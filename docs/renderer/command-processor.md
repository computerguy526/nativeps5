# The command processor: what it costs, and why "straight to Metal" does not pay

DRAFT. A recurring idea: skip the PM4 command processor, intercept the game's graphics API calls (or patch the
executable) and record Metal directly. We measured what that could win. The answer is: very little, and here is why.

## 1. What the command threads do

Sampled CPU time on the two command threads (the recorder and the draw-stage thread), direct-Metal path, M5 Pro,
one 5 s sample per workload, ms of CPU a frame [M]:

| Class | What | Platformer (4,900 draws) | UE5 (700 dispatches) | 4K (10,100 draws) |
|---|---|---|---|---|
| **(a) Command processor proper** | PM4 decode, register tracking, emitting operations | **1.47 (4 %)** | **1.53 (12 %)** | **1.28 (5 %)** |
| (b) Resource walk | replay each stage's descriptor reads against guest memory | 8.57 | 0.95 | 4.30 |
| (b) Program and pipeline lookup | | 3.25 | 0.71 | 3.11 |
| (b) Guest range to Metal buffer or texture | | 4.21 | 1.20 | 2.56 |
| (b) Inputs, targets, pass set-up, hand-over, encode glue | | 5.28 | 0.78 | 6.81 |
| **(c) Metal calls** | encoder creation, draw and dispatch, pipeline set, residency commits | 5.52 | 3.63 | 4.52 |
| (d) Order | sync, hazards, labels, flushes, drains | 4.90 | 4.26 | 3.82 |
| Total CPU | | 33.2 | 13.1 | 26.4 |
| Waits (not CPU) | the once-a-frame CPU read | 5.65 | 10.4 | 19.6 |

Cross-check: the sampled draw-preparation classes of the platformer sum to 14.3 ms; the renderer's own counter says
14.4.

## 2. Three readings

1. **The packets are not the cost.** Decoding PM4 and tracking registers is 1.1-1.3 ms a frame; with the back end's
   own code, 1.5 ms. That is the whole prize for "no command processor".
2. **The cost is translation, and it comes from the console's binding model, not from PM4.** A draw sets a few
   user-data registers to pointers. The shader then reads its textures, samplers, buffers and constants out of game
   memory through those pointers. To issue a Metal draw we must know what the shader will read, so we replay its
   pointer walk on the CPU, compare the result with the program's specialization and turn guest addresses into Metal
   objects. That is 16 of the 33 ms on the platformer. An intercepted API call hands us exactly the same pointers.
3. **Metal calls are 17-28 %, mostly on the second thread.** Binding calls barely show (psm binds in ranges). What shows
   is encoder creation (88 passes a frame), draw calls and pipeline sets.

And none of the three workloads is limited by these threads on the M5 Pro: wall minus GPU busy is 3.2, 2.5 and 1.9 ms.
Removing the command processor entirely and for free is worth at most that, realistically 0-0.5 ms.

## 3. Could an API hook even see the draws?

We counted the graphics library calls per frame in 60-frame captures [M]:

| Per frame | Platformer | UE5 | 4K |
|---|---|---|---|
| Library calls | 44,000 | 11,600 | 55,300 |
| Draw calls through the library | about 5,050 | 170 | 10,160 |
| "Give me the payload address" calls (the game then writes the packet words itself) | 9,465 | 1,069 | 15,736 |
| Registers appended later to a table in game memory | 8,240 | 937 | 5,749 |
| Packets that are a pointer to a register table in game memory | 2,547 | 1,464 | 1,473 |
| Order primitives (event write, wait, predication, jump, release, acquire) | 2,300 | 1,870 | 950 |
| Submits | 5 + 3 | 58 + 20 | under 30 |

Every draw passes through a library call, but **the data does not**. For two of every three state calls the library
only reserves a packet; the game fills it later through the returned address. At call time a hook sees an empty
packet. The values exist only at submit, so a hook must defer to the submit and read the words back: a command
processor again, plus a per-call hook on 44,000-55,000 calls a frame. Buffers are built on 4 threads and their order
is defined only at submit. The share of draws whose complete state arrived by value: 0 % on two workloads, a few per
cent on the third.

## 4. The options we weighed

