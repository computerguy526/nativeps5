#!/usr/bin/env python3
"""v2rc4 rows (consolidation 12-15): a later edit must not lose or spread them without a test failing.
- KYTY_CFG_BREAK_MERGE=1 + KYTY_CFG_SKIP_ROUTE=1 on every title (Kyty back end).
- KYTY_CFG_CLONE_EXITS=1 only for Cronos (PPSA24096) and SAROS (PPSA07631); never ASTRO.
- NPS5_PSM_GROW_KEEPS_WRITTEN=1 only for Rayman (PPSA34056) and SAROS (PPSA07631, with KYTY_TEX_MIP_SKIP=0; USER M5 Pro A/B 12-18) on the Metal renderer.
- Never set by a profile: NPS5_PSM_QUEUE_INDIRECT, NPS5_PSM_NATIVE_INDIRECT, NPS5_PSM_WD_HOLD (stay off).
- Every row has a register row (promotions.tsv) with verdict KEEP.
Profiles only (no game data is read). Negative controls on temporary copies."""
import importlib.util, os, sys, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_syncfix_rows as base  # Copy, register, titles, GAMES, M4

spec = importlib.util.spec_from_file_location("game", os.path.join(HERE, "..", "games", "game.py"))
game = importlib.util.module_from_spec(spec); spec.loader.exec_module(game)
GAMES = base.GAMES
ASTRO, SAROS, CRONOS, RAYMAN = "PPSA21567", "PPSA07631", "PPSA24096", "PPSA34056"


def env(t, renderer="metal", runtime=None, gpu="kyty"):
    rows = game.compose_env(game.Profile(os.path.join(GAMES, t)), gpu=gpu, hw=base.M4, renderer=renderer, runtime=runtime)
    return {k: v for k, v, _ in rows}


class CfgWords(unittest.TestCase):
    def test_break_merge_and_skip_route_on_every_title(self):
        for t in base.titles():
            e = env(t)
            self.assertEqual(e.get("KYTY_CFG_BREAK_MERGE"), "1", t)
            self.assertEqual(e.get("KYTY_CFG_SKIP_ROUTE"), "1", t)

    def test_clone_exits_only_cronos_and_saros(self):
        for t in base.titles():
            want = "1" if t in (CRONOS, SAROS) else None
            self.assertEqual(env(t).get("KYTY_CFG_CLONE_EXITS"), want, t)
        self.assertNotIn("KYTY_CFG_CLONE_EXITS", env(ASTRO))

    def test_kyty_only_rows_are_not_pending_on_other_back_ends(self):
        # A title whose profile runs another gpu back end never composes these gpu=kyty words: a pending/landed KEEP
        # row there fails `profdrift check --release` (PPSA30552, rc-review 12-15); it is registered optin.
        for t in base.titles():
            gpu = game.Profile(os.path.join(GAMES, t)).one("gpu")
            for w in ("KYTY_CFG_BREAK_MERGE=1", "KYTY_CFG_SKIP_ROUTE=1"):
                f = base.register(os.path.join(GAMES, t), t, w)
                if gpu != "kyty" and f:
                    self.assertEqual(f[5], "optin", (t, gpu, w))
                    self.assertIsNone(env(t, gpu=gpu).get(w.split("=")[0]), (t, gpu, w))

    def test_registered(self):
        for t in base.titles():
            for w in ("KYTY_CFG_BREAK_MERGE=1", "KYTY_CFG_SKIP_ROUTE=1"):
                f = base.register(os.path.join(GAMES, t), t, w)
                self.assertIsNotNone(f, (t, w))
                self.assertEqual(f[2], "KEEP")
        for t in (CRONOS, SAROS):
            self.assertIsNotNone(base.register(os.path.join(GAMES, t), t, "KYTY_CFG_CLONE_EXITS=1"), t)
        self.assertIsNone(base.register(os.path.join(GAMES, ASTRO), ASTRO, "KYTY_CFG_CLONE_EXITS=1"))

    def test_negative_control(self):
        with base.Copy(CRONOS, lambda l: l.startswith("env\tKYTY_CFG_CLONE_EXITS=")) as d:
            e = {k: v for k, v, _ in game.compose_env(game.Profile(d), gpu="kyty", hw=base.M4, renderer="metal")}
            self.assertNotIn("KYTY_CFG_CLONE_EXITS", e)


class GrowKeeps(unittest.TestCase):
    W = "NPS5_PSM_GROW_KEEPS_WRITTEN"

    def test_rayman_and_saros_metal_only(self):
        for t in (RAYMAN, SAROS):
            self.assertEqual(env(t, "metal").get(self.W), "1", t)
            self.assertNotIn(self.W, env(t, "vulkan"), t)
        for t in base.titles():
            if t not in (RAYMAN, SAROS):
                self.assertNotIn(self.W, open(os.path.join(GAMES, t, "game.tsv")).read(), t)

    def test_saros_full_texture_detail_on_metal_only(self):
        # sarosmetal 12-18: the Vulkan memory saving (MIP_SKIP=2) reached Metal and broke the background there
        self.assertEqual(env(SAROS, "metal").get("KYTY_TEX_MIP_SKIP"), "0")
        self.assertEqual(env(SAROS, "vulkan").get("KYTY_TEX_MIP_SKIP"), "2")
        for t in base.titles():
            if t != SAROS:
                self.assertNotEqual(env(t, "metal").get("KYTY_TEX_MIP_SKIP"), "0", t)

    def test_pad_auto_per_title_not_in_the_preset(self):
        self.assertEqual(env(SAROS, "metal").get("ASTROHYBRID_PAD_PREFER"), "auto")
        self.assertNotIn("ASTROHYBRID_PAD_PREFER", open(os.path.join(HERE, "..", "titles", "kyty-preset.env")).read())
        for t in base.titles():
            if t != SAROS:
                self.assertNotIn("ASTROHYBRID_PAD_PREFER", env(t, "metal"), t)

    def test_registered(self):
        f = base.register(os.path.join(GAMES, RAYMAN), RAYMAN, self.W + "=1")
        self.assertIsNotNone(f)
        self.assertEqual(f[2], "KEEP")


class StayOff(unittest.TestCase):
    def test_no_profile_sets_the_off_words(self):
        for t in base.titles():
            txt = open(os.path.join(GAMES, t, "game.tsv")).read()
            for w in ("NPS5_PSM_QUEUE_INDIRECT", "NPS5_PSM_NATIVE_INDIRECT", "NPS5_PSM_WD_HOLD", "NPS5_PSM_TARGET_KEEP_PARTIAL"):
                self.assertNotIn(w, txt, (t, w))


if __name__ == "__main__":
    unittest.main()
