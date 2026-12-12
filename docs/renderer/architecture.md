# Architecture: from PS5 command buffers to the Apple GPU

DRAFT. This page is the map. The topic pages hold the measurements. The layers below the GPU back end
(static recompilation, the guest/host memory seam) are only touched where they matter for rendering.

## 1. The picture

```mermaid
flowchart TD
    G["Game code, recompiled ahead of time to arm64<br/>(writes PM4 command buffers into its own memory)"]
    S["Submit: buffers + register state<br/>live in guest memory"]
    CP["Command processor<br/>(Kyty's, or Keel's)<br/>PM4 decode, registers, labels, waits"]
    WALK["Per-draw state translation<br/>replay the shader's descriptor reads,<br/>find the program, guest range to Metal object"]
    SH["Shader translation<br/>RDNA bytecode to IR to SPIR-V"]
    subgraph OLD["Path 1 (first): Vulkan"]
        VK["Kyty Vulkan renderer"]
        KK["KosmicKrisp (Mesa): Vulkan on Metal<br/>SPIR-V to NIR to MSL"]
    end
    subgraph NEW["Path 2 (now): direct Metal, 'psm'"]
        PSM["psm renderer<br/>zero-copy guest memory, own sync"]
        XC["SPIRV-Cross to MSL + our text passes"]
    end
    MTL["Metal: Apple's compiler (MSL to AIR to GPU code),<br/>command buffers, residency sets"]
    GPU["Apple GPU"]

    G --> S --> CP --> WALK
    WALK --> SH
    WALK --> VK --> KK --> MTL
    WALK --> PSM --> MTL
    SH --> KK
    SH --> XC --> MTL
    MTL --> GPU
    GPU -. "labels, query answers,<br/>GPU-written records" .-> CP
```

The dotted arrow is the hard part. The game reads results the GPU wrote (labels, occlusion answers, counts for
indirect draws) and waits on them. Every path has to keep that order. See [cpu-reads.md](cpu-reads.md).

## 2. The pieces

| Piece | What it does | Ours or upstream |
|---|---|---|
| Recompiled game | Builds PM4 command buffers on several threads and submits them, as on the console | translated by our static recompiler |
| Command processor (CP) | Walks the submitted packets: register writes, draws, dispatches, DMA, labels, waits, predication, indirect buffers | Kyty's (upstream, GPL) and Keel's (ours, GPL, a replacement written against a conformance suite) |
| State translation | A PS5 draw does not say "bind texture 7". It sets user-data registers to pointers; the shader reads its descriptors from game memory. We replay that pointer walk on the CPU for every draw to learn what the draw binds | Kyty's recompiler, mostly ours by now |
| Shader translation | RDNA2 bytecode to an IR to SPIR-V | Kyty's recompiler, about half of it ours |
| Path 1: Vulkan | Kyty's Vulkan renderer on KosmicKrisp, Mesa's Vulkan-on-Metal driver. SPIR-V to NIR to MSL | upstream plus our patch series |
| Path 2: psm | A renderer written straight against Metal. Guest memory is used in place (no copies). SPIR-V to MSL with SPIRV-Cross and our own text passes | ours, in development |
| Metal | Apple's shader compiler, command queues, residency | Apple |

**Keel** is our name for the Kyty replacement: a command processor, a register model and the plumbing around psm,
Mac-native first. Today the library is still about 96 % non-Keel code by reachable machine code (9.48 MB live, of
which 0.37 MB is Keel and 1.44 MB psm) [M]. Most of the rest is the shader recompiler, which we keep and own, not
rewrite: a rewrite would cost months, make every cache cold and buy no speed.

## 3. Why we moved from Vulkan to direct Metal

In late November we estimated that a native Metal back end would save only 0.5-1.5 ms a frame [E], and called it too
early. That estimate looked only at the cost KosmicKrisp adds to shaders. It was wrong by a wide margin, because the
real costs of the Vulkan path were elsewhere:

