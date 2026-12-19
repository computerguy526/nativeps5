#!/bin/bash
# SAROS (PPSA07631) A/B of the coherent-atomics words on an Apple Silicon Mac. One command; everything lands in one
# results folder to send back. Branch `saros-coherent-ab` (docs/testing/saros-coherent.md).
#
#   scripts/test-saros-coherent.sh [--skip-build] [--skip-unit] [--check] [--secs N] [--frames N]
#     --check    prerequisites and the two dry runs only (prints both arms' words; starts no game)
#     --secs N   length of every run, 60..180 (default 170: the same route and length as the standard SAROS A/B)
#     --frames N frame dumps kept per run in the results folder (default 8, evenly spaced; the runner makes the dumps)
#
# Arms (same library, only the words differ):
#   A = the standard SAROS profile: r.Nanite.PersistentThreadsCulling=0, none of the coherent words
#   B = r.Nanite.PersistentThreadsCulling=1 + KYTY_INDIRECT_COHERENT=1 + KYTY_COHERENT_BDA_ATOMIC=1 + KYTY_COHERENT_BUFFER_ATOMIC=1
# Order: one unscored prepare run of B (builds B's shader cache; the words change the codegen key), then A, B, A (3 scored
# runs, the cap). Every run: NPS5_PSM_LOOP_COUNT=1, rumble and haptics off, fps in the title, flight recorder, CpGaps stats,
# memory guard 18432 MiB from the title's profile (never raised here). 60 fps cap: the SAROS profile has none, so none is set.
#
# Prerequisites: scripts/fetch-components.sh has been run; SAROS is installed and built as a title (README, BUILDING.md:
# `scripts/nps5 build <dump>`), `scripts/nps5 run PPSA07631 --dry-run` works. AC power, a quiet Mac (no builds, no other games).
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(dirname "$HERE")"
. "$HERE/nps5-env.sh"
TID=PPSA07631; SECS=170; DO_BUILD=1; DO_UNIT=1; CHECK_ONLY=0; NFRAMES=8
while [ $# -gt 0 ]; do
  case "$1" in
    --skip-build) DO_BUILD=0;; --skip-unit) DO_UNIT=0;; --check) CHECK_ONLY=1;;
    --secs) SECS="${2:?}"; shift;; --frames) NFRAMES="${2:?}"; shift;;
    -h|--help) sed -n 2,19p "$0"; exit 0;;
    *) echo "unknown option $1" >&2; exit 2;;
  esac; shift
done
case "$SECS" in ''|*[!0-9]*) echo "--secs must be a number" >&2; exit 2;; esac
[ "$SECS" -ge 60 ] && [ "$SECS" -le 180 ] || { echo "--secs must be 60..180 (the unattended cap is 180 s)" >&2; exit 2; }
case "$NFRAMES" in ''|*[!0-9]*) echo "--frames must be a number" >&2; exit 2;; esac
[ "$(uname -s)-$(uname -m)" = Darwin-arm64 ] || { echo "needs an Apple Silicon Mac" >&2; exit 2; }
unset NPS5_SELF_MEM_LIMIT_MB_OVERRIDE
if [ -n "${NPS5_SELF_MEM_LIMIT_MB:-}" ] && [ "$NPS5_SELF_MEM_LIMIT_MB" -gt 18432 ] 2>/dev/null; then
  echo "NPS5_SELF_MEM_LIMIT_MB=$NPS5_SELF_MEM_LIMIT_MB is above 18432: this test never raises the guard; unset it" >&2; exit 2; fi

STAMP="$(date +%Y%m%d-%H%M%S)"; OUT="${NPS5_RESULTS_DIR:-$REPO/results}/saros-coherent-$STAMP"; mkdir -p "$OUT"
LOG="$OUT/test.log"; SUMMARY="$OUT/SUMMARY.txt"
say() { echo "$*" | tee -a "$LOG"; }
step_fail=()
step() {   # step <name> <command...>: output to $OUT/<name>.log, result into the summary
  local n="$1"; shift
  say "== $n"; if "$@" > "$OUT/$n.log" 2>&1; then say "PASS $n"; echo "PASS $n" >> "$SUMMARY"
  else say "FAIL $n (see $OUT/$n.log)"; echo "FAIL $n" >> "$SUMMARY"; step_fail+=("$n"); tail -5 "$OUT/$n.log" | tee -a "$LOG"; fi
}
sha16() { shasum -a 256 "$1" 2>/dev/null | cut -c1-16; }

