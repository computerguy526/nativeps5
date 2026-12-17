# The two renderers

v2.0 ships one renderer: **Metal**, the renderer that talks to Metal directly (`kyty_gpu_psm.dylib`; under `--runtime keel` the Keel library,
which is the Metal renderer too). There is no Vulkan library in this build: `--renderer vulkan` and `RENDERER=vulkan` stop with
"the Vulkan renderer is not in this build". Every title with Metal settings starts on Metal with no flag, on every Mac.

## Choosing

    scripts/nps5 run <id> --renderer metal        # this run (the same as no flag)

For every start: `RENDERER=metal` in `titles/<id>.env` for one title, `NPS5_RENDERER=metal` in `nps5.conf` or the
environment for all of them. `auto` is the same as not setting it.

`nps5 run <id> --dry-run` prints which renderer a start would use and why; `nps5 doctor` prints it for every title. The first of
these that says something decides:

| | What | Set by |
|---|---|---|
| 1 | `--renderer` | you, for one run |
| 2 | the Metal renderer stopped this title's last Metal run | nps5, see below |
| 3 | `RENDERER=`, then `NPS5_RENDERER` | you, for every run |
| 4 | the title's profile (`renderer` rows of `games/<id>/game.tsv`) | the project |

Metal is refused for a title whose profile has no settings for it, on a Mac that lacks what the title needs, and when the Metal
library (`kyty_gpu_psm.dylib`, beside `kyty_gpu.dylib`, built by `scripts/build.sh kyty`; `NPS5_KYTY_METAL_LIB` or `KYTY_METAL_LIB=` name another place) is not built.
With `--renderer metal` that is an error; with a setting or a profile the start says why Metal cannot run (there is nothing else to start). A library
named with `--arm kyty=` runs with the Metal words only if it is called `kyty_gpu_psm.dylib` or `--renderer metal` is given.

## When the Metal renderer stops

The Metal renderer ends the game when the GPU stops answering, before macOS takes the whole screen down with it. The next start of
that title then tries Metal again by itself and says so in one line; a second stop in a row is a clear error (below).

| How the game ended | Exit code | Next start |
|---|---|---|
| the GPU stopped answering | 88 | Metal again |
| Metal reported a GPU error | 89 | Metal again |
| any other abnormal end, and macOS wrote a new `gpuEvent` report | any | Metal again |
| memory: the limit, or the GPU ran out | 86 | unchanged |
| a crash without such a report, a closed window, Ctrl+C, a time limit | any | unchanged |

- One stop: the next start tries Metal again and says so. Ten minutes of it without a stop and the title is back to normal.
- Two stops in a row: every start of that title is refused, with the reason, until `nps5 doctor --reset-renderer <id>` (without an id: for all titles).
- An update of nps5 forgets the stops.
- The note is `<scratch>/renderer/<id>.json`. If the Mac restarted under a game, the next start looks for a GPU report from that time.

The renderer says why it ended the game in one line of `<run dir>/exit-reason.txt` (`NPS5_EXIT_REASON`):
`v1 <gpu-stall|gpu-error|gpu-memory|memory-limit> <exit code> <pid> <unix seconds> <words>`.

## Shader cache

The Metal renderer keeps its own cache in `<scratch>/cache/<id>/metal`; the GPU guard's report and its list of
refused shaders are in `metal/guard`. It has a pipeline list of its own (`games/<id>/pipelines.metal.kyplst`: the Vulkan renderer's and
what only Metal needs), or shares `pipelines.kyplst` where there is none. The first start on Metal prepares the shaders once,
behind a card; a switch between the renderers costs nothing once both are prepared.

    scripts/nps5 cache prepare <id>                     # the renderer a start would use
    scripts/nps5 cache prepare <id> --renderer metal    # this one
    scripts/nps5 cache status <id>                      # both
    scripts/nps5 cache clear <id> --renderer metal      # start over; your journals and the guard's files stay

## The size of the scene

ASTRO BOT on Metal draws its scene at 720p, which MetalFX scales up, and holds it there. On a slower Mac:
`--env NPS5_RENDER=540` (or `ENV="NPS5_RENDER=540"` in `titles/<id>.env`) = 540p, after the first 600 frames; `NPS5_RENDER=auto` = 720p, and
540p while frames take longer than 33 ms (not tried on Metal yet). The launcher passes the choice on for every level
(`NPS5_RENDER_LEVELS`), unless you set that word yourself.

## For profiles

- `metal_renderer<TAB>open|flag<TAB><hardware the title needs, or -><TAB><a sentence for the player>`: the title has settings for Metal.
  `open`: anybody may choose it. `flag`: only `--renderer metal` (a title that is not ready for more).
- `renderer<TAB>metal|vulkan<TAB><conditions><TAB><why>`: what a start uses; the last row whose conditions hold wins. Conditions are those
  of `env` rows: `gpufam=`, `gen>=` (Apple M generation), `ram>=`, `os>=`, `osbuild=`, and `mac=tested`: the title was played on such a Mac
  (`games/metal-macs.tsv`).
- `env` rows with `renderer=metal` (or `vulkan`) hold only with that renderer. Every word the Metal renderer is played with is such a row
  and has a register row in `promotions.tsv` with `renderer=metal` in its note ([promotion.md](promotion.md)).
- A developer's check that the library's own presets add nothing a profile lacks:
  `python3 -I scripts/nps5lib/renderer.py words <kyty>/src/graphics/psm/psm_settings.h`.
