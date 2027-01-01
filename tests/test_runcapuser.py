#!/usr/bin/env python3
"""run_cap_user: a per-title, USER-approved longer cap for cache-fill / bring-up-diag runs (games/game.py, scripts/nps5lib/run.py). Synthetic profiles only."""
import importlib.util, os, sys, tempfile, types, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
def load(name, *path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, "..", *path))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
game = load("game", "games", "game.py")
from nps5lib import run
QUOTE = "proceed with these yes"
ROW = "run_cap_user\t%s\t2026-11-28\t" + QUOTE + "\n"
BASE = "title_id\tPPSA00009\nname\tFixture\ngpu\tkyty\nstage\tS1\n"


class RunCapUser(unittest.TestCase):
    def setUp(self): self.tmp = tempfile.TemporaryDirectory()
    def tearDown(self): self.tmp.cleanup()
    def prof(self, text, tid="PPSA00009"):
        d = os.path.join(self.tmp.name, tid); os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "game.tsv"), "w") as f: f.write(text.replace("PPSA00009", tid))
        return game.Profile(d, True)
    def check(self, p, secs, reason="GTA cache-fill run", play=False, env=None):
        plan = types.SimpleNamespace(env={}, order=[], layers={}, play=play, warnings=[])
        environ = {"NPS5_SELF_MEM_LIMIT_MB": "18944"}
        if reason is not None: environ["NPS5_RUN_REASON"] = reason
        environ.update(env or {})
        run.check_final(game, p, plan, secs, environ, "kyty")

    def test_no_row_refuses_300(self):
        with self.assertRaises(run.Refuse) as c: self.check(self.prof(BASE), 300)
        self.assertIn("180 s cap", str(c.exception)); self.assertNotIn("run_cap_user", str(c.exception))
        self.check(self.prof(BASE), 180)

    def test_row_with_cache_fill_reason(self):
        p = self.prof(BASE + ROW % 300)
        self.assertEqual(game.run_cap_user(p)[0], "300")
        self.check(p, 300)
        with self.assertRaises(run.Refuse) as c: self.check(p, 301)
        self.assertIn("run_cap_user 300", str(c.exception))

    def test_row_with_bring_up_diag_reason(self):
        p = self.prof(BASE + ROW % 360)
        self.check(p, 360, reason="GTA bring-up-diag run past the cinematic")
        with self.assertRaises(run.Refuse): self.check(p, 361, reason="GTA bring-up-diag run")
        with self.assertRaises(run.Refuse): self.check(p, 360, reason="GTA diag run")   # only the exact keyword grants it

    def test_row_without_cache_fill_reason(self):
        p = self.prof(BASE + ROW % 300)
        for r in ("perf run", "", None):
            with self.assertRaises(run.Refuse, msg=repr(r)): self.check(p, 300, reason=r)

    def test_bound_540(self):
        p = self.prof(BASE + ROW % 541)
        self.assertIsNone(game.run_cap_user(p))
        with self.assertRaises(run.Refuse): self.check(p, 541)
        with self.assertRaises(run.Refuse): self.check(p, 300)           # an invalid row grants nothing
        errs, _ = game.check_profile(p, game.load_schema())
        self.assertTrue([e for e in errs if "run_cap_user" in e], errs)
        self.assertIsNotNone(game.run_cap_user(self.prof(BASE + ROW % 540)))

    def test_540_row_allows_540_not_more(self):
        p = self.prof(BASE + ROW % 540)
        self.check(p, 540)                                               # the GTA route cap (USER 2026-12-01)
        with self.assertRaises(run.Refuse): self.check(p, 541)
        with self.assertRaises(run.Refuse): self.check(p, 540, reason="perf run")

    def test_quote_required(self):
        for bad in ("run_cap_user\t300\t2026-11-28\n", "run_cap_user\t300\t2026-11-28\t \n", "run_cap_user\t300\t" + QUOTE + "\n",
                    "run_cap_user\t300\t2026-11-28\tq\textra\n", "run_cap_user\tabc\t2026-11-28\tq\n"):
            p = self.prof(BASE + bad)
            self.assertIsNone(game.run_cap_user(p), bad)
            errs, _ = game.check_profile(p, game.load_schema())
            self.assertTrue([e for e in errs if "run_cap_user" in e], bad)

    def test_valid_row_passes_check(self):
        errs, _ = game.check_profile(self.prof(BASE + ROW % 300), game.load_schema())
        self.assertFalse([e for e in errs if "run_cap_user" in e], errs)

    def test_other_titles_refuse(self):
        self.prof(BASE + ROW % 300, "PPSA00009")
        with self.assertRaises(run.Refuse): self.check(self.prof(BASE, "PPSA00010"), 300)

    def test_env_cannot_raise(self):
        p = self.prof(BASE)
        with self.assertRaises(run.Refuse): self.check(p, 300, env={"NPS5_RUN_CAP_USER": "300", "NPS5_RUN_CAP_S": "300"})

    def test_play_cap_unchanged(self):
        p = self.prof(BASE + ROW % 300)
        with self.assertRaises(run.Refuse): self.check(p, run.PLAY_CAP_S + 1, play=True)


if __name__ == "__main__":
    unittest.main()
