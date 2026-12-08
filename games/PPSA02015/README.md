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

## Contributor starting points

Establish the first differing input on the upstream pins, then isolate it in
the component that owns the behavior. The
[contribution guide](../../CONTRIBUTING.md) describes where to send fixes and
what evidence can be shared. Keep the memory guard in place; share text
observations and run measurements.
