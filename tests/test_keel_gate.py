#!/usr/bin/env python3
"""scripts/gates/keel_gate.py on canned run folders (synthetic logs, synthetic BMPs): a pass, and each failure kind."""
import contextlib, importlib.util, io, json, os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.join(HERE, "..")
def load(n, p):
    s = importlib.util.spec_from_file_location(n, os.path.join(REPO, p)); m = importlib.util.module_from_spec(s); sys.modules[n] = m; s.loader.exec_module(m); return m
G = load("keel_gate_t", "scripts/gates/keel_gate.py")
bmp = load("bmp_t", "scripts/nps5lib/bmp.py")

ARCH = "[kk-archive] stats (sigterm): libraries 0 (0 slow, 0 ms), pipelines archive-hit 29 (12 ms) compiled %d (0 slow, 0 ms), pending 0, segments written 0 (0.0 MiB), loaded 1.0 MiB"
def put(p, t, m="w"):
    with open(p, m) as f: f.write(t)

def pic(x, y, k=0): return ((x * 7 + k) % 256, (y * 5) % 256, (x + y) % 256)

def make(root, name, keel, wall=16.0, compiled=0, peak=9000, shadow=("cp", 2000000, 0), verdict="DONE_FIXED", extra="", noise=0, title="PPSA00001", lib="kyty_gpu_psm.dylib", psm=None, envx=None):
    d = os.path.join(root, name); os.makedirs(os.path.join(d, "frames"))
    env = {"NPS5_KYTY_GPU_LIB": "/x/" + lib, "A": "1", "KYTY_DUMP_DIR": d + "/frames", "CACHE": "/c/metal"}
    if keel: env["KEEL_CP"] = "2"
    env.update(envx or {})
    rj = dict(title=title, verdict=verdict, env=env, machine={"chip": "m4"}, timings={"peak_footprint_mib": peak})
    if keel: rj["runtime"] = {"name": "keel", "library": "/x/" + lib}
    put(d + "/run.json", json.dumps(rj))
    lines = ["Launch phase: first draw", ARCH % compiled]
    if psm is not None:   # a Metal-renderer run: no [kk-archive] line; (live builds since the start, not-built cache lines)
        lines = ["Launch phase: first draw", "[psm] live builds 10s: %d (shaders %d pipelines 0 kernels 0), %d since the start" % (psm[0], psm[0], psm[0])]
        lines += ["[psm] cache: not built (journal): pipeline of ms %d: no stored text" % i for i in range(psm[1])]
    lines += ["CpGaps %ds: frames 300 wall %.1f ms/frame | commit 10.0 | gap 6.0 = wait 6.0 (100%%)" % (10 * (i + 1), wall + (i % 2) * .1) for i in range(5)]
    if keel and shadow: lines.append("[keel-shadow] %s: %d compared, %d mismatches" % shadow)
    put(d + "/run.out", "\n".join(lines + [extra]) + "\n")
    for n in (15, 30, 45, 60): put(d + "/frames/f_%d.bmp" % n, bmp.make_bmp(32, 24, lambda x, y: pic(x, y, noise)), "wb")
    return d


