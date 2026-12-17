# The Keel runtime on nps5 (keel/main only)

Project Keel replaces Kyty's GPU front end with our own library. This page is about the launcher side: how to start a title on it and how to judge it.
v2.0: the Keel runtime is the default. `nps5 run <id>` with no flag starts the Keel library on the Metal renderer for every title that has
Metal settings, as soon as a `keel_gpu.dylib` is found (`NPS5_KEEL_LIB`, `KEEL_LIB=`, or beside the Kyty library in `build-arm64/` or in `build-keel/` of the
Kyty checkout). `--runtime kyty` asks for the Kyty runtime (the control arm). With no Keel library found a start falls back to the Kyty runtime and the
dry run says "no Keel library found"; a release must carry the library (the rehearsal stage checks it).

## Starting a title

```
NPS5_KEEL_LIB=/path/to/keel_gpu.dylib scripts/nps5 run <id> --runtime keel [--dry-run]
```

- `--runtime kyty|keel`, default `keel` when its library is found, else `kyty`. Also `RUNTIME=` in `titles/<id>.env` and `NPS5_RUNTIME`; the flag wins, then the titles file, then the environment.
- `NPS5_KEEL_LIB` (or `KEEL_LIB=` in the titles file): a `keel_gpu*.dylib`, or the folder that holds `keel_gpu.dylib`. A Kyty library is refused here.
- Keel runs on the Metal renderer: `--renderer vulkan` is refused in every build ("not in this build"), and `--runtime keel` with `--arm kyty=` too. The profile must allow Metal for the title.
- `--dry-run` and `nps5 doctor` show the runtime and the library. A keel run writes `runtime: {name: keel, library}` into `run.json` (a Kyty run does not).
- The title's Metal stop marker is neither read nor written by a keel run: an experimental library cannot switch a player's Metal renderer off.
- Profile rows may say `runtime=keel` (a condition like `renderer=`); rows without it hold in both runtimes, so no existing row changes meaning.
  `games/game.py <id> --env --runtime keel` shows the result. A `renderer` row cannot depend on the runtime.
- Control arm of every comparison: `--runtime kyty --renderer metal` of the same base commit, same profile, same warm cache.

## The gate (design section 3.3)

```
scripts/gates/keel_gate.py CONTROL_RUN CANDIDATE_RUN --title ID --subsystem cp [--aa RUN] [--conformance F --unit-tests F --rehearsal F.json]
```

Reads two run folders, prints one line per rule and `GATE PASS | FAIL | INCOMPLETE` (exit 0 / 1 / 3; usage 2). A rule without evidence is SKIP and the
gate INCOMPLETE, never PASS. `scripts/gates/keel_gate.py --help` has the exact definition. Rules: arms (the candidate is keel, the control is not, same
title, machine and environment apart from the library and `KEEL_*`), 1 shadergate (the `shadergate.py game --release` judgement of both runs), 2 shadow
counters (`[keel-shadow] <subsystem>: <N> compared, <M> mismatches`; this line is the contract with the diagnostics module), 3 picture (mean luma
correlation of paired frame dumps against the A/A value), 4 CpGaps wall ms a frame (ASTRO is a hard gate), 5 peak footprint, 6 conformance and unit
tests, 7 rehearsal, 8 crash. The by-eye sheet stays a person's step (`nps5 pics`). Tests: `tests/test_keel_gate.py` (canned folders, a pass and each failure kind).

## Rehearsal stage

`scripts/gates/keel_rehearse.py --lib <keel_gpu.dylib> --out r.json` composes the `--runtime keel` plan of every shipped Metal title offline and checks it
(Metal, the Keel library, nothing else different from the Kyty plan except `runtime=keel` rows, no Keel word without the flag). `--queue` prints the in-game
stage (box 3, through main). To run it with the other rehearsal stages, `work/release/rehearse/rehearse.sh` can call it; that script is not in this repository
and was not changed.

## Build option

`scripts/build.sh keel` builds `keel_gpu.dylib` into `build-keel/` of the Kyty checkout (not part of `all`). `KEEL_LTO=thin` turns on ThinLTO;
`KEEL_PGO=gen` makes an instrumented build and `KEEL_PGO=use=<file.profdata>` a profile-guided one. Both are off unless asked. Measured gain decides whether
they stay (design section 5, row 5: under 0.5 ms on ASTRO Sky: drop).

In a release app bundle (the launcher sits under `<name>.app/Contents/`, or `NPS5_RELEASE=1`) a missing Keel library is not a fallback: the start is refused
with the missing file's name and "reinstall nps5". `NPS5_RELEASE=0` and checkouts keep the Kyty-runtime fallback.
