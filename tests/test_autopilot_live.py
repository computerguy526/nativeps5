#!/usr/bin/env python3
"""Tests for tools/autopilot_live.py + autopilot_run --live with a fake host/runner. Synthetic run dirs; no game data, no ssh."""
import json, os, re, sys, tempfile, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import autopilot_run as A  # noqa: E402
import autopilot_live as LV  # noqa: E402
import crash_classify as C  # noqa: E402

H1 = ("nps5 crash report v1\nsignal: 10 (SIGBUS)\nreason: memory fault in guest code\nguest_rip: 0x1000100\nfault_class: unmapped guest address\n"
      "fault_addr: 0x%s\nfault_guest_addr: 0x76d2021600\n")
H3 = "nps5 crash report v1\nsignal: 10 (SIGBUS)\nreason: memory fault in guest code\nfault_class: guest image\nfault_range_name: image\n"
X1 = "nps5 crash report v1\nsignal: 6 (SIGABRT)\nreason: abort()\ncxx_exception: std::runtime_error: VideoOut: invalid output handle\n"
LIVE = ("TST1\tlocal\trunner {tag} {env}\t/rd/{tag}\t/LOCK\t[T]ST1\t/owner\t150\ttrue\n")


class FakeHost:
    """Scripted host: `crashes` = crash.txt text per launched run (None = no crash)."""
    def __init__(self, crashes, lock="", ps="", remote_names=(), wall=None, power_rc=0):
        self.crashes, self.lock, self.ps, self.names, self.launches, self.power_rc = list(crashes), lock, ps, list(remote_names), [], power_rc
        self.cur = None; self.cmds = []

    def run(self, cmd, timeout=60):
        self.cmds.append(cmd)
        if cmd.startswith("cat /LOCK"):
            return 0, self.lock
        if cmd.startswith("ps -axo"):
            return 0, self.ps
        if cmd.startswith("cat /owner"):
            return 0, ""
        if cmd == "true":
            return self.power_rc, ""
        if cmd.startswith("ls /rd"):
            return 0, "\n".join(self.names)
        if "set -C" in cmd:
            if self.lock:
                return 1, ""
            self.lock = "autopilot-TST1 now"; return 0, ""
        if cmd.startswith("grep -q"):
            self.lock = ""; return 0, ""
        if cmd.startswith("nohup"):
            self.launches.append(cmd)
            self.cur = self.crashes.pop(0) if self.crashes else None
            tag = re.search(r"runner (ap\d+)", cmd).group(1)
            self.names.append(tag)
            return 0, "4242\n"
        if cmd.startswith("kill -0"):
            return 1, ""
        if cmd.startswith("kill "):
            return 0, ""
        if "crash.txt" in cmd:
            return 0, self.cur or ""
        if "last.log" in cmd:
            return 0, "log line\n"
        return 0, ""


