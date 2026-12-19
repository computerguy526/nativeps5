# SAROS shader-series A/B (branch `saros-shader-series`)

For an Apple Silicon Mac with SAROS (PPSA07631) installed and built as a title. Question: does the upstream Kyty
shader-translator series (the commits of the upstream KytyPS5 line since 2026-11-19 that apply to our translator) change
the SAROS picture, the shader cache or the speed? The test runs the same profile with two Kyty libraries that differ only
by the series.

The branch is the `saros-coherent-ab` stack. `components.lock` pins Kyty branch `saros-shader-series` = Kyty
`saros-coherent-ab` plus the series commits; the translator pin is unchanged.

What the series changes by default (all in the shader translator): storage
image swizzles that equal the format's fill order are dropped (indirect storage images keep theirs), per-vertex pixel
inputs interpolated as P0 + deltas, cached runtime-value validation, an earlier non-invariant Phi reject and a memo in
resource-plan extraction, the V_CMP_NLE_F16 compare, one EXEC read per V_MOVRELD_B32, and V_RSQ_F64. The DPP quad_perm
reads through quad operations are in the library but off (`KYTY_DPP_QUAD_PERM=1` turns them on; this test leaves them off).

## Get it

    git clone https://github.com/computerguy526/nativeps5.git && cd nativeps5
    git fetch origin saros-shader-series && git checkout saros-shader-series
    scripts/fetch-components.sh            # clones ps5recomp, kyty, anyps5 at the pinned commits (components.lock)

(If you already have the `saros-coherent-ab` checkout: `git fetch origin saros-shader-series && git checkout saros-shader-series && scripts/fetch-components.sh`.)
Then BUILDING.md for the prerequisites, and build SAROS as a title once (`scripts/nps5 build <your SAROS dump>`; README) so
`scripts/nps5 run PPSA07631 --dry-run` works.

The test builds the translator and Kyty twice itself: arm A at the commit below the series, arm B at the locked commit. The
two libraries go to `kyty-ssA/build-arm64/` and `kyty-ssB/build-arm64/` beside `kyty/`; Kyty is checked out back at the
locked commit afterwards (it refuses to start when the Kyty checkout has local changes). A second start can skip the two
builds with `--skip-build`. The script refuses two libraries that are not A = without the series, B = with it.

## Rules for the run

- On AC power (refused on battery), a quiet Mac: no builds, no other games, no screen sharing, no video. Do not touch the Mac
  while a run is going.
- Memory guard 18432 MiB: it is in the title's profile; the script never raises it and stops if you set a higher `NPS5_SELF_MEM_LIMIT_MB`.
- Four runs of 170 s: one unscored prepare run of arm B, then A, B, A (3 scored runs, the cap). About 15 minutes plus the builds.
- Muted, no haptics, no rumble, fps in the window title.

## Run

    scripts/test-saros-shader-series.sh --check     # optional: prerequisites, both libraries and both arm plans, no game start
    scripts/test-saros-shader-series.sh

`--check` needs the two libraries: run the full command once, or build them first with the full command and stop it
after the builds. Options: `--skip-build`, `--skip-unit`, `--secs N` (60..180, default 170), `--frames N` (dumps kept per run, default 8).

| arm | Kyty library | words |
|---|---|---|
| A | `kyty-ssA/build-arm64/kyty_gpu_psm.dylib` (Kyty `saros-coherent-ab`, without the series) | standard profile |
| B | `kyty-ssB/build-arm64/kyty_gpu_psm.dylib` (Kyty `saros-shader-series`) | standard profile |

All runs: `KYTY_FLIGHTREC=1`, `KYTY_CP_GAP_STATS=1`, `NPS5_SHOW_FPS=1`, `NPS5_HAPTICS=0 NPS5_RUMBLE_SCALE=0`, `--class func`.
The series changes generated shader code, so part of B's shader cache is new: that is what the unscored prepare run is for.

## Results

`results/saros-shader-series-<time>/` and `results/saros-shader-series-<time>.tar.gz`. **Send me this folder** (the
`.tar.gz` is the same thing; if it is too big, drop `runs/*/frames`).

- `SUMMARY.txt`: PASS/FAIL per step; both `LIB ... sha256_16=` lines; per run: verdict, peak footprint, the library the run
  loaded (`WRONG LIB` if not the arm's), live shader/pipeline builds since the start, CpGaps wall and commit ms per frame
  over the steady windows (from 100 s on); then A and B means, B against A in percent and the A-to-A spread as the noise floor.
- `pics/A1-vs-B1.png`, `pics/A2-vs-B1.png`: one row per pair of frame dumps, A | B | difference heat. `pics/A1-vs-A2-AA-control.png`
  is A against A: what a clean pair looks like (the scene moves, so some difference is normal).
- `runs/<tag>/`: `run.json`, `frames/`, `frames-stats.txt`, `cpgaps.txt`, flight recorder, compressed run logs, exit-report tail.
- `machine.txt`, one log per step, `dry-run-A.log` and `dry-run-B.log`.

## Judging

- Picture (the real test): open the `pics` sheets. Missing geometry, wrong colours, flicker or shimmer in B that A1-vs-A2
  does not show = FAIL. Also tell us what you saw on screen.
- Live builds: a scored B run should show 0 (the prepare run built B's shaders); live builds in B but not in A mean the
  prepare run did not cover the route.
- Speed: B against A in wall ms/frame, against the noise floor. Within the noise is NEUTRAL.
- A run with a verdict other than DONE_FIXED, a crash, or a frame over 500 ms is a FAIL for that arm.

Frame dumps and logs are of the game's picture: keep the archive private between you and us.
