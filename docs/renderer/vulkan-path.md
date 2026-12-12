# The Vulkan path (KosmicKrisp): stub

STUB. Outline of what this page will hold. The short version of why we moved is in
[architecture.md](architecture.md), section 3.

## Outline

1. The stack: Kyty's Vulkan renderer, KosmicKrisp (Mesa's Vulkan on Metal 4), SPIR-V to NIR to MSL, our patch series
   (`kosmickrisp/patches`).
2. What it needed to start: optional device features, 64-bit buffer atomics lowered, per-vertex fragment inputs
   replaced ([../reference/rendering.md](../reference/rendering.md)).
3. Its costs, with numbers: guest-memory copies, fences and write faults; aliasing and tiler traffic; the pipeline
   archive and its flush traps.
4. Tuned MSL rows ("overrides") keyed by the driver's text hash: what they gained, how they silently de-keyed, the
   guards we built (hit counters, key gate).
5. What worked on this path and still matters elsewhere: the honest GPU clock for the game's dynamic resolution,
   present when ready, lock-free guest reads, the texture resident trim.
6. What did not: fast math everywhere (flicker), command-buffer batching (slower), memoryless attachments
   (impossible: compute reads the G-buffer before lighting), hardware vertex fetch (same machine code).

Sources to fill it from: [../learnings.md](../learnings.md), [../playbook.md](../playbook.md),
[../reference/shaders.md](../reference/shaders.md).
