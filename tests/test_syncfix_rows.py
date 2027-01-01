#!/usr/bin/env python3
"""v2rc3 rows from syncfix 12-13 (guest thread priorities, Kyty real-time GPU threads, the sequencer's park words) and
cronosfable 12-13 (psm target words): a later edit must not lose or spread them without a test failing.
- PPSA21567 (ASTRO 01.019): NPS5_THREAD_PRIO=1 and NPS5_SEMA_WAKE=1 on every start (runtime words), with their register rows.
- PPSA34056 (Rayman) on the Metal renderer: NPS5_QOS_GPU=rt, KYTY_SPIN_RELAX=pause and KYTY_CP_SEQ_SPIN_US=0.
- KYTY_SPIN_RELAX=pause never without KYTY_CP_SEQ_SPIN_US=0 in any composition (pause alone is a loss: playbook row 146).
- NPS5_THREAD_PRIO / NPS5_SEMA_WAKE only where measured (ASTRO 01.019): no other profile carries them until its priority log is read.
- PPSA24096 (Cronos): the two target words are profile rows on the Metal renderer only (v2rc4-nps5-r3 added the metal_renderer row), with register rows.
Profiles only (no game data is read). Each check has a negative control on a temporary copy of the profile."""
import importlib.util, os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("game", os.path.join(HERE, "..", "games", "game.py"))
game = importlib.util.module_from_spec(spec); spec.loader.exec_module(game)
GAMES = os.path.join(HERE, "..", "games")
M4 = dict(chip="Apple M4 Pro", chip_key="m4pro", gen=4, gpufam="g16", pcores=10, ram_gb=24, os="27.2", os_major=27, osbuild="26B131", **{"class": "m4pro-24g"})
SEQ = {"KYTY_SPIN_RELAX": "pause", "KYTY_CP_SEQ_SPIN_US": "0"}


def env(pdir, renderer=None, hw=M4):
    return {k: v for k, v, _ in game.compose_env(game.Profile(pdir), gpu="kyty", hw=hw, renderer=renderer)}


def register(pdir, title, word):
    for line in open(os.path.join(pdir, "promotions.tsv")).read().splitlines():
        f = line.split("\t")
        if len(f) >= 6 and f[0] == title and f[1] == word:
            return f
    return None


# Bring-up profiles on a bring-up branch (docs/bringup/): not shipped, so the every-title release rows below do not apply.
BRINGUP = ("PPSA03671",)


def titles():
    return sorted(t for t in os.listdir(GAMES) if os.path.isfile(os.path.join(GAMES, t, "game.tsv")) and t not in BRINGUP)


class Copy:
    """A temporary copy of games/<title> with rows dropped by a predicate on the line."""
    def __init__(self, title, drop):
        self.title, self.drop = title, drop

    def __enter__(self):
        self.tmp = tempfile.mkdtemp()
        self.dir = os.path.join(self.tmp, self.title)
        shutil.copytree(os.path.join(GAMES, self.title), self.dir)
        p = os.path.join(self.dir, "game.tsv")
        lines = open(p).read().splitlines()
        open(p, "w").write("\n".join(l for l in lines if not self.drop(l)) + "\n")
        return self.dir

    def __exit__(self, *a):
        shutil.rmtree(self.tmp)


class AstroThreadPrio(unittest.TestCase):
    T = "PPSA21567"

    def test_on_every_renderer(self):
        d = os.path.join(GAMES, self.T)
        for r in (None, "metal", "vulkan"):
            e = env(d, r)
            self.assertEqual(e.get("NPS5_THREAD_PRIO"), "1", r)
            self.assertEqual(e.get("NPS5_SEMA_WAKE"), "1", r)
        for w in ("NPS5_THREAD_PRIO=1", "NPS5_SEMA_WAKE=1"):
            f = register(d, self.T, w)
            self.assertIsNotNone(f, w)
            self.assertEqual(f[2], "KEEP")

    def test_negative_control_row_removed(self):
        with Copy(self.T, lambda l: l.startswith("env\tNPS5_THREAD_PRIO=")) as d:
            self.assertNotIn("NPS5_THREAD_PRIO", env(d, "metal"))


