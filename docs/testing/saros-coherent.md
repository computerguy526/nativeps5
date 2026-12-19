# SAROS coherent-atomics A/B (branch `saros-coherent-ab`)

For an Apple Silicon Mac with SAROS (PPSA07631) installed and built as a title. Question: with persistent-threads Nanite culling
on (`r.Nanite.PersistentThreadsCulling=1`), do the three coherent words (`KYTY_INDIRECT_COHERENT`, `KYTY_COHERENT_BDA_ATOMIC`,
`KYTY_COHERENT_BUFFER_ATOMIC`) make the culling kernels finish their hand-offs (no budget cuts, a picture equal to the standard
profile), and what does it cost? The words are off by default; this test is the only place they are on.

The branch is the `sarosm5` stack (same translator branch, Kyty `sarosm5` plus the coherent-atomics commits). `components.lock`
pins Kyty branch `saros-coherent-ab`; the translator pin is unchanged from `sarosm5`.

## Get it

    git clone https://github.com/computerguy526/nativeps5.git && cd nativeps5
    git fetch origin saros-coherent-ab && git checkout saros-coherent-ab
    scripts/fetch-components.sh            # clones ps5recomp, kyty, anyps5 at the pinned commits (components.lock)

(If you already have the `sarosm5` checkout: `git fetch origin saros-coherent-ab && git checkout saros-coherent-ab && scripts/fetch-components.sh`.)
Then BUILDING.md for the prerequisites, and build SAROS as a title once (`scripts/nps5 build <your SAROS dump>`; README) so
`scripts/nps5 run PPSA07631 --dry-run` works.

The test builds the translator and Kyty (including the Metal renderer library `kyty_gpu_psm.dylib`) itself. If you would rather
not build Kyty, copy a prebuilt `kyty_gpu_psm.dylib` from the branch's Kyty commit (we hand it to you directly, it is not in
GitHub) to `kyty/build-arm64/kyty_gpu_psm.dylib` and pass `--skip-build`. The summary prints its sha, and the script refuses a
library that does not contain the coherent words.

## Rules for the run

- On AC power (refused on battery), a quiet Mac: no builds, no other games, no screen sharing, no video. Do not touch the Mac
  while a run is going.
- Memory guard 18432 MiB: it is in the title's profile; the script never raises it and stops if you set a higher `NPS5_SELF_MEM_LIMIT_MB`.
- Four runs of 170 s: one unscored prepare run of arm B, then A, B, A (3 scored runs, the cap). About 15 minutes plus the build.
  The first 80 s of every run are boot and the opening movies, then the first level loads (same route and length as the standard SAROS A/B).
- Muted, no haptics, no rumble, fps in the window title.

## Run

    scripts/test-saros-coherent.sh --check     # optional: prerequisites and both arm plans only, no game start
    scripts/test-saros-coherent.sh

Options: `--skip-build`, `--skip-unit`, `--secs N` (60..180, default 170), `--frames N` (dumps kept per run, default 8).

Arms (same library, only the words differ):

| arm | cvar | words |
|---|---|---|
| A | `r.Nanite.PersistentThreadsCulling=0` (standard profile) | none |
| B | `r.Nanite.PersistentThreadsCulling=1` (the rest of the profile's cvar list unchanged) | `KYTY_INDIRECT_COHERENT=1 KYTY_COHERENT_BDA_ATOMIC=1 KYTY_COHERENT_BUFFER_ATOMIC=1` |

All runs: `NPS5_PSM_LOOP_COUNT=1`, `KYTY_FLIGHTREC=1`, `KYTY_CP_GAP_STATS=1`, `NPS5_SHOW_FPS=1`, `NPS5_HAPTICS=0 NPS5_RUMBLE_SCALE=0`,
`--class func`. The words change the shader codegen key, so B's first start compiles new shaders: that is what the unscored
prepare run is for (a scored B run must show no live-compile start-up). The SAROS profile has no 60 fps cap, so none is set.

What it does: records the machine and the commits, checks the components are the locked commits, builds, runs the unit suites
(`check.sh --tree --tests`, the summary tests, Kyty's `psm_deadrt` and `coherent_poll`), checks both arm plans with `--dry-run`
(A: culling 0 and no coherent word; B: culling 1 and all three), runs prepare-B, A1, B1, A2, then writes the summary and the pictures.

## Results

`results/saros-coherent-<time>/` and `results/saros-coherent-<time>.tar.gz`. **Send me this folder** (the `.tar.gz` is the same
thing; if it is too big, drop `runs/*/frames`).

- `SUMMARY.txt`: PASS/FAIL per step; the `LIB sha256_16=...` line (the library the runs loaded); per run: verdict, peak
  footprint, the words that prove the arm (`WRONG ARM` if they do not), CpGaps wall and commit ms per frame over the steady
  windows (from 100 s on), the `[psm] loops: ran out` counts (B wants threads 0, no kernel with ran-out threads), then A and B
  means, B against A in percent and the A-to-A spread as the noise floor. GPU ms/frame: n/a (the GPU timestamp capture words are
  not in this library); wall and commit ms/frame are the speed numbers.
- `pics/A1-vs-B1.png`, `pics/A2-vs-B1.png`: one row per pair of frame dumps, A | B | difference heat. `pics/A1-vs-A2-AA-control.png`
  is A against A: what a clean pair looks like (the scene moves, so some difference is normal).
- `runs/<tag>/`: `run.json`, `frames/` (the kept dumps), `frames-stats.txt`, `cpgaps.txt`, flight recorder, compressed run logs, exit-report tail.
- `machine.txt`, one log per step, `dry-run-A.log` and `dry-run-B.log` (the final environment of each arm).

## Judging

- Picture (look at it, this is the real test): open the `pics` sheets. Holes in the Nanite geometry, missing meshes, flicker or
  shimmer in B that A1-vs-A2 does not show = FAIL. Also tell us what you saw on screen, especially geometry pop-in or holes.
- Budget cuts: B should print `loops: ran out: threads 0`; threads above 0 in the culling kernels = still cut.
- Speed: B against A in wall ms/frame, against the noise floor. A within the noise is NEUTRAL.
- A run with verdict other than DONE_FIXED, a crash, or a frame over 500 ms is a FAIL for that arm.

Frame dumps and logs are of the game's picture: keep the archive private between you and us.
