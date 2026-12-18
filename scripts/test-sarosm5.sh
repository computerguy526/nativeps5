#!/bin/bash
# SAROS (PPSA07631) integration test for an Apple Silicon Mac: build, unit suites, A/B of the two Metal rows.
# Everything lands in one results folder to send back. Branch `sarosm5` (docs/testing/sarosm5.md).
#
#   scripts/test-sarosm5.sh [--skip-build] [--skip-unit] [--skip-ab] [--reps N]   (N = runs per arm, 1..3, default 2)
#
# Prerequisites: scripts/fetch-components.sh has been run; SAROS is installed and built as a title (README, BUILDING.md:
# `scripts/nps5 build <dump>`), so `scripts/nps5 run PPSA07631 --dry-run` works. AC power, a quiet Mac (no builds, no other
# games), memory guard 18432 MiB: the title's profile sets it, this script never raises it. At most 3 runs per arm.
# Run length: 170 s (the unattended cap is 180 s; the title's run_secs row allows 150 default, 300 max), enough to pass
# the opening movies (boot and intro take about 80 s) and reach the first level load.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(dirname "$HERE")"
. "$HERE/nps5-env.sh"
TID=PPSA07631; SECS=170; REPS=2; DO_BUILD=1; DO_UNIT=1; DO_AB=1
while [ $# -gt 0 ]; do
  case "$1" in
    --skip-build) DO_BUILD=0;; --skip-unit) DO_UNIT=0;; --skip-ab) DO_AB=0;;
    --reps) REPS="${2:?}"; shift;;
    -h|--help) sed -n 2,12p "$0"; exit 0;;
    *) echo "unknown option $1" >&2; exit 2;;
  esac; shift
done
case "$REPS" in 1|2|3) ;; *) echo "--reps must be 1, 2 or 3 (at most 3 runs per arm)" >&2; exit 2;; esac
[ "$(uname -s)-$(uname -m)" = Darwin-arm64 ] || { echo "needs an Apple Silicon Mac" >&2; exit 2; }
unset NPS5_SELF_MEM_LIMIT_MB_OVERRIDE
if [ -n "${NPS5_SELF_MEM_LIMIT_MB:-}" ] && [ "$NPS5_SELF_MEM_LIMIT_MB" -gt 18432 ] 2>/dev/null; then
  echo "NPS5_SELF_MEM_LIMIT_MB=$NPS5_SELF_MEM_LIMIT_MB is above 18432: this test never raises the guard; unset it" >&2; exit 2; fi

STAMP="$(date +%Y%m%d-%H%M%S)"; OUT="${NPS5_RESULTS_DIR:-$REPO/results}/sarosm5-$STAMP"; mkdir -p "$OUT"
LOG="$OUT/test.log"; SUMMARY="$OUT/SUMMARY.txt"
say() { echo "$*" | tee -a "$LOG"; }
step_fail=()
step() {   # step <name> <command...>: output to $OUT/<name>.log, result into the summary
  local n="$1"; shift
  say "== $n"; if "$@" > "$OUT/$n.log" 2>&1; then say "PASS $n"; echo "PASS $n" >> "$SUMMARY"
  else say "FAIL $n (see $OUT/$n.log)"; echo "FAIL $n" >> "$SUMMARY"; step_fail+=("$n"); tail -5 "$OUT/$n.log" | tee -a "$LOG"; fi
}

# ---- machine and revision record
{
  echo "date: $(date)"; echo "machine: $(sysctl -n machdep.cpu.brand_string 2>/dev/null) $(sysctl -n hw.memsize | awk '{printf "%d GiB", $1/1073741824}')"
  echo "macOS: $(sw_vers -productVersion) ($(sw_vers -buildVersion))"; echo "power: $(pmset -g batt | head -1)"
  echo "nativeps5: $(git -C "$REPO" rev-parse HEAD) ($(git -C "$REPO" rev-parse --abbrev-ref HEAD))"
  for c in "$NPS5_RECOMP_DIR" "$NPS5_KYTY_DIR"; do echo "$(basename "$c"): $(git -C "$c" rev-parse HEAD 2>&1) ($(git -C "$c" rev-parse --abbrev-ref HEAD 2>&1))"; done
  echo "lock:"; grep -v '^#' "$REPO/components.lock" | cut -d'|' -f1,6,7
  echo "load: $(uptime)"
} > "$OUT/machine.txt" 2>&1
cat "$OUT/machine.txt" | tee -a "$LOG"
pmset -g batt | head -1 | grep -q 'AC Power' || { say "NOT on AC power: plug in, then run again"; exit 3; }

