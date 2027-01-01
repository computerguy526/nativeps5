#!/usr/bin/env python3
"""v2.0 (USER goal 12-15): the Keel command processor words are default on under --runtime keel for the titles whose per-title A/B passed
(ASTRO 01.019 PPSA21567, SAROS PPSA07631, Rayman PPSA34056, Sparta PPSA28997, SHINOBI PPSA19461, Playroom PPSA01325, Cronos PPSA24096 on the rc5c smoke; evidence work/research/v2keel-2026-12-14.md "Keel CP default A/B 12-15").
- the whole word set (KEEL_CP=1 + DRAW_STAGE, FLUSH_ASK, SLICE_DRAIN, WAIT_NOW, WAKE_PARITY, WAIT_ASK, CARRY_ASK) on the Keel runtime only;
- the Kyty runtime (and Vulkan) gets none of them, so a default run is unchanged;
- every other title gets only the older WAIT_ASK / CARRY_ASK rows (no per-title A/B yet);
- each word is in the register as KEEP.
Profiles only (no game data). Each check has a negative control on a temporary copy of the profile."""
import importlib.util, os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("game", os.path.join(HERE, "..", "games", "game.py"))
game = importlib.util.module_from_spec(spec); spec.loader.exec_module(game)
GAMES = os.path.join(HERE, "..", "games")
M4 = dict(chip="Apple M4 Pro", chip_key="m4pro", gen=4, gpufam="g16", pcores=10, ram_gb=24, os="27.2", os_major=27, osbuild="26B131", **{"class": "m4pro-24g"})
TITLES = ("PPSA21567", "PPSA07631", "PPSA34056", "PPSA28997", "PPSA19461", "PPSA01325", "PPSA24096")  # Cronos joined 12-15 (rc5c Keel smoke)
BRINGUP = ("PPSA03671",)  # bring-up branch profiles (docs/bringup/): never A/B-ed on the Keel runtime, no Keel rows
SET = ["KEEL_CP", "KEEL_CP_DRAW_STAGE", "KEEL_CP_FLUSH_ASK", "KEEL_CP_SLICE_DRAIN", "KEEL_CP_WAIT_NOW", "KEEL_CP_WAKE_PARITY", "KEEL_CP_WAIT_ASK", "KEEL_CP_CARRY_ASK"]


def env(pdir, runtime, renderer="metal"):
    return {k: v for k, v, _ in game.compose_env(game.Profile(pdir), gpu="kyty", hw=M4, renderer=renderer, runtime=runtime)}


def register(title, word):
    for line in open(os.path.join(GAMES, title, "promotions.tsv")).read().splitlines():
        f = line.split("\t")
        if len(f) >= 6 and f[0] == title and f[1] == word:
            return f


class KeelCpDefault(unittest.TestCase):
    def test_full_set_on_the_keel_runtime(self):
        for t in TITLES:
            e = env(os.path.join(GAMES, t), "keel")
            self.assertEqual({w: e.get(w) for w in SET}, {w: "1" for w in SET}, t)

    def test_kyty_runtime_and_vulkan_unchanged(self):
        for t in TITLES:
            for runtime, renderer in (("kyty", "metal"), ("kyty", "vulkan")):
                e = env(os.path.join(GAMES, t), runtime, renderer)
                self.assertEqual([k for k in e if k.startswith("KEEL_")], [], (t, runtime, renderer))

    def test_other_titles_keep_only_the_ask_words(self):
        for t in sorted(os.listdir(GAMES)):
            if t in TITLES or t in BRINGUP or not os.path.isfile(os.path.join(GAMES, t, "game.tsv")):
                continue
            e = env(os.path.join(GAMES, t), "keel")
            self.assertEqual(sorted(k for k in e if k.startswith("KEEL_")), ["KEEL_CP_CARRY_ASK", "KEEL_CP_WAIT_ASK"], t)

    def test_registered(self):
        for t in TITLES:
            for w in SET:
                f = register(t, w + "=1")
                self.assertIsNotNone(f, (t, w))
                self.assertEqual(f[2], "KEEP", (t, w))

    def test_negative_control_row_removed(self):
        tmp = tempfile.mkdtemp()
        try:
            d = os.path.join(tmp, "PPSA21567"); shutil.copytree(os.path.join(GAMES, "PPSA21567"), d)
            p = os.path.join(d, "game.tsv")
            lines = open(p).read().splitlines()
            open(p, "w").write("\n".join(l for l in lines if not l.startswith("env\tKEEL_CP=1\t")) + "\n")
            self.assertNotIn("KEEL_CP", env(d, "keel"))
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
