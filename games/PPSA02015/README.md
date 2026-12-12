# Death Stranding 2: On the Beach (`PPSA02015`)

PS5 version `01.013.000`. Decima engine, AGC graphics, and the Kyty back end
with KosmicKrisp.

[PlayStation's launch interview](https://blog.playstation.com/?p=407261)
describes the engine and the base PS5's graphics modes.

## Status (2026-12-08)

Experimental arm64 macOS builds with local component changes reached the title
menu, started New Game and accepted movement input. A ridge test build saved
during Order No. 1 ("Return Home") at 01:29:45 in-game, with a sampled peak
of 17,835 MiB. That test used a separate executable and Kyty library. The
installed bundle was checked separately at the opening overlook, with a
sampled peak of 16,944 MiB. Arrival at the shelter and order completion
remain unverified.

The tests used an Apple M5 Pro Mac with 24 GB of memory and the 18,944 MiB
process memory guard.
The note records functional and rendering observations. Frame-rate and
picture-quality parity remain to be measured.

## Build baseline

Follow [Building NativePS5](../../BUILDING.md) with your own extracted
`PPSA02015` dump at version `01.013.000`. Build with `scripts/nps5 build`,
configure `titles/PPSA02015.env` from `titles/example.env`, then inspect the
launch plan with `scripts/nps5 run PPSA02015 --dry-run`. This is the starting
point for testing the upstream pins.

This profile uses the revisions in [`components.lock`](../../components.lock):
`ps5recomp` `58737b48117a`, Kyty `c48d50ea1a04`, and AnyPS5
`ae90fd988fe6`. KosmicKrisp uses the repository's Mesa pin and patch series.

Reproducing the experimental app also requires the local translator and
runtime changes, Kyty and KosmicKrisp changes, the title's launch settings,
and a way to rebuild its Metal shader libraries locally. Those pieces have
yet to be packaged as a reproducible source build. The earlier gameplay
observations are from the local bring-up stack, and reaching the same point
with the current upstream pins remains open.

## Scenes to check

1. Start New Game and capture the first controllable overlook with Sam and Lou
   visible. Keep the camera and exposure timing consistent across runs.
2. On Order No. 1, descend the western ridge. Hold the camera where foreground
   rock, vegetation and the track share the view, then take consecutive frames
   across a visible flash. Record the game version, component revisions,
   settings and peak memory.
3. Continue to the shelter and verify the game's completion screen.

## Known issues

- **Ridge geometry.** One traced rock batch with 131,580 indices went from 27
  instances to one in consecutive guest submissions. Coverage changed with
  the submitted instance list. Compare the guest list producer and inputs
  across those frames to find why its count falls.
- **Foreground material.** A separate trace attributed flat-gray foreground
  pixels to a 1,335-index, four-instance draw using fragment shader
  `0x1a94f4f7d04f8ee8`. A constant-output shader control still changed the
  sampled destination. The guest RGB blend uses source alpha and inverse
  source alpha. The next comparison needs the actual color attachment
  immediately before and after the same draw, with matching mip and layer.
- **Lighting and atmosphere.** The opening overlook shows a directional
  shadow and distant haze. Foreground color, terrain detail and cloud
  structure differ visually from reference footage. The capture contains a
  deferred-lighting submission with shader `0x4b7c0de7f5da8ed4`. The writers
  and consumer of the suspected ambient-occlusion inputs remain unverified.

## Engineering priorities and acceptance tests

The numbered `fact.next_step_*` entries in [the game profile](game.tsv) record this order. The renderer observations
come from earlier local test builds and serve as regression baselines.

| Priority | Issue | Work and acceptance test |
| --- | --- | --- |
| 1 | **Establish a repeatable visual and timing baseline** | Use the “Return home with Lou” checkpoint, a fixed camera, and the same movement route. Record the display and internal render resolutions. Run timing tests on AC power with frame dumps and verbose logging disabled. Capture visual evidence in a separate run. Record guest frames, unique presented frames, median and 99th-percentile frame times, and peak footprint. Repeat from cold and warm caches. |
| 2 | **Restore the dropped depth-producing pass** | Kyty dropped a 1920×1080 single-sample R32 color attachment paired with four-sample depth. Two later shaders read the surface, and a GPU readback found all **2,073,600 texels were zero**. Implement the mixed-sample path and preserve existing color wherever the depth test rejects a fragment. Verify covered and uncovered pixels in a small renderer test, then capture the producer and both consumers in the mission. |
| 3 | **Find the first draw that corrupts Sam or the terrain** | Repeat the reference scene after restoring the attachment. If triangles still stretch, isolate one character draw and one terrain draw. Follow their indices, vertex and instance data, skinning or compute output, and final vertex positions. Check whether the shaders rely on the logged vertex-stage lane-zero fallback. Instrument the workaround that discards invalid GPU records to see whether it drops valid objects during play. Verify intact meshes while walking, turning the camera, and approaching terrain. |
| 4 | **Verify texture streaming and level-of-detail transitions** | Kyty logged a level-of-detail statistics write spanning GPU-dirty and clean pages without notifying the memory tracker. Trace one report from GPU completion through guest consumption to the resulting asset request. A production run also logged **20 retried I/O page faults**. Verify the returned bytes and measure read delay. Use a repeatable approach, retreat, and checkpoint reload to distinguish normal detail changes from missing textures, persistent low detail, or pop-in. The cause of the stretched meshes remains open. |
| 5 | **Make shader compilation and memory use reliable beyond the opening** | Keep `0x410b96c3d76ff27a` as a regression test. Its prepared Metal library loaded in **0.29 ms**. Test a clean install, warm relaunch, cache rejection and rebuild, repeated checkpoint loads, and travel into new areas. Attribute peaks to compiler memory, live GPU resources, and pending retirements. Require normal compilation, every required draw present, and a run free of guard exits and Metal allocation failures under **18,944 MiB**. |
| 6 | **Reach sustained 60 FPS** | Once the scene renders correctly, measure guest CPU execution, command processing, shader and pipeline creation, GPU execution, streaming, and presentation separately. Optimize the largest measured contributor, then rerun the same route and compare timings and images. Check the game's frame cap and simulation pacing. The proposed target is **60 unique game frames per second at a stated resolution**, with 99th-percentile frame time at or below **16.67 ms** during representative traversal. Report loading transitions and cold-cache hitches separately. |
| 7 | **Qualify the app for full play** | Complete New Game through the end of the first mission, including the unskipped opening, delivery interaction, checkpoint creation, quit, and resume. Extend coverage to later missions and longer sessions, including cutscenes, audio, controller input, menus, combat, and area transitions. Test the signed app from a fresh user profile with a documented game-data location. Record the Mac, macOS version, resolution, and settings that meet the target. Later-game coverage remains open. |

## Contributor starting points

Establish the first differing input on the upstream pins, then isolate it in
the component that owns the behavior. The
[contribution guide](../../CONTRIBUTING.md) describes where to send fixes and
what evidence can be shared. Keep the memory guard in place; share text
observations and run measurements.
