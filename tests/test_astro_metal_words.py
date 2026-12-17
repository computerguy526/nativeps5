#!/usr/bin/env python3
"""ASTRO BOT (PPSA21567) on the Metal renderer: words that a later edit must not lose without a test failing.
NPS5_PSM_MFX_DIRECT=1 (MetalFX writes the title's upscale target itself: same picture, no copy; mfxdirect-2026-12-13): on every Metal
start, never on Vulkan, and its promotions row is there. Profiles only (no game data is read). Each check has a negative control on a
temporary copy of the profile with the row removed or moved."""
import importlib.util, os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("game", os.path.join(HERE, "..", "games", "game.py"))
game = importlib.util.module_from_spec(spec); spec.loader.exec_module(game)
T = "PPSA21567"
M4 = dict(chip="Apple M4 Pro", chip_key="m4pro", gen=4, gpufam="g16", pcores=10, ram_gb=24, os="27.2", os_major=27, osbuild="26B131", **{"class": "m4pro-24g"})
M6 = dict(M4, chip="Apple M6", chip_key="m6", gen=6, gpufam="unknown", **{"class": "m6-24g"})
M5_16 = dict(M4, chip="Apple M5", chip_key="m5", gen=5, ram_gb=16, **{"class": "m5-16g"})
MACS = (None, M4, M6, M5_16)
MFX = ("NPS5_PSM_MFX_DIRECT", "1")
OUT = ("NPS5_OUTPUT", "p1440")


def env(pdir, renderer=None, hw=None):
    return {k: v for k, v, _ in game.compose_env(game.Profile(pdir), gpu="kyty", hw=hw, renderer=renderer)}


def promotion(pdir, word):
    """The promotions.tsv row of <word> (title, word=value, verdict, ...) or None."""
    p = os.path.join(pdir, "promotions.tsv")
    for line in open(p).read().splitlines():
        f = line.split("\t")
        if len(f) >= 3 and f[0] == T and f[1] == word:
            return f
    return None


class Copy:
    """A temporary copy of the profile directory with game.tsv / promotions.tsv lines rewritten by edit(name, lines) -> lines."""
    def __init__(self, edit): self.edit = edit
    def __enter__(self):
        self.tmp = tempfile.mkdtemp(prefix="astrowords")
        self.dir = os.path.join(self.tmp, T)
        src = os.path.join(game.REPO, "games", T)
        os.mkdir(self.dir)
        for n in os.listdir(src):          # small text files are copied, large lists linked (read only here)
            s = os.path.join(src, n)
            if n in ("game.tsv", "promotions.tsv"):
                lines = open(s).read().splitlines()
                open(os.path.join(self.dir, n), "w").write("\n".join(self.edit(n, lines)) + "\n")
            elif os.path.isdir(s):
                os.symlink(s, os.path.join(self.dir, n))
            else:
                os.symlink(s, os.path.join(self.dir, n))
        return self.dir
    def __exit__(self, *a): shutil.rmtree(self.tmp, ignore_errors=True)


REAL = os.path.join(game.REPO, "games", T)


class MfxDirect(unittest.TestCase):
    def test_on_for_every_metal_start(self):
        for hw in MACS:
            self.assertEqual(env(REAL, "metal", hw).get(MFX[0]), MFX[1], hw and hw["class"])

    def test_never_on_vulkan(self):
        for hw in MACS:
            self.assertNotIn(MFX[0], env(REAL, None, hw), hw and hw["class"])
            self.assertNotIn(MFX[0], env(REAL, "vulkan", hw), hw and hw["class"])

    def test_promotions_row_says_keep(self):
        f = promotion(REAL, "%s=%s" % MFX)
        self.assertIsNotNone(f, "no promotions.tsv row for NPS5_PSM_MFX_DIRECT=1")
        self.assertEqual(f[2], "KEEP")
        self.assertIn("mfxdirect-2026-12-13", f[3])
        self.assertIn("renderer=metal", "\t".join(f[6:]))

    def test_negative_control_row_removed(self):
        drop = lambda n, ls: [l for l in ls if not (n == "game.tsv" and l.startswith("env\tNPS5_PSM_MFX_DIRECT="))]
        with Copy(drop) as d:
            self.assertNotIn(MFX[0], env(d, "metal", M4))

    def test_negative_control_row_on_vulkan_is_seen(self):
        moved = lambda n, ls: [l.replace("gpu=kyty,renderer=metal", "gpu=kyty") if n == "game.tsv" and l.startswith("env\tNPS5_PSM_MFX_DIRECT=") else l for l in ls]
        with Copy(moved) as d:
            self.assertEqual(env(d, None, M4).get(MFX[0]), "1")          # the check above would fail on such a profile

    def test_negative_control_promotion_removed(self):
        drop = lambda n, ls: [l for l in ls if not (n == "promotions.tsv" and "\tNPS5_PSM_MFX_DIRECT=1\t" in l)]
        with Copy(drop) as d:
            self.assertIsNone(promotion(d, "%s=%s" % MFX))


