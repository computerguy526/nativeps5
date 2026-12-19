#!/bin/bash
# SAROS (PPSA07631) A/B of the upstream Kyty shader-translator series on an Apple Silicon Mac. One command; everything lands
# in one results folder to send back. Branch `saros-shader-series` (docs/testing/saros-shader-series.md).
#
#   scripts/test-saros-shader-series.sh [--skip-build] [--skip-unit] [--check] [--secs N] [--frames N]
#     --check      prerequisites, both libraries and the two dry runs only (starts no game)
#     --skip-build use the two libraries built by an earlier run (kyty-ssA/ and kyty-ssB/ beside kyty/)
#     --secs N     length of every run, 60..180 (default 170: the same route and length as the standard SAROS A/B)
#     --frames N   frame dumps kept per run in the results folder (default 8, evenly spaced; the runner makes the dumps)
#
# Arms (same profile, same words; only the Kyty library differs):
#   A = Kyty at the commit below the series (SERIES_BASE): today's SAROS test library
#   B = Kyty at the commit components.lock pins (branch saros-shader-series): the same plus the series
# Order: one unscored prepare run of B (the series changes generated shader code, so B's first start compiles new
# shaders), then A, B, A (3 scored runs, the cap). Every run: rumble and haptics off, fps in the title, flight recorder,
# CpGaps stats, memory guard 18432 MiB from the title's profile (never raised here). No 60 fps cap: the SAROS profile has none.
#
# Prerequisites: scripts/fetch-components.sh has been run; SAROS is installed and built as a title (README, BUILDING.md:
# `scripts/nps5 build <dump>`), `scripts/nps5 run PPSA07631 --dry-run` works. AC power, a quiet Mac (no builds, no other games).
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(dirname "$HERE")"
. "$HERE/nps5-env.sh"
TID=PPSA07631; SECS=170; DO_BUILD=1; DO_UNIT=1; CHECK_ONLY=0; NFRAMES=8
SERIES_BASE=e9544a2355f92f43b363f0cb52c6176f3985ea2a     # Kyty saros-coherent-ab: the series is the commits above it
SERIES_WORD=KYTY_DPP_QUAD_PERM                            # a string only the series library holds (its one opt-in word)
while [ $# -gt 0 ]; do
  case "$1" in
    --skip-build) DO_BUILD=0;; --skip-unit) DO_UNIT=0;; --check) CHECK_ONLY=1;;
    --secs) SECS="${2:?}"; shift;; --frames) NFRAMES="${2:?}"; shift;;
    -h|--help) sed -n 2,20p "$0"; exit 0;;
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

STAMP="$(date +%Y%m%d-%H%M%S)"; OUT="${NPS5_RESULTS_DIR:-$REPO/results}/saros-shader-series-$STAMP"; mkdir -p "$OUT"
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
  echo "series base (arm A): $SERIES_BASE"
  echo "lock:"; grep -v '^#' "$REPO/components.lock" | cut -d'|' -f1,6,7
  echo "load: $(uptime)"
} > "$OUT/machine.txt" 2>&1
tee -a "$LOG" < "$OUT/machine.txt"
if [ $CHECK_ONLY = 0 ]; then
  pmset -g batt | head -1 | grep -q 'AC Power' || { say "NOT on AC power: plug in, then run again"; exit 3; }
fi

# the components must be the locked commits (a stale checkout tests the wrong stack)
KYTY_LOCKED=""
while IFS='|' read -r name _ _ _ _ _ commit; do
  name="$(echo $name)"; commit="$(echo $commit)"
  case "$name" in ps5recomp) d="$NPS5_RECOMP_DIR";; kyty) d="$NPS5_KYTY_DIR"; KYTY_LOCKED="$commit";; *) continue;; esac
  have="$(git -C "$d" rev-parse HEAD 2>/dev/null)"
  if [ "$have" != "$commit" ]; then say "FAIL lock: $name is at ${have:-missing}, components.lock pins $commit (run scripts/fetch-components.sh, or git -C $d checkout $commit)"; exit 4; fi
