# Standalone game app

`tools/pack_standalone_app.py` turns one built, prepared game into a normal double-clickable Mac app (default folder
`~/Applications/nativeps5/`). It is the engine behind the bundler's `./play --app` and the launcher's "Make Mac app".

```
python3 tools/pack_standalone_app.py <GAME.pkg or dump folder> [--title PPSA12345] [--runtime keel|kyty] [--to DIR] [--json] [-j 4]
```

The app holds the runtime (v2.0 default: `keel_gpu.dylib` on the Metal renderer, plus the AnyPS5 libraries), the title's
composed environment (`launch.env`), the level-fix overlay, and a seal and signature (`codesign --verify --strict` passes).
The prepared shader caches are copied (copy-on-write) to `~/Library/Application Support/nativeps5/<id>/`. The game itself is
never copied into the app and never modified.

## Fingerprint

```
python3 tools/pack_standalone_app.py --fingerprint --json --title PPSA12345
```

This read-only check composes the runtime and reports the same source library and profile hashes as a pack.
It never builds, copies or signs anything. Give a package or dump folder instead of `--title` to read the id
from the game. Keel is the default. Use `--runtime kyty` for Kyty.

With `--json` the single success line contains only `ok`, `title`, `runtime`, `libs` and `profile_sha`.
Omit `--json` for a readable line. A missing title id gives `game_missing`, and a missing library gives
`not_built`. Both use the usual refusal format and exit 1.

## Finding the game again

The app stores the package path only as a first guess. When that path (or the stub folder under
`Application Support/nativeps5/<id>/game/<package name>/app0`) is missing, the launcher runs the hook
`Contents/Resources/nps5-resolve-game` (`tools/app_resolve_game.py`), which looks, in order:

1. the stored path;
2. the path in `~/Library/Application Support/nativeps5/<id>/game.json` (written by the packer, updated by the hook);
3. the standard places, matched by content (size + sample hash, the way nps5 identifies packages): the toolkit's `games/`,
   `/Volumes/*/ps5/<id>/`, `~/Downloads`;
4. a macOS dialog "Where is <Game>'s .pkg?" with a file chooser (a file of another size or content is refused); the answer is
   remembered in `game.json`.

The stub folder is made again from the package when missing (about as long as `nps5` takes the first time; it needs
`python3` from the Xcode command line tools). A dump-folder game is matched by `sce_sys/param.json` title id.
The hook is a generic launcher feature (`NPS5_LAUNCH_HOOK`, `NPS5_HOOK_NEED` in ps5recomp `pkg/pack/assets/launcher.c`);
the packer refuses a ps5recomp whose launcher lacks it.

## Refusals and the `--json` contract

With `--json` stdout is one line (progress goes to stderr); exit 0 means `ok`.

```
{"ok":true,"app":"<abs path>","title":"<id>","name":"<game name>","runtime":"keel",
 "libs":{"keel_gpu":"<sha256-12>","libnps5_gpu":"<sha256-12>"},"profile_sha":"<sha256-12 of games/<id>/game.tsv>","warnings":[...]}
{"ok":false,"title":"<id>","error":"<code>","message":"<plain words>"}
```

| code | meaning | fix |
|---|---|---|
| `not_built` | no toolkit/title build, runtime library missing, `nps5 build` failed, launcher without the hook | `./play <GAME> --build-only`, `scripts/build.sh` |
| `not_prepared` | the Metal shader cache is missing (the app would compile while you play) | `./play <GAME> --prepare-only` |
| `no_overlay` | the profile expects level fixes (`NPS5_OVERLAY_DIR`) that are not generated | start the game once, `./play <GAME>`, then pack again |
| `game_missing` | the package/folder is not there or is not the game of `titles/<id>.env` | check the path / `GAME=` |
| `env_cap` | `launch.env` has more lines than the launcher reads (1024) | rebuild nps5 from a ps5recomp with the cap fix |
| `sign_failed` | sealing or signing the bundle failed | see stderr |

`libs.*` are hashes (first 12 hex of SHA-256) of the source libraries, not of the re-signed copies in the app; `profile_sha` is
the hash of the title profile `games/<id>/game.tsv` (front ends use both to flag an app as stale). The game places are recorded
in `Contents/Resources/launch.env` as `PS4_APP_DIR`, `NPS5_APP0_DIR` and `NPS5_PKG` (no `NPS5_GAME` key).

A launcher bundle's `titles/<id>.env` sets `NPS5_TIER1_TRANSLATOR` (the tier-1 fragment translator the runtime spawns on demand) to a file of that
Mac; the packer copies it into `Contents/Resources/nps5-tier1` (signed on its own), writes `${CONTENTS}/Resources/nps5-tier1`, and does the same for
`NPS5_TIER1_MANIFEST` (`tier1-manifest`). A translator file that is not there refuses with `not_prepared`.

## Runtime line

The cap (1024 lines, loud overflow) and the hook are in ps5recomp branch `launcher/envcap` (`dbbed1ff`, then the hook),
based on `815e137b`, the public v2.0 tip, so it is the right base for the v2.0.1 runtime line.