class Output1440(unittest.TestCase):
    """NPS5_OUTPUT=p1440 (astro1440-2026-12-13) is back ON for the Metal renderer: the white level title card was the recomp patch
    writing the Display property; recomp fc3abab2 patches the VideoOut start's display size instead (r3_p1440b, box 3: the card text draws,
    output 2560x1440). On every Metal start, never on Vulkan, the register row says KEEP."""
    def test_on_for_every_metal_start(self):
        for hw in MACS:
            self.assertEqual(env(REAL, "metal", hw).get(OUT[0]), OUT[1], hw and hw["class"])

    def test_never_on_vulkan(self):
        for hw in MACS:
            for r in (None, "vulkan"):
                self.assertNotIn(OUT[0], env(REAL, r, hw), (r, hw and hw["class"]))

    def test_promotions_row_says_keep(self):
        f = promotion(REAL, "%s=%s" % OUT)
        self.assertIsNotNone(f)
        self.assertEqual(f[2], "KEEP")
        self.assertIn("fc3abab2", f[3])

    def test_negative_control_row_removed(self):
        drop = lambda n, ls: [l for l in ls if not (n == "game.tsv" and "\tNPS5_OUTPUT=p1440\t" in l)]
        with Copy(drop) as d:
            self.assertIsNone(env(d, "metal", M4).get(OUT[0]))


class FramerateUp(unittest.TestCase):
    """meshnow part A (recomp 6e0b4475): NPS5_FRAMERATE_UP=1 + _UP_PROBE=1 + _VIDEO=scene on every Metal start, never on Vulkan."""
    WORDS = (("NPS5_FRAMERATE_UP", "1"), ("NPS5_FRAMERATE_UP_PROBE", "1"), ("NPS5_FRAMERATE_VIDEO", "scene"))

    def test_on_for_every_metal_start(self):
        for hw in MACS:
            e = env(REAL, "metal", hw)
            for k, v in self.WORDS:
                self.assertEqual(e.get(k), v, (k, hw and hw["class"]))

    def test_never_on_vulkan(self):
        for hw in MACS:
            for r in (None, "vulkan"):
                e = env(REAL, r, hw)
                for k, _ in self.WORDS:
                    self.assertNotIn(k, e, (k, r, hw and hw["class"]))

    def test_promotions_rows_say_keep(self):
        for k, v in self.WORDS:
            f = promotion(REAL, "%s=%s" % (k, v))
            self.assertIsNotNone(f, k)
            self.assertEqual(f[2], "KEEP")
            self.assertIn("mn_fr_", f[3])
            self.assertIn("renderer=metal", "\t".join(f[6:]))

    def test_negative_control_row_removed(self):
        drop = lambda n, ls: [l for l in ls if not (n == "game.tsv" and l.startswith("env\tNPS5_FRAMERATE_UP_PROBE="))]
        with Copy(drop) as d:
            self.assertNotIn("NPS5_FRAMERATE_UP_PROBE", env(d, "metal", M4))

    def test_negative_control_row_on_vulkan_is_seen(self):
        moved = lambda n, ls: [l.replace("gpu=kyty,renderer=metal", "gpu=kyty") if n == "game.tsv" and l.startswith("env\tNPS5_FRAMERATE_VIDEO=") else l for l in ls]
        with Copy(moved) as d:
            self.assertEqual(env(d, None, M4).get("NPS5_FRAMERATE_VIDEO"), "scene")

    def test_negative_control_promotion_removed(self):
        drop = lambda n, ls: [l for l in ls if not (n == "promotions.tsv" and "\tNPS5_FRAMERATE_UP=1\t" in l)]
        with Copy(drop) as d:
            self.assertIsNone(promotion(d, "NPS5_FRAMERATE_UP=1"))


