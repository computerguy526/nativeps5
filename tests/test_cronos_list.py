#!/usr/bin/env python3
"""Cronos: The New Dawn (PPSA24096) ships a preliminary UE5 warm list (games/PPSA24096/pipelines.kyplst, v2rc4-nps5-r4, grown v2rc5): runtime shaders
only (code comes from the player's own shader library, cache code=ue5), keys of the Kyty-format journals of Cronos routes (440 shaders) plus the shader
journal of a psm (Keel runtime) session (NPS5_PSM_LIST_JOURNAL, 995 shaders) and (games/PPSA24096/pipelines.metal.kyplst) the psm pipelines of that session in the Metal section (1000). Pins the
list (sha, counts), its no-game-code record, and the profile rows it needs. Changing the list is deliberate: update the pin with a Cronos
prepare + run."""
import hashlib, os, sys, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "scripts", "nps5lib"))
sys.path.insert(0, HERE)
import kyplst as K  # noqa: E402
import test_shipped_lists as S  # noqa: E402

GAME = os.path.join(ROOT, "games", "PPSA24096")
SHA256 = "6b8c7ea390f1fb7d01f26cc0e0c6dd6fa6cb7a5665eeadaaacc4317c5df32b70"
COUNTS = dict(shaders=998, vertex=150, pixel=294, compute=554, permutations=1095, pipelines=121)
SECTION_METAL = 1000          # the Metal renderer's own pipelines (cache_tool harvest of the psm journal)


@unittest.skipUnless(S.HAVE_ZSTD, "needs Python 3.14 or the zstd tool")
class CronosList(unittest.TestCase):
    def data(self):
        with open(os.path.join(GAME, "pipelines.kyplst"), "rb") as f:
            return f.read()

    def test_pinned(self):
        self.assertEqual(hashlib.sha256(self.data()).hexdigest(), SHA256)

    def test_counts_and_record_agree(self):
        self.assertEqual(S.list_counts(self.data()), COUNTS)
        with open(os.path.join(GAME, "pipelines.kyplst.verified")) as r:
            rec = r.read()
        self.assertIn("sha256=%s" % SHA256, rec)
        self.assertIn("result=verify: no shader code in the list", rec)
        self.assertIn("title=PPSA24096 01.010.000", rec)
        self.assertIn("counts=shaders 998 (vertex 150, pixel 294, compute 554), permutations 1095, pipelines 121", rec)

    def test_metal_list_is_the_list_plus_the_psm_pipelines(self):
        with open(os.path.join(GAME, "pipelines.metal.kyplst"), "rb") as f:
            _v, secs = K.read_sections(f.read())
        metal = [x for x in secs if x["id"] == SECTION_METAL]
        self.assertEqual(len(metal), 1)
        self.assertGreater(len(metal[0]["raw"]), 50000)
        self.assertIn(K.main(["metal", os.path.join(GAME, "pipelines.kyplst"), os.path.join(GAME, "pipelines.metal.kyplst")]), (0, None))

    def test_clean_and_for_this_title(self):
        st = K.check(os.path.join(GAME, "pipelines.kyplst"))
        self.assertEqual((st["repaired"], st["unknown_layout"]), (0, 0))
        self.assertEqual(self.data()[:8], b"KYPLST1\0")

    def test_profile_rows_the_list_needs(self):
        with open(os.path.join(GAME, "game.tsv")) as f:
            rows = [l.split("\t") for l in f.read().splitlines() if l and not l.startswith("#")]
        cache = [r for r in rows if r[0] == "cache"][0]
        self.assertIn("kind=kyplst", cache)
        self.assertIn("code=ue5", cache)
        self.assertIn("app_ver=01.010.000", cache)
        self.assertTrue([r for r in rows if r[0] == "ue5" and any(c.startswith("decoder=") for c in r)])
        self.assertTrue([r for r in rows if r[0] == "env" and r[1] == "NPS5_PSM_LIST=1"])


if __name__ == "__main__":
    unittest.main()
