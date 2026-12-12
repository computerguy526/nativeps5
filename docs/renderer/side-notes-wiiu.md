# Side notes from a Wii U static recompiler: stub

STUB. Outline. We also work on a generic Wii U static recompiler (games are profiles, one shared code line). Some
lessons crossed over in both directions.

## Outline

1. Linear scans per sampled texture in a surface cache: removing two of them doubled the frame rate in a busy scene.
2. Staged texture uploads batched per frame: worst entry frame 83-87 ms to 76 ms.
3. GPU-side MetalFX present: neutral on frames, -1 ms on the main thread.
4. Upstream intake one commit at a time, each with a benchmark, instead of tree merges.