| Option | Removes | Gain on M5 Pro | Risk | Verdict |
|---|---|---|---|---|
| API-level interception, no packets | class (a) | CPU -1.5 ms, wall 0-0.3 | very high: a second front end with its own ordering bugs | no |
| Patch the engine above the graphics library | (a), maybe part of the walk | wall 0-1 [E] | highest, per engine and per game version | no |
| Memoize parsed ranges | part of (a) | CPU -0.5 to -1, wall 0 | low | only if a census shows parse time on the critical path |
| Replay pre-encoded Metal (indirect command buffers) | (c) for stable draws | 0: no draw repeats its complete bindings frame to frame (per-frame ring addresses) [M] | high: a stale replay is a silent wrong picture | no, unless a census finds stable ranges |
| Argument buffers, bindless heap, pre-baked passes | binding calls | about 0 | medium (new shader text = cold caches) | no |
| Parallel render encoders | (c) on more cores | 0: the critical thread is translation, not encoding | medium | no |
| Prepare draws ahead on spare cores, validate at commit | most of (b) | recorder CPU -8 to -10 ms [E]; wall 0-1 today, 5-6 on a GPU 1.5x faster | medium-high | yes, after the census |
| Shorten the CPU-read stall | the waits | wall -0.5 to -2.5 [E], estimated before the census that ruled out its second-queue form | see [cpu-reads.md](cpu-reads.md) | the only kind of change that moves wall now |

**In one paragraph.** A command processor has two jobs. Turning packets into operations is cheap, and is the only part
a hook replaces. Keeping the order the game can observe (labels, waits, predication, CPU reads of GPU results,
GPU-written indirect arguments, flips) is the other; every workload's largest stall is there, and the game's own code
needs those semantics whatever API we give it. The expensive part of a draw is neither: it is finding out what the
shader will read from game memory. No interception point makes that cheaper.

## 5. Measured on the Vulkan path first

The same conclusion came earlier from the other direction [M, M4 Pro, platformer, n=1 each]:

- Adding 13-19 ms of commit work per frame moved the frame by 0-4 ms: the command processor had 13-18 ms of slack.
- A synthetic +2 us per draw (+13 ms a frame, idle to 0) gave 51.6-54.1 ms against 52.2-57.9.
- 76-78 % of draws already continued a run of the previous draw; 0 % had the previous draw's buffers, and 0.0 % of all
  draws repeated their complete bindings from the two frames before. Nothing to memoize.
- Upstream's 33-switch preset for this title: slower on this Mac (57.2 against 49.1-53.3 ms).

## 6. Keel: our own command processor, and the conformance suite

We are replacing Kyty's command processor with our own (Keel), not to make packets cheaper but to own the recorder and
the resource walk, which the levers above need.

The conformance suite is a set of headless cases (349 at the time of writing), each a small synthetic command stream
with a known answer: labels, waits, query answers, indirect buffers, DMA, predication, flips. It runs on the real
renderer, needs no game, and finishes in about 8 minutes per configuration on the M4 Pro laptop. It also runs in a **shadow mode**: both
command processors read the same stream and their reads are compared.

What it caught when we pointed it at Keel's command processor for the first time:

| Run | Passed | Failed |
|---|---|---|
| Kyty's command processor | 349 | 0 (2 skipped) |
| Keel's command processor | 334 | 15 (2 skipped) |
| Keel's, after two fixes | 349 | 0 (2 skipped) |

The two bugs:

1. **Occlusion answers written to one slot of 16.** The hardware writes a query answer once per depth block (16 slots,
   16 bytes apart). Keel wrote 8 bytes at the address; 15 slots kept the clear's zeros and read "not visible".
2. **An indirect buffer read before the GPU wrote it.** A copy earlier in the same submission rewrote the callee; Keel
   parsed the callee at submit, Kyty at execution. Fix: when unfinished GPU work owns the callee's bytes, read it in
   order into a copy.

One more lesson from the same day: for weeks every "349 passed" had exercised Kyty's command processor, because the
suite never set the switch that selects Keel's. **Make a test say which implementation it ran**, and fail when it
cannot tell. The suite now prints the command processor per case.

After the fixes, Keel's command processor matched Kyty's frame time on the UE5 and 4K workloads (level), was unclear
on the platformer (+0.75 ms on an M6, +1.4 to +1.7 ms on the M5 Pro, in single runs, inside a 1.1 ms spread between
identical runs), and reached
gameplay on a ray-traced title before a fault at about 51 s that the Kyty command processor does not show. Open.

## 7. What we would do next

1. Census, then prepare draws ahead on spare cores (validated by read-set versions at commit).
2. Thin the serial chain: coalesce end-of-pipe and barrier runs (the UE5 workload has about 650 end-of-pipe events and
   280 releases a frame).
3. Keel as the only command processor once conformance and every supported workload pass; then unlink what it replaced.
