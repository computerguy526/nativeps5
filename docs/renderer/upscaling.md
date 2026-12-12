# MetalFX, render scale and what scales with resolution

DRAFT. Lowering the scene resolution and upscaling with MetalFX is the first lever everyone reaches for. It helped
less than expected on most workloads, for one reason: much of a frame does not scale with resolution. One related trap: a game that
sizes its own dynamic resolution from a GPU clock must be given honest GPU completion times, or it picks the wrong size.

## 1. Where MetalFX sits

We put MetalFX where the game already upscales: at its upscaler slot (a temporal upscale pass, or an engine's FSR
slot), not after the final picture. The game renders its scene at a lower size; MetalFX produces the output size;
the game's own post chain and HUD then run at output size. MetalFX needs colour, depth, motion and jitter. On the
direct-Metal path all four are in hand.

## 2. What we measured

| Change | Workload, machine, n | Result | Verdict |
|---|---|---|---|
| Fixed 540p scene instead of 720p | deferred platformer, Vulkan path, M4 Pro, 5 runs | -2.4 to -3.0 ms mean (about 6 %), p99 -4 to -6 ms; softer picture | small; offered as an option |
| Automatic render scale 720p to 540p from frame time | same, A-B-A plus a confirm run | 53.5 / 56.4 ms (fixed 720p) against 50.3 / 46.3 ms (auto); game speed 92 / 86 % against 99 / 100 %. Worst frames around a switch 63-117 ms against 60-168 ms before it | shipped on the Vulkan path |
| MetalFX temporal instead of spatial | synthetic harness | 31.8 dB against 18.8 dB; frame-time difference inside noise | quality, not speed |
| Lower MetalFX output size (1080p instead of 2432x1368) | platformer, Vulkan path | neutral: the post chain runs at output size but was not the bound | closed |
| MetalFX spatial from 1440p to 4K, ray tracing on | 4K deferred workload, Vulkan path, M5 Pro, n=1 | 25.3 ms at 100 % game speed against 44.0 ms at 75 % at native 4K | shipped as the default render size |
| Engine FSR3 path left on, scene 2260x1272 | UE5 title, Vulkan path (machine not recorded) | +17 ms against the control | MetalFX at the engine's slot instead |
| The game's own temporal upscale plus a light sharpen, instead of MetalFX temporal | platformer, Vulkan path, M4 Pro and M5 Pro | MetalFX temporal was 2-8 % slower and used 100-400 MiB more there | default on that path |
| MetalFX writes straight into the game's target (skip one copy) | platformer, direct Metal, M6, A-B-A | -0.15 ms GPU, -26 MiB, picture identical | kept |
| Variable-rate shading (rasterization rate maps) on G-buffer and pre-pass | platformer, analysis | ceiling under 1 ms: every consumer samples the G-buffer by screen position in translated game code, so it needs a warp and an un-warp | closed |
| MetalFX frame interpolation | M4 Pro | 13-22 ms of GPU per 4K picture, 2.3-7.6 ms at 1080p | not pursued |

## 3. Why lower resolution gave so little

In the platformer, compute, the shadow maps, a half-resolution pass and the post chain do not scale with the scene
size. On the direct-Metal path a per-level census found a fixed floor of 9-12 ms of GPU on an M6 in
every level, including levels with almost no geometry. A chain of 39 one-draw passes at 320x180 runs every frame.
MetalFX itself plus the game's sharpen cost 1.6 ms of a 20 ms GPU frame on one level, M5 Pro, from six frames of one
run.

**Lesson.** Before you plan around resolution, measure the frame at two resolutions and subtract. The difference is
your ceiling.

## 4. Jitter: a premise that was wrong for days

Temporal upscaling needs the game's sub-pixel jitter. For days we believed the game did not jitter. It did: about
0.083 px at 720p. Writing our own value into the game's settings objects failed, because the game copies them into
the scene every frame. What worked was patching the instruction that reads the jitter scale so it loads a host value.

**Lesson.** A premise older than a day gets one cheap check (a log line, a dump) before more work is planned on it.

## 5. The read-back trap

An engine's FSR3 slot hands MetalFX a 256-byte constant block (render size, jitter, exposure). The block sat in memory
that a GPU copy wrote in the same frame, so reading it drained the GPU every frame: 7.5-8.2 ms on a ray-traced title.
The copy's source was CPU data the command processor already held; forwarding it removed the drain (-4.06 ms a frame).
Details in [cpu-reads.md](cpu-reads.md).

## 6. Profile settings must reach the renderer

The 4K workload's profile asked for MetalFX from 1440p. The direct-Metal renderer only read that setting in its menu,
so the title rendered at 3840x2160: about 34 ms a frame where the same renderer at 1440p measured about 26 ms (M5 Pro,
one run each). Nobody noticed, because the picture was right. A new renderer silently ignoring an old setting is the
most expensive kind of bug. Audit every profile setting against the new code path (of 51 speed items from the old
path, 7 had no working counterpart on the new one).

## 7. What we would do next

1. Bring the automatic render scale to the direct-Metal path (it is pinned to 720p there to avoid a flicker): an
   estimated 0.5-1.5 ms on the M5 Pro and 2-4 ms on the M4 Pro [E].
2. Price the fixed post chain pass by pass, then merge consecutive one-draw passes.
3. A side-by-side of the game's own upscaler against MetalFX on the direct-Metal path, judged by eye.
