# Shader preparation: lists, caches, compile threads

DRAFT. How a guest shader becomes a Metal pipeline, where a cold prepare spends its time, and how we make sure
nothing compiles while the player plays. This page is about the cost of
running the shader chain, not its internals.

## 1. The chain and its cost

```
guest RDNA2 bytecode
  -> recompiler IR -> SPIR-V            (ours, shared by both paths)
  -> MSL text                           (Vulkan path: KosmicKrisp via NIR;  direct Metal: SPIRV-Cross + our passes)
  -> Metal library (MSL -> AIR -> GPU code, Apple's compiler service)
  -> render or compute pipeline state   (Apple)
```

Where a cold prepare spends its time. A ray-traced title's full list: 3,810 shader permutations, 8,420 items
(libraries plus pipelines), 71 million SPIR-V words, direct-Metal path, M4 Pro, one run per stage [M]. The machine
was busy with other jobs, so the absolute times are noisy; the split held:

| Stage | Whole list | Largest kernels (515k-566k SPIR-V words) |
|---|---|---|
| Guest to SPIR-V | 26.7 s CPU | 1.0-1.2 s each |
| SPIR-V to MSL | about 34 s single-thread | 0.45-0.7 s each |
| Metal library | 638 s of thread time | 9.6-19.6 s each |
| Render pipelines | 237 s of thread time | - |
| Compute pipelines | 256 s of thread time | about 8 s |

**Apple's compiler is about 92 % of the thread time. Our translation is about 2 %, SPIRV-Cross about 7 %.** Library
plus pipeline time grows roughly linearly with size (2.9k words 22 ms, 100k words 1.4 s, 234k words 3.3 s). We found
no super-linear step of our own. The Vulkan path told the same story earlier: translation under 1 % of a live
compile, 681 ms mean per Metal library over 35,901 libraries in 253 runs [M].

**Lesson.** Do not optimise your translator for prepare time until you have split the time by stage. Ours was never
the cost.

## 2. What made a cold prepare faster

Same list, M6 (12 cores, Metal reports 6 concurrent compiles), one run per arm [M]:

| Change | Wall | Verdict |
|---|---|---|
| Baseline, 9 threads | 159.0 s | |
| Call the ray-tracing node test instead of inlining it 13 times in each giant kernel | 146.4 s (-8 %) | kept for the title whose game never dispatches those kernels; kernel thread time 352 to 285 s. It changes GPU code, so it needs a GPU A/B before it goes on for a title that runs them |
| 18 threads instead of 9 | 158.5 s (0 %) | no gain: thread time doubles, the compiler service is saturated |
| Metal 4 `MTL4Compiler`, 4 compiler objects round robin | 163.0 s (+2.5 %, noise) | no gain: they share one service queue |
| `optimizationLevel = Size` | 9.9 s vs 9.6 s on one giant library | no gain |
| Deduplicate identical SPIR-V | 132 of 3,810 identical (3.5 %) | not worth it |
| Second start, same app and cache folder | **1.53 s** (cold 160.6 s) | Metal's own per-app cache survives relaunch. A second platformer list: 1.68 s against 128.7 s cold |

**Thread count.** A fixed rule failed both ways (one run each):

| Machine | Threads | Cold wall |
|---|---|---|
| M6, 12 cores, Metal 6 at once | 6 | 143.8 s |
| | 9 (80 % of cores) | 134.0 s (-7 %) |
| M4 Pro, 14 cores, Metal 14 at once | 14 | 108.6 s |
| | 11 (80 % of cores) | 128.6 s (+19 %) |

So we start at `max(80 % of cores, Metal's concurrency)` and hill-climb one thread at a time on items per second,
then store the learned count per machine model, core count, Metal concurrency and OS major version. On a second M6,
with a smaller list, the adaptive run finished in 131.7 s (start 9, final 10) against 129.7 s fixed at 9 (one run
each): within run noise, and it never needs a per-machine table.

## 3. Warm caches and what invalidates them