# the components must be the locked commits (a stale checkout tests the wrong stack)
while IFS='|' read -r name _ _ _ _ _ commit; do
  name="$(echo $name)"; commit="$(echo $commit)"
  case "$name" in ps5recomp) d="$NPS5_RECOMP_DIR";; kyty) d="$NPS5_KYTY_DIR";; *) continue;; esac
  have="$(git -C "$d" rev-parse HEAD 2>/dev/null)"
  if [ "$have" != "$commit" ]; then say "FAIL lock: $name is at ${have:-missing}, components.lock pins $commit (run scripts/fetch-components.sh, or git -C $d checkout $commit)"; exit 4; fi
done < <(grep -v '^#' "$REPO/components.lock")
echo "PASS components match components.lock" | tee -a "$LOG" >> "$SUMMARY"

# ---- 1. build
if [ $DO_BUILD = 1 ]; then
  step build-recomp  "$HERE/build.sh" recomp
  step build-kyty    "$HERE/build.sh" kyty
  [ -f "$NPS5_KYTY_DIR/build-arm64/kyty_gpu_psm.dylib" ] || { say "FAIL build: no kyty_gpu_psm.dylib (Metal renderer): see $OUT/build-kyty.log"; echo "FAIL no Metal renderer lib" >> "$SUMMARY"; step_fail+=("metal-lib"); }
fi

# ---- 2. unit suites
if [ $DO_UNIT = 1 ]; then
  step check-tree-tests   "$HERE/check.sh" --tree --tests
  step test-fetch         python3 "$REPO/tests/test_fetch.py"
  step recomp-go-tests    bash -c "cd '$NPS5_RECOMP_DIR' && go test ./pkg/... ./cmd/..."
  step kyty-psm-deadrt    "$NPS5_KYTY_DIR/tests/psm/run.sh" psm_deadrt
  step kyty-psm-tests     env PSM_TEST_OUT="$OUT/psm-tests-bin" "$NPS5_KYTY_DIR/tests/psm/run.sh" psm_
fi

