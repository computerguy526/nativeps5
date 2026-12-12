# Render passes, command buffers and target traffic: stub

STUB. Outline.

## Outline

1. Command-buffer borders cost GPU idle (about 0.15 ms each on the direct-Metal path): 22 to 5 command buffers a frame
   gave -2.2 ms on a deferred platformer, M5 Pro.
2. A pass that samples its own depth can continue instead of ending (125 to 85 passes a frame).
3. Load and store traffic: a census on a 4K deferred workload (about 1.7 GiB loaded and 1.9 GiB stored a frame) found
   0 dead stores and 0 unused loads. Every split is needed: compute between passes, feedback, commits. Store
   "don't care" had nothing to act on.
4. Merging encoders on the Vulkan path was slower (removing an in-pass flush cost 2.9 ms); suspending and resuming
   render encoders across command buffers had a ceiling under 0.5 ms.
5. Aliased transient memory: one surface per address, fast clears, metadata ranges the game's frame allocator reuses
   for other targets in the same frame, and the flicker classes that come from it.
6. Lossless compression: what keeps it and what loses it (shader writes).
