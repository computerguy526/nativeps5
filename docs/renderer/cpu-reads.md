# CPU reads of GPU results: labels, waits and the once-a-frame stall

DRAFT. The single largest CPU-side cost we found is not work. It is waiting: the command thread stops until the GPU
has produced a value the game (or we) must read on the CPU. This page is about those reads.

## 1. Why the reads exist

A console game treats GPU memory and CPU memory as one. It:

- writes **labels** from the GPU (end-of-pipe events) and polls or waits on them from the CPU;
- issues **WAIT_REG_MEM** packets: the command stream itself waits for a memory value;
- reads **occlusion query** answers and uses them for predication;
- lets compute kernels write **indirect arguments** (draw counts, mesh group counts) that a later draw consumes;
- moves small CPU-written blocks with **GPU copy kernels** and later reads the destination.

On a Mac, the renderer sometimes needs such a value on the CPU too: to turn an indirect draw into a direct one, or to
fill a constant block for MetalFX. Each such read means: commit what is recorded, wait until the GPU has run
everything up to the writer, then go on.

## 2. The frame is one chain on the recorder thread

On the direct-Metal path, M5 Pro, one run per workload, all three workloads show the same identity [M]:

| Workload | Recorder CPU ms | + its one blocking read ms | = | Wall ms |
|---|---|---|---|---|
| Deferred platformer | 20.3 | 5.65 | 25.9 | 25.3-25.9 |
| UE5, compute heavy | 11.8 | 10.4 | 22.2 | 22.15 |
| 4K deferred, many draws | 14.3 | 19.6 | 33.9 | 34.0 |

The recorder is never idle and never ahead. It works, stalls until the GPU catches up with the read, and starts again
with no lead. **Making its CPU part shorter only makes the stall longer.** We saw exactly that: a third recording
thread took 6 ms off the thread and 0 ms off the frame. The only CPU-side change that moves wall time is a shorter
stall.

## 3. What we tried

| Idea | Workload, machine, n | Result | Verdict |
|---|---|---|---|
| Labels written at GPU completion instead of at record time | all, direct Metal | record-time labels gave flickering shards (the game read memory the GPU had not finished) | required on a zero-copy path |
| Commit the writer earlier ("read kick") | platformer, M6, n=1 | moved one commit by 0.15 ms and nothing else. The writer was queued behind 11 ms of other GPU work; committing earlier does not make it run earlier | closed |
| Convert the GPU-written mesh record on the GPU, use the newest finished result (one or two frames old) | platformer, M6 | about -2 to -3 ms a frame where the read was 5-7 ms | built; see 3.1 for the freezes |
| The read's writer chain on a second `MTLCommandQueue`, ahead of the backlog (the GPU work already queued in front of it) | probe: M4 Pro and M5 Pro; census: all three workloads, M5 Pro | the probe passed, the census killed it (3.2) | dead for these workloads |
| Store forwarding: when the writer is a GPU copy of CPU data, read the source at record time | ray-traced title (ray tracing off), MetalFX on, Vulkan path, M5 Pro, one run with the switch toggled live, plus verify runs | 29.6 to about 25.5 ms a frame (-4.06 ms); one full drain per frame (7.5-8.2 ms) gone; frame now GPU-bound; verify mode: 0 differences | kept (3.3) |
| Signals inside a command buffer (`encodeSignalEvent` between encoders), so a label wakes at its point, not at the buffer's end | unit tests, a GPU timeline model with 3,000 random interleavings, conformance | built and tested; conformance found one real early-label bug, fixed with a test | not yet measured in a game |
| Larger eager read-back set (Vulkan path) | platformer level, M4 Pro | fault handler 1,250-1,700 ms per second down to 8-77 | kept on that path |
| Bound the CPU lead over the GPU to 16 ms (Vulkan path) | platformer, M4 Pro | mean -3.5 ms, p90 -6.5 ms, frames over 70 ms -55 % | kept on that path; psm bounds its lead its own way |