- **Metal's per-app cache** is keyed by content and survives relaunch. A second start does no compile work. We ship
  no compiled shaders of any game: every cache is built on the player's Mac.
- **Our own record** of a prepared list names the list hash, the converter ABI, the OS version and the GPU. An OS
  update or another GPU makes the first start wait for the list again; Metal still hits for unchanged texts.
- **`MTLBinaryArchive`** for render pipelines works but costs about 3x its file size in process memory, so it is off.
- On the Vulkan path the KosmicKrisp pipeline archive did the same job. Two traps there: it was written only at
  exit, so a killed run never got warm (fixed with periodic flushes; a SIGKILL test kept 38 valid periods); and
  closing the window skipped the flush.

**Cache identity is fragile, and it fails silently.**

| What happened | Rule we adopted |
|---|---|
| A "format only" commit to the code generator changed the codegen fingerprint, and every cache went cold | Any byte change in the codegen source set is a cache break. Batch such changes; check the key before and after a commit that "changes nothing" |
| An upstream change to the SPIR-V we emit silently de-keyed 107 of our tuned Metal shader rows and all mesh rows for three releases. Every check stayed green, because each proved our text was right, not that it was used | Every lookup has a hit counter, and a gate compares hits with a baseline. A check that did not run is a failure |
| Offline tool keys differed in kind from the keys the game computed (0 of 26 matched) | Key from a real run, never from an offline tool |

## 4. Pipeline lists: zero compiles while playing

A shader list (`pipelines.kyplst`, one per game profile) names
shaders by offset and hash in the player's own executable, plus permutation keys and pipeline state. It holds no
code. `nps5 cache prepare` builds everything in it before the first start.

Hard-won points:

- **The gate is "0 live compiles", not "fast enough".** Any shader, library or pipeline compiled while playing fails a
  release. A per-title allowlist exists, with a reason per row, and the gate prints its size every time so it cannot
  grow quietly.
- **Harvest from every session, every level, every machine.** The shipped list is the union. Harvesting from the
  pipeline journal alone missed 70 compute and 3 mesh shaders that lived only in the program cache.
- **Driver helpers count too.** The driver builds some internal pipelines (format-conversion copies, buffer-update
  kernels at an alignment) while commands are recorded. A never-submitted command buffer at start-up reaches them.
  Lazily created renderer pipelines (a colour-to-depth copy) needed the same.
- **UE5 shaders are not in the executable.** Only about 40 of about 1,000 shader codes of a UE5 title sit in the
  executable; the rest come from the engine's shader library. A list keyed by executable offset cannot name them. That warm list is built from the
  engine's shader library instead.
- **A package start needs the list's data files as real files.** A title started from its package read the list's
  data through placeholders, matched almost none of its shaders and compiled while playing. The fix copies the data
  files out once.

## 5. What did not work

| Idea | Result |
|---|---|
| Translate and library-compile a level's shaders at level open, so the first draw pays only the pipeline | No. Translation is under 1 % of the cost, and on the Vulkan path the vertex layout and target formats are baked into the shader text, so there is no library without full pipeline state |
| Read the game's own pipeline records at level open | There are none to read. The game registers vertex and pixel shader pairs seconds ahead of their first draw, but render state is derived per draw |
| More compile threads than the compiler service runs | No gain on any machine (see above) |
| Async compile with completion handlers | Not built: 18 blocking threads are its upper bound and gave nothing |
| A progressive save of our program cache during prepare | No effect: list programs do not read it, and translation is 2 % of the time |

## 6. What we would do next

1. Skip kernels the title cannot dispatch in its configuration (ray-tracing kernels under a ray-tracing-off switch):
   about 40-50 s of compiler thread time for one title [E].
2. Pipeline creation through Metal 4 with specialization, measured as a probe first. The library half showed no
   headroom, so expectations are low.
3. Find out whether macOS evicts the per-app Metal cache under disk pressure or across reboots. Not measured.