# ---- machine and revision record
{
  echo "date: $(date)"; echo "machine: $(sysctl -n machdep.cpu.brand_string 2>/dev/null) $(sysctl -n hw.memsize | awk '{printf "%d GiB", $1/1073741824}')"
  echo "macOS: $(sw_vers -productVersion) ($(sw_vers -buildVersion))"; echo "power: $(pmset -g batt | head -1)"
  echo "nativeps5: $(git -C "$REPO" rev-parse HEAD) ($(git -C "$REPO" rev-parse --abbrev-ref HEAD))"
  for c in "$NPS5_RECOMP_DIR" "$NPS5_KYTY_DIR"; do echo "$(basename "$c"): $(git -C "$c" rev-parse HEAD 2>&1) ($(git -C "$c" rev-parse --abbrev-ref HEAD 2>&1))"; done
  echo "lock:"; grep -v '^#' "$REPO/components.lock" | cut -d'|' -f1,6,7
  echo "load: $(uptime)"
} > "$OUT/machine.txt" 2>&1
tee -a "$LOG" < "$OUT/machine.txt"
if [ $CHECK_ONLY = 0 ]; then
  pmset -g batt | head -1 | grep -q 'AC Power' || { say "NOT on AC power: plug in, then run again"; exit 3; }
fi

# the components must be the locked commits (a stale checkout tests the wrong stack)
while IFS='|' read -r name _ _ _ _ _ commit; do
  name="$(echo $name)"; commit="$(echo $commit)"
  case "$name" in ps5recomp) d="$NPS5_RECOMP_DIR";; kyty) d="$NPS5_KYTY_DIR";; *) continue;; esac
  have="$(git -C "$d" rev-parse HEAD 2>/dev/null)"
  if [ "$have" != "$commit" ]; then say "FAIL lock: $name is at ${have:-missing}, components.lock pins $commit (run scripts/fetch-components.sh, or git -C $d checkout $commit)"; exit 4; fi
done < <(grep -v '^#' "$REPO/components.lock")
echo "PASS components match components.lock" | tee -a "$LOG" >> "$SUMMARY"
LIB="$NPS5_KYTY_DIR/build-arm64/kyty_gpu_psm.dylib"

# ---- 1. build (skip with --skip-build when you built it already, or copied the prebuilt kyty_gpu_psm.dylib to $LIB)
if [ $DO_BUILD = 1 ] && [ $CHECK_ONLY = 0 ]; then
  step build-recomp  "$HERE/build.sh" recomp
  step build-kyty    "$HERE/build.sh" kyty
fi
if [ ! -f "$LIB" ]; then say "FAIL no Metal renderer library at $LIB (build it: scripts/build.sh kyty)"; echo "FAIL no Metal renderer lib" >> "$SUMMARY"; exit 5; fi
LIBSHA="$(sha16 "$LIB")"
say "LIB sha256_16=$LIBSHA $LIB (the library every run loads; recorded again after the runs)"; echo "LIB sha256_16=$LIBSHA" >> "$SUMMARY"
# the coherent words must be in this library (a Kyty without them would run B as a plain PTC=1 test)
if strings -a "$LIB" 2>/dev/null | grep -q 'KYTY_COHERENT_BUFFER_ATOMIC' && strings -a "$LIB" | grep -q 'KYTY_COHERENT_BDA_ATOMIC'; then
  echo "PASS library knows KYTY_COHERENT_BDA_ATOMIC and KYTY_COHERENT_BUFFER_ATOMIC" | tee -a "$LOG" >> "$SUMMARY"
else say "FAIL the library does not contain the coherent words: wrong Kyty (branch saros-coherent-ab?)"; echo "FAIL lib lacks coherent words" >> "$SUMMARY"; exit 5; fi

# ---- 2. unit suites
if [ $DO_UNIT = 1 ] && [ $CHECK_ONLY = 0 ]; then
  step check-tree-tests   "$HERE/check.sh" --tree --tests
  step test-saros-coherent python3 -I "$REPO/tests/test_saros_coherent.py"
  step kyty-psm-deadrt    "$NPS5_KYTY_DIR/tests/psm/run.sh" psm_deadrt
  step kyty-coherent-poll env PSM_TEST_OUT="$OUT/psm-tests-bin" "$NPS5_KYTY_DIR/tests/psm/run.sh" coherent_poll
fi

# ---- 3. A/B
COMMON=(--class func --secs "$SECS" --env NPS5_HAPTICS=0 --env NPS5_RUMBLE_SCALE=0 --env NPS5_AUDIO_NULL=1 --env KYTY_FLIGHTREC=1
        --env NPS5_SHOW_FPS=1 --env KYTY_CP_GAP_STATS=1 --env NPS5_PSM_LOOP_COUNT=1)
