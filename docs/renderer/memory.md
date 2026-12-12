# Memory: the 16 GB goal

DRAFT. The aim is to run our heaviest supported workload on a 16 GB Mac. This page says what fills the footprint,
which knobs moved it and which did not. The first wins came from three mechanisms: whole mip chains committed at level load, pages
counted once per mapping, and mip skip.

## 1. On a real 16 GB machine

Deferred platformer on the direct-Metal path, M6 with 16 GB, macOS 27, 720p with MetalFX, frame cap 60, 180 s per
level, n=1 per level [M]:

| Level type | Peak footprint | Of it compressed by macOS | Real RAM, estimate | Swap | GPU frame ms |
|---|---|---|---|---|---|
| Outdoor, heavy foliage | 10,117 MiB | 4.8 GB | about 8.1 GB | flat | 22.1 |
| Outdoor, large tree level | 10,531 MiB | 5.1 GB | 8.1-8.5 GB | flat | 21.9 |
| Character level | 9,769 MiB | 5.1 GB | about 8.0 GB | flat | 21.4 |

No swap growth and no memory kills in any run. Frame times are GPU-bound figures for that GPU, not a memory effect.

## 2. What the footprint is made of

`footprint -p` at about 150 s, all three levels alike:

| Part | MiB | Share | Who can change it |
|---|---|---|---|
| Guest memory (the game's own pools) | 6,462-7,183 | about 68 % | the game; macOS compresses most of it at once, it is cold data |
| Metal-owned (targets, textures, buffers) + IOAccelerator | about 1,300-1,550 | about 15 % | the renderer |
| malloc small + large | about 1,000-1,050 | | about 0.5 MB per live pipeline |
| Wired kernel objects mapped nowhere in the task | 268-362 | | not us |
| Reservation tables for the 1 TB guest address space | about 280 | | the memory seam |

**The renderer's knobs reach about 1.5 GB of a 10 GB footprint.** The rest is the game. Long play sessions reached
13-15 GB, all of it the same guest pools grown over many levels.

System wired memory reached 7.6-8.3 GB during play, because the residency set wires the windows over guest pages. It
stays below the device limit Metal reports on a 16 GB Mac (9,699 MiB), but it is the next thing to watch.

## 3. What worked

| Change | Where | Saved | Speed |
|---|---|---|---|
| Texture resident trim: do not keep whole mip chains of textures that only have coarse levels resident | both paths | the largest single win: textures 7.5 GB down to 0.4-1.1 GB on direct Metal | equal |
| Mip skip 2 (drop the two finest mips of large textures; virtual-texture pools excluded) | both paths | part of the above; 3 saves about 0.1 GB more and looks softer | equal |
| One mapping per guest page for footprint purposes (alias-view trim) | Vulkan path, a large open-world workload (machine and run count not recorded) | peak 19.7-20.6 to 16.2 GiB | equal |
| Turn off libmalloc's large-free cache (`MallocLargeCache=0`) | Vulkan path, M5 Pro, n=3 | 1.2-1.5 GB (large malloc 1.75 to 0.55 GB) | equal |
| | direct Metal, M5 Pro, n=1 | 0.26 GB | 25.4 against 25.5 ms |
| Compress the program cache on disk | Vulkan path, n=1 | read size 400 to 101 MiB, large malloc -0.3 GB | equal |
| Scene resolution, a settings overlay and a GPU budget | UE title, first bring-up (machine not recorded) | 17-20 to 8.6-8.8 GB | menu faster |

## 4. What did not work

| Idea | Result |
|---|---|
| Retire idle GPU buffers after 600 / 1,800 / 3,600 frames (Vulkan path, one run per arm) | no lower peak; at 600 frames 1,859 buffers (520 MiB) were retired and came back. Freed buffers leave holes in 256 MiB allocator blocks |
| Turn off the bindless engine, raise or lower cache limits (Vulkan path, M4 Pro, A-B-A) | footprint the same (14.5 GB in all arms) |
| A "relief" mode that frees on pressure | 0 saved in 3 runs; removed |
| Commit residency changes on a helper thread ahead of use (direct Metal, M6) | 24.89-24.92 ms mean in all three on/off/on runs, long frames unchanged. The long-frame commits are demand windows: the game's own first use needs them at once, so they cannot move off the frame |
| Free render targets that were rewritten without a read | freed 0 targets in a level |
| Zero-copy buffers on the Vulkan path | no fps or footprint gain ever measured |
| Colour compression on the Vulkan path | no fps change, +1 GiB |

## 5. Lessons

- **Measure the composition before the knobs.** We spent effort on renderer knobs that could reach 15 % of the
  footprint.
- **Read footprint with `footprint`, and disk with `df`, not `du`.** `du` counts APFS clones in full, and macOS counts
  a page once per mapping.
- **"Real RAM" is not the footprint.** On 16 GB macOS compressed half of it at once. The useful numbers are swap growth,
  memory kills and free memory, next to the footprint.
- **A memory guard needs a reason per raised limit.** Our launcher stops a run at a self limit (about 17 GB by default,
  higher per title only with a recorded reason). It caught several leaks before macOS did.

## 6. What we would do next

1. Spill cold guest pages: built, not wired. In long play it could free 2-5 GB, the only large lever left [E].
2. Lower the idle-texture limits. Measured inside one level on the 16 GB M6 it saved nothing (n=1); the estimate for
   long play is 0.3-0.6 GB [E]. Measure it there, with the re-upload hitches.
3. Track wired memory from the residency set on 16 GB machines as a gate, next to the footprint.
