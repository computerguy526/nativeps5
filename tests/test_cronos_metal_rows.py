#!/usr/bin/env python3
"""Cronos: The New Dawn (PPSA24096) on the Metal (psm) renderer, v2rc4-nps5-r3: the rows the title needs there (the RC4 profile had no
metal_renderer row, so `--renderer metal` was refused), and the renderer every v2.0 title reaches with `--renderer metal`.
- the metal_renderer row (level `open`: v2.0 ships no other renderer; nothing about Cronos pictures is proven) and the renderer row (Metal, the default);
- the five bring-up rows of the box-3 gate clone (NPS5_KYTY_PSM, GUARD_ON, NATIVE_MESH_INDIRECT=0 + the two metal rows) and the memory words the
  title cannot run without (TARGET_REACHED/IDLE_FRAMES, SHADER_OPT 274735 = the dispatch work budget);
- every Metal row holds for the Metal renderer only (the Vulkan composition is what the RC4 profile gave) and has a register row;
- no test-rig words (run hygiene, scans, list switches of a run, timing probes) in the profile;
- every v2.0 title accepts --renderer metal on the Mac it was played on (dry resolution, nothing is started).
Profiles only (no game data is read). Negative controls on temporary copies."""
import importlib.util, os, sys, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "nps5lib"))
import test_syncfix_rows as base  # Copy, register, titles, GAMES, M4


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, "..", path))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


game = load("nps5_game_cm", "games/game.py")
R = load("nps5_renderer_cm", "scripts/nps5lib/renderer.py")
CR = "PPSA24096"
V2_TITLES = ("PPSA21567", "PPSA07631", "PPSA19461", "PPSA01325", "PPSA28997", "PPSA34056", CR)
BRINGUP = {"NPS5_KYTY_PSM": "1", "NPS5_PSM_GUARD_ON": "1", "NPS5_PSM_NATIVE_MESH_INDIRECT": "0"}
MEMORY = {"NPS5_PSM_TARGET_REACHED": "1", "NPS5_PSM_TARGET_IDLE_FRAMES": "8", "NPS5_PSM_SHADER_OPT": "274735", "MallocLargeCache": "0"}
# words of a test rig, never of a profile (cronosab / rc4g6 rig files); LOOP_COUNT, RECT_INDIRECT and DMEM_RANGES left this list when they became profile rows (rc5c, 12-15)
RIG = ("NPS5_PSM_QUERY_ORDER", "NPS5_PSM_KEEP_SMALL", "NPS5_AUDIO_NULL", "KYTY_FLIGHTREC",
       "NPS5_SHOW_FPS", "NPS5_UECVAR_DUMP", "NPS5_UECVAR_AT", "NPS5_UECVAR_LIST", "NPS5_PSM_GPU_TS", "NPS5_PSM_PERF_EVERY", "KYTY_METALFX", "NPS5_HAPTICS",
       "NPS5_RUMBLE_SCALE", "KYTY_AUDIO_MASTER_VOLUME", "NPS5_OVERLAY_DIR", "KYTY_PIPELINE_LIST", "NPS5_PSM_DUMP_AT", "KYTY_DUMP_FRAMES", "NPS5_SELF_MEM_LIMIT_MB_RIG")
CP = ("KYTY_PS_UINT32_TARGETS", "KYTY_BUNDLE_COMPACT", "KYTY_PREDICATION_NO_DRAIN", "KYTY_GDS_EOP_MODE", "KYTY_STORE_COMPLETION_FENCE", "KYTY_DISPATCHER_TREE",
      "KYTY_SKIP_UNDECODABLE", "KYTY_GBCOPY_REMAP", "KYTY_DCC_KNOWN_FILL_ALIASED", "KYTY_CP_READ_IMAGE_SYNC", "KYTY_IMAGE_CONTAINS", "KYTY_DEPTH_GROW_RECREATE",
      "KYTY_ALIAS_REBUILD_PRESERVE_TIGHT", "KYTY_PIPELINE_TAKE_TIMEOUT_MS")


def profile(d=None):
    return game.Profile(d or os.path.join(base.GAMES, CR))


def env(d=None, renderer=None, runtime=None):
    return {k: v for k, v, _ in game.compose_env(profile(d), gpu="kyty", hw=base.M4, renderer=renderer, runtime=runtime)}