class Live(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.runs = os.path.join(self.t, "runs"); os.makedirs(self.runs)
        self.titles = os.path.join(self.t, "titles.tsv"); self.livef = os.path.join(self.t, "live.tsv")
        self.applied = os.path.join(self.t, "applied.tsv")
        open(self.titles, "w").write("TST1\t%s\t%s\t-\t-\t%s\ttool run TST1 --tag {tag} {env}\n" % (self.runs, self.t, self.applied))
        open(self.livef, "w").write(LIVE)
        self._lint, self._stamp = A.lint_gate, A.S.check_file
        A.lint_gate = lambda *a: (0, ["fake PASS"])
        A.S.check_file = lambda p: (3, ["no stamp"])
        self.hist("h1", H1 % "1000000001")
        self.searches = []
        self.out = []

    def tearDown(self):
        A.lint_gate, A.S.check_file = self._lint, self._stamp

    def hist(self, name, crash):
        d = os.path.join(self.runs, name); os.makedirs(d)
        open(os.path.join(d, "crash.txt"), "w").write(crash)
        t = 1000 + len(os.listdir(self.runs))
        os.utime(os.path.join(d, "crash.txt"), (t, t))

    def args(self, **kw):
        a = types.SimpleNamespace(title="TST1", titles=self.titles, live_table=self.livef, state=os.path.join(self.t, "st.json"), dry_run=False,
                                  upto=None, runs_dir=None, applied="", hle_report=None, stamp=None, registry=C.DEFAULT_REGISTRY,
                                  allow_title_scope=False, cap=3, json=False, live=True, max_runs=4, no_launch=False)
        a.__dict__.update(kw)
        return a

    def go(self, host, **kw):
        def search(terms):
            self.searches.append(terms); return {"terms": terms, "notes": [], "hits": []}
        notes = []
        code = A.run_live(self.args(**kw), host=host, search=search, notes=lambda *x: notes.append(x), poll=0, log=self.out.append)
        self.notes = notes
        return code

    def state(self):
        return json.load(open(os.path.join(self.t, "st.json")))

    def test_crash_sequence_applies_switches_then_stops_on_code_fix(self):
        h = FakeHost([H3, X1])
        code = self.go(h)
        self.assertEqual(code, 1)
        st = self.state()
        self.assertEqual(len(h.launches), 2)
        self.assertIn("--env NPS5_PTHREAD_SELF_GUEST=1", h.launches[0])
        self.assertIn("NPS5_QMP_IMAGE=1", h.launches[1])
        self.assertIn("NPS5_HAPTICS=0", h.launches[0]); self.assertIn("KYTY_FLIGHTREC=1", h.launches[0])
        self.assertEqual(st["applied"], {"NPS5_PTHREAD_SELF_GUEST": "1", "NPS5_QMP_IMAGE": "1"})
        self.assertEqual([r["tag"] for r in st["runs"]], ["ap1", "ap2"])
        self.assertEqual([r.get("class") for r in st["runs"]], ["H3", "X1"])
        self.assertIn("code fix", st["stop_reason"])
        self.assertTrue(any(u["trigger"] == "stop:X1" for u in st["upstream"]))
        self.assertIn("VideoOut: invalid output handle", self.searches[-1])
        self.assertEqual(h.lock, "")  # LOCK released
        self.assertEqual(len(self.notes), 1)

    def test_progress_stops_and_reports(self):
        h = FakeHost([None])
        code = self.go(h)
        # the fake run is instantaneous (wall 0): a crash-less early end is "unknown failure", not progress
        self.assertEqual(code, 1)
        self.assertIn("without crash.txt", self.state()["stop_reason"])
        LV_wait = LV.launch_and_wait
        LV.launch_and_wait = lambda *a, **k: {"pid": 1, "wall": 151.0, "timed_out": False}
        try:
            import shutil; shutil.rmtree(os.path.join(self.runs, "ap1"))
            h2 = FakeHost([None]); st = os.path.join(self.t, "st2.json")
            self.assertEqual(self.go(h2, state=st), 0)
            self.assertIn("PROGRESS", json.load(open(st))["stop_reason"])
        finally:
            LV.launch_and_wait = LV_wait

    def test_max_runs_and_class_cap(self):
        h = FakeHost([H3, H3])
        code = self.go(h, max_runs=1)
        self.assertEqual(code, 1)
        self.assertIn("--max-runs 1", self.state()["stop_reason"])
        self.assertEqual(len(h.launches), 1)
        # class retry cap from the persistent state
        st = LV.State(os.path.join(self.t, "st.json")); st.d["retries"]["H3"] = 3; st.d["stop_reason"] = None; st.save()
        self.assertEqual(self.go(FakeHost([]), max_runs=4), 1)
        self.assertTrue("run cap" in self.state()["stop_reason"] or "code fix" in self.state()["stop_reason"])

    def test_lock_and_process_refusal(self):
        h = FakeHost([H3], lock="wolverine-pass4 Fri")
        self.assertEqual(self.go(h), 2)
        self.assertIn("LOCK", self.state()["stop_reason"]); self.assertEqual(h.launches, [])
        h = FakeHost([H3], ps="123 05:00 /x/TST1 game")
        self.assertEqual(self.go(h), 2)
        self.assertIn("process of the title is live", self.state()["stop_reason"])
        h = FakeHost([H3], power_rc=1)
        self.assertEqual(self.go(h), 2)
        self.assertIn("High Power", self.state()["stop_reason"]); self.assertEqual(h.launches, [])

    def test_no_launch_plans_only(self):
        h = FakeHost([H3])
        self.assertEqual(self.go(h, no_launch=True), 0)
        self.assertEqual(h.launches, [])
        self.assertTrue(any("NO-LAUNCH plan: tag ap1" in o for o in self.out))

    def test_unknown_class_stops_with_upstream(self):
        self.hist("h2", "nps5 crash report v1\nsignal: 11\nreason: never seen\n")
        h = FakeHost([])
        self.assertEqual(self.go(h), 1)
        self.assertEqual(h.launches, [])
        self.assertTrue(self.searches)

    def test_forbidden_env_and_gate_refusal(self):
        self.assertTrue(LV.check_env({"NPS5_PSM_GUARD_MB": "99999"}))
        self.assertFalse(LV.check_env(dict(LV.BASE_ENV)))
        A.lint_gate = lambda *a: (2, ["FAIL"])
        h = FakeHost([H3])
        self.assertEqual(self.go(h), 2); self.assertEqual(h.launches, [])


class HostRuns(FakeHost):
    """FakeHost that also lists run dirs of the host (newest first) and serves their crash.txt (nested stamp dir or plain)."""
    def __init__(self, hostruns, *a, **k):
        super().__init__(*a, **k)
        self.hostruns = hostruns  # [(tag, crash text or "")], newest first

    def run(self, cmd, timeout=60):
        if cmd.startswith("ls -t "):
            return 0, "\n".join(t for t, _ in self.hostruns)
        if cmd.startswith("for f in "):
            m = re.match(r"for f in /rd/(\S+?)/crash\.txt", cmd)
            return 0, dict(self.hostruns).get(m.group(1), "") if m else ""
        if cmd.startswith("tail -c") and "last.log" in cmd:
            return 0, "newest log\n"
        return super().run(cmd, timeout)


H_NEW = ("nps5 crash report v1\nsignal: 10 (SIGBUS)\nreason: memory fault in guest code\nguest_rip: 0x4416da3\n"
         "fault_class: guest null guard (null or near-null guest pointer)\nfault_addr: 0x10000000008\nfault_guest_addr: 0x8\n")


class SyncAndFixed(Live):
    def test_newest_manual_run_on_the_host_is_the_state_not_the_old_crash(self):
        # stale local state: last crash X1, class H3 retried 3 times (cap) -> without the sync the loop would stop on the cap
        self.hist("h2", X1)
        st = LV.State(os.path.join(self.t, "st.json")); st.d["retries"]["X1"] = 3; st.d["runs"].append({"tag": "h2", "class": "X1"}); st.save()
        h = HostRuns([("m9", H_NEW), ("h2", X1)], [])
        self.go(h, no_launch=True)
        self.assertTrue(any("SYNC m9" in o for o in self.out))
        self.assertTrue(os.path.exists(os.path.join(self.runs, "m9", "crash.txt")))
        self.assertEqual(open(os.path.join(self.runs, "m9", "stderr.txt")).read(), "newest log\n")  # log only for the newest run
        s = self.state()
        self.assertEqual(s["runs"][-1]["tag"], "m9")
        self.assertFalse(any("run cap" in (s.get("stop_reason") or "") for _ in [0]))
        self.assertTrue(any("m9" in o for o in self.out) or s["stop_reason"])
        # the decision starts from m9 (class of H_NEW), not from h2
        self.assertEqual(s["runs"][-1].get("class"), C.classify([os.path.join(self.runs, "m9")], {}, C.load_registry(C.DEFAULT_REGISTRY),
                                                                C.default_roots(types.SimpleNamespace(anyps5=None, kyty=None, ours=[])))["class"])

    def test_blocker_moved_clears_old_retry_counts(self):
        self.hist("h2", H1 % "1000000002")
        st = LV.State(os.path.join(self.t, "st.json")); st.d["retries"]["H1"] = 3; st.d["runs"].append({"tag": "h2", "class": "H1"}); st.save()
        h = HostRuns([("m9", H3)], [])
        self.go(h, no_launch=True)
        self.assertTrue(any("blocker moved H1 -> H3" in o for o in self.out), self.out)
        self.assertEqual(self.state()["retries"], {})

    def test_known_tags_are_not_resynced(self):
        h = HostRuns([("h1", H1 % "1")], [])
        self.go(h, no_launch=True)
        self.assertFalse(any("SYNC" in o for o in self.out))

    def test_hand_saved_crash_file_counts_as_the_run(self):
        open(os.path.join(self.runs, "m5-crash.txt"), "w").write(H3)
        h = HostRuns([("m5", H3)], [])
        self.go(h, no_launch=True)
        self.assertFalse(any("SYNC m5" in o for o in self.out))

    def test_fixed_class_does_not_count_towards_the_cap(self):
        for n in ("h2", "h3", "h4"):
            self.hist(n, H3)
        # trailing streak of 3 H3 runs = the cap (3); a fixed-by row up to h2 leaves a streak of 1 -> the loop goes on
        open(os.path.join(self.t, "autopilot-fixed.tsv"), "w").write("# class\tlast_tag\tcommit\nH3\th2\tabc123\n")
        a = self.args(); a.fixed = {"H3": "h2"}
        d = A.decide("TST1", a)
        self.assertNotIn("run cap", " ".join(d.get("why", [])))
        a.fixed = {}
        d = A.decide("TST1", a)
        self.assertIn("run cap", " ".join(d.get("why", [])))

    def test_newest_hle_report_glob(self):
        d = tempfile.mkdtemp()
        old, new = os.path.join(d, "hle_report-a.txt"), os.path.join(d, "hle_report-b.txt")
        open(old, "w").write("x"); open(new, "w").write("y")
        os.utime(old, (1000, 1000)); os.utime(new, (2000, 2000))
        self.assertEqual(A.newest_glob(os.path.join(d, "hle_report*.txt")), new)
        self.assertEqual(A.newest_glob("/x/plain.txt"), "/x/plain.txt")

    def test_nested_crash_dir_and_log_column(self):
        h = HostRuns([], [])
        cmds = []
        h.run = lambda cmd, timeout=60, _c=cmds: (_c.append(cmd) or (0, "")) 
        live = LV.load_live("TST1", self.livef); live["log"] = "$HOME/a b/logs/last.log"
        LV.mirror_run(live, h, "t1", self.runs, {})
        self.assertTrue(any("/rd/t1/*/crash.txt" in c for c in cmds))
        self.assertTrue(any('"$HOME/a b/logs/last.log"' in c for c in cmds))


class Parts(unittest.TestCase):
    def test_state_roundtrip_and_import(self):
        d = tempfile.mkdtemp()
        tsv = os.path.join(d, "a.tsv")
        open(tsv, "w").write("# c\nwv1\t\nwv5\tNPS5_PTHREAD_SELF_GUEST=1\nwv8\tNPS5_PTHREAD_SELF_GUEST=1 NPS5_QMP_IMAGE=1\n")
        s = LV.State(os.path.join(d, "x", "s.json"))
        self.assertTrue(s.import_applied(tsv)); self.assertFalse(s.import_applied(tsv))
        s.d["retries"]["H1"] = 2; s.save()
        s2 = LV.State(os.path.join(d, "x", "s.json"))
        self.assertEqual(s2.d["applied"], {"NPS5_PTHREAD_SELF_GUEST": "1", "NPS5_QMP_IMAGE": "1"})
        self.assertEqual(s2.d["retries"], {"H1": 2}); self.assertTrue(s2.d["imported_applied"]); self.assertEqual(s2.tags(), {"wv1", "wv5", "wv8"})

    def test_tag_allocation_unique(self):
        d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "ap2")); os.makedirs(os.path.join(d, "wv9"))
        s = LV.State(os.path.join(d, "s.json")); s.d["runs"].append({"tag": "ap4"})
        h = FakeHost([], remote_names=["ap7", "wv1"])
        self.assertEqual(LV.alloc_tag(s, d, h, "/rd"), "ap8")
        self.assertEqual(LV.alloc_tag(LV.State(os.path.join(d, "n.json")), None), "ap1")


if __name__ == "__main__":
    unittest.main()
