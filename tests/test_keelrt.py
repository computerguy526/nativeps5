#!/usr/bin/env python3
"""keel/main: `nps5 run --runtime keel`, the `runtime=keel` profile condition, doctor's line. Fixture profile for the conditions, the shipped
profiles for the dry-run. Nothing is started."""
import contextlib, importlib.util, io, json, os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.join(HERE, "..")
def put(path, text="x", mode="w"):
    with open(path, mode) as f: f.write(text)
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, path)); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
run = load("nps5run_k", "scripts/nps5lib/run.py"); game = load("game_k", "games/game.py"); keelrt = load("keelrt_k", "scripts/nps5lib/keelrt.py")
rend = load("renderer_k", "scripts/nps5lib/renderer.py")

GAME = """title_id\tPPSA00001
name\tFixture
build\t01.001\teboot=0123456789abcdef
package\t01.001
gpu\tkyty
env\tA_ALL=1
env\tK_ONLY=1\truntime=keel
env\tK_NOT=1\truntime=kyty
env\tK_BOTH=x\tgpu=kyty
env\tK_BOTH=y\truntime=keel,gpu=kyty
"""


class Conditions(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "PPSA00001")); put(os.path.join(self.d, "PPSA00001", "game.tsv"), GAME, "w")
        self.p = game.Profile(os.path.join(self.d, "PPSA00001"), False)

    def env(self, **kw): return {k: v for k, v, _ in game.compose_env(self.p, **kw)}

    def test_default_is_kyty_and_keel_only_rows_do_not_hold(self):
        e = self.env()
        self.assertEqual((e["A_ALL"], e.get("K_ONLY"), e["K_NOT"], e["K_BOTH"]), ("1", None, "1", "x"))
        self.assertEqual(self.env(runtime="kyty"), e)

    def test_keel_rows_hold_with_runtime_keel_and_the_rest_is_unchanged(self):
        e, k = self.env(), self.env(runtime="keel")
        self.assertEqual((k["K_ONLY"], k.get("K_NOT"), k["K_BOTH"]), ("1", None, "y"))
        self.assertEqual({a: b for a, b in k.items() if a not in ("K_ONLY", "K_NOT", "K_BOTH")}, {a: b for a, b in e.items() if a not in ("K_ONLY", "K_NOT", "K_BOTH")})

    def test_a_bad_runtime_is_refused(self):
        with self.assertRaises(game.Err): self.env(runtime="vulkan")
        _, err = game.parse_when("runtime=vulkan"); self.assertIn("keel|kyty", err)

    def test_a_renderer_row_cannot_depend_on_the_runtime(self):
        self.assertIn("runtime=", game.v_renderer(["metal", "runtime=keel"], ""))

    def test_every_shipped_profile_composes_the_same_without_keel(self):
        for tid in sorted(game.find_all({})):
            p = game.Profile(*game.find_profile(tid, {}))
            if p.one("gpu") != "kyty": continue
            for r in ("vulkan", "metal"):
                self.assertEqual(game.compose_env(p, renderer=r), game.compose_env(p, renderer=r, runtime="kyty"), (tid, r))


