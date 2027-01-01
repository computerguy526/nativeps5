#!/usr/bin/env python3
"""Tests of the renderer choice and the fallback to Vulkan (scripts/nps5lib/renderer.py, games/game.py renderer rows, nps5 run
--renderer). Made-up profiles, exit codes, reports and folders only; nothing is started."""
import contextlib, importlib.util, io, json, os, shutil, subprocess, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "scripts", "nps5lib"))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, path))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


R = load("nps5_renderer_t", "scripts/nps5lib/renderer.py")
run = load("nps5_run_t", "scripts/nps5lib/run.py")
game = load("nps5_game_t", "games/game.py")
TID = "PPSA00001"
M4 = dict(chip="Apple M4 Pro", chip_key="m4pro", gen=4, gpufam="g16", pcores=10, ram_gb=24, os="27.2", os_major=27, osbuild="26B131", **{"class": "m4pro-24g"})
M1 = dict(M4, chip="Apple M1", chip_key="m1", gen=1, gpufam="g13", ram_gb=16, **{"class": "m1-16g"})
M6 = dict(M4, chip="Apple M6", chip_key="m6", gen=6, gpufam="unknown", **{"class": "m6-24g"})

BASE = """title_id\t%s
name\tFixture
build\t01.001\teboot=0123456789abcdef
package\t01.001
gpu\tkyty
canonical_lineage\tlin1
env\tA_ALL=1
env\tA_METAL=1\tgpu=kyty,renderer=metal\twhy
env\tA_VULKAN=1\tgpu=kyty,renderer=vulkan
env\tA_ALL=2\trenderer=metal
""" % TID
METAL_ROWS = """metal_renderer\topen\tgen>=3\ta preview
renderer\tmetal\tmac=tested,ram>=24\tfaster there
"""


def profile(root, text=BASE + METAL_ROWS):
    d = os.path.join(root, "games", TID); os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "game.tsv"), "w") as f: f.write(text)
    return game.Profile(d)


def rows(*c):
    return [(n, list(x)) for n, x in enumerate(c, 1)]


# v2.0 (USER 12-15): the titles whose per-title A/B passed the Keel CP gate (tests/test_keelcp_default.py)
KEEL_CP_DEFAULT_TITLES = ("PPSA21567", "PPSA07631", "PPSA34056", "PPSA28997", "PPSA19461", "PPSA01325", "PPSA24096")

