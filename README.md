# nativeps5

![ASTRO BOT running natively on a Mac with nativeps5 v2.0](docs/images/hero-astro.jpg)

Play your own PlayStation 5 games on Apple silicon Macs. nativeps5 turns the game you already own into a native Mac program that draws with Metal. It is not an emulator: there is no JIT and no interpreter.

**Version 2.0 is a preview.** It is for people comfortable with Terminal. A new point-and-click launcher (below) makes it much easier.

> **No game content is included.** You need your own legally dumped copy of each game. Nothing from any game is in this repository, and the project is not affiliated with Sony Interactive Entertainment or any game publisher. "PlayStation" and "PS5" are trademarks of their owners.

## New: the nps5launcher app

![nps5launcher library with game covers](docs/images/launcher-library.jpg)

**nps5launcher** is a small Mac app that shows your games as a cover library: double-click a cover to play, with progress while a game gets ready. **Check my Mac** (the stethoscope button) tells you in plain words what is still missing, with a Fix button for each item. The covers come from your own game files; none are bundled.

It ships separately and is paired with nativeps5 v2.0, which it checks at start. Get it from [nps5launcher releases](https://github.com/computerguy526/nps5launcher/releases/tag/v1.0.0) (source: [computerguy526/nps5launcher](https://github.com/computerguy526/nps5launcher)).

## Games

| Game | State in v2.0 |
|---|---|
| [ASTRO BOT](games/PPSA21567/README.md) | Playable end to end on the tested route; capped at 60 fps |
| [SAROS](games/PPSA07631/README.md) | Plays well; frame rate not measured |
| [Rayman Legends Retold](games/PPSA34056/README.md) | Preview; levels run (known issues in the game note) |
| [Astro's Playroom](games/PPSA01325/README.md) | Preview |
| [SHINOBI: Art of Vengeance](games/PPSA19461/README.md) | Preview; not every stage played through |
| [God of War: Sons of Sparta](games/PPSA28997/README.md) | Preview; capped at 60 fps |
| [Cronos: The New Dawn](games/PPSA24096/README.md) | Bring-up: gets to the main menu only |
| [A Game About Digging A Hole](games/PPSA30552/README.md) | Bring-up, not finished |

"Preview" means it starts, plays and saves; not every level was played to the end. Other games are not supported.

**Faster than v1.5.2.** The same ASTRO BOT route, measured without recording (average fps / 1% low fps): M4 Pro laptop 46.1 / 28.0 against 33.3 / 9.5; M5 Pro 52.8 / 35.9 against 43.7 / 23.9. Single route, single Mac each, not a promise for yours. Frame rate caps and more numbers: [Technical overview](docs/technical.md).

![ASTRO BOT, same route: v2.0 (top) against v1.5.2 (bottom) on an M4 Pro, a 16 GB M6 and an M5 Pro](docs/images/v20-vs-v152-grid.jpg)

On the 16 GB M6 (12-core GPU), v2.0 averages 48.8 fps (1% low 32.4); v1.5.2 does not fit in 16 GB there.

## Get started

1. **Check your Mac.** Apple silicon, macOS 26 or later, 24 GB of memory or more (16 GB works for ASTRO BOT: its first level ran at about 49 fps on a 16 GB M6 Mac in our test; other games are not tested on 16 GB), and tens of GB of free disk. Install Xcode or the Command Line Tools (`xcode-select --install`).
2. **Get nativeps5.** Download the v2.0 release, or clone this repository and build it by following [BUILDING.md](BUILDING.md) (about 40 minutes).
3. **Add your game.** Put your own dump (its folder or its `.pkg`) in the `games/` folder.
4. **Play.** Either open nps5launcher and double-click the cover, or in Terminal run `scripts/nps5 run <title id> --play` (for example `PPSA21567`).
5. **Be patient on the first start.** The game's shaders are prepared once behind a "PREPARING SHADERS" card; a small warm-up window opens and closes by itself, which is not a crash. Later starts are quick.

Saves are early-preview data: keep a backup of your save folder. No online features and no trophies. Controllers: DualSense, DualShock 4, Switch Pro and Xbox pads (with more than one pad connected, `--env ASTROHYBRID_PAD_PREFER=auto` makes the pad last connected or pressed player 1, and `switch`, `ps`, `xbox` or `generic` pins one family; SAROS has `auto` on by default; on a Switch Pro pad Cross is the bottom button, B); keyboard and mouse also work ([keys](docs/keyboard.md)).

## More details

- [BUILDING.md](BUILDING.md): from a clean Mac to a running game, step by step
- [CHANGELOG.md](CHANGELOG.md): what changed in every release, with known issues
- [Technical overview](docs/technical.md): full games table, limitations, performance numbers, options, how the components fit together
- [games/](games/README.md): one note per game
- [docs/](docs/README.md): documentation map; [CONTRIBUTING.md](CONTRIBUTING.md): how to help
- Related projects: [PS4Recomp](https://github.com/wie-project/PS4Recomp) (the translator this one grew from) and [nxnative](https://github.com/seedds/nxnative)

## Acknowledgements

nativeps5 builds on PS4Recomp, KytyPS5, AnyPS5 and Mesa's KosmicKrisp; the full list with licences is in the [Technical overview](docs/technical.md#acknowledgements).

## License

GPL-2.0-only for this repository and the component forks; the KosmicKrisp patches are MIT, as Mesa. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
