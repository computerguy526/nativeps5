# Bring-up notes: PPSA03671 (a large open-area action title, custom in-house engine)

Status: **paused, not playable, no release.** This branch keeps the bring-up work so that someone else can take it
on. Nothing here is in a release and nothing here changes another title: every code change is behind a switch that
is off unless this title's profile (or a run) sets it.

No game content is included: no game files, no shader texts (GCN, SPIR-V or MSL), no translated programs, no saves.
You need your own dump of the game (content version 01.001.005).

## 1. Where the code is

| Repository | Branch | Commit | What is on it |
|---|---|---|---|
| `nativeps5` | `wolverine-bringup` | this commit | title profile `games/PPSA03671/` (game.tsv, promotions.tsv + its test; the every-title release-row tests skip it), runner fixes (title log watch, per-title run cap), `tools/nid_match.py`, this page |
| `nativeps5-recomp` | `wolverine-bringup` | `520388342c425de0161182c0cf3af8ed64629961` | on top of the v2.0.1 pin: translator profile `profiles/PPSA03671.json`, AMM/APR (libAmpr) shims, pthread/memory-protection answers, online/save-data stubs, AJM fixes, diagnostics (crash report, fiber/guest-function traces, page history, job-system sync ring, spin sampler), lifter fuzz tools |
| `nativeps5-kyty` | `wolverine-bringup` | `a4c1bf555e03ab88d9d3ac0b5da793796fa287e5` | the psm (direct Metal) renderer and recompiler words listed in section 4, with their unit tests; all default off |
| `nativeps5-anyps5` | - | - | nothing title-specific; use the v2.0.3 pin |

The Kyty branch is one commit holding the tree of the development line as it was tested, on top of its fork point
in the mainline history (before v2.0.3). Its commit message lists the development commits it contains that are
not in v2.0.3 (short hash and subject, the names the research notes use). It was not rebased onto v2.0.3: a trial
merge has about 160 conflict hunks in psm, and nobody could have checked a rebase in game. Rebasing it is step 1
in section 7. The fastest library measured was built from development commit `a470a4072` of that list; the ones
after it add only diagnostic and experimental words (all off).

`components.lock` still pins the release tags; `components.bringup` names the Kyty bring-up commit, which
`scripts/keel_cfg_check.sh` uses for the profile-word table. The recomp branch has C lines that `git clang-format`
would still reformat (the CI step runs only on pushes with a base commit). To build the bring-up:

```sh
scripts/fetch-components.sh                       # clones at the release pins
git -C ../ps5recomp fetch origin wolverine-bringup && git -C ../ps5recomp checkout FETCH_HEAD
git -C ../kyty      fetch origin wolverine-bringup && git -C ../kyty      checkout FETCH_HEAD
scripts/build.sh all                              # fetch-components leaves existing clones alone and names the other commit
```

## 2. What works

- The pkg is read through `nps5-pkgfsd` (about 183 GiB logical, 102 GB pkg file); nothing has to be extracted.
- The eboot (192 MB, about 629k FDEs, 21.9 M reachable instructions) translates with 0 unsupported opcodes. The
  UI middleware (a Chromium-like HTML UI library with its own JIT-less V8 builtins) and the renderer prx load.
- 0 unresolved imports with the recomp branch (`tools/nid_match.py` maps unresolved NIDs to AnyPS5 / Kyty / our own
  implementations and flags stale tables).
- Boot to the studio logos, title menu, the prologue cutscene, the first outdoor area and past the first combat
  tutorial into a second, heavier area (fire, many particles). A scripted pad walks this route.
- Saves are written (the title opens its save mount read-only and then calls the prepare call; the profile row
  `NPS5_SAVEDATA_PREPARE_RW=1` makes that work) and a run can continue from a checkpoint.
- Audio: the middleware's AJM/ATRAC9/Opus paths initialise (AJM rows in the profile).
- Known picture bugs fixed (rows in game.tsv): strand-rendered hair drew streaks to the screen edge (the engine
  kills primitives with a non-finite position; Apple GPUs clip them instead of dropping them:
  `KYTY_POSITION_NONFINITE_CULL=1`); dithered skin prepass missing on characters (mesh program inputs not linked to
  the pixel program: `NPS5_PSM_MESH_FIELDS=1`); R8 alpha views in the UI (`KYTY_ALPHA_VIEW_READS_RED`).

## 3. What does not work (why it is not playable)

- **Speed.** At a fixed 720p internal resolution (the profile sets it through two guest data words and scales the
  picture up with MetalFX):
  - first outdoor area: about 17-22 fps on a 24 GB M5 Pro with the best word set (section 5), about 10-11 fps with
    the profile rows alone;
  - the heavier combat area: 7-10 fps on an M5 Pro, 9-14 fps on a 16 GB M6 (after the CP words of section 4.3).
  - The frame is a ping-pong between the command processor (CP) thread and the GPU: the CP records about 375 draws
    and 860 dispatches (39 ms at the start of the work, 30-34 ms after the CP words) and then waits for GPU
    completion labels; the GPU is busy 58-80 ms and idle between 20-70 hand-overs a frame. Perfect overlap alone
    would not pass about 14 fps. Details and budget tables: section 6.