if ! "$HERE/nps5" run "$TID" "${COMMON[@]}" --tag saros-coh-dryA --dry-run > "$OUT/dry-run-A.log" 2>&1; then
  say "FAIL: 'nps5 run $TID --dry-run' did not pass (SAROS built as a title? see $OUT/dry-run-A.log)"; echo "FAIL dry-run A" >> "$SUMMARY"; exit 6; fi
# the profile's own cvar list, with only the persistent-culling value changed for B
UEC="$(grep -o 'NPS5_UECVAR_SET=[^[:space:]"'"'"']*' "$OUT/dry-run-A.log" | head -1 | cut -d= -f2-)"
if [ -z "$UEC" ]; then
  UEC="$(awk -F'\t' '$1=="env" && $2 ~ /^NPS5_UECVAR_SET=/ {print substr($2, index($2,"=")+1); exit}' "$REPO/games/$TID/game.tsv")"; fi
case "$UEC" in *r.Nanite.PersistentThreadsCulling=0*) ;; *) say "FAIL: the profile's NPS5_UECVAR_SET lacks r.Nanite.PersistentThreadsCulling=0, cannot derive arm B: '$UEC'"; echo "FAIL cvar list" >> "$SUMMARY"; exit 6;; esac
UEC_B="${UEC/r.Nanite.PersistentThreadsCulling=0/r.Nanite.PersistentThreadsCulling=1}"
ARM_B=(--env "NPS5_UECVAR_SET=$UEC_B" --env KYTY_INDIRECT_COHERENT=1 --env KYTY_COHERENT_BDA_ATOMIC=1 --env KYTY_COHERENT_BUFFER_ATOMIC=1)
"$HERE/nps5" run "$TID" "${COMMON[@]}" "${ARM_B[@]}" --tag saros-coh-dryB --dry-run > "$OUT/dry-run-B.log" 2>&1 \
  || { say "FAIL: dry run of arm B refused (see $OUT/dry-run-B.log)"; echo "FAIL dry-run B" >> "$SUMMARY"; exit 6; }
bad=0
for w in KYTY_INDIRECT_COHERENT=1 KYTY_COHERENT_BDA_ATOMIC=1 KYTY_COHERENT_BUFFER_ATOMIC=1 PersistentThreadsCulling=1; do grep -q "$w" "$OUT/dry-run-B.log" || { say "arm B plan lacks $w"; bad=1; }; done
for w in KYTY_COHERENT_BDA_ATOMIC KYTY_COHERENT_BUFFER_ATOMIC; do grep -q "$w" "$OUT/dry-run-A.log" && { say "arm A plan has $w"; bad=1; }; done
grep -q 'PersistentThreadsCulling=0' "$OUT/dry-run-A.log" || { say "arm A plan lacks PersistentThreadsCulling=0"; bad=1; }
[ $bad = 0 ] || { echo "FAIL arm plans" >> "$SUMMARY"; exit 6; }
echo "PASS arm plans: A = PTC 0 and no coherent word; B = PTC 1 and the three words" | tee -a "$LOG" >> "$SUMMARY"
grep -q '18432' "$OUT/dry-run-A.log" && echo "PASS memory guard 18432 in the run plan" >> "$SUMMARY" || { say "WARN: 18432 not seen in the plan (see dry-run-A.log); not raising it"; echo "WARN guard line not found" >> "$SUMMARY"; }
[ $CHECK_ONLY = 1 ] && { say "--check done: both arms planned, nothing was run. Results: $OUT"; cat "$SUMMARY"; exit 0; }

