# Making translated shaders faster: stub

STUB. Outline. Existing reference: [../reference/shaders.md](../reference/shaders.md).

## Outline

1. Exact rewrites that measured: fast sin and cos are bit-identical to the precise forms below 2^21 on the GPUs we
   tested (exhaustive over all 2^32 inputs), and the guest instruction is defined only to about 2^11: -20 % on the
   heaviest foliage vertex programs, real inputs, M6. On an older GPU the same identity gained only 0-4 %.
2. Vector and select reads, constant-space reads, varying linking between stages: what each did per stage.
3. What did not reach the frame: a 60-shader tuned table (no in-game gain while the frame was bound elsewhere), loop
   budget per nest (fewer instructions, same time), threadgroup re-blocking (about 28 us a frame), occupancy hints,
   forced inlining (no real calls existed).
4. Global fast math: flickered; per-shader only, with a deny list.
5. Validation: on real captured inputs only; near-exact rules (per-row precision registrations) and what they allow.
6. Foliage: the largest single GPU item in an outdoor deferred workload, and the option to stop plant sway.
