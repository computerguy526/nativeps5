# Workload patterns: stub

STUB. Outline. Numbers are attributed to a workload pattern and a machine, not to a title.

## Outline

1. **Deferred 3D platformer** (about 4,900 draws and 240 dispatches a frame, 720p scene with MetalFX): vertex and
   triangle bound; instanced foliage; a fixed 9-12 ms post and compute floor; one GPU-written particle record read
   per frame.
2. **UE5, compute heavy** (about 200 draws, 600-700 dispatches a frame): Nanite shade-bin compaction handled on the
   CPU; engine console variables set from the profile; shaders mostly outside the executable (the warm list:
   [../ue5-warmlist.md](../ue5-warmlist.md)); about 10 us of recording per dispatch.
3. **4K deferred, many draws** (about 10,000 draws a frame, 5-target G-buffer at 3840x2160): bandwidth bound, 3.6 GiB
   of target traffic a frame; ray-traced lighting area; MetalFX from 1440p.
4. **Ray-traced title run with ray tracing off**: very large kernels (57-60k MSL lines), stand-in inputs for the
   missing ray-traced terms, transient-memory flicker classes, a GPU copy feeding MetalFX constants.
5. **Unity IL2CPP titles**: light GPU load; pacing and frame caps matter more than the renderer.