RUNS_ROOT="$NPS5_SCRATCH/runs/$TID"
do_run() {   # do_run <tag> <scored 0|1> <extra args...>
  local tag="$1" scored="$2"; shift 2
  sleep 20   # a gap between runs: the GPU and the memory settle
  say "== run $tag ($SECS s; do not touch the Mac)"
  "$HERE/nps5" run "$TID" "${COMMON[@]}" --tag "$tag" "$@" > "$OUT/$tag.run.log" 2>&1; local rc=$?
  say "run $tag rc=$rc"; echo "run $tag rc=$rc" >> "$SUMMARY"
  local rd="$RUNS_ROOT/$tag"; [ -d "$rd" ] || { say "no run folder $rd"; return; }
  [ "$scored" = 1 ] || return
  mkdir -p "$OUT/runs/$tag"
  ( cd "$rd" && find . -maxdepth 1 -type f \( -name 'run.json' -o -name '*.txt' -o -name '*.tsv' -o -name '*.csv' \) -size -4M -exec cp {} "$OUT/runs/$tag/" \; )
  [ -d "$rd/flightrec" ] && cp -R "$rd/flightrec" "$OUT/runs/$tag/" 2>/dev/null
  # the runner's frame dumps are evenly spaced over the run (same present spacing in every run): keep NFRAMES of them, evenly
  local files n i idx
  files=(); while IFS= read -r f; do files+=("$f"); done < <(find "$rd" -maxdepth 3 -type f \( -name '*.bmp' -o -name '*.png' -o -name '*.ppm' \) 2>/dev/null | sort -V)
  n=${#files[@]}
  if [ "$n" -gt 0 ] && [ "$NFRAMES" -gt 0 ]; then
    mkdir -p "$OUT/runs/$tag/frames"
    for ((i = 0; i < NFRAMES && i < n; i++)); do
      if [ "$NFRAMES" -gt 1 ]; then idx=$(( i * (n - 1) / (NFRAMES - 1) )); else idx=0; fi
      cp "${files[$idx]}" "$OUT/runs/$tag/frames/" 2>/dev/null
    done
  fi
  local l
  for l in $(python3 -I - "$rd/run.json" <<'PY' 2>/dev/null
import json,sys
j=json.load(open(sys.argv[1]))
for v in (j.get("logs") or {}).values():
    print(v)
PY
  ); do [ -f "$l" ] && gzip -c "$l" > "$OUT/runs/$tag/$(basename "$l").gz"; done
  "$HERE/nps5" analyze frames "$rd" > "$OUT/runs/$tag/frames-stats.txt" 2>&1
  local outlog; outlog="$(python3 -I -c 'import json,sys;print((json.load(open(sys.argv[1])).get("logs") or {}).get("out",""))' "$rd/run.json" 2>/dev/null)"
  [ -f "$outlog" ] && { "$HERE/nps5" analyze gaps "$outlog" > "$OUT/runs/$tag/cpgaps.txt" 2>&1; tail -n 60 "$outlog" > "$OUT/runs/$tag/exit-report-tail.txt"; }
  [ "$(sha16 "$LIB")" = "$LIBSHA" ] || { say "WARN: the library changed during the run ($tag)"; echo "WARN lib changed during $tag" >> "$SUMMARY"; }
}

do_run saros-coh-prepB 0 "${ARM_B[@]}"      # unscored: B's words re-key the shader cache; this run builds it
do_run saros-coh-A1 1
do_run saros-coh-B1 1 "${ARM_B[@]}"
do_run saros-coh-A2 1

# ---- 4. summary and the A-against-B pictures
python3 -I "$HERE/saros_coherent_summary.py" --runs "$RUNS_ROOT" --lib "$LIB" --lib-sha "$LIBSHA" \
  saros-coh-A1:A saros-coh-B1:B saros-coh-A2:A 2>&1 | tee -a "$SUMMARY" "$LOG"
mkdir -p "$OUT/pics"
"$HERE/nps5" pics "$RUNS_ROOT/saros-coh-A1" "$RUNS_ROOT/saros-coh-B1" --out "$OUT/pics/A1-vs-B1.png" --max 12 > "$OUT/pics/A1-vs-B1.txt" 2>&1
"$HERE/nps5" pics "$RUNS_ROOT/saros-coh-A2" "$RUNS_ROOT/saros-coh-B1" --out "$OUT/pics/A2-vs-B1.png" --max 12 > "$OUT/pics/A2-vs-B1.txt" 2>&1
"$HERE/nps5" pics "$RUNS_ROOT/saros-coh-A1" "$RUNS_ROOT/saros-coh-A2" --out "$OUT/pics/A1-vs-A2-AA-control.png" --max 12 > "$OUT/pics/A1-vs-A2-AA-control.txt" 2>&1
say "pictures: $OUT/pics (each sheet row = A | B | difference heat; the A1-vs-A2 control shows what a clean pair looks like)"

# ---- 5. pack the results
( cd "$(dirname "$OUT")" && tar -czf "$OUT.tar.gz" "$(basename "$OUT")" ) && say "results: $OUT and $OUT.tar.gz ($(du -sh "$OUT.tar.gz" | cut -f1))"
echo "---- SUMMARY"; cat "$SUMMARY"
say "Send me this folder: $OUT (or $OUT.tar.gz)"
[ ${#step_fail[@]} -eq 0 ] && { echo "ALL STEPS PASSED"; exit 0; } || { echo "FAILED: ${step_fail[*]}"; exit 1; }
