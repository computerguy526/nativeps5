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

## How to read the numbers

- **Machines.** "M4 Pro" = a 14-core laptop with a 20-core GPU and 24 GB. "M5 Pro" = a 16-core GPU, 24 GB.
  "M6" = a 12-core machine; one of them has 16 GB, which we used as the real 16 GB test. A number from one machine
  does not transfer to another: the same shader text was faster on one GPU generation and slower on another.
- **n.** The number of runs per arm. One run per arm is a hint, not a result. We say so each time.
- **Marks.** [M] measured, [E] estimated from measured numbers, [G] a guess. An estimate is never quoted as a win.
- **Workloads, not titles.** Numbers are attributed to a workload pattern and a machine, for example "a deferred
  platformer, about 4,900 draws a frame, 720p scene with MetalFX to 2432x1368, M5 Pro". Per-title facts are kept out of
  these pages.
- **Frame time without game speed is not a result.** A title can draw at a steady rate while its simulation runs at
  half speed. See [testing.md](testing.md).
- **Paths.** "Vulkan path" = the first renderer, on KosmicKrisp. "Direct Metal" = the new renderer (psm). Each number says
  which path it was measured on.

## Terms

| Term | Meaning here |
|---|---|
| PM4 | The packet format of AMD command buffers. A PS5 game writes PM4 packets (register writes, draws, dispatches, waits) into its own memory and submits them. |
| Command processor (CP) | The code that reads those packets in order and turns them into GPU work. On the console it is hardware; here it is software. |
| Label | A memory word the GPU writes when it reaches a point in the command stream. The game polls it from the CPU or waits on it. |
| WAIT_REG_MEM | A PM4 packet that makes the command stream itself wait until a memory word has a value. |
| Indirect draw | A draw whose counts come from a buffer, often one a GPU kernel wrote earlier in the frame. |
| Descriptor, user data | A PS5 shader finds its textures and buffers by reading descriptors from game memory, through pointers set in a few "user-data" registers. |
| RDNA2 | The AMD GPU architecture of the PS5. Its shader bytecode is the input of our shader translation. |
| SPIR-V, NIR, MSL, AIR | Shader forms on the way to the Apple GPU: SPIR-V (Khronos IR), NIR (Mesa's IR), MSL (Metal Shading Language, text), AIR (Apple's IR, built by Apple's compiler). |
| SPIRV-Cross | An open-source tool that turns SPIR-V into MSL. |
| Kyty | The open-source PS5 emulator project whose command processor, shader recompiler and Vulkan renderer we started from. |
| KosmicKrisp | Mesa's Vulkan driver on top of Metal. |
| psm | Our renderer written directly against Metal. In development, not yet released. |
| Keel | Our replacement for the Kyty parts: a command processor, a register model and the plumbing around psm. In development, not yet released. |
| MetalFX | Apple's upscaler (spatial and temporal modes). |
| G-buffer | In deferred rendering, the set of render targets that hold surface data (colour, normals, depth) for a later lighting pass. |
| Residency set | A Metal object that lists the memory the GPU may touch; changing it has a CPU cost. |
| Footprint | macOS's count of a process's memory (`footprint` tool), including pages macOS has compressed. |
| Game speed | The game's simulated time divided by real time. 100 % means the game runs at its intended pace. |
| Census | A counting run that changes no behaviour and records what a planned change could act on, before it is built. |
| A/B, A-B-A | Two arms (A without the change, B with it), run in turn on the same machine. |
| Prepare (cold, warm) | Building every shader library and pipeline of a list before play. Cold: nothing cached yet. Warm: everything cached. |
| Recorder | The thread that runs the command processor and records Metal commands. psm adds a second, draw-stage thread. |
| Wall ms, GPU busy ms | Wall: real time per frame. GPU busy: the time per frame in which the GPU ran our command buffers. |

## Status of the code

The direct-Metal renderer ("psm") and our command processor ("Keel") are in development, not yet released. Behaviour
described on these pages may change before they are.
