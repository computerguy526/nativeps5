#!/usr/bin/env python3
"""Marvel's Wolverine (PPSA03671) profile: the coherent pair (KYTY_INDIRECT_COHERENT + KYTY_COHERENT_BDA_ATOMIC) is in the kyty
env (wv114-wv123 lost it in a variant script and ran at half speed: work/research/wolverine-perf-2026-12-19.md), and the health
check names a run that lacks it. Profiles + synthetic run dirs only (no game data)."""
import importlib.util, json, os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("game", os.path.join(HERE, "..", "games", "game.py"))
game = importlib.util.module_from_spec(spec); spec.loader.exec_module(game)
hs = importlib.util.spec_from_file_location("health", os.path.join(HERE, "..", "scripts", "nps5lib", "health.py"))
H = importlib.util.module_from_spec(hs); hs.loader.exec_module(H)
WV = "PPSA03671"
PAIR = {"KYTY_INDIRECT_COHERENT": "1", "KYTY_COHERENT_BDA_ATOMIC": "1"}
K1 = {"KYTY_COHERENT_BUFFER_ATOMIC_ONLY": "ea9c786442013593"}  # per-kernel list; never the all-kernels word (bad108 +28 %)
F64 = {"KYTY_F64_INT_COMPARE": "1"}  # RT kernels compare F64 pairs; Metal has no double (pass 15, USER OK 2026-12-19)


def env(gpu="kyty"):
    return {k: v for k, v, _ in game.compose_env(game.Profile(os.path.join(game.REPO, "games", WV)), gpu=gpu)}


class WolverineProfile(unittest.TestCase):
    def test_pair_in_kyty_env(self):
        e = env("kyty")
        for k, v in PAIR.items():
            self.assertEqual(e.get(k), v, k)

    def test_pair_only_for_kyty(self):
        e = env("anyps5")
        for k in PAIR:
            self.assertNotIn(k, e)

    def test_rules_list_the_pair(self):
        words = {(k, v) for k, v, _ in H.title_rules(WV)["words"]}
        for k, v in PAIR.items():
            self.assertIn((k, v), words)


class WolverineK1(unittest.TestCase):
    def test_list_word_in_kyty_env_only(self):
        self.assertEqual(env("kyty").get("KYTY_COHERENT_BUFFER_ATOMIC_ONLY"), "ea9c786442013593")
        self.assertNotIn("KYTY_COHERENT_BUFFER_ATOMIC_ONLY", env("anyps5"))

    def test_all_kernels_word_stays_off(self):
        self.assertNotIn(env("kyty").get("KYTY_COHERENT_BUFFER_ATOMIC"), ("1", "true"))


class WolverineMeshFields(unittest.TestCase):
    def test_word_in_kyty_env_only(self):
        self.assertEqual(env("kyty").get("NPS5_PSM_MESH_FIELDS"), "1")
        self.assertNotIn("NPS5_PSM_MESH_FIELDS", env("anyps5"))

    def test_promotion_registered(self):
        rows = [l.split("\t") for l in open(os.path.join(game.REPO, "games", WV, "promotions.tsv")) if l.startswith(WV + "\t")]
        self.assertIn(("NPS5_PSM_MESH_FIELDS=1", "KEEP"), {(r[1], r[2]) for r in rows})


class WolverineWindowCap(unittest.TestCase):
    def test_word_in_kyty_env_only(self):
        self.assertEqual(env("kyty").get("NPS5_PSM_MAX_WINDOW_MB"), "3072")
        self.assertNotIn("NPS5_PSM_MAX_WINDOW_MB", env("anyps5"))

    def test_promotion_registered_pending(self):
        rows = [l.rstrip("\n").split("\t") for l in open(os.path.join(game.REPO, "games", WV, "promotions.tsv")) if l.startswith(WV + "\t")]
        r = [x for x in rows if x[1] == "NPS5_PSM_MAX_WINDOW_MB=3072"]
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0][2], r[0][5]), ("KEEP", "pending"))