class Gate(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
        self.c = make(self.d, "c", False)

    def judge(self, k, **o):
        o.setdefault("subsystem", ["cp"])
        if "conformance" not in o: o["conformance"] = self.conf()
        if "unit_tests" not in o: o["unit_tests"] = self.unit()
        if "rehearsal" not in o: o["rehearsal"] = self.reh()
        return G.judge(self.c, k, o)

    def conf(self, t="conformance 288/288\n"): p = os.path.join(self.d, "conf%d.txt" % hash(t)); put(p, t); return p
    def unit(self, t="Ran 5 tests\n\nOK\n"): p = os.path.join(self.d, "unit%d.txt" % hash(t)); put(p, t); return p
    def reh(self, ok=True): p = os.path.join(self.d, "reh%d.json" % ok); put(p, json.dumps(dict(ok=ok, stages=[dict(name="dry", ok=ok, detail="x")]))); return p
    def status(self, rules): return {r.name.split()[-1]: r.status for r in rules}

    def test_pass(self):
        v, rules = self.judge(make(self.d, "k", True, lib="keel_gpu.dylib"))
        self.assertEqual(v, "PASS", [r.line() for r in rules]); self.assertEqual(len(rules), 9)

    def test_cli_exit_codes_and_json(self):
        k = make(self.d, "k", True, lib="keel_gpu.dylib")
        base = [self.c, k, "--subsystem", "cp", "--conformance", self.conf(), "--unit-tests", self.unit(), "--rehearsal", self.reh()]
        with contextlib.redirect_stdout(io.StringIO()) as o: self.assertEqual(G.main(base + ["--json"]), 0)
        self.assertEqual(json.loads(o.getvalue())["verdict"], "PASS")
        with contextlib.redirect_stdout(io.StringIO()) as o: self.assertEqual(G.main([self.c, k, "--subsystem", "cp"]), 3)   # no evidence for 6, 7
        self.assertIn("GATE INCOMPLETE", o.getvalue())
        with contextlib.redirect_stderr(io.StringIO()): self.assertEqual(G.main([self.c]), 2); self.assertEqual(G.main([self.c, k, "--nope"]), 2)

    def fails(self, k, word, **o):
        v, rules = self.judge(k, **o); self.assertEqual(v, "FAIL", [r.line() for r in rules])
        self.assertTrue(any(r.status == "FAIL" and word in r.line() for r in rules), [r.line() for r in rules])

    def test_arms(self):
        self.fails(make(self.d, "k", False), "did not run with --runtime keel")
        k = make(self.d, "k2", True, lib="keel_gpu.dylib"); j = json.load(open(k + "/run.json")); j["env"]["A"] = "2"; put(k + "/run.json", json.dumps(j))
        self.fails(k, "differ in A")
        v, rules = self.judge(k, allow_diff=["A"]); self.assertEqual(v, "PASS")

    def test_live_compile_and_invalid_control(self):
        self.fails(make(self.d, "k", True, compiled=3, lib="keel_gpu.dylib"), "pipelines compiled live")
        shutil.rmtree(self.c); shutil.rmtree(self.d + "/k"); self.c = make(self.d, "c", False, compiled=2)
        self.fails(make(self.d, "k", True, lib="keel_gpu.dylib"), "INVALID PAIR")

    def test_shadow(self):
        k = make(self.d, "k", True, shadow=("cp", 2000000, 4), lib="keel_gpu.dylib"); self.fails(k, "4 mismatches")
        shutil.rmtree(k); self.fails(make(self.d, "k", True, shadow=("cp", 10, 0), lib="keel_gpu.dylib"), "only 10 compared")
        shutil.rmtree(self.d + "/k"); self.fails(make(self.d, "k", True, shadow=None, lib="keel_gpu.dylib"), "no [keel-shadow]", subsystem=[])
        shutil.rmtree(self.d + "/k"); self.fails(make(self.d, "k", True, shadow=("agc", 2000000, 0), lib="keel_gpu.dylib"), "cp: no counter line")
        shutil.rmtree(self.d + "/k"); v, rules = self.judge(make(self.d, "k", True, shadow=None, lib="keel_gpu.dylib"), subsystem=[], no_shadow=True)
        self.assertEqual(v, "PASS")

    def test_picture(self):
        k = make(self.d, "k", True, noise=40, lib="keel_gpu.dylib")
        v, rules = self.judge(k, corr_min=0.999999)                                   # below the floor, no A/A: timing is unknowable
        self.assertEqual(self.status(rules)["picture"], "SKIP"); self.assertEqual(v, "INCOMPLETE")
        v, _ = self.judge(k, corr_min=0.5); self.assertEqual(v, "PASS")
        aa = make(self.d, "aa", False)                                             # A/A identical: floor 0.999 beats the shifted candidate
        v, rules = self.judge(k, aa=aa); self.assertEqual(self.status(rules)["picture"], "FAIL")
        shutil.rmtree(self.d + "/k"); self.fails(make(self.d, "k", True, lib="keel_gpu.dylib"), "dump pairs", min_pairs=9)

    def test_perf(self):
        k = make(self.d, "k", True, wall=17.0, lib="keel_gpu.dylib")                   # +6 %
        self.fails(k, "CpGaps wall")
        shutil.rmtree(self.d + "/k"); k = make(self.d, "k", True, wall=16.2, lib="keel_gpu.dylib"); v, _ = self.judge(k); self.assertEqual(v, "PASS")
        shutil.rmtree(self.d + "/k"); k = make(self.d, "k", True, wall=16.4, lib="keel_gpu.dylib")                       # +2.5 %
        self.assertEqual(self.judge(k)[0], "PASS"); self.fails(k, "HARD GATE", title="PPSA21567")
        self.assertEqual(self.judge(k, title="PPSA21567", wall_tol_pct=4)[0], "PASS")
        self.assertEqual(self.judge(make(self.d, "k3", True, wall=30.0, lib="keel_gpu.dylib"), no_perf=True)[0], "PASS")
        shutil.rmtree(self.d + "/k3"); put(self.d + "/k/run.out", "Launch phase: x\n" + ARCH % 0 + "\n"); self.fails(self.d + "/k", "no CpGaps")

    def test_memory(self):
        self.fails(make(self.d, "k", True, peak=9100, lib="keel_gpu.dylib"), "peak 9100")
        shutil.rmtree(self.d + "/k"); self.assertEqual(self.judge(make(self.d, "k", True, peak=9100, lib="keel_gpu.dylib"), mem_slack_mib=200)[0], "PASS")
        shutil.rmtree(self.d + "/k"); self.assertEqual(self.judge(make(self.d, "k", True, peak=8000, lib="keel_gpu.dylib"))[0], "PASS")

    def test_conformance_rehearsal_incomplete_and_fail(self):
        k = make(self.d, "k", True, lib="keel_gpu.dylib")
        self.fails(k, "conformance 280/288", conformance=self.conf("280/288"))
        self.fails(k, "need 288", conformance=self.conf("100/100"))
        self.fails(k, "unit tests", unit_tests=self.unit("FAILED (failures=1)\n"))
        self.fails(k, "dry", rehearsal=self.reh(False))
        v, rules = G.judge(self.c, k, {"subsystem": ["cp"]}); self.assertEqual(v, "INCOMPLETE")
        self.assertEqual({r.name.split()[-1] for r in rules if r.status == "SKIP"}, {"conformance", "rehearsal"})

    def test_crash(self):
        self.fails(make(self.d, "k", True, verdict="CRASH", lib="keel_gpu.dylib"), "verdict CRASH")
        shutil.rmtree(self.d + "/k"); self.fails(make(self.d, "k", True, extra="[RED] self memory limit 19000 MiB", lib="keel_gpu.dylib"), "log line")

    def test_arms_edge_cases(self):
        k = make(self.d, "k", True, lib="keel_gpu.dylib")
        shutil.rmtree(self.d + "/k"); os.makedirs(self.d + "/k")
        self.fails(self.d + "/k", "run.json missing")
        k = make(self.d, "k9", True, lib="keel_gpu.dylib"); j = json.load(open(k + "/run.json")); j["machine"] = {"chip": "m1"}; put(k + "/run.json", json.dumps(j))
        self.fails(k, "different machine")
        k = make(self.d, "k8", True, lib="keel_gpu.dylib", title="PPSA00002"); self.fails(k, "different titles")
        k = make(self.d, "k7", True, lib="keel_gpu.dylib"); j = json.load(open(k + "/run.json")); j["runtime"] = {"name": "kyty"}; put(k + "/run.json", json.dumps(j))
        self.fails(k, "did not run with --runtime keel")
        put(self.c + "/run.json", json.dumps(dict(json.load(open(self.c + "/run.json")), runtime={"name": "keel"})))
        self.fails(make(self.d, "k6", True, lib="keel_gpu.dylib"), "the control ran with --runtime keel")

    def test_picture_edge_cases(self):
        k = make(self.d, "k", True, lib="keel_gpu.dylib")
        for n in (15, 30): put(k + "/frames/f_%d.bmp" % n, bmp.make_bmp(8, 8, lambda x, y: (0, 0, 0)), "wb")        # other size: skipped
        self.fails(k, "dump pairs", min_pairs=3)
        put(k + "/frames/f_45.bmp", "junk", "w")                                                                    # unreadable: skipped
        self.fails(k, "unreadable", min_pairs=2)
        aa = make(self.d, "aa", False)
        for n in (15, 30, 45, 60): os.remove(aa + "/frames/f_%d.bmp" % n)
        k2 = make(self.d, "k2", True, lib="keel_gpu.dylib"); self.fails(k2, "A/A run pairs", aa=aa)

    def test_perf_noise_from_aa_widens_the_limit(self):
        aa = make(self.d, "aa", False, wall=16.8)                                                                   # A/A differs by 5 %
        k = make(self.d, "k", True, wall=16.8, lib="keel_gpu.dylib")
        self.assertEqual(self.judge(k, title="PPSA21567")[0], "FAIL"); self.assertEqual(self.judge(k, title="PPSA21567", aa=aa)[0], "PASS")

    def test_perf_uses_median_windows_of_20_frames_and_run_err(self):
        k = make(self.d, "k", True, lib="keel_gpu.dylib")
        put(k + "/run.err", "CpGaps 99s: frames 5 wall 99.0 ms/frame | commit 1.0 | gap 98.0 = wait 98.0 (100%)\n")  # too short: ignored
        self.assertEqual(G.wall_ms(k)[1], 5)
        put(k + "/run.err", "CpGaps 99s: frames 50 wall 16.0 ms/frame | commit 1.0 | gap 15.0 = wait 15.0 (100%)\n"); self.assertEqual(G.wall_ms(k)[1], 6)

    def test_shadow_takes_the_last_counter_line(self):
        t = "[keel-shadow] cp: 10 compared, 3 mismatches\n[keel-shadow] cp: 2000000 compared, 0 mismatches\n[keel-shadow] agc: 5 compared, 0 mismatches"
        self.assertEqual(G.shadow_counts(t), {"cp": (2000000, 0), "agc": (5, 0)})

    def test_runner_bad_verdicts_fail_rule_8(self):
        # rc-review 12-15: verdicts nps5 itself calls broken must not pass the crash rule
        for i, v in enumerate(("LOADED_MISMATCH", "EARLY_BLACK", "EARLY_STALL", "INTERRUPTED", "DUMP_MODIFIED", "RUNNING")):
            self.fails(make(self.d, "kv%d" % i, True, verdict=v, lib="keel_gpu.dylib"), "verdict " + v)

    def test_no_verdict_is_a_crash_failure(self):
        k = make(self.d, "k", True, verdict="", lib="keel_gpu.dylib"); self.fails(k, "no verdict")

    def test_option_parsing(self):
        pos, o = G.parse(["a", "b", "--subsystem", "cp", "--subsystem", "agc", "--min-compared", "5", "--no-perf", "--allow-diff", "X"])
        self.assertEqual((pos, o["subsystem"], o["min_compared"], o["no_perf"], o["allow_diff"]), (["a", "b"], ["cp", "agc"], 5, True, ["X"]))
        for bad in (["a"], ["a", "b", "--min-compared", "x"], ["a", "b", "--aa"], ["a", "b", "--no-shadow", "--subsystem", "cp"]):
            with self.assertRaises(ValueError): G.parse(bad)

    def test_correlation(self):
        self.assertEqual(G.correlation([1, 2, 3], [1, 2, 3]), 1.0); self.assertAlmostEqual(G.correlation([1, 2, 3], [3, 2, 1]), -1.0)
        self.assertEqual(G.correlation([5, 5], [5, 5]), 1.0); self.assertEqual(G.correlation([5, 5], [9, 9]), 0.0); self.assertEqual(G.correlation([], []), 0.0)

    # ---- psm runs (Metal renderer): the adaptations of 2026-12-11 ----
    def test_run_specific_dirs_are_ignored_but_other_words_are_not(self):
        k = make(self.d, "k", True, lib="keel_gpu.dylib", envx={"NPS5_RUN_TAG": "tag-keel", "NPS5_USERDATA_DIR": "/u/keel", "NPS5_EXIT_REASON": "/r/keel"})
        v, rules = self.judge(k); self.assertEqual(self.status(rules)["arms"], "PASS")
        d = [r for r in rules if r.name == "arms"][0].detail
        for key in ("NPS5_EXIT_REASON", "NPS5_RUN_TAG", "NPS5_USERDATA_DIR"): self.assertIn(key, d)
        self.assertIn("run-specific, ignored:", d)
        shutil.rmtree(k); self.fails(make(self.d, "k", True, lib="keel_gpu.dylib", envx={"NPS5_PSM_THREADS": "2"}), "differ in NPS5_PSM_THREADS")

    def test_psm_shader_rule(self):
        shutil.rmtree(self.c); self.c = make(self.d, "c", False, psm=(0, 3))
        v, rules = self.judge(make(self.d, "k", True, lib="keel_gpu.dylib", psm=(0, 3)))
        self.assertEqual(v, "PASS", [r.line() for r in rules]); self.assertIn("psm: 0 live builds", [r for r in rules if "shader" in r.name][0].detail)
        shutil.rmtree(self.d + "/k"); self.fails(make(self.d, "k", True, lib="keel_gpu.dylib", psm=(2, 3)), "built 2 shaders/pipelines live")
        shutil.rmtree(self.d + "/k"); self.fails(make(self.d, "k", True, lib="keel_gpu.dylib", psm=(0, 9)), "9 '[psm] cache: not built' lines, the control 3")
        shutil.rmtree(self.d + "/k"); k = make(self.d, "k", True, lib="keel_gpu.dylib", psm=(0, 3)); put(k + "/run.out", "[psm] device: x\n")
        self.fails(k, "no '[psm] live builds' line in the candidate")
        shutil.rmtree(self.c); self.c = make(self.d, "c", False, psm=(1, 3))
        shutil.rmtree(self.d + "/k"); self.fails(make(self.d, "k", True, lib="keel_gpu.dylib", psm=(0, 3)), "INVALID PAIR: the control itself built 1")
        shutil.rmtree(self.c); self.c = make(self.d, "c", False, psm=(0, 3)); put(self.c + "/run.out", "[psm] device: x\n")
        shutil.rmtree(self.d + "/k"); self.fails(make(self.d, "k", True, lib="keel_gpu.dylib", psm=(0, 3)), "INVALID PAIR: no '[psm] live builds' line in the control")

    def test_kk_runs_still_use_the_kk_archive_rule(self):
        v, rules = self.judge(make(self.d, "k", True, lib="keel_gpu.dylib"))
        self.assertNotIn("psm:", [r for r in rules if "shader" in r.name][0].detail)

    def test_picture_uses_the_aa_spread_for_timing_only_differences(self):
        # control vs A/A already differ (timing): the candidate, differing the same way, is inside the spread
        aa = make(self.d, "aa", False, noise=40)
        k = make(self.d, "k", True, noise=40, lib="keel_gpu.dylib")
        v, rules = self.judge(k, aa=aa); self.assertEqual(self.status(rules)["picture"], "PASS", [r.line() for r in rules])
        # a candidate worse than the A/A spread fails
        shutil.rmtree(k); k = make(self.d, "k", True, noise=200, lib="keel_gpu.dylib")
        v, rules = self.judge(k, aa=aa); self.assertEqual(self.status(rules)["picture"], "FAIL")
        # no A/A and a high correlation: still a pass
        shutil.rmtree(k); k = make(self.d, "k", True, lib="keel_gpu.dylib")
        self.assertEqual(self.status(self.judge(k)[1])["picture"], "PASS")

    def test_memory_slack_from_the_aa_spread_with_its_reason(self):
        aa = make(self.d, "aa", False, peak=9500)                                    # two runs of one library differ by 500 MiB
        k = make(self.d, "k", True, peak=9400, lib="keel_gpu.dylib")
        v, rules = self.judge(k, aa=aa)
        r = [r for r in rules if "memory" in r.name][0]; self.assertEqual(r.status, "PASS"); self.assertIn("control-vs-A/A spread 500 MiB", r.detail)
        shutil.rmtree(k); k = make(self.d, "k", True, peak=9600, lib="keel_gpu.dylib")
        self.assertEqual([r for r in self.judge(k, aa=aa)[1] if "memory" in r.name][0].status, "FAIL")      # +600 > 500
        self.assertEqual([r for r in self.judge(k, aa=aa, mem_slack_mib=700)[1] if "memory" in r.name][0].status, "PASS")  # explicit slack wins when larger
        self.assertEqual([r for r in self.judge(k)[1] if "memory" in r.name][0].status, "FAIL")            # no A/A: slack as given (0)
        put(aa + "/run.json", json.dumps({"title": "PPSA00001", "env": {}}))
        self.fails(k, "no peak_footprint_mib in the A/A", aa=aa)

    def test_missing_cpgaps_says_to_set_cp_gap_stats_in_both_arms(self):
        shutil.rmtree(self.c); self.c = make(self.d, "c", False, envx={"KYTY_CP_GAP_STATS": "0"}); put(self.c + "/run.out", "Launch phase: x\n" + ARCH % 0 + "\n")
        k = make(self.d, "k", True, lib="keel_gpu.dylib")
        self.fails(k, "set KYTY_CP_GAP_STATS=1 in BOTH arms")
        shutil.rmtree(self.c); self.c = make(self.d, "c", False, envx={"KYTY_CP_GAP_STATS": "1"}); put(self.c + "/run.out", "Launch phase: x\n" + ARCH % 0 + "\n")
        v, rules = self.judge(k); self.assertNotIn("BOTH arms", [r for r in rules if "frame" in r.name][0].detail)

    # ---- 2026-12-13: several A/A runs, moment-matched pictures, memory floor ----
    def dumps(self, run, shifts, other=None):
        """Rewrite the 4 dumps of a run: dump i is the base picture shifted by shifts[i]; 'other' marks dumps of a different scene."""
        for i, sh in enumerate(shifts):
            fn = (lambda x, y, sh=sh: ((x * 3 + y * 11 + sh * 50) % 256,) * 3) if other and i in other else (lambda x, y, sh=sh: pic(x, y, sh))
            put(run + "/frames/f_%d.bmp" % (15 * (i + 1)), bmp.make_bmp(32, 24, fn), "wb")

    def test_picture_skips_dumps_from_different_game_moments(self):
        # dumps 0,1 are different moments in every run (control-class runs disagree: loads); dumps 2,3 the same moment
        aa1, aa2 = make(self.d, "aa1", False), make(self.d, "aa2", False)
        self.dumps(self.c, [0, 0, 0, 0], other=set()); self.dumps(aa1, [0, 0, 0, 0], other={0}); self.dumps(aa2, [0, 0, 0, 0], other={0, 1})
        k = make(self.d, "k", True, lib="keel_gpu.dylib"); self.dumps(k, [0, 0, 0, 0])
        v, rules = self.judge(k, aa=[aa1, aa2], min_pairs=2)
        r = [r for r in rules if r.name == "3 picture"][0]; self.assertEqual(r.status, "PASS", r.line()); self.assertIn("over 2 pairs", r.detail)
        self.assertIn("2 A/A runs", r.detail)
        # a candidate off on the matched dumps fails even though the unmatched ones are ignored
        self.dumps(k, [0, 0, 40, 40]); self.assertEqual(self.status(self.judge(k, aa=[aa1, aa2], min_pairs=2)[1])["picture"], "FAIL")

    def test_picture_without_enough_matched_dumps_is_incomplete_not_fail(self):
        aa1, aa2 = make(self.d, "aa1", False), make(self.d, "aa2", False)
        self.dumps(aa1, [0, 0, 0, 0], other={0, 1, 2}); self.dumps(aa2, [0, 0, 0, 0], other={1, 2, 3})
        k = make(self.d, "k", True, lib="keel_gpu.dylib")
        v, rules = self.judge(k, aa=[aa1, aa2], min_pairs=2)
        self.assertEqual(self.status(rules)["picture"], "SKIP"); self.assertEqual(v, "INCOMPLETE")
        self.assertIn("different game moments", [r for r in rules if r.name == "3 picture"][0].detail)

    def test_picture_floor_is_the_worst_control_class_pair(self):
        # control vs aa1 identical, aa2 shifted: the worst pair (control vs aa2) sets a low floor that a similarly shifted candidate meets
        aa1, aa2 = make(self.d, "aa1", False), make(self.d, "aa2", False, noise=40)
        k = make(self.d, "k", True, noise=40, lib="keel_gpu.dylib")
        self.assertEqual(self.status(self.judge(k, aa=[aa1, aa2])[1])["picture"], "PASS")
        self.assertEqual(self.status(self.judge(k, aa=aa1)[1])["picture"], "FAIL")      # with only the identical A/A run the same candidate fails

    def test_aa_option_repeats_and_perf_memory_use_the_widest_aa(self):
        pos, o = G.parse(["a", "b", "--aa", "x", "--aa", "y"]); self.assertEqual(o["aa"], ["x", "y"])
        aa1, aa2 = make(self.d, "aa1", False, wall=16.1, peak=9010), make(self.d, "aa2", False, wall=16.8, peak=9300)
        k = make(self.d, "k", True, wall=16.8, peak=9290, lib="keel_gpu.dylib")
        v, rules = self.judge(k, title="PPSA21567", aa=[aa1, aa2])
        st = self.status(rules); self.assertEqual((st["time"], st["memory"]), ("PASS", "PASS"), [r.line() for r in rules])

    def test_memory_floor_is_small_but_not_zero(self):
        self.assertEqual(self.status(self.judge(make(self.d, "k", True, peak=9010, lib="keel_gpu.dylib"))[1])["memory"], "PASS")   # +10 <= 16
        shutil.rmtree(self.d + "/k"); self.assertEqual(self.status(self.judge(make(self.d, "k", True, peak=9030, lib="keel_gpu.dylib"))[1])["memory"], "FAIL")
        shutil.rmtree(self.d + "/k"); aa = make(self.d, "aa", False, peak=9052)                                                    # A/A delta 52 > floor
        self.assertEqual(self.status(self.judge(make(self.d, "k", True, peak=9040, lib="keel_gpu.dylib"), aa=aa)[1])["memory"], "PASS")

    def test_psm_census_without_kk_archive_line_passes_and_live_build_fails(self):
        shutil.rmtree(self.c); self.c = make(self.d, "c", False, psm=(0, 6))
        extra = "[psm] cache: shaders store=376 live=0 failed=0; pipelines store=343 live=0 failed=0; kernels store=59 live=0 failed=0; known=2413 prepared=2407/2413"
        k = make(self.d, "k", True, lib="keel_gpu.dylib", psm=(0, 6), extra=extra)
        v, rules = self.judge(k); self.assertEqual(self.status(rules)["shadergate"], "PASS")
        shutil.rmtree(k); self.fails(make(self.d, "k", True, lib="keel_gpu.dylib", psm=(1, 6), extra=extra), "built 1 shaders/pipelines live")
        bad = extra.replace("pipelines store=343 live=0 failed=0", "pipelines store=343 live=0 failed=2")
        shutil.rmtree(self.d + "/k"); self.fails(make(self.d, "k", True, lib="keel_gpu.dylib", psm=(0, 6), extra=bad), "failed 2")


if __name__ == "__main__":
    unittest.main()