done < <(grep -v '^#' "$REPO/components.lock")
echo "PASS components match components.lock" | tee -a "$LOG" >> "$SUMMARY"
git -C "$NPS5_KYTY_DIR" merge-base --is-ancestor "$SERIES_BASE" "$KYTY_LOCKED" 2>/dev/null \
  || { say "FAIL: the locked Kyty commit does not contain the series base $SERIES_BASE (wrong Kyty branch?)"; echo "FAIL series base" >> "$SUMMARY"; exit 4; }

# The two libraries live in folders beside kyty/ (kyty-ssA, kyty-ssB) so that the library's own search path for the
# AnyPS5 folder (../../anyps5 from the library) is the same as for kyty/build-arm64.
LIB_A="$NPS5_ROOT/kyty-ssA/build-arm64/kyty_gpu_psm.dylib"; LIB_B="$NPS5_ROOT/kyty-ssB/build-arm64/kyty_gpu_psm.dylib"
build_arm() {   # build_arm <commit> <dest lib>: Kyty's Metal renderer at that commit, copied to dest; Kyty is left at the locked commit
  local commit="$1" dest="$2" rc=0
  if [ -n "$(git -C "$NPS5_KYTY_DIR" status --porcelain --untracked-files=no)" ]; then echo "kyty has local changes: commit or stash them first"; return 1; fi
  git -C "$NPS5_KYTY_DIR" checkout -q --detach "$commit" || return 1
  "$HERE/build.sh" kyty || rc=1
  if [ $rc = 0 ]; then mkdir -p "$(dirname "$dest")" && cp -f "$NPS5_KYTY_DIR/build-arm64/kyty_gpu_psm.dylib" "$dest" || rc=1; fi
  git -C "$NPS5_KYTY_DIR" checkout -q --detach "$KYTY_LOCKED" || rc=1
  return $rc
}

# ---- 1. build (A first, then B: Kyty ends at the locked commit and its build folder holds B)
if [ $DO_BUILD = 1 ] && [ $CHECK_ONLY = 0 ]; then
  step build-recomp  "$HERE/build.sh" recomp
  step build-kyty-A  build_arm "$SERIES_BASE" "$LIB_A"
  step build-kyty-B  build_arm "$KYTY_LOCKED" "$LIB_B"
fi
for l in "$LIB_A" "$LIB_B"; do
  [ -f "$l" ] || { say "FAIL no library at $l (run without --skip-build once)"; echo "FAIL missing $l" >> "$SUMMARY"; exit 5; }
done
SHA_A="$(sha16 "$LIB_A")"; SHA_B="$(sha16 "$LIB_B")"
say "LIB A sha256_16=$SHA_A $LIB_A"; say "LIB B sha256_16=$SHA_B $LIB_B"
{ echo "LIB A sha256_16=$SHA_A"; echo "LIB B sha256_16=$SHA_B"; } >> "$SUMMARY"
# B must hold the series (its opt-in word), A must not: two copies of one library would be an A/A test
if strings -a "$LIB_B" | grep -q "$SERIES_WORD" && ! strings -a "$LIB_A" | grep -q "$SERIES_WORD" && [ "$SHA_A" != "$SHA_B" ]; then
  echo "PASS libraries: B holds the series ($SERIES_WORD), A does not" | tee -a "$LOG" >> "$SUMMARY"
else say "FAIL the libraries are not A = without the series, B = with it (rebuild without --skip-build)"; echo "FAIL library arms" >> "$SUMMARY"; exit 5; fi

# ---- 2. unit suites
if [ $DO_UNIT = 1 ] && [ $CHECK_ONLY = 0 ]; then
  step check-tree-tests     "$HERE/check.sh" --tree --tests
  step test-saros-series    python3 -I "$REPO/tests/test_saros_series.py"
  step kyty-psm-deadrt      "$NPS5_KYTY_DIR/tests/psm/run.sh" psm_deadrt
fi

# ---- 3. A/B
COMMON=(--class func --secs "$SECS" --env NPS5_HAPTICS=0 --env NPS5_RUMBLE_SCALE=0 --env NPS5_AUDIO_NULL=1 --env KYTY_FLIGHTREC=1
        --env NPS5_SHOW_FPS=1 --env KYTY_CP_GAP_STATS=1)