- **Memory.** The title's own pools need 14 GB of direct memory; a run peaks at about 14 GiB of host memory with
  the memory rows. The profile's memory guard is set for Macs with at least 24 GB. On 16 GB Macs the guard row does
  not apply (runs need the memory rows and a lower guard; expect swapping).
- **Stability.**
  - An intermittent guest SIGSEGV in the engine's job dispatcher: it reads material arrays that an audio-teardown
    burst freed and reused (seen twice, not fixed). `NPS5_CRASH_JOBDIAG` (recomp) records the sync events around it.
  - One GPU page fault in five runs with `NPS5_PSM_BINDLESS_SAME_TICK=1` before `NPS5_PSM_BINDLESS_RESIDENT_FIRST=3`
    existed; 0 in 4 runs after it (not proven fixed).
  - Some large ray-tracing kernels crashed the Metal compiler when several compiled at once
    (`NPS5_PSM_COMPILE_GATE`, now on by default on this branch, admits compiles by estimated memory).
- **Shader compile walls.** New areas need about 70 large pixel programs (15-70 s each in-process). Without
  `NPS5_PSM_OFFLINE_METAL=1` (Xcode's `metal` tool in child processes) the game crawls at one frame a minute there.
  Offline whole-game prewarm is not possible as is: only about 5 % of the 14,000 distinct shader binaries in the
  package are reached at run time, and keys need draw-time state. Expect several run / prepare / run cycles per area.
- **Tier-1 translation on a miss.** The UI library jumps to code the static pass did not find. The app then needs
  the translator and the build folder on the same Mac (the `NPS5_TIER1_*` words); without them the run ends with
  "Unresolved indirect jump/call".
- Not tested: anything past the second area, controller haptics, 60 fps pacing (capped at 60), keyboard/mouse.

## 4. Switches added for this bring-up (all default off)

Only the groups; `docs/env_switches.tsv` on the component branches and the comments at each word have the details.

1. **Guest/system (recomp):** `NPS5_PTHREAD_SELF_GUEST`, `NPS5_QMP_IMAGE`, `NPS5_APR_FIFO`, `NPS5_AMM_PAGES`,
   `NPS5_NP_WEBAPI_INIT_OK`, `NPS5_SAVEDATA_PREPARE_RW`; diagnostics `NPS5_TRACE_GUEST_FN`, `NPS5_TRACE_GUEST_PEEK`,
   `NPS5_FIBER_TRACE`, `NPS5_PAGEHIST`, `NPS5_CRASH_JOBDIAG`, `NPS5_SPIN_STATS`, `NPS5_AMM_STATS`.
2. **Recompiler (Kyty):** coherent BDA / buffer atomics, FLAT/GLOBAL stores through BDA, F64 compares as integer
   ops, address-independent call expansions (`KYTY_CALL_TARGET_SLOTS`), CFG route words per program list
   (`KYTY_CFG_ONLY` / `KYTY_CFG_DENY`), non-finite position cull, skip of undecodable words.
3. **psm renderer, CP thread cost:** pending-write bucket index, bindless same-tick skip, clustered T# reads,
   resident-first copy-on-write, thread-count indirect dispatches converted on the GPU, inherited instance count on
   the GPU, dispatch merging of single-group kernels (`KYTY_DISPATCH_MERGE=<hash list>`), wide BDA scan, target index.
4. **psm renderer, shaders and memory:** drop depth export in depth-less passes, noinline helpers in very large
   texts, ray kernels left out while they build (`NPS5_PSM_RT_NOWAIT`), compile gate, offline Metal, prepare slices,
   guest-code journal (a new codegen variant can be prepared before any game run), translation copies dropped,
   window/texture caps, early fragment tests for discard programs on draws that write neither depth nor stencil
   (`NPS5_PSM_FEEDBACK_EARLY=2`, exact, no gain measured).
5. **Diagnostics:** GPU time per encoder / per dispatch / vertex-fragment split (`NPS5_PSM_GPU_TS*`), draw-apart
   encoders, gap causes, CPU-read-who, label-fault words, dispatch capture + headless `cs_replay` (replays one
   captured dispatch or a chain and compares outputs), guest data word replace (`KYTY_GUEST_WORDS`).

## 5. How to run

Translate and run as in BUILDING.md sections 7-8 with the branches above (`titles/PPSA03671.env`: BIN, GAME,
`GPU=kyty`). The profile in `games/PPSA03671/game.tsv` is applied by title id. Then:

```sh
scripts/nps5 run PPSA03671 --dry-run
NPS5_RUN_REASON="bring-up" scripts/nps5 run PPSA03671 --secs 330 --class func
```

- The first run on a Mac has a long warm-up (black or slow first minutes while shaders compile). Run a headless
  prepare (`NPS5_PSM_PREPARE_ALL=1 PS4_RECOMP_HEADLESS=1 KYTY_PIPELINE_LIST_PREPARE=1`), then play runs.
- Install Xcode; set `NPS5_PSM_OFFLINE_METAL=1` (section 3).
- Best measured word set on top of the profile (pass each as `--env`; measured, not promoted, see
  `games/PPSA03671/promotions.tsv`): `KYTY_CALL_TARGET_SLOTS=1 KYTY_CFG_SKIP_ROUTE_RT=1 NPS5_PSM_RAY_NODES=1024
  NPS5_PSM_LABELS=auto NPS5_QOS_GPU=rt KYTY_SKIP_UNDECODABLE=1 NPS5_PSM_BINDLESS_SAME_TICK=1 NPS5_PSM_SRT_BATCH=1
  NPS5_PSM_QUICK_RESOLVE=1 NPS5_PSM_CODE_HASH=1 NPS5_PSM_QUICK_BIND=1 NPS5_PSM_BINDLESS_RESIDENT_FIRST=3
  NPS5_PSM_BDA_SCAN_WIDE=1 NPS5_PSM_TARGET_INDEX=1 NPS5_PSM_BINDLESS_KEEP=1`, plus the ray-tracing gloss threshold
  guest argument (`NPS5_GUEST_ARGS`, see the promotions rows). Optional: `NPS5_PSM_SHADER_OPT=12591` (first area
  only; `NPS5_PSM_LINK=1` blocks the draw thread in new areas) and the CFG words
  `KYTY_CFG_BREAK_MERGE=1 KYTY_CFG_SKIP_ROUTE=1 KYTY_CFG_CLONE_EXITS=1` limited to a list of the effect/shadow pixel
  programs that still compile as dispatcher loops (`KYTY_CFG_ONLY=<file>`; build the list from a
  `NPS5_PSM_DRAWLOG` + GPU_TS run: the same words on every program caused a GPU fault).
- Back up saves before runs (`~/Library/Application Support/nativeps5/PPSA03671/savedata`); never delete them.

## 6. Open problems, measured (so you do not repeat them)

| Idea | Result |
|---|---|
| Completion-label overlap (CP and GPU work at once) | the main prize, about 20-26 ms a frame; `NPS5_PSM_LABELS=auto` is safe with resident-first but only part of it |
| Dispatch merge of the four kernels of a per-object dependent chain (about 370 objects x 4 one-group dispatches, 13 ms of launch-bound GPU time) | bit-exact in replay; n=1 win on one Mac did not confirm in an A-B-A on another (gaps grew, pictures differed on 2 of 6 frames); only one kernel is in the profile |
| Drop the bindless feedback stores from pixel programs | a heap of about 7,000 mostly stale descriptors resolved whole: 14.7 GB texture churn, GPU out of memory; form "feedback on every Nth frame" not built |
| Early fragment tests for discard programs | exact on 800 real draws, no GPU gain at the measured spot |
| 540p | GPU -6 ms, wall -9 ms while CP-bound; re-measure now that CP is lower |
| Mesh-path indirect draws on the GPU (`NATIVE_MESH_INDIRECT=4`) | correct but 1.6-4 ms slower; the wait moves to the inherited instance count |
| psm `FAST` words as a set | loss (a bind memo misses: the texture stamp moves every pass); the subset in section 5 is a win |
| Keel CP words | loss; the Keel CP records many forward passes as one (pass/clear/barrier semantics missing) |
| Textures forced to a lower mip / no anisotropy | no speed change; a memory lever only |
| Compute text rewrites (vector rows) | exact but slower on real inputs |

Unexplained: the same number of CP-to-GPU hand-overs costs 0.11 to 0.66 ms each in different scene states.

## 7. Next steps for whoever takes it on

1. Rebase the Kyty branch onto the current mainline (or cherry-pick the words you need; each commit has its tests).
   Then promote the section 5 words into the profile one at a time with an A-B-A at a fixed spot.
2. Tag every GPU gap with its cause (`NPS5_PSM_GAP_CAUSE`, `NPS5_PSM_READ_WHO_MS`) and work on the label overlap.
3. Split G-buffer / prepass / shadow cost into vertex and fragment time (`NPS5_PSM_GPU_TS_VF=1`) before choosing
   between a mesh-stage rewrite and pixel-side work.
4. Fix the job-dispatcher use-after-free (start from a `NPS5_CRASH_JOBDIAG` dump).
5. Find a lower-memory route for 16 GB Macs.

Licence: code on these branches is under each repository's licence (GPL-2.0-only for the components).