### 3.1 The GPU-written mesh record, and why it froze

The platformer draws its particles with one indirect mesh draw a frame. A game kernel writes the record on the GPU.
Reading it on the CPU costs 5.0 ms a frame on a calm level on the M5 Pro, 6.9 ms on the same level on an M6, and
13.8 ms on a heavy level on the M6 (one run each) [M].

Our first "delayed record" mode (convert on the GPU, draw with a one or two frames old result) froze the GPU for about
3 s in six runs (M5 Pro, two workloads). What the six had in common:

1. Each came 3-16 frames after the level's first delayed record, never later.
2. The frame-done signal to the game was off in all six.
3. The delayed draw itself drew nothing.

Cause: once we stopped waiting, the game was told a frame was done while the GPU still read that frame's memory. The
game reused the memory; counts, lists and pointers became garbage; a kernel walking those pointers ran for seconds.
With the frame-done signal on, overwritten reads fell from 46 to 1 per 100 s.

The safe form keeps the frame-done signal, copies other GPU-written indirect records behind their writer and bounds
them (one bad record is 16.8 million vertices, over 5 s of GPU), and falls back to the CPU read for the first 300
frames of a level and for any kernel not yet seen right 8 times. Steady state then costs the same as the fast form.
What it gives up is the level start.

**Lesson.** A stall can be the thing that keeps the game's memory alive. Before removing a wait, find out what it was
protecting.

### 3.2 A second queue: the probe said yes, the census said no

The probe (synthetic, no game data): queue A holds about 11.5 ms of committed work; 1 ms later a tiny compute buffer
goes to queue B. Medians of 8 repetitions [M]:

| Case | B waits, M4 Pro | B waits, M5 Pro |
|---|---|---|
| B alone | 0.12 ms | 0.11 ms |
| A = many dispatches per buffer, B on queue B | 0.22 ms | 0.20 ms |
| A = fragment passes, B on queue B | 0.15 ms | 0.10 ms |
| A = one long dispatch per buffer | 1.67 ms | 1.76 ms |
| Control: B on the same queue | 12.05 ms | 11.04 ms |
| B waits for an event A signals mid-buffer | 4.32 ms | 3.77 ms |

So the GPU switches between queues at encoder borders, even inside a running buffer, and an event signalled between
two encoders releases the other queue there. Useful to know for any Metal renderer.

But the writer chain has to be self-contained. The census traced each read's writer and everything it depends on:
the platformer's 33-operation chain samples an image written at the front of the backlog; the UE5 title's chain of
about 95 dispatches samples pending images; the 4K title's chain reads through GPU pointers. Each closure reached back
to the oldest pending work. Nothing could run early.

**Lesson.** Probe the platform first, but census the dependency closure before you build. Both are cheap.

### 3.3 Store forwarding

A per-frame drain on a MetalFX title came from reading a 256-byte constant block (render size, jitter, exposure).
The block looked GPU-computed. It was not: the game copied it from its CPU ring with a 19-instruction copy kernel,
`dst[i] = src[i & mask]`, and our command processor already held every byte at record time. Reading the source instead
of waiting for the copy removed the drain. A verify mode compares the forwarded bytes with the GPU's result when it
lands (1,737 reads, 0 different).

**Lesson.** Look at what the writer kernel actually does before designing around it.

## 4. What we would do next

1. Find the remaining reads per workload whose writer is a copy of CPU data (store forwarding is cheap and exact).
2. Shorten the CPU-read hold at level starts in the safe mesh form (about 300 held frames per level start, each paying
   the full wait): -0.7 to -2.4 ms a frame averaged over a 100 s run [E].
3. Measure the in-buffer signals in a game, on the compute-heavy workload first: its "other" commits are mostly
   commits that exist only so a wait can pass.
4. Where a read cannot be removed or moved, consume the value on the GPU (indirect draw arguments stay on the GPU).
