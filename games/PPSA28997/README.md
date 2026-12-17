# God of War Sons of Sparta (`PPSA28997`)

Game note. No game data is here and none is accepted; you need your own dump ([CONTRIBUTING.md](../../CONTRIBUTING.md)).
**Bring-up, experimental: not a supported title.** It is the first title of a second kind of engine here (Unity, IL2CPP).

- **Version:** 01.008.001, eboot Build ID `0a58e696c480f431`; dump about 25 GB.
- **Engine and graphics:** Unity PS5 player with IL2CPP: `eboot.bin` is the player, the C# game code is the companion module
  `Il2cppUserAssemblies.prx` (by far the largest of 12 companion modules), with `PS5Util.prx` and plugin modules (FMOD, PSN, SaveData,
  CommonDialog, Burst). AGC graphics through the Kyty route; the intro is a video played by Unity's `VideoPlayer` through `libSceAvPlayer`.
- **Back end:** `kyty`. No `patches.py`; a partial shader list (see "Shader cache").
- **Profile files:** [game.tsv](game.tsv), [scenes.tsv](scenes.tsv), [pad/cross3s.vpad](pad/cross3s.vpad). The title's runtime switches live in
  the translator profile `profiles/PPSA28997.json` of `nativeps5-recomp`, which builds on the engine profile `profiles/engines/unity-ps5.json`
  (`"base": "unity-ps5"`); they are baked into the translated program, so `game.tsv` does not repeat them.
- **Status (2026-11-24, an M5 Pro, 24 GB; v1.3.1 line):** boots; the intro clip plays; with Cross presses the splash is skipped, the title menu
  (NEW GAME / SETTINGS / CREDITS), the save-slot menu, a new game, the narration and the first level (a side-scrolling Cyclops fight with HUD, health
  bars and animation) render and match the PS5 reference video (mean luma 4-12 higher, lower contrast: minor; gamma not proven). Last smoke
  (v1.3.1, 150 s, muted): passed, p50 9.1 ms, p99 14.4 ms, 7.3 GB, no fault; the v1.3.0 run was p50 9.2 / p99 16.5 ms, 7.4 GB. The v1.2.4 release
  smoke reached the Cyclops level at 115 fps average (170 s). Earlier 5-minute scripted runs: 88-95 fps, p99 16-22 ms, uncapped. **Not verified:**
  audio, a real-controller session, anything after the first level.

## Set it up (bring-up)

1. **Pack the dump** first ([step 1](../../docs/reference/disk-space.md)) if disk space is tight; the dump is about 25 GB.
2. **Make a clean `app0` view.** Symlinks to the dump, but `sce_module/`, `Media/`, `Media/Modules/` and `Media/Plugins/` must be **real
   directories** of file links: the translator's companion-module walk does not follow directory symlinks, and a linked `Media` hides every
   Unity module and plugin. Leave out the dumper's `ampr_emu.index` (and any `fakelib/`); do **not** use `-exclude-module libSceAmpr` (it binds
   the library's NIDs to zero stubs).
3. **Translate:** `nps5 build <app0> --profile PPSA28997` (the profile is found by title ID). About 345,000 functions, 36 unsupported-instruction
   stubs, about 4.5 minutes of emit, a 638 MB program. About 1,600 unresolved `sce::Np::CppWebApi` imports from `PSN.prx` are expected (online
   features); the engine profile sets `NPS5_UNRESOLVED_RET0=1`.
4. **`titles/PPSA28997.env`** from `titles/example.env`: `BIN`, `GAME` (your dump: folder or .pkg), `GPU=kyty`. The log of a start must say "121 of 121 exports bound" and
   "138 graphics NIDs bound"; fewer means the Kyty library lacks the title's route rows (see Known issues).
5. **Run** `nps5 run PPSA28997 --scene play` (the Cross script). Without it the splash holds.
6. **Warm the shader cache** by running once or twice with the same cache folder (see "Shader cache").

## What the profile needs and why

All of these are **off for every other title** and set only by the Unity engine profile unless noted (the gating rule: a game- or engine-specific
runtime change is behind a profile or env switch, default off; [playbook](../../docs/playbook.md), "config-gated").