class Cap60(unittest.TestCase):
    """USER rule: ASTRO never above 60, and the player plays at 60: a FIXED 60 on every renderer and Mac (v2best 12-13: auto fell to 30)."""
    def test_fixed_60_everywhere(self):
        for hw in MACS:
            for r in (None, "metal", "vulkan"):
                self.assertEqual(env(REAL, r, hw).get("KYTY_FPS_LIMIT_MILLI"), "60", (r, hw and hw["class"]))

    def test_negative_control_auto_is_seen(self):
        back = lambda n, ls: [l.replace("KYTY_FPS_LIMIT_MILLI=60", "KYTY_FPS_LIMIT_MILLI=auto") if n == "game.tsv" else l for l in ls]
        with Copy(back) as d:
            self.assertEqual(env(d, "metal", M4).get("KYTY_FPS_LIMIT_MILLI"), "auto")

    def test_negative_control_metal_row_removed_still_60(self):
        drop = lambda n, ls: [l for l in ls if not (n == "game.tsv" and l.startswith("env\tKYTY_FPS_LIMIT_MILLI=60\tgpu=kyty,renderer=metal"))]
        with Copy(drop) as d:
            self.assertEqual(env(d, "metal", M4).get("KYTY_FPS_LIMIT_MILLI"), "60")      # the all-renderer row still holds it


ENTRY = (("NPS5_PSM_SCALER_PREWARM", "1"), ("NPS5_PSM_WINDOW_BATCH", "1"), ("NPS5_PSM_PREMAP", "cache"), ("NPS5_PSM_PREMAP_ALL", "1"),
         ("NPS5_PSM_PREMAP_CAP_MB", "6144"))


def run_module():
    sp = importlib.util.spec_from_file_location("nps5run", os.path.join(HERE, "..", "scripts", "nps5lib", "run.py"))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
    return m


class EntryHitch(unittest.TestCase):
    """entryhitch 12-13: the level-entry words (scaler made ahead, windows published in one batch, the player's premap list of every
    window of earlier sessions). Metal starts only; NPS5_PSM_PREMAP=cache becomes the player's file in the Metal cache dir."""
    def test_on_for_every_metal_start(self):
        for hw in MACS:
            e = env(REAL, "metal", hw)
            for k, v in ENTRY:
                self.assertEqual(e.get(k), v, (k, hw and hw["class"]))

    def test_never_on_vulkan(self):
        for hw in MACS:
            for r in (None, "vulkan"):
                e = env(REAL, r, hw)
                for k, _ in ENTRY:
                    self.assertNotIn(k, e, (k, r))

    def test_never_the_hitch_words(self):
        for hw in MACS:
            e = env(REAL, "metal", hw)
            self.assertNotIn("NPS5_PSM_FRAME_STALL_MS", e)          # the stall watch samples the process (hitches; entryhitch 12-13)
            self.assertNotIn("NPS5_PSM_BDA_EAGER", e)               # p95 70 ms on the laptop

    def test_promotions_rows_say_keep(self):
        for k, v in ENTRY:
            f = promotion(REAL, "%s=%s" % (k, v))
            self.assertIsNotNone(f, k)
            self.assertEqual(f[2], "KEEP")
            self.assertIn("entryhitch-2026-12-13", f[3])

    def test_premap_cache_is_the_players_file(self):
        m = run_module()
        self.assertEqual(m.premap_path("cache", "/u/scratch/cache/PPSA21567/metal"), "/u/scratch/cache/PPSA21567/metal/psm.premap")
        self.assertIsNone(m.premap_path(None, "/d"))                 # negative controls: unset, an explicit path, no dir
        self.assertIsNone(m.premap_path("/my/list", "/d"))
        self.assertIsNone(m.premap_path("cache", ""))

    def test_negative_control_rows_removed(self):
        drop = lambda n, ls: [l for l in ls if not (n == "game.tsv" and any(l.startswith("env\t%s=" % k) for k, _ in ENTRY))]
        with Copy(drop) as d:
            e = env(d, "metal", M4)
            for k, _ in ENTRY:
                self.assertNotIn(k, e)


