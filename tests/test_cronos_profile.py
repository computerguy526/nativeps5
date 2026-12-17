#!/usr/bin/env python3
"""Cronos: The New Dawn (PPSA24096) profile: the words the translated program needs on the `nps5 run` path (cronospsm 12-13)
and the Unreal 5.5 cvar set it shares with SAROS. Checks the real profile files plus synthetic negative controls. Profiles only
(no game data is read)."""
import importlib.util, os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("game", os.path.join(HERE, "..", "games", "game.py"))
game = importlib.util.module_from_spec(spec); spec.loader.exec_module(game)
CR, SAROS = "PPSA24096", "PPSA07631"

# On every back end (`-`): the translated program reads them, whatever renders.
RECOMP_WORDS = {"NPS5_UNRESOLVED_RET0": "1", "NPS5_PTHREAD_EXIT_SCE": "1", "NPS5_SIGNIN_RESULT_BYTES": "16",
                "NPS5_AJM_INIT_ANY_RESERVED": "1"}
KK_WORDS = {"NPS5_KK_IMAGE_INT64": "1", "NPS5_KK_BUFFER_INT64": "1", "NPS5_KK_RESIDENCY_LOCK": "1", "NPS5_KK_SWITCH_TREE": "1"}
UE5_CVARS = {"r.Nanite.PersistentThreadsCulling": "0", "r.RayTracing.Enable": "0", "r.Nanite.PrimShaderRasterization": "0",
             "r.Nanite.MeshShaderRasterization": "0", "g.TimeoutForBlockOnRenderFence": "1800000"}


def prof(tid, root=None):
    return game.Profile(os.path.join(root or game.REPO, "games", tid))


def env(p, gpu="kyty"):
    return {k: v for k, v, _ in game.compose_env(p, gpu=gpu)}


def cvars(text):
    return dict(w.split("=", 1) for w in text.split(",") if w)


class CronosProfile(unittest.TestCase):
    def test_validates(self):
        errs, warns = game.check_profile(prof(CR), game.load_schema())[:2]
        # (one older warning: the cache row without ASTROHYBRID_CACHE_TITLE_ID, a bring-up gap these words do not touch)
        self.assertEqual(errs, []); self.assertEqual([w for w in warns if "ASTROHYBRID_CACHE_TITLE_ID" not in w], [])

    def test_recomp_words_on_every_back_end(self):
        for gpu in ("kyty", "anyps5"):
            e = env(prof(CR), gpu)
            for k, v in RECOMP_WORDS.items():
                self.assertEqual(e.get(k), v, (gpu, k))

    def test_kk_words_on_kyty_only(self):
        self.assertEqual({k: env(prof(CR)).get(k) for k in KK_WORDS}, KK_WORDS)
        e = env(prof(CR), "anyps5")
        for k in KK_WORDS:
            self.assertNotIn(k, e)

    def test_ue5_cvar_set(self):
        self.assertEqual(cvars(env(prof(CR))["NPS5_UECVAR_SET"]), UE5_CVARS)

    def test_cvars_are_the_saros_ue5_subset(self):
        # every Nanite / ray-tracing cvar Cronos sets, SAROS sets to the same value (no Cronos-only guess); SAROS's FSR3 slot
        # cvars stay SAROS-only (Cronos ships no FSR3 plugin)
        s, c = cvars(env(prof(SAROS))["NPS5_UECVAR_SET"]), cvars(env(prof(CR))["NPS5_UECVAR_SET"])
        for k, v in c.items():
            if k.startswith("r."):
                self.assertEqual(s.get(k), v, k)
        self.assertFalse([k for k in c if "FidelityFX" in k])

    def test_guard_unchanged(self):
        self.assertEqual(env(prof(CR))["NPS5_SELF_MEM_LIMIT_MB"], "18432")

    def test_registered(self):
        reg = [l.split("\t") for l in open(os.path.join(game.REPO, "games", CR, "promotions.tsv")).read().splitlines()
               if l.startswith(CR + "\t")]
        words = {r[1] for r in reg if r[2] == "KEEP"}
        for k, v in RECOMP_WORDS.items():
            self.assertIn("%s=%s" % (k, v), words)
        for k in ("r.Nanite.PersistentThreadsCulling", "r.RayTracing.Enable"):
            self.assertIn("NPS5_UECVAR_SET[%s]=0" % k, words)

    def test_negative_control_missing_word_is_seen(self):
        # the same checks fail on a copy of the profile without the freeze fix (so they are not vacuous)
        d = tempfile.mkdtemp()
        try:
            shutil.copytree(os.path.join(game.REPO, "games", CR), os.path.join(d, "games", CR))
            p = os.path.join(d, "games", CR, "game.tsv")
            lines = [l for l in open(p).read().splitlines(True) if not l.startswith("env\tNPS5_UNRESOLVED_RET0=")]
            open(p, "w").writelines(lines)
            e = env(prof(CR, d))
            self.assertNotIn("NPS5_UNRESOLVED_RET0", e)
            self.assertEqual(e.get("NPS5_PTHREAD_EXIT_SCE"), "1")
        finally:
            shutil.rmtree(d)

    def test_negative_control_cvar_parse(self):
        self.assertNotEqual(cvars("r.Nanite.PersistentThreadsCulling=1,r.RayTracing.Enable=0"), {k: UE5_CVARS[k] for k in
                            ("r.Nanite.PersistentThreadsCulling", "r.RayTracing.Enable")})


if __name__ == "__main__":
    unittest.main()