class WolverineFixedRes(unittest.TestCase):
    WORDS = {"KYTY_GUEST_WORDS": "0x9f7e898=1664:1280,0x9f7e89c=936:720", "NPS5_PSM_PRESENT_MFX": "1"}

    def test_words_in_kyty_env_only(self):
        e, a = env("kyty"), env("anyps5")
        for k, v in self.WORDS.items():
            self.assertEqual(e.get(k), v)
            self.assertNotIn(k, a)

    def test_guest_words_are_the_720p_floor(self):
        pairs = dict(w.split("=") for w in env("kyty")["KYTY_GUEST_WORDS"].split(","))
        self.assertEqual(pairs, {"0x9f7e898": "1664:1280", "0x9f7e89c": "936:720"})

    def test_promotions_registered_pending_with_user_ok(self):
        rows = [l.rstrip("\n").split("\t") for l in open(os.path.join(game.REPO, "games", WV, "promotions.tsv")) if l.startswith(WV + "\t")]
        for k, v in self.WORDS.items():
            r = [x for x in rows if x[1] == f"{k}={v}"]
            self.assertEqual(len(r), 1)
            self.assertEqual((r[0][2], r[0][5]), ("KEEP", "pending"))
            self.assertIn("USER OK 2026-12-19", r[0][7])


