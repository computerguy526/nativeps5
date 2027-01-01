#!/bin/bash
# Keel word table check for scripts/check.sh --tests (listed in .nps5-check-tests on the keel branch).
# KEEL_KYTY_SRC=<Kyty fork keel tree> (the gate sets it, with KEEL_CFG_STRICT=1: no tree = failure; locally only a sibling worktree at the components.lock kyty commit is found; none = skipped with a note). With KEEL_RECOMP_SRC and KEEL_ANYPS5_SRC also set the whole
# generated table is compared (stale = fail); otherwise only completeness: every profile/preset word must be registered.
# A profile change without `scripts/keel_cfg_words.py --write` fails here.
set -e
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -z "${KEEL_KYTY_SRC:-}" ]; then
  # Not given: use the sibling Kyty worktree (wt/*) that is checked out at exactly the commit components.lock pins for
  # kyty. Never "the newest tree": a stale sibling (wt/v2rc5-kyty once) passed or failed this check for the wrong words.
  # KEEL_CFG_LOCATE=<components.lock> overrides the lock path (tests).
  lock="${KEEL_CFG_LOCATE:-$here/../components.lock}"
  pin=""
  [ -f "$lock" ] && pin="$(awk -F'|' '$1 ~ /^[[:space:]]*kyty[[:space:]]*$/ {gsub(/[[:space:]]/, "", $7); print $7; exit}' "$lock")"
  # Bring-up branch (docs/bringup/): its profile words are registered on the Kyty bring-up commit named in
  # components.bringup ("kyty | <commit>"), not on the release pin; that commit wins when the file is there.
  # KEEL_CFG_BRINGUP=<file> overrides its path (tests); with KEEL_CFG_LOCATE set and no override it is not read.
  bringup="${KEEL_CFG_BRINGUP:-}"
  [ -z "$bringup" ] && [ -z "${KEEL_CFG_LOCATE:-}" ] && bringup="$here/../components.bringup"
  if [ -n "$bringup" ] && [ -f "$bringup" ]; then
    b="$(awk -F'|' '$1 ~ /^[[:space:]]*kyty[[:space:]]*$/ {gsub(/[[:space:]]/, "", $2); print $2; exit}' "$bringup")"
    [ -n "$b" ] && pin="$b"
  fi
  if [ -n "$pin" ]; then
    for d in "$here"/../../*/; do
      [ -f "$d/src/keel/diag/words.inc" ] || continue
      head="$(git -C "$d" rev-parse HEAD 2>/dev/null || true)"
      if [ "$head" = "$pin" ]; then KEEL_KYTY_SRC="$(cd "$d" && pwd)"; break; fi
    done
  fi
fi
if [ -z "${KEEL_KYTY_SRC:-}" ]; then
  if [ "${KEEL_CFG_STRICT:-}" = 1 ]; then
    echo "keel_cfg_check: FAIL: KEEL_KYTY_SRC not set and no sibling Kyty tree is at the commit components.lock pins (the gate and CI must pass KEEL_KYTY_SRC)" >&2
    exit 1
  fi
  echo "keel_cfg_check: SKIPPED: no Kyty keel tree at the pinned commit (set KEEL_KYTY_SRC=<tree>; the gate and CI do, with KEEL_CFG_STRICT=1 this is a failure)" >&2
  exit 0
fi
words="$KEEL_KYTY_SRC/src/keel/diag/words.inc"
[ -f "$words" ] || { echo "keel_cfg_check: $words not found" >&2; exit 1; }
if [ -n "${KEEL_RECOMP_SRC:-}" ] && [ -n "${KEEL_ANYPS5_SRC:-}" ]; then
  exec python3 -I "$here/keel_cfg_words.py" --words "$words" --check "kyty=$KEEL_KYTY_SRC" "recomp=$KEEL_RECOMP_SRC" "anyps5=$KEEL_ANYPS5_SRC"
fi
exec python3 -I "$here/keel_cfg_words.py" --words "$words" --check --registered