class Choose(unittest.TestCase):
    def test_order_flag_titles_environment(self):
        self.assertEqual(keelrt.choose(None, {}, {}), ("kyty", "default (no Keel library found)"))      # no Keel library anywhere: the Kyty runtime
        self.assertEqual(keelrt.choose(None, {}, {}, found=True), ("keel", "default"))                    # v2.0: the Keel runtime is the default when its library is there
        self.assertEqual(keelrt.choose("kyty", {}, {}, found=True), ("kyty", "--runtime"))
        self.assertEqual(keelrt.choose(None, {}, {"NPS5_RUNTIME": "keel"}), ("keel", "NPS5_RUNTIME"))
        self.assertEqual(keelrt.choose(None, {"RUNTIME": "kyty"}, {"NPS5_RUNTIME": "keel"}), ("kyty", "RUNTIME="))
        self.assertEqual(keelrt.choose("keel", {"RUNTIME": "kyty"}, {}), ("keel", "--runtime"))
        with self.assertRaises(keelrt.Bad): keelrt.choose("kyto", {}, {})

    def test_library(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        self.assertIn("not set", keelrt.lib_path({}, {})[1])
        self.assertIn("not there", keelrt.lib_path({}, {"NPS5_KEEL_LIB": d})[1])
        lib = os.path.join(d, "keel_gpu.dylib"); put(lib, "x", "w")
        self.assertEqual(keelrt.lib_path({}, {"NPS5_KEEL_LIB": d}), (lib, ""))
        self.assertEqual(keelrt.lib_path({"KEEL_LIB": lib}, {"NPS5_KEEL_LIB": "/elsewhere"}), (lib, ""))
        sha = os.path.join(d, "keel_gpu-abc1234.dylib"); put(sha, "x", "w")
        self.assertEqual(keelrt.lib_path({}, {"NPS5_KEEL_LIB": sha}), (sha, ""))
        psm = os.path.join(d, "kyty_gpu_psm.dylib"); put(psm, "x", "w")
        self.assertIn("keel_gpu*.dylib", keelrt.lib_path({}, {"NPS5_KEEL_LIB": psm})[1])

    def test_doctor_lines(self):
        self.assertIn("not configured", keelrt.doctor_lines({})[0][1])
        self.assertIn("not there", keelrt.doctor_lines({"NPS5_KEEL_LIB": "/nowhere"})[0][1])
        out = io.StringIO(); rend.doctor({"NPS5_SCRATCH": tempfile.mkdtemp()}, out=out)
        self.assertIn("Keel runtime", out.getvalue())


TID = "PPSA28997"
class DryRun(unittest.TestCase):
    """The shipped profile of a Metal-capable title, composed by `nps5 run --dry-run` machinery (no process is started)."""
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "titles")); os.makedirs(os.path.join(self.d, "keel"))
        self.lib = os.path.join(self.d, "keel", "keel_gpu.dylib"); put(self.lib, "x", "w")
        os.makedirs(os.path.join(self.d, "kyty", "build-arm64"))
        for n in ("kyty_gpu.dylib", "kyty_gpu_psm.dylib"): put(os.path.join(self.d, "kyty", "build-arm64", n), "x", "w")
        put(os.path.join(self.d, "titles", TID + ".env"), "APP0=/dump\nBIN=/b/native\n", "w")
        self.env = dict(NPS5_GAMES_DIR=os.path.join(REPO, "games"), NPS5_SCRATCH=os.path.join(self.d, "s"), NPS5_PUBLIC_DIR=self.d, NPS5_RUN_REASON="unit test",
                        NPS5_SELF_MEM_LIMIT_MB="18944", NPS5_KK_ICD="/kk/icd.json", NPS5_ANYPS5_BUILD="/any/build-arm64", NPS5_KYTY_DIR=os.path.join(self.d, "kyty"),
                        NPS5_BREW_PREFIX="/brew", NPS5_HW="m4pro-24g")

    def plan(self, argv, **env):
        tid, opts = run.parse_args([TID] + argv)
        return run.compose(tid, opts, dict(self.env, **env))

    def test_default_run_is_kyty_and_says_so(self):
        p = self.plan([])
        self.assertEqual(p.runtime, "kyty")
        self.assertIn("runtime: kyty (default (no Keel library found))", run.dry_run_text(p))
        self.assertNotIn("keel", p.env.get("NPS5_KYTY_GPU_LIB", ""))

    def test_runtime_keel_uses_the_keel_library_on_metal_and_shows_it(self):
        p = self.plan(["--runtime", "keel"], NPS5_KEEL_LIB=self.lib)
        self.assertEqual((p.renderer, p.env["NPS5_KYTY_GPU_LIB"]), ("metal", self.lib))
        txt = run.dry_run_text(p)
        self.assertIn("runtime: keel (--runtime), library " + self.lib, txt); self.assertIn("renderer: metal (runtime: --runtime keel)", txt)
        self.assertEqual(run.new_run_json.__name__, "new_run_json")

    def test_keel_changes_nothing_else_in_the_environment(self):
        k, c = self.plan(["--runtime", "keel"], NPS5_KEEL_LIB=self.lib), self.plan(["--renderer", "metal"])
        a, b = dict(k.env), dict(c.env); self.assertEqual(a.pop("NPS5_KYTY_GPU_LIB"), self.lib); b.pop("NPS5_KYTY_GPU_LIB")
        for w in ("KEEL_CP_WAIT_ASK", "KEEL_CP_CARRY_ASK"): self.assertEqual(a.pop(w), "1")      # the profile's Keel-only words (USER OK 12-14)
        # the rest of the title's runtime=keel rows (the CP word set, 12-15): KEEL_* words only, all "1", none on Metal
        for w in [w for w in a if w.startswith("KEEL_") and w not in b]: self.assertEqual(a.pop(w), "1", w)
        self.assertEqual(a, b)

    def test_runtime_from_the_titles_file_and_environment(self):
        put(os.path.join(self.d, "titles", TID + ".env"), "RUNTIME=keel\nKEEL_LIB=%s\n" % self.lib, "a")
        self.assertEqual(self.plan([]).runtime, "keel")
        self.assertEqual(self.plan(["--runtime", "kyty"]).runtime, "kyty")

    def test_refusals(self):
        for argv, env, word in ((["--runtime", "keel"], {}, "NPS5_KEEL_LIB is not set"),
                                (["--runtime", "keel"], {"NPS5_KEEL_LIB": "/nowhere"}, "not there"),
                                (["--runtime", "keel", "--renderer", "vulkan"], {"NPS5_KEEL_LIB": self.lib}, "needs the Metal renderer"),
                                (["--runtime", "keel", "--arm", "x:kyty=/k"], {"NPS5_KEEL_LIB": self.lib}, "both name the GPU library"),
                                (["--runtime", "keil"], {}, "kyty or keel")):
            with self.assertRaises(run.Refuse) as c: self.plan(argv, **env)
            self.assertIn(word, str(c.exception), argv)

    def test_a_keel_run_is_not_blocked_by_the_kyty_metal_stop_marker(self):
        r = rend
        os.makedirs(os.path.join(self.d, "s"), exist_ok=True)
        st = r.state_path(os.path.join(self.d, "s"), TID); os.makedirs(os.path.dirname(st), exist_ok=True)
        put(st, json.dumps(dict(stops=2, kind="hang", version=r.nps5_version())))
        with self.assertRaises(run.Refuse): self.plan(["--renderer", "metal"])                 # the Kyty arm is blocked by two stops ...
        self.assertEqual(self.plan(["--runtime", "keel"], NPS5_KEEL_LIB=self.lib).renderer, "metal")   # ... the Keel arm is not counted