ARM_A=(--arm "A:kyty=$LIB_A"); ARM_B=(--arm "B:kyty=$LIB_B")
bad=0
for a in A B; do
  if [ $a = A ]; then arm=("${ARM_A[@]}"); want="$LIB_A"; else arm=("${ARM_B[@]}"); want="$LIB_B"; fi
  if ! "$HERE/nps5" run "$TID" "${COMMON[@]}" "${arm[@]}" --tag "saros-ss-dry$a" --dry-run > "$OUT/dry-run-$a.log" 2>&1; then
    say "FAIL: 'nps5 run $TID --dry-run' (arm $a) did not pass (SAROS built as a title? see $OUT/dry-run-$a.log)"; bad=1; continue; fi
  grep -q "NPS5_KYTY_GPU_LIB=$want" "$OUT/dry-run-$a.log" || { say "arm $a plan does not load $want"; bad=1; }
  grep -q "renderer: metal" "$OUT/dry-run-$a.log" || { say "arm $a plan is not on the Metal renderer"; bad=1; }
done
[ $bad = 0 ] || { echo "FAIL arm plans" >> "$SUMMARY"; exit 6; }
echo "PASS arm plans: A loads the library without the series, B the one with it, both on the Metal renderer" | tee -a "$LOG" >> "$SUMMARY"
grep -q '18432' "$OUT/dry-run-A.log" && echo "PASS memory guard 18432 in the run plan" >> "$SUMMARY" || { say "WARN: 18432 not seen in the plan (see dry-run-A.log); not raising it"; echo "WARN guard line not found" >> "$SUMMARY"; }
[ $CHECK_ONLY = 1 ] && { say "--check done: both libraries and both arms checked, nothing was run. Results: $OUT"; cat "$SUMMARY"; exit 0; }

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
  [ "$(sha16 "$LIB_A")" = "$SHA_A" ] && [ "$(sha16 "$LIB_B")" = "$SHA_B" ] || { say "WARN: a library changed during the run ($tag)"; echo "WARN lib changed during $tag" >> "$SUMMARY"; }
}

do_run saros-ss-prepB 0 "${ARM_B[@]}"      # unscored: the series re-keys part of the shader cache; this run builds it
do_run saros-ss-A1 1 "${ARM_A[@]}"
do_run saros-ss-B1 1 "${ARM_B[@]}"
do_run saros-ss-A2 1 "${ARM_A[@]}"

# ---- 4. summary and the A-against-B pictures
python3 -I "$HERE/saros_series_summary.py" --runs "$RUNS_ROOT" --lib-a "$LIB_A" --lib-b "$LIB_B" \
  saros-ss-A1:A saros-ss-B1:B saros-ss-A2:A 2>&1 | tee -a "$SUMMARY" "$LOG"
mkdir -p "$OUT/pics"
"$HERE/nps5" pics "$RUNS_ROOT/saros-ss-A1" "$RUNS_ROOT/saros-ss-B1" --out "$OUT/pics/A1-vs-B1.png" --max 12 > "$OUT/pics/A1-vs-B1.txt" 2>&1
"$HERE/nps5" pics "$RUNS_ROOT/saros-ss-A2" "$RUNS_ROOT/saros-ss-B1" --out "$OUT/pics/A2-vs-B1.png" --max 12 > "$OUT/pics/A2-vs-B1.txt" 2>&1
"$HERE/nps5" pics "$RUNS_ROOT/saros-ss-A1" "$RUNS_ROOT/saros-ss-A2" --out "$OUT/pics/A1-vs-A2-AA-control.png" --max 12 > "$OUT/pics/A1-vs-A2-AA-control.txt" 2>&1
say "pictures: $OUT/pics (each sheet row = A | B | difference heat; the A1-vs-A2 control shows what a clean pair looks like)"

# ---- 5. pack the results
( cd "$(dirname "$OUT")" && tar -czf "$OUT.tar.gz" "$(basename "$OUT")" ) && say "results: $OUT and $OUT.tar.gz ($(du -sh "$OUT.tar.gz" | cut -f1))"
echo "---- SUMMARY"; cat "$SUMMARY"
say "Send me this folder: $OUT (or $OUT.tar.gz)"
[ ${#step_fail[@]} -eq 0 ] && { echo "ALL STEPS PASSED"; exit 0; } || { echo "FAILED: ${step_fail[*]}"; exit 1; }