| Setting | Why |
|---|---|
| `NPS5_VQ_RESERVED_UNCOMMITTED=1` | `VirtualQuery` reports a reservation as uncommitted, as the console does; Unity's commit on a reserved range otherwise only `mprotect`s and the first write is a SIGBUS |
| `NPS5_PRX_ENTRY_ARGS=1` | a PRX entry started by `sceKernelLoadStartModule` gets `(argc, argv, NULL)` and its result goes to `*res`; the C# module's entry jumped to a stale register |
| `NPS5_UMTX_OP=1` | `_umtx_op` WAIT/WAKE (PS5Util's events); without it the call spun about 236,000 times |
| `NPS5_PTHREAD_ATTR_REAL=1` | `scePthreadAttrGet/Getstack/Getstackaddr` report the real stack bounds; IL2CPP's Boehm GC reads them for every thread and skipped stacks without it (SIGBUS ~4 s in) |
| `NPS5_AVPLAYER_UNITY=1` | `sceAvPlayerGetStreamInfoEx` (the PS5 record layout), `JumpToTime` seeking with one frame while paused, the looping-back warning at a loop point: Unity's `VideoPlayer` prepares with Start, Pause, JumpToTime and closed the clip after 10 s without them |
| `NPS5_AVPLAYER_CLOSE_CALLER_CTX=1` | title profile only |
| `NPS5_AVPLAYER_JUMP_EVENT=1` | the jump-complete warning (`WARNING_ID` 0x806A00A3) once a `JumpToTime` has its first frame: the Unity PS5 player's seek (every `Prepare`, every `VideoPlayer.time = t`) waits 15 s for it before it resumes. Without it the intro clip started 15 s late and each skip press held the clip for 15 s. Title profile only |
| `NPS5_NP_WEBAPI_INIT_OK=1` | title profile only: the offline `CppWebApi::Common::initialize` stub returned NOT_SIGNED_IN and the game's PS5 init stopped before the title; an experiment, kept because it unblocks the rest |
| `NPS5_ACM_CONTEXT_OK=1` | FMOD's PS5 output creates an ACM context; the offline stub failed it and FMOD threw a managed exception every frame. Now FMOD runs with **no DSP output** |
| `NPS5_NET_SOCKOPT_MAP=1` | `sceNetSetsockopt(SOL_SOCKET, SO_NBIO 0x1200)` failed on the host (FMOD Live Update socket), so FMOD Studio never serviced bank loads and every bank load threw `ERR_NOTREADY`: black scene after the splash. The switch maps it to `fcntl O_NONBLOCK` |
| `NPS5_SAVEDATA_PREPARE_RW=1` | the PS5 transactional save mounts read-only, creates a transaction and calls `sceSaveDataPrepare` to write; Prepare must open the mount for writing (the first save failed with a mount error) |
| `NPS5_KYTY_PROGRESS_VERDICT=1` | Unity's graphics worker writes a descriptor every frame into a 16 KiB host page whose neighbour page Kyty re-arms every frame (~250 faults/s at one address); the fault-livelock guard read that as a livelock after ~80-110 s |
| `NPS5_VFS_DEVLOG=1` | mounts the `/devlog` volume the player log opens (it stays empty; Unity's log goes to stdout) |
| `NPS5_UNRESOLVED_RET0=1` | the unresolved online imports return 0 |
| Kyty route rows 101-137 | 37 graphics NIDs (VideoOut SubmitFlip/DeleteFlipEvent, AgcCb/Acb/Dcb and AgcDriver functions) bound to existing functions; without them Kyty logs "111 of 121 exports bound" and stops at the first SubmitFlip. Generic, not gated; rows 0-100 are unchanged |
| `sceKernelGetOperationMode` and `_sceLibcInternalThreadAtexit` shims | found by the v1.2.4 release smoke: without them the title stops at boot. Generic shims, taken only by an import that names them |
| `NPS5_SELF_MEM_LIMIT_MB=17408` (`game.tsv`) | the footprint guard; the title stays at about 7.4 GB and the guard is never raised |

**Never set for this title:** `KYTY_FPS_LIMIT` (see Known issues). **Diagnostic only, never in a timing run:** `NPS5_UNWIND_PEEK=1` (1,024
`mach_vm_read` per unwind lookup: alone it caused the 1.5-3.6 s start spikes and a 60 s stall) and `NPS5_GUEST_SAMPLE` (inflates spikes ~1.5x).

## How to reach a scene

- `nps5 run PPSA28997 --scene intro`: boot and the intro clip, no input; the title menu follows at about 33 s. The first frame is dim (see below).
- `nps5 run PPSA28997 --scene play`: [pad/cross3s.vpad](pad/cross3s.vpad), a Cross tap at 8, 11, 14 and 17 s, then every 3 s from 30 s. The first
  presses skip the splash; later ones go through the menu and the save slot (`NPS5_VPAD_SCRIPT`). The first level appears at about 19,000 presents.

## Shader cache

[pipelines.kyplst](pipelines.kyplst) (hashes and keys only, no game code; the proof is [pipelines.kyplst.verified](pipelines.kyplst.verified)):
103 shaders, 109 permutations, 83 pipelines, from automated starts of the title, its menus, the opening level and the first room of
the Pit of Agonies; and, for the Metal renderer, [pipelines.metal.kyplst](pipelines.metal.kyplst) (proof:
[pipelines.metal.kyplst.verified](pipelines.metal.kyplst.verified)): the same list with 10 pipelines more that only its own sessions
have (the start, the title menu and the first fight, harvested with `cache_tool harvest`): a start on that route builds nothing while
playing. **It is partial**: the rest of the game (later zones) could not be reached by a start route yet, because a played
save is needed to start there; a first launch of those places still compiles live and the per-player cache folder
(`<scratch>/cache/PPSA28997/kyty-player`) learns them as you play. The listed shaders live in the game's Unity bundles; `nps5 build`
unpacks them from your own files into a local store (seconds; it never leaves your Mac; off: `NPS5_UNITY_CODESTORE=0`). Run
`scripts/nps5 cache prepare PPSA28997` once after `nps5 build`. Quit with the window's close button so the caches are written.

## Known issues

- **The splash ends by itself (since `NPS5_AVPLAYER_JUMP_EVENT`).** Unity's seek waits 15 s for the AvPlayer's jump-complete event
  (`WARNING_ID` 0x806A00A3): without it the clip started 15 s late, every skip press paused it for 15 s, and "the natural splash does not
  end" was that. With the event the no-input start plays the 17.5 s clip (studio logo, then the "presents" picture from the 8.4 s mark)
  and opens the title menu at about 33 s; Cross (or Circle) still skips.
- **The dim title frame is the clip, not a renderer fault.** It is frame 0 of the intro clip drawn by the NV12 video blit; its diagonal seam is in the video.
- **Audio is unverified.** FMOD runs (banks load) with no DSP output.
- **Load hitches:** 4 of 0.3-1.4 s at a start (scene and asset loading in the game's own code, Kyty idle: boot 47 %, Addressables catalog, scene
  activation); with the unwind diagnostic off there were no frames over 100 ms from 10 s to 120 s. A recurring 180-290 ms stall every ~60 s was
  seen in 300 s runs with the diagnostic on, not in 120 s runs without it; unattributed. One unlocalised 1.4-1.6 s spike in an older 300 s run.
- **`KYTY_FPS_LIMIT` is not usable:** 19 fps at a cap of 60 (the limiter holds the present while the game waits on its flip).
- **A Kyty library without route rows 101-137** fails at the first `SubmitFlip` ("111 of 121 exports bound"); use the one line's library.
- **Unity-only switches stay in the Unity profile.** The thread and AvPlayer commits once made ASTRO crash at startup (3 of 3) when ungated;
  ungated leftovers still to audit: a `RecompThread` 16-byte offset, the guest-sample thread bookkeeping, the unwind log (first four only),
  Kyty watch load order.

## Open

- Anything past the first level; a real-controller session; audio output; a save made and loaded again.
- The natural splash end (what Unity's `isPlaying` reads after the loop point).
- The unattributed ~60 s stall and the 1.4-1.6 s spike; the load hitches are the game's own.
- `bench.tsv`, `smoke.tsv` and `validated.tsv`: no route is recorded in the profile format yet (the smokes ran from private runners with the same pad
  script). A pipeline list for `nps5 cache prepare`.
- Host address shifts of the lineages (not recorded); which lineage the v1.3.x smokes translated from.
- Whether the title's `NPS5_NP_WEBAPI_INIT_OK` and `NPS5_AVPLAYER_CLOSE_CALLER_CTX` belong in the Unity base (needs ASTRO and SAROS runs).

## Found on this game

The config-gated rule ([playbook](../../docs/playbook.md)); [memory](../../docs/reference/memory.md): the title is light (7.4 GB),
nothing was raised for it. Method notes (IL2CPP symbolizer that maps every C# method to its translated function, the guest sampler, API-call
tracing of one module) live in `nativeps5-recomp` and the private bring-up notes; none of their output is committed.
