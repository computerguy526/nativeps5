#!/usr/bin/env python3
"""Playroom (PPSA01325), rc6 gate 12-16: the first session after `nps5 cache prepare` waits for the list too (NPS5_PSM_PREPARE_WARM_HOLD=1).
A fresh home's journal names no scene, so without the word the list builds beside the game, in list order; a learned load-time vertex stage
(+ its vertex-only pipeline, both in the shipped list) was then built live. Same mechanism as the ASTRO and Rayman rows.
- the word is on for every Metal start of the title, never on Vulkan, and has a KEEP register row;
- negative controls on temporary copies of the profile (row dropped, register row dropped).
Profiles only (no game data is read)."""
import os, sys, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_syncfix_rows as base  # Copy, register, env, GAMES, M4

T, WORD = "PPSA01325", "NPS5_PSM_PREPARE_WARM_HOLD"


class PlayroomWarmHold(unittest.TestCase):
    def test_on_for_metal(self):
        self.assertEqual(base.env(os.path.join(base.GAMES, T), "metal").get(WORD), "1")

    def test_never_on_vulkan(self):
        self.assertNotIn(WORD, base.env(os.path.join(base.GAMES, T), "vulkan"))

    def test_register_row_says_keep(self):
        f = base.register(os.path.join(base.GAMES, T), T, WORD + "=1")
        self.assertIsNotNone(f)
        self.assertEqual(f[2], "KEEP")

    def test_negative_control_row_removed(self):
        with base.Copy(T, lambda l: l.startswith("env\t" + WORD + "=")) as d:
            self.assertNotIn(WORD, base.env(d, "metal"))

    def test_other_titles_unchanged(self):
        for t in ("PPSA07631", "PPSA28997", "PPSA19461", "PPSA24096"):
            self.assertNotIn(WORD, base.env(os.path.join(base.GAMES, t), "metal"), t)


if __name__ == "__main__":
    unittest.main()