# v2.0 (USER 12-15): KEEL_PAD=1 titles (ASTRO by USER playtest; the rest by the box 3 NetPad e2e pad_all_<id>: 200/200 edges, relay line, audio equal to control)
KEEL_PAD_TITLES = ("PPSA21567", "PPSA01325", "PPSA28997", "PPSA07631", "PPSA19461", "PPSA34056")


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)

    def write(self, rel, text):
        p = os.path.join(self.d, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f: f.write(text)
        return p


# ---------------------------------------------------------------- the profile's rows
class ProfileRows(Tmp):
    MACS = rows(("mac", "hw=m4pro,os>=27", TID, "a run"))

    def pick(self, hw, text=BASE + METAL_ROWS, macs=MACS):
        return game.renderer_row(profile(self.d, text), hw, mac_rows=macs)

    def test_no_row_is_vulkan(self):
        self.assertEqual(self.pick(M4, BASE)["renderer"], "vulkan")
        self.assertIsNone(game.metal_renderer(profile(self.d, BASE), M4))

    def test_conditions_gpu_memory_and_tested_mac(self):
        r = self.pick(M4); self.assertEqual((r["renderer"], r["why"], r["tested"]), ("metal", "faster there", True))
        self.assertEqual(self.pick(dict(M4, ram_gb=16))["renderer"], "vulkan")            # memory
        self.assertEqual(self.pick(M1)["renderer"], "vulkan")                             # another chip: not in the list
        self.assertEqual(self.pick(dict(M4, os_major=26))["renderer"], "vulkan")          # another macOS: not in the list
        self.assertEqual(self.pick(M4, macs=[])["renderer"], "vulkan")                    # an empty list
        self.assertEqual(self.pick(None)["renderer"], "vulkan")                           # an unknown Mac

    def test_last_row_that_holds_wins(self):
        t = BASE + METAL_ROWS + "renderer\tvulkan\tosbuild=26B131\tthat macOS build draws it wrong\n"
        self.assertEqual(self.pick(M4, t)["renderer"], "vulkan")
        self.assertEqual(self.pick(dict(M4, osbuild="26B140"), t)["renderer"], "metal")

    def test_tested_macs(self):
        t = lambda hw, *r: game.mac_tested(TID, hw, rows(*r))
        self.assertTrue(t(M4, ("mac", "gpufam=g16", "*", "x")))
        self.assertTrue(t(M4, ("mac", "gpufam=g17", "*", "x"), ("mac", "gpufam=g16", "PPSA00002,PPSA00001", "x")))
        self.assertFalse(t(M4, ("mac", "gpufam=g16", "PPSA00002", "x")))
        self.assertFalse(t(M4, ("mac", "gpufam=g16,ram>=32", "*", "x")))
        self.assertFalse(t(None, ("mac", "gpufam=g16", "*", "x")))
        self.assertFalse(t(M4, ("mac", "-", "*", "x")))                                   # no condition is not "every Mac"
        self.assertFalse(t(M4, ("mac", "scene=x", "*", "x")))

    def test_what_the_mac_needs(self):
        p = profile(self.d)
        self.assertEqual([game.metal_renderer(p, h)["ok"] for h in (M1, M4, M6, None)], [False, True, True, False])
        self.assertEqual(game.metal_renderer(p, M4)["note"], "a preview")

    def test_env_rows_of_one_renderer(self):
        p = profile(self.d)
        env = lambda **k: {a: b for a, b, _ in game.compose_env(p, hw=M4, **k)}
        for e in (env(), env(renderer="vulkan")):                                          # not said: the Vulkan words, as ever
            self.assertEqual((e["A_ALL"], "A_METAL" in e, e["A_VULKAN"]), ("1", False, "1"))
        e = env(renderer="metal"); self.assertEqual((e["A_ALL"], e["A_METAL"], "A_VULKAN" in e), ("2", "1", False))
        with self.assertRaises(game.Err): env(renderer="opengl")

    def test_check(self):
        schema = game.load_schema()
        errs = lambda t: game.check_profile(profile(self.d, t), schema)[0]
        self.assertEqual(errs(BASE + METAL_ROWS), [])
        for bad, word in (("renderer\tmetal\t-\twhy\n", "metal_renderer"), ("renderer\tmetal\nmetal_renderer\topen\n", "reason"), ("renderer\topengl\n", "metal or vulkan"),
                          ("metal_renderer\tsometimes\n", "open or flag"), ("metal_renderer\topen\tscene=x\n", "hardware"),
                          ("metal_renderer\topen\trenderer=metal\n", "hardware"), ("metal_renderer\tflag\nrenderer\tmetal\t-\twhy\n", "contradict"),
                          ("metal_renderer\topen\nrenderer\tmetal\tscene=x\twhy\n", "scene="), ("metal_renderer\topen\nrenderer\tmetal\tgen=4\twhy\n", "bad condition"),
                          ("metal_renderer\topen\nrenderer\tmetal\tmac=mine\twhy\n", "mac="), ("metal_renderer\topen\nmetal_renderer\tflag\n", "once")):
            e = errs(BASE + bad)
            self.assertTrue(any(word in x for x in e), (bad, e))
        self.assertTrue(any("metal_renderer" in x for x in errs(BASE)), "env rows for Metal need the row that allows it")

    def test_tested_mac_rows_are_checked(self):
        ok = ("mac", "gpufam=g16,os>=27", "PPSA00001,PPSA00002", "a walk, 2026-12-11")
        self.assertEqual(game.check_metal_macs(rows(ok)), [])
        for bad in (("mac", "gpufam=g16", "*"), ("mac", "-", "*", "x"), ("mac", "scene=a", "*", "x"), ("mac", "gpufam=g16", "a title", "x"),
                    ("mac", "gpufam=g16", "*", " "), ("env", "gpufam=g16", "*", "x"), ("mac", "gpu family 16", "*", "x")):
            self.assertEqual(len(game.check_metal_macs(rows(bad))), 1, bad)

    def test_shipped_list_and_profiles(self):
        self.assertEqual(game.check_metal_macs(), [])
        schema = game.load_schema()
        for tid, hits in game.find_all({}).items():
            p = game.Profile(*hits[0])
            self.assertEqual([e for e in game.check_profile(p, schema)[0] if "renderer" in e], [], tid)


# ---------------------------------------------------------------- who decides
class Decide(unittest.TestCase):
    OPEN, FLAG = dict(level="open", needs="gen>=3", ok=True, note="a preview"), dict(level="flag", needs="-", ok=True, note="it hung once")
    STOP = dict(version="v", stops=1, kind="gpu-stall", when="2026-12-11 14:20")
    OFF = dict(STOP, stops=2)

    def d(self, support=OPEN, metal=False, tested=True, why="", **k):
        row = dict(renderer="metal" if metal else "vulkan", when="-", why=why or ("faster" if metal else ""), tested=tested)
        return R.decide(TID, k.pop("gpu", "kyty"), support, row, **k)

    def is_(self, c, renderer, source):
        self.assertEqual((c.renderer, c.source), (renderer, source), c); return c

    def test_profile(self):
        self.is_(self.d(), "vulkan", "profile")
        c = self.is_(self.d(metal=True), "metal", "profile"); self.assertEqual((c.reason, c.lines), ("faster", []))
        self.assertIn("not tested", self.d(tested=False).reason)
        self.assertEqual(self.d(why="slower here").reason, "slower here")

    def test_order_flag_fallback_config_profile(self):
        cfg_m = ("metal", "NPS5_RENDERER")
        self.is_(self.d(config=cfg_m), "metal", "config")                                   # config over a profile that does not choose Metal
        self.is_(self.d(metal=True, config=cfg_m, state=self.STOP), "metal", "retry")       # fallback over config: a retry of Metal
        self.is_(self.d(config=cfg_m, state=self.STOP, flag="metal"), "metal", "flag")      # flag over fallback

    def test_fallback_says_so_in_one_line(self):
        c = self.d(metal=True, state=self.STOP)
        self.assertEqual(len(c.lines), 1)
        self.assertNotIn("Vulkan", c.lines[0]); self.assertIn("the GPU stopped answering", c.lines[0]); self.assertIn("starting it again", c.lines[0])
        self.assertNotIn("\n", c.lines[0])
        with self.assertRaises(R.Bad) as e: self.d(metal=True, state=self.OFF)           # a second stop in a row: a clear error, not a Vulkan start
        self.assertIn("--reset-renderer %s" % TID, str(e.exception)); self.assertIn("stopped 2 times", str(e.exception))

    def test_two_stops_need_a_reset(self):
        with self.assertRaises(R.Bad) as e: self.d(metal=True, state=self.OFF)
        self.assertIn("--reset-renderer", str(e.exception))
        with self.assertRaises(R.Bad) as e: self.d(flag="metal", state=self.OFF)
        self.assertIn("--reset-renderer", str(e.exception))

    def test_vulkan_is_not_in_this_build(self):
        for k in (dict(flag="vulkan"), dict(config=("vulkan", "RENDERER")), dict(flag="vulkan", state=self.OFF), dict(flag="vulkan", metal=True)):
            with self.assertRaises(R.Bad) as e: self.d(**k)
            self.assertIn("not in this build", str(e.exception)); self.assertEqual(e.exception.code, 2)
        self.assertIn("--renderer vulkan", self.bad(flag="vulkan"))
        self.assertIn("RENDERER=vulkan", self.bad(config=("vulkan", "RENDERER")))

    def bad(self, **k):
        try: self.d(**k)
        except R.Bad as e: return str(e)

    def test_flag_that_cannot_be_done_is_refused(self):
        for k in (dict(support=None), dict(support=dict(self.OPEN, ok=False)), dict(lib_problem="no library"), dict(gpu="anyps5")):
            with self.assertRaises(R.Bad): self.d(flag="metal", **k)
        with self.assertRaises(R.Bad): self.d(flag="opengl")

    def test_config_or_profile_that_cannot_be_done_is_a_clear_error(self):
        for k in (dict(support=None), dict(support=dict(self.OPEN, ok=False)), dict(lib_problem="no library")):
            with self.assertRaises(R.Bad) as e: self.d(config=("metal", "RENDERER"), **k)
            self.assertIn("no Vulkan renderer in this build", str(e.exception))
        for k in (dict(lib_problem="no library"), dict(support=dict(self.OPEN, ok=False))):
            with self.assertRaises(R.Bad) as e: self.d(metal=True, **k)
            self.assertIn("no Vulkan renderer in this build", str(e.exception))

    def test_flag_only_titles(self):
        with self.assertRaises(R.Bad): self.d(support=self.FLAG, config=("metal", "RENDERER"))
        c = self.is_(self.d(support=self.FLAG, flag="metal"), "metal", "flag"); self.assertTrue(any("it hung once" in l for l in c.lines))

    def test_own_choice_on_an_untested_mac_is_warned(self):
        self.assertTrue(any("not tested" in l for l in self.d(flag="metal", tested=False).lines))
        self.assertFalse(any("not tested" in l for l in self.d(flag="metal").lines))

    def test_other_back_end(self):
        self.is_(self.d(gpu="anyps5", metal=True), "vulkan", "back end")

    def test_config_of(self):
        self.assertIsNone(R.config_of({}, {}))
        self.assertEqual(R.config_of({}, {"NPS5_RENDERER": "Metal"}), ("metal", "NPS5_RENDERER"))
        self.assertEqual(R.config_of({"RENDERER": "vulkan"}, {"NPS5_RENDERER": "metal"}), ("vulkan", "RENDERER"))
        self.assertEqual(R.config_of({"RENDERER": "auto"}, {"NPS5_RENDERER": "metal"}), ("metal", "NPS5_RENDERER"))
        with self.assertRaises(R.Bad): R.config_of({"RENDERER": "opengl"}, {})


class Library(Tmp):
    def test_where_it_is_looked_for(self):
        v = self.write("kyty/build-arm64/kyty_gpu.dylib", "v")
        path, problem = R.metal_lib(v, {}, {}); self.assertTrue(problem)
        m = self.write("kyty/build-arm64/kyty_gpu_psm.dylib", "m")
        self.assertEqual(R.metal_lib(v, {}, {}), (m, ""))                                   # beside the Vulkan one
        self.assertEqual(R.metal_lib("/elsewhere/kyty_gpu.dylib", {"NPS5_KYTY_DIR": os.path.join(self.d, "kyty")}, {}), (m, ""))
        n = self.write("other/my.dylib", "n")
        self.assertEqual(R.metal_lib(v, {"NPS5_KYTY_METAL_LIB": n}, {}), (n, ""))
        self.assertEqual(R.metal_lib(v, {"NPS5_KYTY_METAL_LIB": n}, {"KYTY_METAL_LIB": os.path.dirname(m)}), (m, ""))
        self.assertTrue(R.metal_lib(v, {"NPS5_KYTY_METAL_LIB": n + "x"}, {})[1])            # a named one that is not there is not replaced


# ---------------------------------------------------------------- how a Metal run ended
class Ends(Tmp):
    V = "v2.0.0+abc"

    def setUp(self):
        Tmp.setUp(self)
        self.clock, self.events = [1000.0], []           # events: times at which macOS writes a GPU report
        self.run_dir = os.path.join(self.d, "run"); os.makedirs(self.run_dir)

    def reports(self, since, panics=False, until=None):
        return ["gpuEvent-x-%d.ips" % t for t in self.events if t <= self.clock[0] and t >= since and (until is None or t <= until)]

    def sleep(self, s): self.clock[0] += s

    def session(self, version=V):
        return R.Session(TID, self.d, version, self.run_dir, "t", self.reports, lambda: self.clock[0], self.sleep, lambda pid: "proc")

    def end(self, rc, verdict="CRASH", seconds=60, version=V, interrupted=False, reason=None, event_after=None):
        s = self.session(version).settle(None).begin(); self.clock[0] += seconds
        if reason: self.write("run/" + R.REASON_NAME, reason % dict(now=int(self.clock[0])))
        if event_after is not None: self.events.append(self.clock[0] + event_after)
        out = s.end(rc, verdict, interrupted)
        self.assertFalse(os.path.exists(R.running_path(self.d, TID)))
        return out

    def stops(self, version=V):
        s = R.load_state(self.d, TID, version)[0]; return s and (s["stops"], s["kind"])

    def test_guard_exit_codes(self):
        out = self.end(88, "FAIL_RC88")
        self.assertEqual(self.stops(), (1, "gpu-stall")); self.assertEqual(len(out), 1); self.assertNotIn("Vulkan", out[0]); self.assertIn("tries Metal again", out[0])
        out = self.end(89, "FAIL_RC89")
        self.assertEqual(self.stops(), (2, "gpu-error")); self.assertIn("--reset-renderer", out[0])

    def test_memory_exit_never_switches(self):
        out = self.end(86, "FAIL_RC86"); self.assertIsNone(self.stops()); self.assertIn("memory", out[0])
        self.end(86, reason="v1 memory-limit 86 4711 %(now)d footprint 18453 MiB > 18432 MiB\n"); self.assertIsNone(self.stops())
        self.end(86, reason="v1 gpu-memory 86 4711 %(now)d the GPU is out of memory\n"); self.assertIsNone(self.stops())
        self.end(86, event_after=0); self.assertIsNone(self.stops())                        # not even with a GPU report
        self.end(86, reason="v1 gpu-error 86 4711 %(now)d an old library\n"); self.assertIsNone(self.stops())
        self.end(137, reason="v1 memory-limit 86 4711 %(now)d x\n", event_after=0); self.assertIsNone(self.stops())

    def test_reason_file_wins_over_the_code(self):
        self.end(143, reason="v1 gpu-stall 88 4711 %(now)d no buffer came back for 3000 ms\n"); self.assertEqual(self.stops(), (1, "gpu-stall"))

    def test_reason_file(self):
        p = os.path.join(self.d, "r")
        get = lambda text, since=100: (self.write("r", text), R.read_reason(p, since))[1]
        self.assertEqual(get("v1 gpu-error 89 12 100 two words\n"), dict(kind="gpu-error", code=89, words="two words"))
        self.assertEqual(get("v1 memory-limit 86 12 2000\n")["kind"], "memory")
        self.assertIsNone(get("v1 gpu-error 89 12 99 from an earlier run\n"))
        for torn in ("", "v1", "v1 gpu-error 89 12", "v2 gpu-error 89 12 100 x", "v1 tired 89 12 100 x", "v1 gpu-error x 12 100 x", "v1 gpu-error 89 12 now x"):
            self.assertIsNone(get(torn), torn)
        self.assertIsNone(R.read_reason(p + "x"))

    def test_old_reason_file_is_removed_before_the_start(self):
        self.write("run/" + R.REASON_NAME, "v1 gpu-stall 88 1 999999999999 x\n")
        self.session().begin(); self.assertFalse(os.path.exists(os.path.join(self.run_dir, R.REASON_NAME)))

    def test_abnormal_exit_with_a_gpu_report(self):
        self.end(139, event_after=0); self.assertEqual(self.stops(), (1, "gpu-event"))
        R.reset(self.d, TID)
        self.end(139, event_after=R.REPORT_WAIT_S - 1); self.assertEqual(self.stops(), (1, "gpu-event"))   # macOS writes it a little later
        R.reset(self.d, TID)
        self.end(None, "INTERRUPTED", interrupted=True, event_after=0); self.assertEqual(self.stops(), (1, "gpu-event"))   # the session was closed under it

    def test_what_is_no_stop(self):
        self.end(139); self.assertIsNone(self.stops())                                      # a crash without a GPU report
        self.events.append(1.0); self.end(139); self.assertIsNone(self.stops())             # a report from before the start
        self.end(0, "DONE_FIXED", event_after=0); self.assertIsNone(self.stops())           # a run that ended well
        self.end(124, "DONE_FIXED", event_after=0); self.assertIsNone(self.stops())
        self.end(143, "DONE_UNTIL", event_after=0); self.assertIsNone(self.stops())         # the watcher ended it on its target
        self.events = []; t = self.clock[0]; self.end(None, "INTERRUPTED", interrupted=True); self.assertIsNone(self.stops())
        self.assertEqual(self.clock[0], t + 60)                                             # nobody waits after Ctrl+C

    def test_watcher_stop_with_a_gpu_report_is_a_stop(self):
        self.end(143, "EARLY_STALL", event_after=0); self.assertEqual(self.stops(), (1, "gpu-event"))

    def test_marker_is_for_one_version(self):
        self.end(88); self.assertEqual(self.stops(), (1, "gpu-stall")); self.assertIsNone(self.stops("v2.0.1+abc"))
        self.end(88, version="v2.0.1+abc"); self.assertEqual(self.stops("v2.0.1+abc"), (1, "gpu-stall"))     # an update starts the count again

    def test_a_good_session_ends_the_row(self):
        self.end(88); self.end(0, "DONE_FIXED", seconds=R.GOOD_SESSION_S - 1); self.assertEqual(self.stops(), (1, "gpu-stall"))
        self.end(139, seconds=R.GOOD_SESSION_S); self.assertEqual(self.stops(), (1, "gpu-stall"))             # a crash is no good session
        self.end(0, "DONE_FIXED", seconds=R.GOOD_SESSION_S); self.assertIsNone(self.stops())
        self.end(88); self.end(88); self.end(0, "DONE_FIXED", seconds=R.GOOD_SESSION_S); self.assertEqual(self.stops(), (2, "gpu-stall"))

    def test_reset(self):
        self.end(88); self.write(R.STATE_DIR + "/PPSA00002.json", "{}")
        self.assertEqual(R.reset(self.d, TID), [TID]); self.assertIsNone(self.stops()); self.assertEqual(R.reset(self.d, TID), [])
        self.assertEqual(R.reset(self.d), ["PPSA00002"]); self.assertEqual(R.reset(os.path.join(self.d, "none")), [])

    def test_torn_marker_is_no_marker(self):
        for text in ("", "{", "[]", '{"version": "%s"}' % self.V, '{"version": "%s", "stops": "x"}' % self.V, '{"version": "%s", "stops": 0}' % self.V):
            self.write("%s/%s.json" % (R.STATE_DIR, TID), text); self.assertIsNone(self.stops(), text)

    # ---- the Mac restarted, or the session was closed, under a run: end() never ran
    def leftover(self, proc="gone"):
        return R.load_state(self.d, TID, self.V, proc=lambda pid: proc, reports=self.reports)

    def test_run_that_never_came_to_its_end(self):
        self.session().begin(); start = self.clock[0]; self.clock[0] += 5000
        self.assertEqual(self.leftover(), (None, None))                                     # no GPU report: nothing to blame
        self.events.append(start + 300)
        state, new = self.leftover(); self.assertEqual((state["stops"], state["kind"], new), (1, "gpu-event", state))
        self.assertEqual(self.leftover(proc="proc"), (None, None))                          # it is still running
        self.assertIsNone(R._read(R.state_path(self.d, TID)))                               # reading writes nothing
        self.session().settle(new)
        self.assertEqual(self.leftover(), (dict(state), None))

    def test_a_much_later_report_is_about_something_else(self):
        self.session().begin(); self.events.append(self.clock[0] + R.LEFTOVER_S + 1); self.clock[0] += 2 * R.LEFTOVER_S
        self.assertEqual(self.leftover(), (None, None))
        self.session().settle(None); self.assertFalse(os.path.exists(R.running_path(self.d, TID)))

    def test_leftover_counts_on_top_of_a_marker(self):
        self.end(88); self.session().begin(); self.events.append(self.clock[0] + 1); self.clock[0] += 100
        self.assertEqual(self.leftover()[0]["stops"], 2)

    def test_end_never_raises(self):
        s = self.session().begin(); shutil.rmtree(self.d); open(self.d, "w").close(); self.addCleanup(os.remove, self.d)
        out = s.end(88); self.assertEqual(len(out), 1); self.assertIn("not written", out[0])


class Reports(Tmp):
    def test_names_and_times(self):
        for n, t in (("gpuEvent-native-2026-12-11.ips", 100), ("gpuEvent-old.ips", 10), ("panic-full-x.panic", 100), ("Safari-x.ips", 100)):
            os.utime(self.write("rep/" + n, ""), (t, t))
        d = [os.path.join(self.d, "rep"), os.path.join(self.d, "missing")]
        self.assertEqual(R.gpu_reports(50, d), ["gpuEvent-native-2026-12-11.ips"])
        self.assertEqual(R.gpu_reports(50, d, panics=True), ["gpuEvent-native-2026-12-11.ips", "panic-full-x.panic"])
        self.assertEqual(R.gpu_reports(5, d, until=50), ["gpuEvent-old.ips"])


class Version(Tmp):
    def test_what_makes_it(self):
        self.assertEqual(R.nps5_version(self.d), "unknown+unknown")
        self.write("CHANGELOG.md", "# Changelog\n\n## v2.0.1 (unreleased)\n\n## v2.0.0\n")
        self.write("components.lock", "# name | x\nps5recomp | a | 1111111111111111\nkyty | b | v2 | 2222222222222222\n")
        self.assertEqual(R.nps5_version(self.d), "v2.0.1+2222222222")

    def test_shipped(self):
        self.assertRegex(R.nps5_version(), r"^v\d[\w.]*\+[0-9a-f]{10}$")


# ---------------------------------------------------------------- nps5 run
class Run(Tmp):
    TEXT = BASE + "metal_renderer\topen\t-\ta preview\ncache\tkind=kyplst\n"

    def setUp(self):
        Tmp.setUp(self)
        self.text(self.TEXT)
        self.write("k/build-arm64/kyty_gpu.dylib", "v")
        self.metal = self.write("k/build-arm64/kyty_gpu_psm.dylib", "m")
        self.app0 = os.path.join(self.d, "app0"); os.makedirs(self.app0)
        self.bin = self.write("native", "bin")
        self.titles("")
        self.env = dict(NPS5_GAMES_DIR=os.path.join(self.d, "games"), NPS5_SCRATCH=os.path.join(self.d, "s"), NPS5_PUBLIC_DIR=self.d, NPS5_SELF_MEM_LIMIT_MB="12629",
                        NPS5_KK_ICD="/kk/icd.json", NPS5_ANYPS5_BUILD="/any/build-arm64", NPS5_KYTY_DIR=os.path.join(self.d, "k"), NPS5_BREW_PREFIX="/brew",
                        NPS5_HW="chip=m4pro ram=24 os=27.2", NPS5_HW_CACHE_KEY="g16-X", NPS5_STACK_KYTY="k", NPS5_STACK_KK="k", NPS5_STACK_RECOMP="r",
                        NPS5_WATCH="0", NPS5_ALLOW_MISSING_HOST_LIBS="1", NPS5_HEALTH="0")

    def text(self, t): profile(self.d, t)
    def titles(self, more): self.write("titles/%s.env" % TID, "APP0=%s\nBIN=%s\n%s" % (self.app0, self.bin, more))

    def plan(self, *argv, **env):
        tid, opts = run.parse_args([TID, "--tag", "t1"] + list(argv))
        return run.compose(tid, opts, dict(self.env, **env))

    def refused(self, *argv, **env):
        with self.assertRaises(run.Refuse) as c: self.plan(*argv, **env)
        return str(c.exception), c.exception.code

    def test_vulkan_is_as_it_was(self):
        p = self.plan(NPS5_RUN_SHADER_CACHE="0")
        self.assertEqual(p.renderer, "vulkan"); self.assertEqual(p.env["NPS5_KYTY_GPU_LIB"], os.path.join(self.d, "k/build-arm64/kyty_gpu.dylib"))
        self.assertEqual([k for k in p.env if "PSM" in k or k in ("NPS5_RENDERER", "NPS5_EXIT_REASON", "KYTY_FRAME_TIMES_LOG")], [])
        self.text(BASE.replace("env\tA_METAL=1\tgpu=kyty,renderer=metal\twhy\n", "").replace("env\tA_ALL=2\trenderer=metal\n", ""))      # a profile that never heard of it
        q = self.plan(NPS5_RUN_SHADER_CACHE="0"); self.assertEqual(p.env, q.env)

    def test_flag_takes_the_library_the_words_and_the_cache(self):
        p = self.plan("--renderer", "metal")
        e = p.env
        self.assertEqual((p.renderer, p.renderer_source, e["NPS5_KYTY_GPU_LIB"], e["NPS5_GPU"], e["NPS5_RENDERER"]), ("metal", "flag", self.metal, "kyty", "metal"))
        self.assertEqual((e["A_METAL"], e["A_ALL"], "A_VULKAN" in e), ("1", "2", False))
        own = os.path.join(self.d, "s", "cache", TID, "metal")
        self.assertEqual((e["NPS5_PSM_CACHE_DIR"], e["NPS5_PSM_GUARD_DIR"]), (own, own + "/guard")); self.assertTrue(os.path.isdir(own + "/guard"))
        self.assertEqual((e["NPS5_PSM_GUARD_ON"], e["NPS5_EXIT_REASON"]), ("1", os.path.join(p.run_dir, "exit-reason.txt")))
        self.assertEqual([k for k in e if k.startswith("KK_") or k in ("KYTY_PROGRAM_CACHE_PATH", "KYTY_PIPELINE_JOURNAL_PATH")], [])     # Vulkan's caches are not its own
        self.assertTrue(any("preview" in l for l in p.renderer_lines))

    def test_dry_run_shows_the_choice_and_why_and_writes_nothing(self):
        for argv, want in (((), "renderer: vulkan (profile: "), (("--renderer", "metal"), "renderer: metal (flag: --renderer metal)")):
            p = self.plan("--dry-run", *argv); self.assertIn(want, run.dry_run_text(p))
        self.assertFalse(os.path.exists(os.path.join(self.d, "s", "cache")))

    def test_config_and_profile(self):
        self.assertEqual(self.plan(NPS5_RENDERER="metal").renderer, "metal")
        self.titles("RENDERER=vulkan\n"); self.assertIn("not in this build", self.refused(NPS5_RENDERER="metal")[0])
        self.titles("RENDERER=opengl\n"); self.assertEqual(self.refused()[1], 2)
        self.titles(""); self.text(self.TEXT + "renderer\tmetal\tgpufam=g16,ram>=24\tmeasured\n")
        p = self.plan(); self.assertEqual((p.renderer, p.renderer_source, p.renderer_reason), ("metal", "profile", "measured"))
        self.assertEqual(self.plan(NPS5_HW="chip=m4pro ram=16 os=27.2").renderer, "vulkan")
        self.assertEqual(self.plan(NPS5_HW="none").renderer, "vulkan")

    def test_word_in_the_wrong_place_is_refused(self):
        for argv, t in ((("--env", "NPS5_RENDERER=metal"), ""), (("--arm", "a:NPS5_RENDERER=metal"), ""), ((), 'ENV="NPS5_RENDERER=metal"\n')):
            self.titles(t); msg, code = self.refused(*argv); self.assertEqual(code, 2); self.assertIn("--renderer", msg)

    def test_guard_cannot_be_turned_off(self):
        for w in ("NPS5_PSM_GUARD_ON=0", "NPS5_PSM_GUARD=0"):
            self.assertEqual(self.refused("--renderer", "metal", "--env", w)[1], 78)
            self.assertEqual(self.plan("--env", w).renderer, "vulkan")                      # no business of a Vulkan run
        self.plan("--renderer", "metal", "--env", "NPS5_PSM_GUARD=1")

    # the size of the scene: the profile holds it at 720p with two words, the runtime looks at the one per level first
    SIZE = "env\tNPS5_RENDER=720\tgpu=kyty,renderer=metal\twhy\nenv\tNPS5_RENDER_LEVELS=*=720\tgpu=kyty,renderer=metal\twhy\n"

    def size(self, *argv):
        e = self.plan("--renderer", "metal", *argv).env
        return e.get("NPS5_RENDER"), e.get("NPS5_RENDER_LEVELS")

    def test_render_choice_sets_both_words(self):
        self.text(self.TEXT + self.SIZE)
        self.assertEqual(self.size(), ("720", "*=720"))
        for v in ("540", "auto", "720", "p540", "Low"):
            self.assertEqual(self.size("--env", "NPS5_RENDER=" + v), (v, "*=" + v.lower()))
        self.assertEqual(self.size("--arm", "a:NPS5_RENDER=540"), ("540", "*=540"))
        self.titles('ENV="NPS5_RENDER=540"\n'); self.assertEqual(self.size(), ("540", "*=540"))
        self.assertEqual(self.size("--env", "NPS5_RENDER=auto"), ("auto", "*=auto"))                            # the last one counts

    def test_render_choice_leaves_the_rest_alone(self):
        self.text(self.TEXT + self.SIZE)
        for v in ("1080", "", "540,x=720", "*=540"):                                                            # nothing the runtime knows: the profile's size stays
            self.assertEqual(self.size("--env", "NPS5_RENDER=" + v), (v, "*=720"))
        self.assertEqual(self.size("--env", "NPS5_RENDER_LEVELS=a_level=540"), ("720", "a_level=540"))          # the levels as they were asked for
        for argv in (("NPS5_RENDER=540", "NPS5_RENDER_LEVELS=*=auto"), ("NPS5_RENDER_LEVELS=*=auto", "NPS5_RENDER=540")):
            self.assertEqual(self.size("--env", argv[0], "--env", argv[1]), ("540", "*=auto"))
        e = self.plan("--env", "NPS5_RENDER=540").env; self.assertEqual((e["NPS5_RENDER"], "NPS5_RENDER_LEVELS" in e), ("540", False))     # Vulkan: as ever
        self.text(self.TEXT + self.SIZE.splitlines(True)[0]); self.assertEqual(self.size("--env", "NPS5_RENDER=540"), ("540", None))         # a profile that holds no level

    def test_scaler_also_only_while_the_size_may_switch(self):
        also = "env\tNPS5_PSM_SCALER_ALSO=1280x720,960x540\tgpu=kyty,renderer=metal\twhy\n"
        self.text(self.TEXT + self.SIZE + also)
        w = lambda *argv: self.plan("--renderer", "metal", *argv).env.get("NPS5_PSM_SCALER_ALSO")
        self.assertEqual(w(), "")                                                                               # 720p held: no second scaler
        self.assertEqual(w("--env", "NPS5_RENDER=540"), "")
        self.assertEqual(w("--env", "NPS5_RENDER=auto"), "1280x720,960x540")                                     # the size may switch
        self.assertEqual(w("--env", "NPS5_RENDER_LEVELS=sky=auto,*=720"), "1280x720,960x540")                    # one level may switch
        self.assertEqual(w("--env", "NPS5_PSM_SCALER_ALSO=960x540,1280x720"), "960x540,1280x720")               # asked for: as asked
        self.assertIsNone(self.plan("--env", "NPS5_RENDER=auto").env.get("NPS5_PSM_SCALER_ALSO"))               # Vulkan: no such row

    # the window's title: NativePS5 <version> - <name> (the text itself is tested in Kyty, tests/WindowTitleTests.cpp)
    def test_words_of_the_windows_title(self):
        for argv in ((), ("--renderer", "metal")):
            e = self.plan(*argv).env
            self.assertEqual((e["NPS5_VERSION"], e["NPS5_WINDOW_TITLE_NAME"]), (R.release_version(), game.Profile(os.path.join(self.d, "games", TID)).one("name")))
            self.assertNotIn("NPS5_SHOW_FPS", e)                                            # no frame rate unless it is asked for
        self.assertEqual(self.plan("--env", "NPS5_WINDOW_TITLE_NAME=Mine").env["NPS5_WINDOW_TITLE_NAME"], "Mine")
        self.titles('ENV="NPS5_SHOW_FPS=1"\n'); self.assertEqual(self.plan().env["NPS5_SHOW_FPS"], "1")
        self.text("".join(l for l in self.TEXT.splitlines(True) if not l.startswith("name\t")))                     # no name: the version alone
        e = self.plan().env; self.assertNotIn("NPS5_WINDOW_TITLE_NAME", e); self.assertEqual(e["NPS5_VERSION"], R.release_version())
        keep = R.release_version; self.addCleanup(setattr, R, "release_version", keep)
        mod = run._renderer(); run_renderer = run._renderer; self.addCleanup(setattr, run, "_renderer", run_renderer)
        mod.release_version = lambda repo=None: ""; run._renderer = lambda: mod                                 # no version: nothing made up
        self.assertNotIn("NPS5_VERSION", self.plan().env)

    def test_statistics_are_off_for_players_and_on_when_asked_for(self):
        self.text(self.TEXT + "env\tA_STAT=1\tgpu=kyty\nenv\tA_STAT=0\tgpu=kyty,renderer=metal\twhy\n")
        stat = lambda *argv: self.plan(*argv).env["A_STAT"]
        self.assertEqual((stat(), stat("--renderer", "metal"), stat("--renderer", "metal", "--class", "perf")), ("1", "0", "0"))
        self.assertEqual((stat("--renderer", "metal", "--env", "A_STAT=1"), stat("--renderer", "metal", "--arm", "a:A_STAT=1")), ("1", "1"))

    def test_missing_library(self):
        os.remove(self.metal)
        self.assertIn("library", self.refused("--renderer", "metal")[0])
        m, code = self.refused(NPS5_RENDERER="metal"); self.assertEqual(code, 2); self.assertIn("no Vulkan renderer in this build", m)      # no Vulkan to start instead

    def test_arm_library_is_the_runs_library(self):
        lib = self.write("mine/kyty_gpu.dylib", "x")
        self.assertEqual(self.plan("--renderer", "metal", "--arm", "a:kyty=" + lib).env["NPS5_KYTY_GPU_LIB"], lib)
        self.text(self.TEXT + "renderer\tmetal\t-\tmeasured\n")                              # a library somebody brings is not for the profile's renderer
        m, code = self.refused("--arm", "a:kyty=" + lib); self.assertEqual(code, 2); self.assertIn("not in this build", m)         # a Vulkan-named library: no Vulkan renderer to run it
        own = self.write("mine/kyty_gpu_psm.dylib", "x"); self.text(self.TEXT)
        p = self.plan("--arm", "a:kyty=" + own); self.assertEqual((p.env["NPS5_KYTY_GPU_LIB"], p.renderer, p.renderer_source), (own, "metal", "arm"))
        self.assertEqual(self.refused("--renderer", "metal", "--arm", "a:kyty=" + lib + "x.dylib")[1], 2)

    def test_list_and_frame_log(self):
        lst = os.path.join(self.d, "games", TID, "pipelines.kyplst")
        self.assertEqual(self.plan("--renderer", "metal").env["KYTY_PIPELINE_LIST"], "0")   # no list yet: the cache fills in play
        with open(lst, "w") as f: f.write("x")
        e = self.plan("--renderer", "metal").env
        self.assertEqual((e["KYTY_PIPELINE_LIST"], e["KYTY_PIPELINE_LIST_EXE"]), (lst, os.path.join(self.app0, "eboot.bin")))
        self.assertNotIn("KYTY_FRAME_TIMES_LOG", e)
        p = self.plan("--renderer", "metal", "--until", "first-present+5"); self.assertEqual(p.env["KYTY_FRAME_TIMES_LOG"], os.path.join(p.run_dir, "run.frames.log"))
        self.assertNotIn("KYTY_FRAME_TIMES_LOG", self.plan("--until", "first-present+5", NPS5_RUN_SHADER_CACHE="0").env)

    def test_the_metal_renderers_own_list(self):
        games = os.path.join(self.d, "games", TID)
        one = lambda: self.plan("--renderer", "metal").env["KYTY_PIPELINE_LIST"]
        for n in ("pipelines.kyplst", "pipelines.metal.kyplst"):
            with open(os.path.join(games, n), "w") as f: f.write(n)
        self.assertEqual(one(), os.path.join(games, "pipelines.metal.kyplst"))
        os.remove(os.path.join(games, "pipelines.metal.kyplst")); self.assertEqual(one(), os.path.join(games, "pipelines.kyplst"))         # none of its own: the shared one
        with open(os.path.join(games, "pipelines.metal.kyplst"), "w") as f: f.write("x")
        os.remove(os.path.join(games, "pipelines.kyplst")); self.assertEqual(self.plan("--renderer", "metal").env["KYTY_PIPELINE_LIST"], os.path.join(games, "pipelines.metal.kyplst"))

    def test_ue5_store_is_the_metal_folders_own(self):
        self.text(self.TEXT.replace("cache\tkind=kyplst", "ue5\tdecoder=0x10 fp=0123456789abcdef abi=oodlelz14\ncache\tkind=kyplst dir=player code=ue5 app_ver=01.001"))
        with open(os.path.join(self.d, "games", TID, "pipelines.kyplst"), "w") as f: f.write("x")
        e = self.plan("--renderer", "metal").env
        self.assertEqual((e["KYTY_PIPELINE_LIST_CODE_STORE"], e["KYTY_UE5_DECODER"]), (os.path.join(self.d, "s", "cache", TID, "metal", TID + ".codestore"), "0x10"))

    # ---- execute() with a made-up child
    def go(self, rc, *argv, code_only=True):
        class Proc:
            returncode = rc
            def __init__(s): s.alive = True
            def poll(s): return None if s.alive else rc
            def wait(s, timeout=None):
                s.alive = False
                if rc == "interrupt": raise KeyboardInterrupt()
                return rc
            def terminate(s): s.alive = False
            kill = terminate
        class Queue:
            def __init__(s, *a): pass
            def acquire(s): return True
            def release(s): pass
        saved = (run.preflight, run.verify_binary, run.components, run.shutil.which, run._renderer)
        run.preflight = lambda plan: ([], [])
        run.verify_binary = lambda *a, **k: dict(build="01.001", build_id="0123456789abcdef", sidecar=None, patches_applied=[], notes=[])
        run.components = lambda plan: dict(public=None, ps5recomp="r", anyps5="a", kk="k", kyty="y")
        run.shutil.which = lambda n: "/usr/bin/true"
        r = saved[4]()
        r.gpu_reports.__defaults__ = ([os.path.join(self.d, "reports")], False, None); r.REPORT_WAIT_S = 0
        run._renderer = lambda: r
        self.err = io.StringIO()
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(self.err):
                plan = self.plan(*argv, NPS5_RUN_SHADER_CACHE="0")
                self.seen = plan
                try:
                    return run.execute(plan, {}, plan.environ, queue_factory=Queue, popen=lambda *a, **k: Proc(), hasher=lambda p: "abcd")
                except KeyboardInterrupt:
                    return 130
        finally:
            run.preflight, run.verify_binary, run.components, run.shutil.which, run._renderer = saved

    def rj(self): return json.load(open(os.path.join(self.seen.run_dir, "run.json")))

    def test_stop_then_vulkan_then_off_then_reset(self):
        self.text(self.TEXT + "renderer\tmetal\t-\tmeasured\n")
        self.assertEqual(self.go(88), 88); self.assertEqual(self.seen.renderer, "metal")
        self.assertEqual(self.rj()["renderer"], dict(name="metal", source="profile", reason="measured")); self.assertIn("tries Metal again", self.err.getvalue())
        self.go(124); self.assertEqual((self.seen.renderer, self.seen.renderer_source), ("metal", "retry"))      # one stop: Metal is retried, with a line
        self.assertEqual(self.err.getvalue().count("starting it again"), 1)
        self.go(124); self.assertEqual(self.seen.renderer, "metal")                         # a run that was stopped by somebody changes nothing
        self.go(89); self.assertIn("off now", self.err.getvalue())
        self.assertNotIn("uses the Vulkan", self.err.getvalue())
        self.assertIn("--reset-renderer", self.refused()[0])
        self.assertIn("--reset-renderer", self.refused("--renderer", "metal")[0])
        out = io.StringIO(); self.assertEqual(R.cmd_reset(["--reset-renderer", TID], self.env, out), 0); self.assertIn(TID, out.getvalue())
        self.assertEqual(self.plan().renderer, "metal")

    def test_memory_exit_changes_nothing(self):
        self.text(self.TEXT + "renderer\tmetal\t-\tmeasured\n")
        self.go(86); self.assertIn("memory", self.err.getvalue()); self.assertEqual(self.plan().renderer, "metal")

    def test_a_vulkan_run_never_writes_a_marker(self):
        for rc in (88, 89, -11): self.go(rc)
        self.assertFalse(os.path.exists(os.path.join(self.d, "s", R.STATE_DIR)))

    def test_interrupted_run(self):
        self.assertEqual(self.go("interrupt", "--renderer", "metal"), 130); self.assertEqual(self.rj()["verdict"], "INTERRUPTED")
        self.assertEqual(os.listdir(os.path.join(self.d, "s", R.STATE_DIR)), [])

    def test_update_clears_the_marker(self):
        self.go(88, "--renderer", "metal")
        p = os.path.join(self.d, "s", R.STATE_DIR, TID + ".json"); d = json.load(open(p)); self.assertEqual(d["version"], R.nps5_version())
        self.text(self.TEXT + "renderer\tmetal\t-\tmeasured\n")
        self.assertEqual(self.plan().renderer_source, "retry")
        d["version"] = "v0.0.1+0000000000"; self.write("s/%s/%s.json" % (R.STATE_DIR, TID), json.dumps(d))
        self.assertEqual(self.plan().renderer_source, "profile")

    # ---- nps5 doctor
    def nps5(self, *argv):
        r = subprocess.run([sys.executable, "-I", os.path.join(REPO, "scripts", "nps5")] + list(argv), capture_output=True, text=True,
                           env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", NPS5_GO_NPS5="/usr/bin/true", **self.env))
        return r.returncode, r.stdout, r.stderr

    def section(self):
        out = io.StringIO(); R.doctor(self.env, out); t = out.getvalue().split("\n")
        i = next(n for n, l in enumerate(t) if l.startswith("  " + TID))
        return t[0], [l[25:] for l in t[i:i + 5]]

    def test_doctor_says_which_renderer_and_why(self):
        head, l = self.section()
        self.assertTrue(head.startswith("renderers"))
        self.assertTrue(l[0].startswith("Vulkan (profile: "), l); self.assertIn("--renderer metal", l[1]); self.assertIn("no Metal shader cache yet", l[2])
        self.text(self.TEXT + "renderer\tmetal\t-\tmeasured\n"); self.go(88)
        self.write("s/cache/%s/metal/guard/psm_guard.report" % TID, "--- pid 1\n[psm] guard: an old one\n--- pid 2\n[psm] guard: GPU stall, leaving; stall 3000 ms\n[psm] guard:   shader 0\n")
        l = self.section()[1]
        self.assertTrue(l[0].startswith("Metal (retry: "), l); self.assertIn("stopped 1 time", l[1]); self.assertIn("--reset-renderer", l[1])
        self.assertIn("not prepared", l[2]); self.assertIn("GPU stall, leaving", l[3])
        os.remove(self.metal); self.assertIn("cannot start", " ".join(self.section()[1]))

    def test_doctor_names_a_flag_only_title(self):
        self.text(self.TEXT.replace("metal_renderer\topen", "metal_renderer\tflag")); self.assertIn("only with --renderer metal", self.section()[1][1])

    def test_doctor_leaves_out_titles_without_metal_and_survives_a_broken_one(self):
        self.text(BASE); out = io.StringIO(); R.doctor(self.env, out); self.assertNotIn(TID, out.getvalue())
        self.text(self.TEXT); self.titles("NOT_A_KEY=1\n"); self.assertIn("unknown (", self.section()[1][0])
        self.titles("RENDERER=opengl\n"); self.assertIn("must be metal, vulkan or auto", self.section()[1][0])

    def test_doctor_command(self):
        rc, out, _ = self.nps5("doctor"); self.assertEqual(rc, 0); self.assertIn("renderers (docs/renderers.md)", out); self.assertIn(TID, out)
        self.go(88, "--renderer", "metal")
        rc, out, _ = self.nps5("doctor", "--reset-renderer", TID); self.assertEqual((rc, out), (0, "the Metal renderer is allowed again for %s\n" % TID))
        rc, out, _ = self.nps5("doctor", "--reset-renderer"); self.assertEqual((rc, out), (0, "nothing to reset\n"))
        self.assertEqual(self.nps5("doctor", "--reset-renderer", "../x")[0], 2)

    def test_show(self):
        with contextlib.redirect_stdout(io.StringIO()) as o: self.assertEqual(R.main(["show", TID, "metal"], self.env), 0)
        self.assertIn("metal (flag", o.getvalue())
        os.remove(self.metal)
        with contextlib.redirect_stdout(io.StringIO()) as o: self.assertEqual(R.main(["show", TID, "metal"], self.env), 1)

    def test_usage(self):
        self.assertEqual(self.refused("--renderer", "opengl")[1], 2)
        with self.assertRaises(run.Refuse): run.parse_args([TID, "--renderer"])


# ---------------------------------------------------------------- the words the Metal renderer is played with
class ShippedWords(unittest.TestCase):
    """Every profile that has settings for the Metal renderer."""
    HW = M4
    # the words of every title: the library's preset for play and its speed words, each said out loud (renderer.py words checks this against the library's source)
    ALL = dict(NPS5_KYTY_PSM="1", NPS5_PSM_PLAY="1", NPS5_PSM_GUARD_ON="1", NPS5_PSM_NATIVE_MESH_INDIRECT="0", NPS5_PSM_LIST="1", NPS5_PSM_LABELS="auto", NPS5_PSM_LINK="1",
               NPS5_PSM_BINDLESS="profile", NPS5_PSM_LODSTATS="1", NPS5_PSM_FRAME_DONE="1", NPS5_PSM_TOUCHED="1", KYTY_MACOS_MENUBAR="1", NPS5_PSM_FAST="1", NPS5_PSM_THREADS="2",
               NPS5_PSM_SRT_BATCH="1", NPS5_PSM_VS_RESET="1", NPS5_PSM_CODE_HASH="1", NPS5_PSM_QUICK_RESOLVE="1", NPS5_PSM_QUICK_BIND="1", NPS5_PSM_BIND_MEMO="1", NPS5_PSM_VERTEX_WAIT="3",
               NPS5_PSM_SHADER_OPT="12591", NPS5_PSM_DEPTH_FEEDBACK="1", NPS5_PSM_FLUSH_HOLD="3", NPS5_PSM_MESH_RESTART="1")
    OWN = {"PPSA21567": dict(NPS5_PSM_NATIVE_MESH_INDIRECT="4", NPS5_PSM_MESH_SAFE="1", NPS5_PSM_MESH_PROVE="3", NPS5_PSM_MESH_BYPASS="2", NPS5_PSM_MESH_DISSOLVE="1", NPS5_PSM_DISSOLVE_STRIDE="6", NPS5_PSM_DISSOLVE_TAIL="1", NPS5_PSM_FLIP_NOW="1", NPS5_PSM_QUERY_BATCH="1", NPS5_PSM_QUERY_SKIP="1", NPS5_PSM_FLUSH_DRY="150", NPS5_PSM_METALFX_JITTER="1", KYTY_METALFX="temporal", NPS5_ASTRO_UPSCALING="metalfx720t", NPS5_RENDER="720",
                             NPS5_RENDER_LEVELS="*=720", KYTY_LOD_STATS_MODE="gpu"),
           "PPSA01325": dict(NPS5_PSM_FLUSH_DRY="150", KYTY_METALFX="spatial", KYTY_METALFX_PASS="67008a703cf06422:input", KYTY_METALFX_MAX_IN_W="4096", NPS5_PLAYROOM_RENDER="mfx1440", KYTY_LOD_STATS_MODE="gpu"),
           "PPSA07631": dict(NPS5_PSM_BLOCK_VIEWS="1", NPS5_PSM_HTILE_EXPAND="1", KYTY_BACK_ADDRESS_BASES="1", KYTY_BACK_ADDRESS_BASES_GFX="1", KYTY_BINDLESS="1", KYTY_METALFX="temporal"),
           "PPSA34056": dict(NPS5_PSM_PACING="1", KYTY_BINDLESS="1", KYTY_GI_STANDIN_NOSIGNAL="0.5", KYTY_PS_INPUT_STANDIN_ONLY="4020002800"),
           "PPSA19461": dict(NPS5_PSM_PACING="1"), "PPSA28997": {},
           # Cronos (v2rc4-nps5-r3): the SAROS virtual-texture words, the UE5 command-processor words of its gate, its own memory words;
           # SHADER_OPT carries the dispatch work budget (the runaway loop at the first load)
           "PPSA24096": dict(NPS5_PSM_SHADER_OPT="274735", NPS5_PSM_BLOCK_VIEWS="1", KYTY_BACK_ADDRESS_BASES="1", KYTY_BACK_ADDRESS_BASES_GFX="1", KYTY_BINDLESS="1",
                             MallocLargeCache="0", NPS5_PSM_TARGET_REACHED="1", NPS5_PSM_TARGET_IDLE_FRAMES="8")}

    BRINGUP = ("PPSA03671",)   # bring-up branch profiles (docs/bringup/): not shipped, the shipped-word rows below do not apply

    @classmethod
    def setUpClass(cls):
        cls.p = {t: game.Profile(*hits[0]) for t, hits in game.find_all({}).items() if t not in cls.BRINGUP}

    def env(self, tid, renderer=None): return {k: v for k, v, _ in game.compose_env(self.p[tid], hw=self.HW, renderer=renderer)}

    def test_which_titles(self):
        self.assertEqual(sorted(t for t, p in self.p.items() if p.get("metal_renderer")), sorted(self.OWN))

    def test_every_word_is_in_the_profile(self):
        for t, own in self.OWN.items():
            e = self.env(t, "metal")
            self.assertEqual({k: e.get(k) for k in list(self.ALL) + list(own)}, dict(self.ALL, **own), t)

    def test_wake_parity_only_for_the_keel_cp_titles_on_keel(self):
        word = "KEEL_CP_WAKE_PARITY"
        for tid, profile in self.p.items():
            for renderer, runtime in (("metal", "keel"), ("metal", "kyty"), ("vulkan", "kyty")):
                with self.subTest(title=tid, renderer=renderer, runtime=runtime):
                    rows = game.compose_env(profile, hw=self.HW, renderer=renderer, runtime=runtime)
                    values = [v for k, v, _ in rows if k == word]
                    self.assertEqual(values, ["1"] if tid in KEEL_CP_DEFAULT_TITLES and runtime == "keel" else [])

    def test_cp_wait_ask_and_carry_ask_on_every_title_under_keel_only(self):
        for word in ("KEEL_CP_WAIT_ASK", "KEEL_CP_CARRY_ASK"):
            for tid, profile in self.p.items():
                for renderer, runtime in (("metal", "keel"), ("metal", "kyty"), ("vulkan", "kyty")):
                    with self.subTest(word=word, title=tid, runtime=runtime):
                        rows = game.compose_env(profile, hw=self.HW, renderer=renderer, runtime=runtime)
                        self.assertEqual([v for k, v, _ in rows if k == word], ["1"] if runtime == "keel" else [])

    def test_keel_pad_only_for_its_titles_under_keel_and_the_thread_words_stay_off(self):
        for tid, profile in self.p.items():
            for renderer, runtime in (("metal", "keel"), ("metal", "kyty"), ("vulkan", "kyty")):
                with self.subTest(title=tid, renderer=renderer, runtime=runtime):
                    rows = game.compose_env(profile, hw=self.HW, renderer=renderer, runtime=runtime)
                    self.assertEqual([v for k, v, _ in rows if k == "KEEL_PAD"],
                                     ["1"] if tid in KEEL_PAD_TITLES and runtime == "keel" else [])
                    self.assertEqual([k for k, v, _ in rows if k in ("KEEL_PAD_THREAD", "KEEL_QOS_TABLE")], [])

    def test_a_vulkan_run_gets_none_of_them(self):
        for t in self.p:
            e = self.env(t)
            self.assertEqual([k for k in e if "PSM" in k], [], t)
        e = self.env("PPSA21567")
        for k in ("KYTY_METALFX", "NPS5_RENDER", "NPS5_RENDER_LEVELS", "NPS5_ASTRO_UPSCALING", "KYTY_MACOS_MENUBAR"): self.assertNotIn(k, e)

    def test_freed_memory_goes_back_at_once_on_every_mac(self):
        macs = [M1, M4, M6] + [dict(M4, ram_gb=n) for n in (16, 32, 48, 64)]
        for t in self.OWN:
            for hw in macs + [None]:
                self.assertEqual({k: v for k, v, _ in game.compose_env(self.p[t], hw=hw, renderer="metal")}.get("MallocLargeCache"), "0", (t, hw))
        vulkan = lambda t, hw: {k: v for k, v, _ in game.compose_env(self.p[t], hw=hw)}.get("MallocLargeCache")      # as in v1.5.3 (tests/test_hw.py)
        self.assertEqual([t for t in sorted(self.OWN) if vulkan(t, M4)], ["PPSA07631"])

    def test_no_statistics_in_a_players_log(self):
        words = ("KYTY_CP_GAP_STATS", "KYTY_CP_PASS_STATS")
        for t in self.OWN:
            e = self.env(t, "metal"); self.assertEqual([k for k in words if e.get(k, "0") != "0"], [], t)
        e = self.env("PPSA21567"); self.assertEqual([e[k] for k in words], ["1", "1"])                               # Vulkan: as in v1.5.3

    def test_the_players_size_of_the_scene_reaches_the_runtime(self):
        # on the shipped rows: whoever changes one of the two words must not leave 540p without effect again
        rows_ = {c[0] for c in self.p["PPSA21567"].get("env") if "renderer=metal" in (c + ["", ""])[1] and c[0].startswith("NPS5_RENDER")}
        self.assertEqual(rows_, {"NPS5_RENDER=720", "NPS5_RENDER_LEVELS=*=720"})
        plan = run.Plan()
        for k, v, layer in game.compose_env(self.p["PPSA21567"], hw=self.HW, renderer="metal"): plan.put(k, v, layer)
        profile_ = dict(plan.layers); plan.put("NPS5_RENDER", "540", "--env"); run.render_choice(plan, profile_)
        self.assertEqual((plan.env["NPS5_RENDER"], plan.env["NPS5_RENDER_LEVELS"]), ("540", "*=540"))

    def test_every_title_has_a_proper_name_for_its_window(self):
        for t, p in self.p.items():
            name = p.one("name")
            self.assertGreaterEqual(len(name), 5, t); self.assertTrue(name.isascii() and name == name.strip() and name.isprintable(), (t, name)); self.assertNotIn("PPSA", name)
            rows_ = [c[0] for c in p.get("env") if c[0].startswith(("NPS5_WINDOW_TITLE_NAME", "NPS5_VERSION", "NPS5_SHOW_FPS"))]
            self.assertEqual(rows_, [], t)                                                  # the name is said once, in the `name` row; no version; no frame rate
        self.assertGreaterEqual(set(self.p), set(self.OWN))

    M5 = dict(M4, chip="Apple M5 Pro", chip_key="m5pro", gen=5, gpufam="g17", **{"class": "m5pro-24g"})

    SIX = ["PPSA01325", "PPSA07631", "PPSA19461", "PPSA24096", "PPSA28997", "PPSA34056"]       # v2.0 ships the Metal renderer only (USER 2026-12-14): Metal on any Mac

    def test_which_title_starts_with_metal_and_where(self):
        default = lambda t, hw: game.renderer_row(self.p[t], hw)["renderer"]
        for hw in (M4, self.M5, dict(M4, ram_gb=48), dict(self.M5, ram_gb=64)):                                  # the tested Macs, 24 GB or more
            self.assertEqual([t for t in sorted(self.p) if default(t, hw) == "metal"], sorted(["PPSA21567"] + self.SIX), hw)
        self.assertEqual([r[1] for r in self.p["PPSA21567"].get("renderer")], ["-"])                              # ASTRO: one unconditional row (no mac=tested / ram>= / Vulkan row)
        others = [M1, M6, None, {}] + [dict(M4, chip_key=c) for c in ("m4", "m4max", "m3pro", "m5", "m5max")]       # ASTRO: no other chip, no other macOS, no less memory
        others += [dict(hw, **k) for hw in (M4, self.M5) for k in (dict(ram_gb=16), dict(ram_gb=18), dict(os_major=26), dict(os_major=28))]
        for hw in others:                                                                  # ASTRO too: there is no Vulkan to fall back to on a Mac that was not tested
            self.assertEqual([t for t in sorted(self.p) if default(t, hw) == "metal"], sorted(["PPSA21567"] + self.SIX), hw)

    def test_the_reason_of_the_default(self):
        p = self.p["PPSA21567"]
        c = lambda hw, **k: R.decide(p.id, "kyty", game.metal_renderer(p, hw), game.renderer_row(p, hw), **k)
        a = c(M4); self.assertEqual((a.renderer, a.source, a.lines), ("metal", "profile", [])); self.assertIn("Metal is this title's default", a.reason)
        a = c(M1); self.assertEqual((a.renderer, a.source, a.lines), ("metal", "profile", []))       # no Mac condition any more
        # nothing leads to Vulkan any more: a stop retries Metal, two stops / a missing library / Vulkan asked for are clear errors
        a = c(M4, state=dict(version="v", stops=1, kind="gpu-error", when="x")); self.assertEqual((a.renderer, a.source, len(a.lines)), ("metal", "retry", 1))
        for k in (dict(state=dict(version="v", stops=2, kind="gpu-error", when="x")), dict(config=("vulkan", "RENDERER")), dict(flag="vulkan"), dict(lib_problem="the Metal library is not built")):
            with self.assertRaises(R.Bad, msg=k): c(M4, **k)

    def test_frames_are_paced_where_the_profile_paces_the_game(self):
        for t in self.OWN:
            e = self.env(t, "metal"); n = int(e.get("KYTY_PACER", "0"))
            if t == "PPSA34056": continue        # Rayman: capped at 60 (KYTY_FPS_LIMIT_MILLI), pacer 0; the pacing word stays as tested (USER 12-14)
            self.assertEqual(e.get("NPS5_PSM_PACING"), "1" if n >= 10 else None, t)

    def test_the_mac_a_title_needs(self):
        self.assertEqual([game.metal_renderer(self.p["PPSA07631"], h)["ok"] for h in (M1, M4, M6)], [False, True, True])     # 64-bit image atomics
        self.assertEqual(game.metal_renderer(self.p["PPSA34056"])["level"], "open")                                            # it stalled the GPU once; the default now, so open (flag + a renderer metal row contradict)

    def test_rows_hold_for_the_metal_renderer_only_and_name_no_machine(self):
        for t in self.OWN:
            for c in self.p[t].get("env"):
                if "PSM" in c[0]:
                    self.assertEqual(c[1], "gpu=kyty,renderer=metal", c); self.assertGreater(len(c[2]), 10, c); self.assertNotIn("/", c[0].partition("=")[2], c)

    def test_mesh_indirect_four_only_with_its_safety_words_and_only_where_proven(self):
        # S1 (12-15, USER playtest OK): the library falls back to 0 without MESH_SAFE, so a profile with =3/4 carries the whole set
        for t in self.OWN:
            e = self.env(t, "metal"); mode = e.get("NPS5_PSM_NATIVE_MESH_INDIRECT")
            if mode in ("3", "4"):
                self.assertEqual((e.get("NPS5_PSM_MESH_SAFE"), e.get("NPS5_PSM_MESH_PROVE"), e.get("NPS5_PSM_MESH_BYPASS")), ("1", "3", "2"), t)
            else:
                self.assertEqual(mode, "0", t)
        self.assertEqual(self.env("PPSA21567", "metal")["NPS5_PSM_NATIVE_MESH_INDIRECT"], "4")
        for t in ("PPSA01325", "PPSA07631", "PPSA34056"):    # Playroom: wall -1.5 ms but an extra ~120 ms frame + one uneven-pacing run: held
            self.assertEqual(self.env(t, "metal")["NPS5_PSM_NATIVE_MESH_INDIRECT"], "0", t)

    def test_register(self):
        import profdrift
        for t in self.OWN:
            rows_, bad = profdrift.read_register(REPO, t); self.assertEqual(bad, [], t)
            reg = {r["word"] for r in rows_ if profdrift.row_renderer(r) == "metal" and r["status"] != "rejected"}   # rejected rows: words kept out
            want = {c[0] for c in self.p[t].get("env") if len(c) > 1 and "renderer=metal" in c[1] and len(c[0]) <= 200}
            self.assertEqual(reg, want, t)
            env = self.env(t, "metal")
            self.assertEqual([r["word"] for r in rows_ if profdrift.row_renderer(r) == "metal" and r["status"] != "rejected" and not profdrift.has_word(env, r)], [], t)
            self.assertEqual([r["word"] for r in rows_ if profdrift.row_renderer(r) == "metal" and r["status"] == "rejected" and profdrift.has_word(env, r)], [], t)


class ShippedDefault(Tmp):
    """`nps5 run PPSA21567` as a player types it: the shipped profile, made-up folders and libraries, on one Mac and on another."""
    ID = "PPSA21567"

    def setUp(self):
        Tmp.setUp(self)
        self.vulkan = self.write("k/build-arm64/kyty_gpu.dylib", "v"); self.metal = self.write("k/build-arm64/kyty_gpu_psm.dylib", "m")
        app0 = os.path.join(self.d, "app0"); os.makedirs(app0)
        self.write("titles/%s.env" % self.ID, "APP0=%s\nBIN=%s\n" % (app0, self.write("native", "bin")))
        self.env = dict(NPS5_SCRATCH=os.path.join(self.d, "s"), NPS5_PUBLIC_DIR=self.d, NPS5_SELF_MEM_LIMIT_MB="12629", NPS5_KK_ICD="/kk/icd.json",
                        NPS5_ANYPS5_BUILD="/any/build-arm64", NPS5_KYTY_DIR=os.path.join(self.d, "k"), NPS5_BREW_PREFIX="/brew", NPS5_HW="chip=m4pro ram=24 os=27.2",
                        NPS5_HW_CACHE_KEY="g16-X", NPS5_STACK_KYTY="k", NPS5_STACK_KK="k", NPS5_STACK_RECOMP="r", NPS5_RUN_SHADER_CACHE="0")

    def plan(self, *argv, **env):
        tid, opts = run.parse_args([self.ID, "--tag", "t1", "--dry-run"] + list(argv))
        return run.compose(tid, opts, dict(self.env, **env))

    def test_metal_on_a_tested_mac(self):
        for chip in ("m4pro", "m5pro"):
            p = self.plan("--play", NPS5_HW="chip=%s ram=24 os=27.2" % chip); e = p.env
            self.assertEqual((p.renderer, p.renderer_source, e["NPS5_KYTY_GPU_LIB"], e["NPS5_PSM_PLAY"], e["NPS5_PSM_GUARD_ON"]), ("metal", "profile", self.metal, "1", "1"))
            self.assertIn("renderer: metal (profile: v2.0 ships the Metal renderer only", run.dry_run_text(p)); self.assertEqual(p.renderer_lines, [])

    def test_auto_frame_cap_held_to_60_unless_the_player_sets_one(self):
        # USER 2026-12-11: ASTRO is held at 60 (uncapped it ran 68-70 fps on a 120 Hz screen): auto under KYTY_FPS_AUTOCAP_MAX=60
        cap = lambda *argv: self.plan(*argv).env["KYTY_FPS_LIMIT_MILLI"]
        self.assertEqual((cap(), cap("--play"), cap("--renderer", "metal")), ("60", "60", "60"))   # v2best 12-13: fixed 60 (auto chose 30 on a 60 Hz screen)
        self.assertEqual((self.plan().env["KYTY_FPS_AUTOCAP_MAX"], self.plan("--renderer", "metal").env["KYTY_FPS_AUTOCAP_MAX"]), ("60", "60"))
        self.assertEqual((cap("--env", "KYTY_FPS_LIMIT_MILLI=60"), cap("--env", "KYTY_FPS_LIMIT_MILLI=auto")), ("60", "auto"))
        with open(os.path.join(self.d, "titles", self.ID + ".env"), "a") as f: f.write('ENV="KYTY_FPS_LIMIT_MILLI=45"\n')
        self.assertEqual(cap(), "45")
        self.assertEqual(run._game().Profile(os.path.join(REPO, "games", "PPSA01325")).get("env").count(["KYTY_FPS_LIMIT_MILLI=0", "gpu=kyty,renderer=metal"]), 0)

    def test_the_shipped_metal_list(self):
        self.assertEqual(self.plan().env["KYTY_PIPELINE_LIST"], os.path.join(REPO, "games", self.ID, "pipelines.metal.kyplst"))

    def test_metal_on_every_mac_and_vulkan_is_not_in_this_build(self):
        for env in (dict(NPS5_HW="chip=m4pro ram=16 os=27.2"), dict(NPS5_HW="chip=m1 ram=32 os=27.2"), dict(NPS5_HW="chip=m4pro ram=24 os=26.5"), dict(NPS5_HW="none")):
            p = self.plan(**env); self.assertEqual((p.renderer, p.env["NPS5_KYTY_GPU_LIB"], p.env["NPS5_PSM_GUARD_ON"]), ("metal", self.metal, "1"), env)
            self.assertIn("renderer: metal (profile: ", run.dry_run_text(p))
        for argv, env in ((("--renderer", "vulkan"), {}), ((), dict(NPS5_RENDERER="vulkan"))):
            with self.assertRaises(run.Refuse) as e: self.plan(*argv, **env)
            self.assertIn("not in this build", str(e.exception)); self.assertEqual(e.exception.code, 2)

    def test_no_shipped_title_starts_on_vulkan_without_a_flag(self):
        """v2.0 ships the Metal renderer only (USER 2026-12-14): `nps5 run <id>` with no flag, on the Mac the titles were played on, is Metal for every shipped title."""
        app0 = os.path.join(self.d, "app0"); self.write("cvars.txt", "x")
        for t in ("PPSA21567", "PPSA07631", "PPSA19461", "PPSA01325", "PPSA28997", "PPSA34056", "PPSA24096"):
            self.write("titles/%s.env" % t, "APP0=%s\nBIN=%s\nENV=\"NPS5_UECVAR_LIST=%s\"\n" % (app0, os.path.join(self.d, "native"), os.path.join(self.d, "cvars.txt")))
            tid, opts = run.parse_args([t, "--tag", "t1", "--dry-run", "--secs", "60"])
            p = run.compose(tid, opts, dict(self.env, NPS5_SELF_MEM_LIMIT_MB="18432"))
            self.assertEqual((p.renderer, p.renderer_source, p.env["NPS5_KYTY_GPU_LIB"], p.env["NPS5_PSM_GUARD_ON"]), ("metal", "profile", self.metal, "1"), t)
            self.assertEqual(p.renderer_lines, [], t)

    def test_a_stop_retries_metal_and_two_stops_are_a_clear_error(self):
        run_ = R.Session(self.ID, self.env["NPS5_SCRATCH"], R.nps5_version(), os.path.join(self.d, "r"), "t0", reports=lambda *a, **k: [], sleep=lambda s: None)
        run_.begin(); run_.end(88)
        p = self.plan(); self.assertEqual((p.renderer, p.renderer_source, len(p.renderer_lines)), ("metal", "retry", 1)); self.assertNotIn("Vulkan", p.renderer_lines[0])
        run_ = R.Session(self.ID, self.env["NPS5_SCRATCH"], R.nps5_version(), os.path.join(self.d, "r"), "t1", reports=lambda *a, **k: [], sleep=lambda s: None)
        run_.begin(); run_.end(88)
        with self.assertRaises(run.Refuse) as e: self.plan()
        self.assertIn("--reset-renderer", str(e.exception)); self.assertNotIn("uses the Vulkan", str(e.exception))

    def test_metal_where_the_library_is_not_built_is_a_clear_error(self):
        os.remove(self.metal)
        with self.assertRaises(run.Refuse) as e: self.plan()
        self.assertIn("no Vulkan renderer in this build", str(e.exception))


class Presets(unittest.TestCase):
    """renderer.py words: the library's own presets against a profile (a made-up header)."""
    H = """inline constexpr Word FastWords[] = {
    {"W_FAST", "2"},              // a comment
    // Not {"W_NEVER", "3"}: no
};
inline constexpr Word PlayWords[] = {
    {"W_PLAY", "1"},
};
inline constexpr Word PlaySafeWords[] = {
    {"W_SAFE", "1"},
};
inline constexpr Word PlayOwn[] = {
    {"W_OWN", "x:input"}, // why
};
inline constexpr PlayTitle PlayTitles[] = {
    {"PPSA00001", PlayOwn},
};
		constexpr Word paced[] = {{"W_PACED", "1"}};
"""
    FULL = dict(W_FAST="2", W_PLAY="1", W_SAFE="1", W_OWN="x:input")

    def want(self, tid=TID, **env): return dict(R.preset_want(self.H, tid, env))

    def test_what_the_preset_makes_of_a_title(self):
        self.assertEqual(self.want(), self.FULL); self.assertEqual(self.want("PPSA00002"), {k: v for k, v in self.FULL.items() if k != "W_OWN"})
        self.assertEqual(self.want(KYTY_PACER="30")["W_PACED"], "1"); self.assertNotIn("W_PACED", self.want(KYTY_PACER="5"))

    def test_tables_on_one_line_and_on_many(self):
        t = R.preset_words("void f() {\n\tconstexpr Word one[] = {{\"A_A\", \"1\"}, {\"B_B\", \"x=2\"}};\n\tg();\n}\ninline constexpr Word many[] = {\n    {\"C_C\", \"3\"},\n};\n")[0]
        self.assertEqual(t, dict(one=dict(A_A="1", B_B="x=2"), many=dict(C_C="3")))

    def test_drift_both_ways(self):
        d = lambda env, rows=None: R.word_drift(self.FULL, env, env if rows is None else rows)
        self.assertEqual(d(dict(self.FULL)), [])
        for k in self.FULL:
            self.assertEqual(d({a: b for a, b in self.FULL.items() if a != k}), [(k, self.FULL[k], None)])          # the presets have a new word
            self.assertEqual(d(dict(self.FULL, **{k: "other"})), [(k, self.FULL[k], "other")])                      # ... or a new value
        self.assertEqual(d(dict(self.FULL), dict(self.FULL, W_GONE="1")), [("W_GONE", None, "1")])                  # ... or dropped one
        self.assertEqual(d(dict(self.FULL), dict(self.FULL, NPS5_PSM_LISTS="/x")), [])
        self.assertEqual(d(dict(self.FULL), dict(self.FULL, MallocLargeCache="0", KYTY_CP_GAP_STATS="0")), [])      # the launcher's, not the renderer's

    # the command, on a made-up profile
    def words(self, rows, header=None, play=None):
        with tempfile.TemporaryDirectory() as d:
            profile(d, BASE.replace("env\tA_METAL=1\tgpu=kyty,renderer=metal\twhy\n", "").replace("env\tA_ALL=2\trenderer=metal\n", "") + "metal_renderer\topen\n" +
                    "".join("env\t%s\tgpu=kyty,renderer=metal\twhy\n" % w for w in rows))
            h = os.path.join(d, "psm_settings.h")
            with open(h, "w") as f: f.write(self.H if header is None else header)
            if play is not None:
                os.makedirs(os.path.join(d, "best"))
                with open(os.path.join(d, "best", TID + ".play.env"), "w") as f: f.write(play)
            run_ = R._load; mod = game
            class Run:                                     # only this profile, whatever titles ship
                @staticmethod
                def _game():
                    import types
                    return types.SimpleNamespace(find_all=lambda e: {TID: 1}, find_profile=lambda t, e: (os.path.join(d, "games", TID), True), Profile=mod.Profile,
                                                 metal_renderer=mod.metal_renderer, compose_env=mod.compose_env, resolve_hw=lambda *a: None, parse_when=mod.parse_when)
            R._load = lambda *a: Run
            try:
                with contextlib.redirect_stdout(io.StringIO()) as o: rc = R.cmd_words(h, {}, os.path.join(d, "best") if play is not None else None)
            finally:
                R._load = run_
            return rc, o.getvalue()

    ROWS = ["%s=%s" % kv for kv in FULL.items()]

    def test_command(self):
        self.assertEqual(self.words(self.ROWS), (0, "renderer words %s: ok\n" % TID))
        rc, out = self.words(self.ROWS[1:]); self.assertEqual(rc, 1); self.assertIn("W_FAST: should be 2, the profile lacks it", out)
        rc, out = self.words(self.ROWS[1:] + ["W_FAST=3"]); self.assertEqual(rc, 1); self.assertIn("W_FAST: should be 2, the profile has 3", out)
        rc, out = self.words(self.ROWS + ["NPS5_PSM_OLD=1"]); self.assertEqual(rc, 1); self.assertIn("NPS5_PSM_OLD: the presets no longer have it", out)
        self.assertEqual(self.words(self.ROWS + ["KYTY_OWN=1", "NPS5_PSM_PLAY=1"])[0], 0)                            # nobody can say without the play presets

    def test_command_with_what_is_played(self):
        play = "# a comment\nNPS5_PSM_PLAY=1\nNPS5_PSM_LISTS=/a:/b   # a path\nKYTY_OWN=a:1,b   # why\n"
        self.assertEqual(self.words(self.ROWS + ["NPS5_PSM_PLAY=1", "KYTY_OWN=a:1,b"], play=play)[0], 0)
        self.assertIn("KYTY_OWN: should be a:1,b, the profile lacks it", self.words(self.ROWS + ["NPS5_PSM_PLAY=1"], play=play)[1])
        self.assertIn("KYTY_MORE: the presets no longer have it", self.words(self.ROWS + ["NPS5_PSM_PLAY=1", "KYTY_OWN=a:1,b", "KYTY_MORE=1"], play=play)[1])

    def test_a_source_it_cannot_read_is_never_ok(self):
        for h in ("", "int x;", self.H.replace("PlayWords", "OtherWords"), self.H.replace("PlayTitles", "Others"), self.H.replace("{\"W_OWN\", \"x:input\"}, // why", "")):
            rc, out = self.words(self.ROWS, h); self.assertEqual(rc, 1, h[:40]); self.assertIn("FAIL", out)
        rc, out = self.words(self.ROWS, self.H.replace("{\"PPSA00001\", PlayOwn},", "{\"PPSA00001\", PlayOwn},\n    {\"PPSA00009\", PlayOwn},"))
        self.assertEqual(rc, 1); self.assertIn("PPSA00009", out)

    def test_the_librarys_source(self):
        # <kyty>/src/graphics/psm/psm_settings.h: named, or of the Kyty checkout this repository builds (scripts/fetch-components.sh); NPS5_PSM_PLAY_ENV: the play presets
        path = os.environ.get("NPS5_PSM_SETTINGS_H") or os.path.join(os.environ.get("NPS5_KYTY_DIR") or os.path.join(os.path.dirname(os.path.realpath(REPO)), "kyty"), R.SETTINGS_H)
        if not os.path.isfile(path): self.skipTest("no Kyty checkout with the Metal renderer here (NPS5_PSM_SETTINGS_H)")
        with contextlib.redirect_stdout(io.StringIO()) as o: rc = R.cmd_words(path, {}, os.environ.get("NPS5_PSM_PLAY_ENV") or None)
        self.assertEqual(rc, 0, o.getvalue())


# ---------------------------------------------------------------- nps5 cache
class CacheCommands(Run):
    """nps5 cache prepare / status / clear with the Metal renderer; the runner is made up."""
    # the tests of Run are not run again
    for _n in [n for n in dir(Run) if n.startswith("test_")]:
        locals()[_n] = None

    EVENTS = ("KYTY_EVENT: prepare-progress frame=0 t=3.0 phase=pipelines shaders=10/30 pipelines=0/50 compute=5/20\n"
              "KYTY_EVENT: prepare-done frame=0 t=66.0 seconds=66 shaders=30 pipelines=50 known=0 compute=20\n")

    def setUp(self):
        Run.setUp(self)
        import cache
        self.cache = cache
        self.calls = []
        self.lst = self.write("games/%s/pipelines.kyplst" % TID, "a list")
        self.own = os.path.join(self.d, "s", "cache", TID, "metal")

    def runner(self, rc=0, out=EVENTS):
        def f(cmd, env=None, capture=False):
            self.calls.append(cmd)
            self.write("s/runs/%s/cache-prepare/run.out" % TID, out)
            return rc
        return f

    def nps5cache(self, *argv, rc=0, out=EVENTS):
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            r = self.cache.main(list(argv), dict(self.env), runner=self.runner(rc, out))
        return r, o.getvalue() + e.getvalue()

    def test_prepare_is_for_the_chosen_renderer(self):
        self.assertEqual(self.nps5cache("prepare", TID, "--renderer", "metal")[0], 0)
        self.assertEqual(len(self.calls), 1); c = self.calls[0]
        self.assertEqual(c[c.index("--renderer") + 1], "metal"); self.assertIn("KYTY_PIPELINE_LIST_PREPARE=1", c); self.assertEqual(c[c.index("--tag") + 1], "cache-prepare")
        self.assertFalse([w for w in c if w.startswith("KK_") or "JOURNAL" in w])
        plan = run.compose(*run.parse_args(c[3:]), dict(self.env, NPS5_RUN_REASON="prepare")); self.assertEqual(plan.renderer, "metal"); self.assertTrue(run.is_prepare_run(plan))   # nps5 run takes it
        self.titles("RENDERER=metal\n"); self.calls = []
        self.assertEqual(self.nps5cache("prepare", TID)[0], 0); self.assertEqual(self.calls[0][self.calls[0].index("--renderer") + 1], "metal")          # as a start would choose
        self.calls = []; out = self.nps5cache("prepare", TID, "--renderer", "vulkan", "--dry-run")[1]
        self.assertIn("--renderer vulkan", out); self.assertIn("KYTY_PIPELINE_JOURNAL_PATH", out)

    def test_vulkan_runs_of_the_tool_stay_vulkan_whatever_the_profile_chooses(self):
        self.text(self.TEXT + "renderer\tmetal\t-\tmeasured\n")
        c = self.cache.run_cmd(TID, "cache-warm-1", None, 60, []); self.assertEqual(c[c.index("--renderer") + 1], "vulkan")

    def test_prepare_result(self):
        r, out = self.nps5cache("prepare", TID, "--renderer", "metal"); self.assertIn("30 shaders, 50 pipelines and 20 compute kernels in 66 s", out)
        r, out = self.nps5cache("status", TID, "--renderer", "metal"); self.assertEqual(r, 0, out); self.assertIn("state: prepared", out)
        self.write("games/%s/pipelines.kyplst" % TID, "another list")
        r, out = self.nps5cache("status", TID, "--renderer", "metal"); self.assertEqual(r, 1); self.assertIn("state: stale", out)

    def test_prepare_goes_by_the_metal_renderers_own_list(self):
        self.write("games/%s/pipelines.metal.kyplst" % TID, "its own")
        state = lambda: self.nps5cache("status", TID, "--renderer", "metal")[1]
        self.nps5cache("prepare", TID, "--renderer", "metal"); self.assertIn("state: prepared", state())
        self.write("games/%s/pipelines.kyplst" % TID, "another list"); self.assertIn("state: prepared", state())               # the Vulkan renderer's list is none of its business
        self.write("games/%s/pipelines.metal.kyplst" % TID, "its own, longer"); self.assertIn("state: stale", state())
        os.remove(os.path.join(self.d, "games", TID, "pipelines.kyplst")); self.assertEqual(self.nps5cache("prepare", TID, "--renderer", "metal")[0], 0)

    def test_prepare_that_did_not_finish(self):
        for rc, text in ((143, self.EVENTS.split("\n")[0] + "\n"), (0, "the window was closed\n"), (88, self.EVENTS)):
            r, out = self.nps5cache("prepare", TID, "--renderer", "metal", rc=rc, out=text); self.assertEqual(r, 1, (rc, text)); self.assertIn("stopped before the end", out)
            self.assertEqual(self.nps5cache("status", TID, "--renderer", "metal")[0], 1)

    def test_prepare_never_reads_an_older_runs_log(self):
        self.write("s/runs/%s/cache-prepare/run.out" % TID, self.EVENTS); os.utime(os.path.join(self.d, "s/runs", TID, "cache-prepare/run.out"), (1, 1))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.cache.main(["prepare", TID, "--renderer", "metal"], dict(self.env), runner=lambda *a, **k: 0), 1)

    def test_prepare_removes_nothing(self):
        self.write("s/cache/%s/metal/%s.journal" % (TID, TID), "mine"); self.write("s/cache/%s/metal/store/x" % TID, "x")
        self.nps5cache("prepare", TID, "--renderer", "metal")
        self.assertTrue(os.path.exists(os.path.join(self.own, TID + ".journal")) and os.path.exists(os.path.join(self.own, "store", "x")))

    def test_prepare_that_cannot_be_done(self):
        os.remove(self.metal); r, out = self.nps5cache("prepare", TID, "--renderer", "metal"); self.assertEqual(r, 2); self.assertIn("library", out); self.assertEqual(self.calls, [])

    def test_status_names_both(self):
        r, out = self.nps5cache("status", TID); self.assertIn("state: fresh", out); self.assertIn("Metal renderer", out); self.assertEqual(r, 1)
        self.nps5cache("prepare", TID, "--renderer", "metal")
        self.assertEqual(self.nps5cache("status", TID)[0], 1)                             # without --renderer the exit code is Vulkan's, as ever
        self.text(BASE + "cache\tkind=kyplst\n"); self.assertNotIn("Metal renderer", self.nps5cache("status", TID)[1])
        self.text(self.TEXT.replace("kind=kyplst", "kind=journal")); self.assertIn("Metal shader cache", self.nps5cache("status", TID, "--renderer", "metal")[1])      # a title without a list has one too

    def test_status_of_vulkan_does_not_see_the_metal_folder(self):
        self.nps5cache("prepare", TID, "--renderer", "metal")
        self.assertNotIn("STALE", self.nps5cache("status", TID)[1])

    def fill(self):
        for n in ("%s.journal" % TID, "%s.list" % TID, "guard/psm_deny.learned", "store/text/a.msl", "psm.programs.bin", "%s.prepared" % TID, "prepared.tsv", "%s.codestore" % TID):
            self.write("s/cache/%s/metal/%s" % (TID, n), "x" * 5000)
        self.write("s/cache/%s/kyty-other/keep" % TID, "x")

    def test_clear_metal_keeps_what_is_the_players(self):
        self.fill()
        before = sorted(os.listdir(self.own))
        r, out = self.nps5cache("clear", TID, "--renderer", "metal", "--dry-run"); self.assertEqual(r, 0); self.assertIn("would remove", out); self.assertEqual(sorted(os.listdir(self.own)), before)
        self.assertEqual(self.nps5cache("clear", TID, "--renderer", "metal")[0], 0)
        self.assertEqual(sorted(os.listdir(self.own)), sorted(["%s.journal" % TID, "%s.list" % TID, "%s.codestore" % TID, "guard"]))
        self.assertTrue(os.path.exists(os.path.join(self.own, "guard/psm_deny.learned"))); self.assertTrue(os.path.exists(os.path.join(self.d, "s/cache", TID, "kyty-other/keep")))
        self.assertEqual(self.nps5cache("clear", TID, "--renderer", "metal")[0], 0)      # nothing left: fine

    def test_clear_vulkan_leaves_metal_alone(self):
        self.fill()
        with contextlib.redirect_stdout(io.StringIO()): cx = self.cache.context(TID, dict(self.env))
        for n in ("%s.pipelines.journal" % TID, "%s.bin" % TID, "kk-archive/seg", "prepared.tsv"):
            self.write(os.path.relpath(os.path.join(cx.dir, n), self.d), "x")
        saved = self.cache.os_metal_dir; self.cache.os_metal_dir = lambda mid: None
        try:
            self.assertEqual(self.nps5cache("clear", TID, "--renderer", "vulkan")[0], 0)
        finally:
            self.cache.os_metal_dir = saved
        self.assertEqual(os.listdir(cx.dir), ["%s.pipelines.journal" % TID]); self.assertTrue(os.path.exists(os.path.join(self.own, "psm.programs.bin")))

    def test_clear_needs_to_be_told_and_waits_for_a_running_title(self):
        self.fill()
        self.assertEqual(self.nps5cache("clear", TID)[0], 2)
        self.write("s/guard/title.lock/pid", "%d\n" % os.getpid())
        r, out = self.nps5cache("clear", TID, "--renderer", "metal"); self.assertEqual(r, 1); self.assertIn("running", out); self.assertTrue(os.path.exists(os.path.join(self.own, "store")))
        self.write("s/guard/title.lock/pid", "999999999\n"); self.assertEqual(self.nps5cache("clear", TID, "--renderer", "metal")[0], 0)

    def test_other_commands_do_not_take_a_renderer(self):
        self.assertEqual(self.nps5cache("merge", TID, "--renderer", "metal")[0], 2); self.assertEqual(self.nps5cache("prepare", TID, "--renderer", "opengl")[0], 2)

    def test_progress_line(self):
        self.assertEqual(self.cache.progress_line(self.EVENTS), "Metal shaders: 15/100 (15%)")
        self.assertEqual(self.cache.progress_line("Pipeline replay: 1/2 (50%): x\n" + self.EVENTS), "Pipeline replay: 1/2 (50%): x")


if __name__ == "__main__":
    unittest.main()