# ---- 3. A/B: the two Metal rows on (shipped profile) against the old values
# arm new = the profile as it is (KYTY_TEX_MIP_SKIP=0, NPS5_PSM_GROW_KEEPS_WRITTEN=1 on Metal)
# arm old = the Vulkan-era values: KYTY_TEX_MIP_SKIP=2, NPS5_PSM_GROW_KEEPS_WRITTEN=0
if [ $DO_AB = 1 ]; then
  COMMON=(--class func --secs "$SECS" --env NPS5_HAPTICS=0 --env NPS5_RUMBLE_SCALE=0 --env NPS5_AUDIO_NULL=1 --env KYTY_FLIGHTREC=1
          --env NPS5_SHOW_FPS=1 --env KYTY_CP_GAP_STATS=1)
  if ! "$HERE/nps5" run "$TID" "${COMMON[@]}" --tag sarosm5-dry --dry-run > "$OUT/dry-run.log" 2>&1; then
    say "FAIL A/B: 'nps5 run $TID --dry-run' did not pass (SAROS built as a title? see $OUT/dry-run.log)"; echo "FAIL ab-dry-run" >> "$SUMMARY"; step_fail+=("ab-dry-run")
  else
    grep -q 'NPS5_SELF_MEM_LIMIT_MB.*18432\|NPS5_SELF_MEM_LIMIT_MB=18432' "$OUT/dry-run.log" && echo "PASS memory guard 18432 in the run plan" >> "$SUMMARY" \
      || { say "WARN: memory guard 18432 not seen in the plan (see dry-run.log); not raising it"; echo "WARN guard line not found" >> "$SUMMARY"; }
    ARMS_RUN=0
    # order A B B A ... capped at REPS per arm
    order=(new old old new new old); i=0; n_new=0; n_old=0
    while [ $((n_new + n_old)) -lt $((REPS * 2)) ]; do
      arm="${order[$((i % 6))]}"; i=$((i+1))
      if [ "$arm" = new ]; then [ $n_new -ge $REPS ] && continue; n_new=$((n_new+1)); tag="sarosm5-new-$n_new"; extra=()
      else [ $n_old -ge $REPS ] && continue; n_old=$((n_old+1)); tag="sarosm5-old-$n_old"; extra=(--arm "old:KYTY_TEX_MIP_SKIP=2,NPS5_PSM_GROW_KEEPS_WRITTEN=0"); fi
      sleep 20   # a gap between runs: the GPU and the memory settle
      say "== run $tag ($arm, $SECS s; do not touch the Mac)"
      "$HERE/nps5" run "$TID" "${COMMON[@]}" --tag "$tag" ${extra[@]+"${extra[@]}"} > "$OUT/$tag.run.log" 2>&1; rc=$?
      say "run $tag rc=$rc"; echo "run $tag rc=$rc" >> "$SUMMARY"
      rd="$NPS5_SCRATCH/runs/$TID/$tag"; mkdir -p "$OUT/runs/$tag"
      if [ -d "$rd" ]; then
        # small files whole, frame dumps and the flight recorder as they are, the big logs compressed
        ( cd "$rd" && find . -maxdepth 1 -type f \( -name 'run.json' -o -name '*.txt' -o -name '*.tsv' -o -name '*.csv' \) -size -4M -exec cp {} "$OUT/runs/$tag/" \; )
        [ -d "$rd/flightrec" ] && cp -R "$rd/flightrec" "$OUT/runs/$tag/" 2>/dev/null
        find "$rd" -maxdepth 3 -type f \( -name '*.bmp' -o -name '*.png' -o -name '*.ppm' \) 2>/dev/null \
          | while read -r f; do rel="${f#$rd/}"; mkdir -p "$OUT/runs/$tag/$(dirname "$rel")"; cp "$f" "$OUT/runs/$tag/$rel"; done
        for l in $(python3 -I - "$rd/run.json" <<'PY' 2>/dev/null
import json,sys
j=json.load(open(sys.argv[1]))
for v in (j.get("logs") or {}).values():
    print(v)
PY
        ); do [ -f "$l" ] && gzip -c "$l" > "$OUT/runs/$tag/$(basename "$l").gz"; done
        python3 -I - "$rd/run.json" "$tag" <<'PY' | tee -a "$SUMMARY" "$LOG"
import json,sys
j=json.load(open(sys.argv[1])); e=j.get("env") or {}; t=j.get("timings") or {}
print("%s verdict=%s rc=%s peak_footprint_mib=%s KYTY_TEX_MIP_SKIP=%s NPS5_PSM_GROW_KEEPS_WRITTEN=%s MEM_LIMIT=%s lib=%s" % (
  sys.argv[2], j.get("verdict"), j.get("rc"), t.get("peak_footprint_mib"), e.get("KYTY_TEX_MIP_SKIP"),
  e.get("NPS5_PSM_GROW_KEEPS_WRITTEN"), e.get("NPS5_SELF_MEM_LIMIT_MB"), (j.get("components") or {})))
PY
        "$HERE/nps5" analyze frames "$rd" > "$OUT/runs/$tag/frames-stats.txt" 2>&1
        outlog="$(python3 -I -c 'import json,sys;print((json.load(open(sys.argv[1])).get("logs") or {}).get("out",""))' "$rd/run.json" 2>/dev/null)"
        [ -f "$outlog" ] && "$HERE/nps5" analyze gaps "$outlog" > "$OUT/runs/$tag/cpgaps.txt" 2>&1
        # the exit report: the last lines of the run's log (the title prints no exit line at a --secs end, README)
        [ -f "$outlog" ] && tail -n 60 "$outlog" > "$OUT/runs/$tag/exit-report-tail.txt"
        ARMS_RUN=$((ARMS_RUN+1))
      else say "no run folder $rd"; fi
    done
    say "runs finished: $ARMS_RUN"
  fi
fi

# ---- 4. pack the results
( cd "$(dirname "$OUT")" && tar -czf "$OUT.tar.gz" "$(basename "$OUT")" ) && say "results: $OUT and $OUT.tar.gz ($(du -sh "$OUT.tar.gz" | cut -f1))"
echo "---- SUMMARY"; cat "$SUMMARY"
[ ${#step_fail[@]} -eq 0 ] && { echo "ALL STEPS PASSED"; exit 0; } || { echo "FAILED: ${step_fail[*]}"; exit 1; }