class CronosMetalRows(unittest.TestCase):
    def test_the_profile_validates(self):
        errs, warns = game.check_profile(profile(), game.load_schema())[:2]
        self.assertEqual(errs, [])
        self.assertEqual([w for w in warns if "ASTROHYBRID_CACHE_TITLE_ID" not in w], [])

    def test_metal_is_allowed_and_the_default(self):
        p = profile()
        sup = game.metal_renderer(p, base.M4)
        self.assertEqual((sup["level"], sup["ok"]), ("open", True))
        c = R.decide(CR, "kyty", sup, game.renderer_row(p, base.M4), flag="metal")
        self.assertEqual(c.renderer, "metal")
        c = R.decide(CR, "kyty", sup, game.renderer_row(p, base.M4))
        self.assertEqual((c.renderer, c.source), ("metal", "profile"))          # v2.0 ships the Metal renderer only (USER 2026-12-14)

    def test_without_the_row_metal_is_refused(self):
        with base.Copy(CR, lambda l: l.startswith("metal_renderer\t")) as d:
            self.assertIsNone(game.metal_renderer(profile(d), base.M4))
            errs = game.check_profile(profile(d), game.load_schema())[0]
            self.assertTrue(any("metal_renderer" in e for e in errs), errs)      # the env rows for Metal need the row that allows it

    def test_bringup_and_memory_words_on_metal(self):
        e = env(renderer="metal")
        for k, v in dict(BRINGUP, **MEMORY).items():
            self.assertEqual(e.get(k), v, k)
        self.assertEqual(e.get("NPS5_PSM_PLAY"), "1")

    def test_the_cp_words_ride_with_metal(self):
        e = env(renderer="metal")
        for k in CP:
            self.assertIn(k, e, k)
            self.assertNotIn(k, env(renderer="vulkan"), k)

    def test_vulkan_composition_is_unchanged(self):
        e = env(renderer="vulkan")
        self.assertEqual([k for k in e if "PSM" in k], [])
        for k in list(MEMORY) + list(BRINGUP) + list(CP) + ["KYTY_BINDLESS"]:
            self.assertNotIn(k, e, k)

    def test_every_metal_row_is_registered(self):
        d = os.path.join(base.GAMES, CR)
        rows = [l.split("\t") for l in open(os.path.join(d, "game.tsv")).read().splitlines() if l.startswith("env\t") and "renderer=metal" in l.split("\t")[2]]
        self.assertGreaterEqual(len(rows), 40)
        for r in rows:
            f = base.register(d, CR, r[1])
            self.assertIsNotNone(f, r[1])
            self.assertEqual(f[2], "KEEP", r[1])
            self.assertIn("renderer=metal", f[7], r[1])

    def test_no_test_rig_words(self):
        text = open(os.path.join(base.GAMES, CR, "game.tsv")).read()
        for w in RIG:
            self.assertNotIn("\t" + w + "=", text, w)
        self.assertNotIn("\tNPS5_PSM_LIST=0", text)         # a run with no list says 0; the shipped row is the title's list (none yet: nothing is built)

    def test_the_cronos_fix_words_are_profile_rows(self):
        # rc5c 12-15: the three words of the Cronos bring-up rig are player words now (loop budget, native rect indirect draws, console direct-memory ranges)
        e = env(renderer="metal")
        for k in ("NPS5_PSM_LOOP_COUNT", "NPS5_PSM_RECT_INDIRECT", "NPS5_DMEM_RANGES", "NPS5_SIGNIN_RESULT_BYTES"):
            self.assertEqual(e.get(k), "1" if k != "NPS5_SIGNIN_RESULT_BYTES" else "16", k)
        for k in ("NPS5_PSM_LOOP_COUNT", "NPS5_PSM_RECT_INDIRECT"):
            self.assertNotIn(k, env(renderer="vulkan"), k)                 # the rect/loop words are Metal-renderer words
            f = base.register(os.path.join(base.GAMES, CR), CR, k + "=1")
            self.assertIsNotNone(f, k)
            self.assertEqual(f[2], "KEEP", k)

    def test_only_cronos_has_these_values(self):
        self.assertNotEqual(env("%s/PPSA07631" % base.GAMES, "metal").get("NPS5_PSM_SHADER_OPT"), "274735")
        for t in base.titles():
            if t != CR:
                self.assertNotIn("NPS5_PSM_TARGET_IDLE_FRAMES", open(os.path.join(base.GAMES, t, "game.tsv")).read(), t)


class EveryV2TitleReachesPsm(unittest.TestCase):
    """`nps5 run <id> --renderer metal` resolves to the Metal (psm) renderer for every v2.0 title on the Mac it was played on (M4 Pro, 24 GB)."""

    def test_flag_metal(self):
        for t in V2_TITLES:
            p = game.Profile(os.path.join(base.GAMES, t))
            sup = game.metal_renderer(p, base.M4)
            self.assertIsNotNone(sup, t)
            self.assertTrue(sup["ok"], t)
            c = R.decide(t, "kyty", sup, game.renderer_row(p, base.M4), flag="metal")
            self.assertEqual((c.renderer, c.source), ("metal", "flag"), t)

    def test_the_composed_words_name_the_renderer(self):
        for t in V2_TITLES:
            self.assertEqual(env(os.path.join(base.GAMES, t), "metal").get("NPS5_KYTY_PSM"), "1", t)
            self.assertEqual(env(os.path.join(base.GAMES, t), "metal").get("NPS5_PSM_GUARD_ON"), "1", t)

    def test_no_shipped_title_resolves_to_vulkan_without_a_flag(self):
        """v2.0 ships no Vulkan library (USER 2026-12-14): the flag-less player path must reach Metal for every title, on the Mac it was played on."""
        got = {}
        for t in V2_TITLES:
            p = game.Profile(os.path.join(base.GAMES, t))
            c = R.decide(t, "kyty", game.metal_renderer(p, base.M4), game.renderer_row(p, base.M4))
            got[t] = (c.renderer, c.source)
        self.assertEqual(got, {t: ("metal", "profile") for t in V2_TITLES}, got)


if __name__ == "__main__":
    unittest.main()
