# Engine and middleware pattern rows

A row that a title needs because of the ENGINE or MIDDLEWARE it carries (not because of the game) lives here once, in
`patterns/<engine>.tsv`, and applies to every title the detector (`tools/engine_detect.py`) recognises it in. The rules
for what belongs here, the resolution order and the opt-outs are in `scripts/nps5lib/patterns.py` (module docstring).

Format (TAB separated, `#` comments on their own lines), one row per word:

    env <TAB> KEY=VALUE <TAB> when <TAB> reason <TAB> requires <TAB> status

- `when`: as in `games/<id>/game.tsv` (`-` or `gpu=kyty,renderer=metal,...`).
- `requires`: `-` or comma-joined `conf>=low|medium|high` (the engine's detection confidence, default medium) and
  `feature:<name>` (an SCE library fact the detector found: ajm, acm, ngs2, audioout2, avplayer, np_cppwebapi, savedata ...).
- `status`: `candidate` (one title or a guess) or `validated-on PPSA... PPSA...` (titles that ran green with it).

The file name is the engine (`wwise`, `unity`, `unreal`, `havok`, ...); `any.tsv` holds rows that depend only on
`feature:` words, whatever the engine. No game content: public middleware names, words, title IDs.

Off by default: `NPS5_PATTERNS=1` applies candidate and validated rows, `NPS5_PATTERNS=validated` only validated rows.
A title row for the same KEY always wins. `pattern_optout <engine|KEY ...>` in game.tsv turns an engine or one word off.