if __name__ == "__main__":
    unittest.main()


class DefaultRuntime(unittest.TestCase):
    """v2.0: a player types `nps5 run <id>` and gets the Keel runtime on the Metal renderer, for every title that ships Metal settings."""
    TITLES = ("PPSA21567", "PPSA07631", "PPSA19461", "PPSA01325", "PPSA28997", "PPSA34056", "PPSA24096")

    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "titles")); os.makedirs(os.path.join(self.d, "kyty", "build-arm64"))
        for n in ("kyty_gpu.dylib", "kyty_gpu_psm.dylib", "keel_gpu.dylib"): put(os.path.join(self.d, "kyty", "build-arm64", n), "x", "w")
        self.keel = os.path.join(self.d, "kyty", "build-arm64", "keel_gpu.dylib")
        put(os.path.join(self.d, "cvars.txt"), "x", "w")
        for t in self.TITLES: put(os.path.join(self.d, "titles", t + ".env"), "APP0=/dump\nBIN=/b/native\nENV=\"NPS5_UECVAR_LIST=%s\"\n" % os.path.join(self.d, "cvars.txt"), "w")
        self.env = dict(NPS5_GAMES_DIR=os.path.join(REPO, "games"), NPS5_SCRATCH=os.path.join(self.d, "s"), NPS5_PUBLIC_DIR=self.d, NPS5_RUN_REASON="unit test",
                        NPS5_SELF_MEM_LIMIT_MB="18944", NPS5_KK_ICD="/kk/icd.json", NPS5_ANYPS5_BUILD="/any/build-arm64", NPS5_KYTY_DIR=os.path.join(self.d, "kyty"),
                        NPS5_BREW_PREFIX="/brew", NPS5_HW="m4pro-24g")

    def plan(self, tid, *argv, **env):
        t, opts = run.parse_args([tid] + list(argv))
        return run.compose(t, opts, dict(self.env, **env))

    def test_no_title_resolves_to_the_kyty_runtime_without_a_flag(self):
        for t in self.TITLES:
            p = self.plan(t)
            self.assertEqual((p.runtime, p.runtime_where, p.renderer, p.env["NPS5_KYTY_GPU_LIB"]), ("keel", "default", "metal", self.keel), t)
            self.assertIn("runtime: keel (default), library " + self.keel, run.dry_run_text(p))

    def test_the_flag_still_asks_for_kyty_and_vulkan_is_refused(self):
        for t in self.TITLES:
            self.assertEqual(self.plan(t, "--runtime", "kyty").runtime, "kyty", t)
            with self.assertRaises(run.Refuse) as e: self.plan(t, "--renderer", "vulkan")
            self.assertIn("not in this build", str(e.exception))

    def test_the_keel_library_is_found_beside_the_kyty_one_or_by_name_and_the_default_needs_it(self):
        os.remove(self.keel)
        self.assertEqual(self.plan("PPSA28997").runtime, "kyty")                # the one place a title can still start on Kyty: a build with no Keel library
        other = os.path.join(self.d, "elsewhere", "keel_gpu.dylib"); os.makedirs(os.path.dirname(other)); put(other, "x", "w")
        p = self.plan("PPSA28997", NPS5_KEEL_LIB=other); self.assertEqual((p.runtime, p.keel_lib), ("keel", other))

    def test_no_default_for_a_title_without_metal_settings_or_an_arm_library(self):
        arm = os.path.join(self.d, "mine", "kyty_gpu_psm.dylib"); os.makedirs(os.path.dirname(arm)); put(arm, "x", "w")
        self.assertEqual(self.plan("PPSA28997", "--arm", "a:kyty=" + arm).runtime, "kyty")

    def test_a_release_bundle_without_the_keel_library_refuses_and_a_checkout_falls_back(self):
        os.remove(self.keel)
        with self.assertRaises(run.Refuse) as e: self.plan("PPSA28997", NPS5_RELEASE="1")
        self.assertIn("keel_gpu.dylib", str(e.exception)); self.assertIn("reinstall", str(e.exception)); self.assertEqual(e.exception.code, 2)
        self.assertEqual(self.plan("PPSA28997", NPS5_RELEASE="0").runtime, "kyty")                      # a dev tree
        self.assertEqual(self.plan("PPSA28997", "--runtime", "kyty", NPS5_RELEASE="1").runtime, "kyty")   # asked for outright
        put(self.keel, "x", "w"); self.assertEqual(self.plan("PPSA28997", NPS5_RELEASE="1").runtime, "keel")

    def test_release_is_told_by_the_app_bundle_path(self):
        self.assertTrue(keelrt.is_release({}, "/Applications/X.app/Contents/Resources/nps5/scripts/nps5lib"))
        self.assertFalse(keelrt.is_release({}, "/opt/p/nps5/scripts/nps5lib"))
        self.assertFalse(keelrt.is_release({}, "/opt/p/My.application/Contents2/x"))
        self.assertTrue(keelrt.is_release({"NPS5_RELEASE": "1"}, "/x")); self.assertFalse(keelrt.is_release({"NPS5_RELEASE": "0"}, "/a.app/Contents/x"))
