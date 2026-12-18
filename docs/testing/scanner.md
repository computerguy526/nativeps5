# Testing the engine scanner and bring-up lint (branch `scanner-autopilot`)

For an Apple Silicon Mac with some PS4/PS5 titles installed. Everything here is read-only: nothing writes to a game
folder, nothing launches a title, no GPU is used.

## Get it

    git clone https://github.com/computerguy526/nativeps5.git && cd nativeps5
    git checkout scanner-autopilot
    scripts/check.sh --tree --tests        # unit tests of the scanner, lint, patterns, autopilot (synthetic data only)

## 1. Engine detector

    python3 tools/engine_detect.py /path/to/title-folder-1 /path/to/title-folder-2
    python3 tools/engine_detect.py --json --min low /path/to/title-folder > engine-<name>.json

It reads file names, layout and strings and reports the engine / middleware (Unreal, Unity, Wwise, Havok, ...) with a
confidence and the SCE library facts it found. Run it on every installed title (a dump folder or an unpacked package),
and note for each one what you know the engine to be.

## 2. Bring-up lint

    scripts/nps5 lint <TITLE_ID> --bringup-dir <dir with analyze + hle_report>   # PASS / WARN / FAIL table, exit 0/1/2
    python3 tools/bringup_lint.py --help                                        # other inputs (--dump, --eboot, --log ...)

Needs a bring-up directory from a translate run; without one, run it only with `--dump <folder>` (modules check) and
`--detect <folder>` (patterns check). A check without input prints SKIP.

## 3. Engine pattern rows (off by default)

    NPS5_PATTERNS=1 scripts/nps5 run <TITLE_ID> --dry-run          # prints the environment and the command, then stops
    NPS5_PATTERNS=validated scripts/nps5 run <TITLE_ID> --dry-run  # only rows validated on titles

`--dry-run` does not start the title. Look for the `patterns` lines in the output: which engine was detected and which
rows were added. A title's own row for the same KEY always wins.

## Send back

- the output of step 1 (text or `--json`) for each title, and the real engine if the detector is wrong or says nothing;
- the `nps5 lint` table (step 2) if you ran it;
- the `--dry-run` output of step 3 for two or three titles, diffed against the same run without `NPS5_PATTERNS`;
- the output of `scripts/check.sh --tree --tests` (last 10 lines);
- anything that crashed or took longer than a minute.

No game data is needed: paths and file names in the output are fine to send, never the game files.
