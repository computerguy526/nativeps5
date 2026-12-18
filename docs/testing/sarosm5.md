# Testing the SAROS Metal integration (branch `sarosm5`)

For an Apple Silicon Mac with SAROS (PPSA07631) installed. The branch pins the integrated stack in `components.lock`:
the translator (`nativeps5-recomp`, branch `sarosm5`) and Kyty (`nativeps5-kyty`, branch `sarosm5`). It carries the SAROS Metal
rows `KYTY_TEX_MIP_SKIP=0` (full texture detail) and `NPS5_PSM_GROW_KEEPS_WRITTEN=1` (a grown GPU-written image keeps what was drawn).

## Get it

    git clone https://github.com/computerguy526/nativeps5.git && cd nativeps5
    git checkout sarosm5
    scripts/fetch-components.sh            # clones ps5recomp, kyty, anyps5 at the pinned commits (components.lock)

Then follow BUILDING.md for the prerequisites (Xcode with the Metal toolchain, go, cmake, ninja, ...) and build SAROS as a
title once (`scripts/nps5 build <your SAROS dump>`; README). `scripts/nps5 run PPSA07631 --dry-run` must work before the test.

## Rules for the run

- On AC power (the script refuses on battery), a quiet Mac: no builds, no other games, no screen sharing, no video.
- Memory guard 18432 MiB: it is in the title's profile. The script never raises it and stops if you set a higher
  `NPS5_SELF_MEM_LIMIT_MB`.
- At most 3 runs per arm (`--reps` is 1..3, default 2, so 4 runs, about 15 minutes).
- Each run is 170 s (the unattended cap is 180 s; the title's row allows 150 default / 300 max). The first 80 s are boot
  and the opening movies, then the first level loads. Muted, no haptics, no rumble.
- Do not touch the Mac while a run is going; the window is the test.

## Run

    scripts/test-sarosm5.sh

Options: `--skip-build`, `--skip-unit`, `--skip-ab`, `--reps N`.

What it does:

1. Records the machine, macOS, power state and the commits of nativeps5, ps5recomp and kyty, and checks the two components are the commits in `components.lock`.
2. Builds: `scripts/build.sh recomp` and `scripts/build.sh kyty` (including the Metal renderer library).
3. Unit suites: `scripts/check.sh --tree --tests`, `tests/test_fetch.py`, the translator's Go tests (`go test ./pkg/... ./cmd/...`), Kyty's psm tests
   (`tests/psm/run.sh psm_deadrt`, then every `psm_*` test).
4. A/B on SAROS through the normal `nps5 run` path, order new, old, old, new: arm `new` is the profile as shipped (the two Metal rows),
   arm `old` sets `KYTY_TEX_MIP_SKIP=2` and `NPS5_PSM_GROW_KEEPS_WRITTEN=0` (`--arm`). Every run: `--class func --secs 170`,
   `NPS5_AUDIO_NULL=1 NPS5_HAPTICS=0 NPS5_RUMBLE_SCALE=0 KYTY_FLIGHTREC=1 NPS5_SHOW_FPS=1 KYTY_CP_GAP_STATS=1`; frame dumps are the
   runner's own, evenly spaced over the 170 s (the same times on every run, so pictures pair up).
5. Collects everything into `results/sarosm5-<time>/` and `results/sarosm5-<time>.tar.gz`.

## Send back

The `.tar.gz` (a few hundred MB at most; if too big, drop `runs/*/frames`). It holds `SUMMARY.txt` (PASS/FAIL per step; per run verdict, **peak
footprint MiB**, and the values of the two words, which proves which arm it was), `machine.txt`, one log per step, and per run: `run.json`,
`frames-stats.txt` (frame time stats), `cpgaps.txt` (CpGaps windows), the frame dumps, the flight recorder, compressed run logs, the
exit-report tail. Also tell us what you saw on screen: the background once running starts (broken or not), and texture pop-in.

Frame dumps and logs are of the game's picture: keep the archive private between you and us.