class RaymanMetalRows(unittest.TestCase):
    T = "PPSA34056"

    def test_metal_carries_rt_and_park_words(self):
        e = env(os.path.join(GAMES, self.T), "metal")
        self.assertEqual(e.get("NPS5_QOS_GPU"), "rt")
        for k, v in SEQ.items():
            self.assertEqual(e.get(k), v, k)
        self.assertEqual(e.get("NPS5_PSM_META_LAST_WRITE"), "1")  # presentfix: Rayman Metal only
        self.assertNotIn("NPS5_PSM_META_LAST_WRITE", env(os.path.join(GAMES, self.T), "vulkan"))
        # pg-drr 12-16: strict dropped (no win on the RC words, crash-class risk); LOOP_COUNT only served it
        self.assertNotIn("NPS5_PSM_PAGE_GROUPS", e)
        self.assertNotIn("NPS5_PSM_LOOP_COUNT", e)
        self.assertNotIn("NPS5_PSM_PAGE_GROUPS", env(os.path.join(GAMES, self.T), "vulkan"))

    def test_registered(self):
        d = os.path.join(GAMES, self.T)
        for w in ("NPS5_QOS_GPU=rt", "KYTY_SPIN_RELAX=pause", "KYTY_CP_SEQ_SPIN_US=0", "NPS5_PSM_META_LAST_WRITE=1"):
            f = register(d, self.T, w)
            self.assertIsNotNone(f, w)
            self.assertEqual(f[2], "KEEP", w)
        for w in ("NPS5_PSM_PAGE_GROUPS=strict", "NPS5_PSM_LOOP_COUNT=1"):
            f = register(d, self.T, w)
            self.assertIsNotNone(f, w)
            self.assertEqual((f[2], f[5]), ("NEUTRAL", "rejected"), w)

    def test_negative_control_row_removed(self):
        with Copy(self.T, lambda l: l.startswith("env\tNPS5_QOS_GPU=rt")) as d:
            self.assertNotIn("NPS5_QOS_GPU", env(d, "metal"))


class SpinRelaxOnlyWithSequencerZero(unittest.TestCase):
    def check(self, e):
        return e.get("KYTY_SPIN_RELAX") != "pause" or e.get("KYTY_CP_SEQ_SPIN_US") == "0"

    def test_every_title_every_renderer(self):
        for t in titles():
            for r in (None, "metal", "vulkan"):
                try:
                    e = env(os.path.join(GAMES, t), r)
                except Exception:
                    continue  # titles that refuse a renderer are checked by their own tests
                self.assertTrue(self.check(e), "%s %s: KYTY_SPIN_RELAX=pause without KYTY_CP_SEQ_SPIN_US=0" % (t, r))

    def test_negative_control_pause_alone(self):
        with Copy("PPSA34056", lambda l: l.startswith("env\tKYTY_CP_SEQ_SPIN_US=0")) as d:
            self.assertFalse(self.check(env(d, "metal")))


class MetaLastWriteRaymanOnly(unittest.TestCase):
    def test_no_other_profile(self):
        for t in titles():
            if t != "PPSA34056":
                self.assertNotIn("NPS5_PSM_META_LAST_WRITE=1", open(os.path.join(GAMES, t, "game.tsv")).read(), t)


class PageGroupsRaymanOnly(unittest.TestCase):
    def test_no_other_profile(self):
        for t in titles():
            if t != "PPSA34056":
                self.assertNotIn("NPS5_PSM_PAGE_GROUPS", open(os.path.join(GAMES, t, "game.tsv")).read(), t)

    def test_strict_always_has_loop_count(self):
        for t in titles():
            e = env(os.path.join(GAMES, t), "metal")
            if e.get("NPS5_PSM_PAGE_GROUPS") == "strict":
                self.assertEqual(e.get("NPS5_PSM_LOOP_COUNT"), "1", t)

    def test_negative_control_row_removed(self):
        with Copy("PPSA34056", lambda l: l.startswith("env\tNPS5_PSM_PAGE_GROUPS=")) as d:
            self.assertNotIn("NPS5_PSM_PAGE_GROUPS", env(d, "metal"))


class ThreadPrioOnlyWhereMeasured(unittest.TestCase):
    MEASURED = {"PPSA21567"}

    def test_no_other_profile(self):
        for t in titles():
            if t in self.MEASURED:
                continue
            text = open(os.path.join(GAMES, t, "game.tsv")).read()
            self.assertNotIn("\tNPS5_THREAD_PRIO=1", text, t)
            self.assertNotIn("\tNPS5_SEMA_WAKE=1", text, t)


class CronosTargetWords(unittest.TestCase):
    T = "PPSA24096"
    WORDS = ("NPS5_PSM_TARGET_REACHED=1", "NPS5_PSM_TARGET_IDLE_FRAMES=8")

    def test_profile_rows_on_the_metal_renderer_only(self):
        d = os.path.join(GAMES, self.T)
        for w in self.WORDS:
            k, v = w.split("=")
            self.assertEqual(env(d, "metal").get(k), v, w)
            self.assertNotIn(k, env(d, "vulkan"), w)
            self.assertNotIn(k, env(d), w)       # the default renderer is Vulkan in this profile
            f = register(d, self.T, w)
            self.assertIsNotNone(f, w)
            self.assertEqual((f[2], f[5]), ("KEEP", "pending"), w)
            self.assertIn("renderer=metal", f[7], w)

    def test_no_other_title_has_them(self):
        for t in titles():
            if t != self.T:
                self.assertNotIn("NPS5_PSM_TARGET_", open(os.path.join(GAMES, t, "game.tsv")).read(), t)


if __name__ == "__main__":
    unittest.main()
