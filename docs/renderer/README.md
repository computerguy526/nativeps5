# The renderer: what we built, what we measured, what we learned

DRAFT. These pages describe how PS5 graphics work reaches an Apple GPU in this project, and what three to four
weeks of measurement (mid November to mid December 2026) taught us. They are written for people building something
similar: a console-to-Mac port layer, an emulator back end on Metal, or a Vulkan-on-Metal driver.

The most useful parts are the negative results. Each page has a "what did not work" table. Read it before you
spend a week on an idea that sounds obvious.

## Pages

| Page | Status | Covers |
|---|---|---|
| [architecture.md](architecture.md) | written | the two render paths (Vulkan through KosmicKrisp, and direct Metal), the command processor, where time goes, why we moved |
| [shader-prep.md](shader-prep.md) | written | the translation chain, where a cold compile spends its time, pipeline lists, warm caches, compile threads |
| [cpu-reads.md](cpu-reads.md) | written | CPU reads of GPU results, labels and waits, the once-a-frame stall, indirect records the GPU writes |
| [command-processor.md](command-processor.md) | written | what a PM4 command processor costs, why "skip it and go straight to Metal" does not pay, our own command processor and its conformance suite |
| [upscaling.md](upscaling.md) | written | MetalFX, render scale, what scales with resolution and what does not |
| [memory.md](memory.md) | written | the 16 GB goal, what fills the footprint, residency, the knobs that worked and the ones that did not |
| [testing.md](testing.md) | written | how we measure: A/B method, run caps, game speed, warm caches, gates, conformance, review loops |
| [vulkan-path.md](vulkan-path.md) | stub | the first path in detail: KosmicKrisp, its archive, MSL overrides, the costs that pushed us off it |
| [frame-pacing.md](frame-pacing.md) | stub | game speed versus frame rate, present timing, frame caps, thread QoS |
| [passes-and-targets.md](passes-and-targets.md) | stub | render passes, command-buffer borders, load/store traffic, aliasing, fast clears |
| [shader-text.md](shader-text.md) | stub | making translated shaders faster: exact rewrites, fast math, what reached the frame |
| [workloads.md](workloads.md) | stub | per engine or workload pattern: UE5 compute-heavy, a deferred platformer, a 4K many-draw title, a ray-traced title |
| [metal4.md](metal4.md) | stub | Metal 4: what it offers this kind of renderer and what we tried |
| [process.md](process.md) | stub | working with many coding agents: briefs, review, escalation, hand-offs |
| [side-notes-wiiu.md](side-notes-wiiu.md) | stub | lessons from a Wii U static recompiler that carried over |

## How to read the numbers

- **Machines.** "M4 Pro" = a 14-core laptop with a 20-core GPU and 24 GB. "M5 Pro" = a 16-core GPU, 24 GB.
  "M6" = a 12-core machine; one of them has 16 GB, which we used as the real 16 GB test. A number from one machine
  does not transfer to another: the same shader text was faster on one GPU generation and slower on another.
- **n.** The number of runs per arm. One run per arm is a hint, not a result. We say so each time.
- **Marks.** [M] measured, [E] estimated from measured numbers, [G] a guess. An estimate is never quoted as a win.
- **Workloads, not titles.** Numbers are attributed to a workload pattern and a machine, for example "a deferred
  platformer, about 4,900 draws a frame, 720p scene with MetalFX to 2432x1368, M5 Pro". Per-title facts live in
  the game notes under [games/](../../games/README.md).
- **Frame time without game speed is not a result.** A title can draw at a steady rate while its simulation runs at
  half speed. See [testing.md](testing.md).

## Where else to look

- [../reference/](../reference/README.md): the subsystem reference (shaders, memory, frame rate, profiling). These
  pages link to it instead of repeating it.
- [../learnings.md](../learnings.md): one dated row per measured idea, win or loss.
- [../playbook.md](../playbook.md): the row-by-row history of the first bring-up.
- A switch named on these pages that is missing from [../env_switches.tsv](../env_switches.tsv) lives on a branch
  that is not integrated yet. Most `NPS5_PSM_*` and `KEEL_*` switches are in that state.