class WolverineMemoryWords(unittest.TestCase):
    """wolvperf17 (12-21): the psm memory rows ASTRO/SAROS ship are in the kyty env (peak 16081 vs 17827/17705 MiB A-B-A)."""
    WORDS = {"KYTY_TEXTURE_RESIDENT_TRIM": "1", "KYTY_TEX_MIP_SKIP": "2", "MallocLargeCache": "0",
             "NPS5_PSM_TEX_ADDR_CAP": "4", "NPS5_PSM_VIEW_CAP": "32", "NPS5_PSM_KEEP_TRANSLATION": "0"}
    CODEGEN = {"NPS5_PSM_LINK": "1", "NPS5_PSM_SHADER_OPT": "12591"}  # w17o1/o2 21.3-22.0 vs 18.2-18.5 fps

    def test_codegen_words_in_kyty_env_only(self):
        e, a = env("kyty"), env("anyps5")
        for k, v in self.CODEGEN.items():
            self.assertEqual(e.get(k), v, k)
            self.assertNotIn(k, a)

    def test_words_in_kyty_env_only(self):
        e, a = env("kyty"), env("anyps5")
        for k, v in self.WORDS.items():
            self.assertEqual(e.get(k), v, k)
            self.assertNotIn(k, a)

    def test_mip_skip_comes_with_the_trim(self):
        e = env("kyty")
        self.assertEqual(e.get("KYTY_TEXTURE_RESIDENT_TRIM"), "1")  # psm honours MIP_SKIP only with the trim

    def test_guard_within_runner_cap_on_24gb(self):
        rows = [l.split("\t") for l in open(os.path.join(game.REPO, "games", WV, "game.tsv")) if l.startswith("env\tNPS5_SELF_MEM_LIMIT_MB=")]
        self.assertEqual(len(rows), 1)
        self.assertLessEqual(int(rows[0][1].split("=")[1]), 24 * 1024 * 37 // 48)

    def test_promotions_landed(self):
        rows = [l.rstrip("\n").split("\t") for l in open(os.path.join(game.REPO, "games", WV, "promotions.tsv")) if l.startswith(WV + "\t")]
        for k, v in self.WORDS.items():
            r = [x for x in rows if x[1] == f"{k}={v}"]
            self.assertEqual(len(r), 1, k)
            self.assertEqual(r[0][2], "KEEP")
            self.assertTrue(r[0][5].startswith("landed "), r[0][5])


class WolverineIndirectThreads(unittest.TestCase):
    """wolvperf20 (12-21): NPS5_PSM_INDIRECT_THREADS=2 (Kyty 4eb883f70): combat area 9.92 vs 9.31/9.41 fps A-B-A, wall 101.9 vs 109.8/107.2 ms."""

    def test_in_kyty_env_only(self):
        self.assertEqual(env("kyty").get("NPS5_PSM_INDIRECT_THREADS"), "2")
        self.assertNotIn("NPS5_PSM_INDIRECT_THREADS", env("anyps5"))

    def test_not_the_convert_all_mode(self):
        # =1 converts every record (wolvperf19: GPU +10.6 ms, a LOSS); the profile must carry the per-record mode
        self.assertNotEqual(env("kyty").get("NPS5_PSM_INDIRECT_THREADS"), "1")

    def test_with_pending_index(self):
        # measured on top of NPS5_PSM_PENDING_INDEX=1 only
        self.assertEqual(env("kyty").get("NPS5_PSM_PENDING_INDEX"), "1")


class WolverinePendingIndex(unittest.TestCase):
    """wolvperf18 (12-21): NPS5_PSM_PENDING_INDEX=1 (Kyty a9dbf134a): combat area 9.62 vs 6.88/7.01 fps A-B-A, CP 55.5 vs 94.8/92.9 ms."""

    def test_in_kyty_env_only(self):
        self.assertEqual(env("kyty").get("NPS5_PSM_PENDING_INDEX"), "1")
        self.assertNotIn("NPS5_PSM_PENDING_INDEX", env("anyps5"))

    def test_not_the_shadow_mode(self):
        # =2 walks as well (diagnostic); the profile must carry the fast mode
        self.assertNotEqual(env("kyty").get("NPS5_PSM_PENDING_INDEX"), "2")


class WolverineF64(unittest.TestCase):
    def test_f64_word_in_kyty_env_only(self):
        self.assertEqual(env("kyty").get("KYTY_F64_INT_COMPARE"), "1")
        self.assertNotIn("KYTY_F64_INT_COMPARE", env("anyps5"))

    def test_rules_list_the_f64_word(self):
        words = {(k, v) for k, v, _ in H.title_rules(WV)["words"]}
        self.assertIn(("KYTY_F64_INT_COMPARE", "1"), words)

    def test_promotion_registered(self):
        rows = [l.split("\t") for l in open(os.path.join(game.REPO, "games", WV, "promotions.tsv")) if l.startswith(WV + "\t")]
        self.assertIn(("KYTY_F64_INT_COMPARE=1", "KEEP"), {(r[1], r[2]) for r in rows})


RIG = {"KYTY_GLOBAL_STORES": "1", "NPS5_PSM_RT_NOWAIT": "1", "NPS5_PSM_DROP_DEPTH_EXPORT": "1", "NPS5_PSM_HELPER_CALLS": "1",
       "KYTY_INDIRECT_FORMAT_COMPACT": "1", "KYTY_INDIRECT_RAW_OUTLINE": "1",
       "KYTY_POSITION_NONFINITE_CULL": "1"}  # profile = rig (pass 15: player path died without GLOBAL_STORES)


class WolverineRigWords(unittest.TestCase):
    def test_rig_words_in_kyty_env(self):
        e = env("kyty")
        for k, v in RIG.items():
            self.assertEqual(e.get(k), v, k)

    def test_kyty_recompiler_words_only_for_kyty(self):
        e = env("anyps5")
        for k in ("KYTY_GLOBAL_STORES", "KYTY_INDIRECT_FORMAT_COMPACT", "KYTY_INDIRECT_RAW_OUTLINE", "KYTY_POSITION_NONFINITE_CULL"):
            self.assertNotIn(k, e)

    def test_promotions_registered(self):
        rows = [l.split("\t") for l in open(os.path.join(game.REPO, "games", WV, "promotions.tsv")) if l.startswith(WV + "\t")]
        keep = {r[1] for r in rows if r[2] == "KEEP"}
        for k, v in RIG.items():
            self.assertIn("%s=%s" % (k, v), keep)


class RunMissesProfileWords(unittest.TestCase):
    def test_missing_pair_is_named(self):
        words = H.title_rules(WV)["words"]
        run_env = dict(env("kyty"))
        run_env["NPS5_GPU"] = "kyty"
        self.assertEqual(H.profile_words_missing(words, run_env), [])
        for k in PAIR:
            run_env.pop(k)
        self.assertEqual(sorted(k for k, _, _ in H.profile_words_missing(words, run_env)), sorted(PAIR))

    def test_other_back_end_is_not_judged(self):
        self.assertEqual(H.profile_words_missing([("KYTY_INDIRECT_COHERENT", "1", "gpu=kyty")], {"NPS5_GPU": "anyps5"}), [])
        self.assertEqual(H.profile_words_missing([("X", "1", "weird=1")], {}), [])


# psm sync lines as the game log prints them (labels: address+offset, waits, total ms; cumulative). wv119-like: one label waited on
# every frame for ~80 ms (the scan kernel without the pair); wv105-like: short waits.
SYNC_BAD = "[psm] sync: commits 16319 gpu 4621.5ms | waits cpuread=1200/354.53ms progress=4741/674.11ms [118c5f0090+4 102x 8348.7ms] [11871f41b0+4 300x 118.1ms] | flush\n"
SYNC_OK = "[psm] sync: commits 9000 gpu 900.0ms | waits cpuread=300/30.0ms progress=10/1.0ms [118c5f0090+4 300x 450.0ms] [11871f41b0+4 300x 60.0ms] | flush\n"


class SyncWaits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def run_dir(self, sync, pair=True):
        home = os.path.join(self.tmp, "home%d" % len(os.listdir(self.tmp)))
        logs = os.path.join(home, "Library", "Application Support", "nativeps5", WV, "logs")
        os.makedirs(logs)
        open(os.path.join(logs, "last.log"), "w").write("[psm] sync: commits 1 gpu 1.0ms | waits [118c5f0090+4 1x 1.0ms] |\n" + sync)
        run = os.path.join(self.tmp, "run%d" % len(os.listdir(self.tmp)))
        os.makedirs(run)
        open(os.path.join(run, "run.out"), "w").write("")
        e = dict(env("kyty")); e.update({"HOME": home, "NPS5_GPU": "kyty"})
        if not pair:
            for k in PAIR:
                e.pop(k)
        json.dump({"title": WV, "rc": 0, "verdict": "DONE_UNTIL", "env": e, "timings": {}}, open(os.path.join(run, "run.json"), "w"))
        return run

    def test_label_wait_every_frame_fails(self):
        r = H.analyze(self.run_dir(SYNC_BAD))
        self.assertTrue(any("118c5f0090+4" in f for f in r["fails"]), r["fails"])

    def test_short_waits_pass(self):
        r = H.analyze(self.run_dir(SYNC_OK))
        self.assertFalse(any("CPU waits on label" in f for f in r["fails"]), r["fails"])
        self.assertFalse(any("profile word" in w for w in r["warns"]), r["warns"])

    def test_run_without_pair_warns(self):
        r = H.analyze(self.run_dir(SYNC_OK, pair=False))
        named = " ".join(w for w in r["warns"] if "profile word" in w)
        for k in PAIR:
            self.assertIn(k, named)

    def test_last_sync_line_wins(self):
        self.assertEqual(H.sync_waits([SYNC_BAD, SYNC_OK])["118c5f0090+4"], (300, 450.0))


if __name__ == "__main__":
    unittest.main()


class WolverineSaveWrite(unittest.TestCase):
    """wolvcov 2026-12-21: the title mounts its save RDONLY|CREATE2 (0x31) and writes through sceSaveDataPrepare; without
    NPS5_SAVEDATA_PREPARE_RW Prepare answers INTERNAL (0x809f000b), the save-error dialog opens and nothing is written."""
    def test_prepare_rw_in_profile(self):
        self.assertEqual(env("kyty").get("NPS5_SAVEDATA_PREPARE_RW"), "1")

    def test_prepare_rw_is_a_title_row(self):
        rows = [l.split("\t") for l in open(os.path.join(game.REPO, "games", WV, "game.tsv")) if l.startswith("env\t")]
        self.assertIn("NPS5_SAVEDATA_PREPARE_RW=1", {r[1] for r in rows})
