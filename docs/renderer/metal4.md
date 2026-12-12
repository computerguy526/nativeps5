# Metal 4: stub

STUB. Outline.

## Outline

1. What Metal 4 changes for a renderer of this kind: no hazard tracking (only the barriers you encode), one residency
   set per queue, argument tables, batch commit ([../reference/rendering.md](../reference/rendering.md)).
2. The Vulkan path already ran on Metal 4 through KosmicKrisp; the direct-Metal path uses Metal 3 command encoders.
3. Measured: `MTL4Compiler` for libraries gave no prepare-time gain (163 s against 159 s; the compiler objects share
   one service queue) ([shader-prep.md](shader-prep.md)).
4. Estimated: moving the frame to Metal 4 queues and argument tables, 0.3-1.5 ms a workload [E]. Metal 4 has no
   in-buffer signal, so it does not help the CPU-read stall.
5. Next probe: pipeline specialization through the Metal 4 compiler.