WARM = ("NPS5_PSM_PREPARE_WARM_HOLD", "1")


class WarmHold(unittest.TestCase):
    """astrolist 12-13: the first session after a prepare run waits for the list too (psm library word; Metal starts only)."""
    def test_on_for_every_metal_start(self):
        for hw in MACS:
            self.assertEqual(env(REAL, "metal", hw).get(WARM[0]), WARM[1], hw and hw["class"])

    def test_never_on_vulkan(self):
        for hw in MACS:
            for r in (None, "vulkan"):
                self.assertNotIn(WARM[0], env(REAL, r, hw), r)

    def test_promotions_row_says_keep(self):
        f = promotion(REAL, "%s=%s" % WARM)
        self.assertIsNotNone(f)
        self.assertEqual(f[2], "KEEP")
        self.assertIn("astrolist-2026-12-13", f[3])

    def test_negative_control_row_removed(self):
        drop = lambda n, ls: [l for l in ls if not (n == "game.tsv" and l.startswith("env\t%s=" % WARM[0]))]
        with Copy(drop) as d:
            self.assertNotIn(WARM[0], env(d, "metal", M4))

    def test_negative_control_promotion_removed(self):
        drop = lambda n, ls: [l for l in ls if not (n == "promotions.tsv" and ("\t%s=" % WARM[0]) in l)]
        with Copy(drop) as d:
            self.assertIsNone(promotion(d, "%s=%s" % WARM))


GI_LEVELS = ("underwater_aerial_garden", "spring_punch_sky_aztec", "booster_construction", "enemy_gorilla", "hero_ape_escape", "path_maker_mana_tree", "mana_tree", "enemy_snake")
GI_LEAK = (("NPS5_PSM_TEX_COMPARE_NONDEPTH", "1"), ("NPS5_PSM_TEX_ADDR_CAP", "4"), ("NPS5_PSM_VIEW_CAP", "32"))


class PerLevelGi(unittest.TestCase):
    """rc5c 12-15 (USER 12-14, v2.0): GI probes off by default, on only in the levels that need them (NPS5_PATCH_LEVELS, recomp 0ee19aa1),
    with the GI-on memory fix words on Metal. The rule string is exact: flag gi_probes 1 = probes OFF, so `*=1` is off everywhere and
    `<level>=0` turns them ON there."""
    @staticmethod
    def rules(e):
        word = e.get("NPS5_PATCH_LEVELS", "")
        head, _, rest = word.partition(":")
        return head, dict(r.split("=") for r in rest.split(","))

    def test_rule_off_everywhere_on_in_the_seven_levels(self):
        for r in (None, "metal"):
            head, rules = self.rules(env(REAL, r, M4))
            self.assertEqual(head, "gi_probes")
            self.assertEqual(rules.pop("*"), "1")
            self.assertEqual(sorted(rules), sorted(GI_LEVELS))
            self.assertEqual(set(rules.values()), {"0"})

    def test_global_off_flag_stays_the_base(self):
        self.assertEqual(env(REAL, "metal", M4).get("NPS5_ASTRO_GI_PROBES_OFF"), "1")

    def test_leak_fix_words_on_metal_only(self):
        for k, v in GI_LEAK:
            self.assertEqual(env(REAL, "metal", M4).get(k), v, k)
            self.assertNotIn(k, env(REAL, "vulkan", M4), k)

    def test_registered_keep(self):
        for w in [env(REAL, "metal", M4)["NPS5_PATCH_LEVELS"]] and ["NPS5_PATCH_LEVELS=" + env(REAL, "metal", M4)["NPS5_PATCH_LEVELS"]] + ["%s=%s" % kv for kv in GI_LEAK]:
            f = promotion(REAL, w)
            self.assertIsNotNone(f, w)
            self.assertEqual(f[2], "KEEP", w)

    def test_negative_control_row_removed(self):
        drop = lambda n, ls: [l for l in ls if not (n == "game.tsv" and l.startswith("env\tNPS5_PATCH_LEVELS="))]
        with Copy(drop) as d:
            self.assertNotIn("NPS5_PATCH_LEVELS", env(d, "metal", M4))


if __name__ == "__main__":
    unittest.main()