- **Copies of guest memory.** A Vulkan buffer is not the game's memory. The game writes descriptors, constants and
  vertex data into its own pages; the Vulkan path copied and tracked them, with fences and write faults to know when.
  Several of our largest wins on that path were removals of this cost (fence fixes, reaching guest memory directly),
  each worth several milliseconds a frame on the workload it was found on. psm uses guest pages in place (one Metal
  buffer per page range, no copy), so the whole family does not exist there.
- **Sync built for a different model.** Labels, waits and CPU reads went through Vulkan semaphores and full queue
  drains. psm writes labels at GPU completion and owns its command buffers.
- **Tiling and aliasing traffic.** The Vulkan path rebuilt aliased images and moved bytes between layouts. psm keeps
  one surface per address and keeps lossless compression.

What the prototype gave, deferred platformer workload, about 4,900 draws a frame, 540p, standing still, no cap,
M5 Pro, one run per step [M]:

| Step | Frame ms |
|---|---|
| Shipped Vulkan path, same settings | 35.1 |
| psm, first working build | 51.9 |
| Draws recorded on a second thread | 43.5 |
| Cheaper per-draw steps (7.0 to 4.9 us a draw); label stores no longer wait | 35.9 |
| No CPU wait for the GPU-written mesh record (see note) | 35.5 |
| A pass continues when its own depth is sampled (125 to 85 passes) | 34.7 |
| 5 command buffers a frame instead of 22 | 32.5 |
| A vertex stage waits only for what it reads | 1.3 less, measured as a step of its own |
| Cheaper vertex shaders (exact fast trig, vector and select reads), from 32.5 | 27.2 |
| All of it, with picture fixes | **25.4 (39 fps)** |

Note on the mesh step: it was measured in a form that later froze the GPU, and it now runs only in a safe form that
keeps the CPU wait for the first 300 frames of each level ([cpu-reads.md](cpu-reads.md), section 3.1).

On its first evening, on a different scene (a hub area at native 4K), the prototype's GPU time was 35.7 ms against 52.4 ms on the
Vulkan path (M5 Pro, one run each, not yet a clean A/B) [M]. The first player test described it as far more
responsive. From the "no CPU wait" step on, the GPU sets the speed on this machine; CPU savings after that only show
on a faster GPU.

**Lesson.** Estimate a rewrite from the whole frame (CPU threads, waits, copies, GPU), not from the part you happen
to have a profiler for.

## 4. What bounds a frame now (direct Metal, M5 Pro)

One run per workload, Keel's command processor [M]:

| Workload | Wall ms | GPU busy ms | Draws / dispatches a frame | Bound by |
|---|---|---|---|---|
| Deferred platformer, 720p + MetalFX | 25.3 | 22.1 | 4,873 / 242 | GPU, vertex and triangle work (instanced foliage is the largest single item) |
| UE5 title, compute heavy | 22.2 | 19.6 | 211 / 700 | GPU compute; the CPU records about 10 us per dispatch |
| 4K deferred, many draws | 34.0 | 32.1 | 10,125 / 51 | GPU and bandwidth: 3.6 GiB of render-target traffic a frame |

The gap between wall and GPU busy (1.9-3.2 ms) is the most any CPU-side change can return on this machine. Where it goes:
[cpu-reads.md](cpu-reads.md) and [command-processor.md](command-processor.md).

A second finding from a per-level count of the platformer (38 levels, M6): every level has a fixed floor of about
9-12 ms of GPU, even levels with almost no geometry (8.8-10.8 ms) [M]. A fit of GPU time against geometry explains
about a third of the spread between levels [E]; the rest is post-processing chains, compute and many small passes. Resolution levers are small for the same reason
([upscaling.md](upscaling.md)).

## 5. What we would do next

1. Remove the once-a-frame CPU read from the critical path where the game allows it (the one CPU-side lever that
   moves wall time today) [cpu-reads.md](cpu-reads.md).
2. Prepare draws on spare cores ahead of the recorder: about 8-10 ms less recorder CPU at 4,900 draws [E]. Worth
   little on the M5 Pro, a lot on a GPU 1.5x faster or toward 60 fps.
3. Price the fixed post chain per pass, then merge the chains of one-draw passes.
4. Make Keel's command processor the only one ([command-processor.md](command-processor.md)), then unlink the rest
   of Kyty that Keel has replaced.
