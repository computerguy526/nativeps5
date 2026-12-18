#!/usr/bin/env python3
"""Tests for tools/autopilot_run.py (dry run). Synthetic run dirs, titles table and registry; no game data."""
import os, sys, tempfile, time, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import autopilot_run as A  # noqa: E402
import crash_classify as C  # noqa: E402

H1 = ("nps5 crash report v1\nsignal: 10 (SIGBUS)\nreason: memory fault in guest code\nguest_rip: 0x1000100\nfault_class: unmapped guest address\n"
      "fault_addr: 0x%s\nfault_guest_addr: 0x76d2021600\n")
H3 = "nps5 crash report v1\nsignal: 10 (SIGBUS)\nreason: memory fault in guest code\nfault_class: guest image\nfault_range_name: image\n"


class Dry(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.runs = os.path.join(self.t, "runs"); os.makedirs(self.runs)
        self.titles = os.path.join(self.t, "titles.tsv")
        open(self.titles, "w").write("TST1\t%s\t%s\t-\t-\t-\ttool run TST1 --tag {tag} {env}\n" % (self.runs, self.t))
        self.n = 0
        self._lint, self._stamp = A.lint_gate, A.S.check_file
        A.lint_gate = lambda *a: (0, ["fake PASS"])
        A.S.check_file = lambda p: (3, ["no stamp"])

    def tearDown(self):
        A.lint_gate, A.S.check_file = self._lint, self._stamp

    def add(self, name, crash):
        d = os.path.join(self.runs, name); os.makedirs(d)
        open(os.path.join(d, "crash.txt"), "w").write(crash)
        self.n += 1
        os.utime(os.path.join(d, "crash.txt"), (time.time() + self.n, time.time() + self.n))

    def go(self, **kw):
        a = types.SimpleNamespace(runs_dir=None, upto=None, applied="", hle_report=None, stamp=None, registry=C.DEFAULT_REGISTRY,
                                  allow_title_scope=False, cap=3, json=False, titles=self.titles)
        a.__dict__.update(kw)
        return A.decide("TST1", a)

    def test_safe_switch_gives_next_command(self):
        self.add("r1", H1 % "1000000001")
        d = self.go()
        self.assertEqual(d["verdict"], "NEXT")
        self.assertEqual(d["command"], "tool run TST1 --tag ap2 --env NPS5_PTHREAD_SELF_GUEST=1")

    def test_env_accumulates(self):
        self.add("r1", H3)
        d = self.go(applied="NPS5_PTHREAD_SELF_GUEST=1")
        self.assertEqual(d["command"], "tool run TST1 --tag ap2 --env NPS5_PTHREAD_SELF_GUEST=1 --env NPS5_QMP_IMAGE=1")

    def test_unknown_class_stops(self):
        self.add("r1", "nps5 crash report v1\nsignal: 11\nreason: never seen\n")
        d = self.go()
        self.assertEqual(d["verdict"], "STOP")
        self.assertIn("unknown", d["why"][0])

    def test_run_cap_counts_trailing_streak(self):
        for i, a in enumerate(("1", "2", "3")):
            self.add("r%d" % i, H1 % ("100000000" + a))
        self.assertEqual(self.go()["verdict"], "STOP")
        self.assertIn("run cap", self.go()["why"][0])
        self.assertEqual(self.go(cap=4)["verdict"], "NEXT")

    def test_applied_switch_that_still_crashes_stops_with_code_fix(self):
        self.add("r1", H1 % "1000000001")
        d = self.go(applied="NPS5_PTHREAD_SELF_GUEST=1")
        self.assertEqual(d["verdict"], "STOP")
        self.assertIn("code fix", d["why"][0])

    def test_unsafe_and_title_scope_not_auto(self):
        self.add("r1", "nps5 crash report v1\nsignal: 10 (SIGBUS)\nreason: memory fault in runtime/HLE code\nhost_symbol: _ZN3Agc26ProbeImportWriteProtection+0x1\n")
        d = self.go()
        self.assertEqual(d["verdict"], "STOP")
        self.assertIn("--allow-title-scope", d["why"][0])
        self.assertEqual(self.go(allow_title_scope=True)["verdict"], "NEXT")

    def test_lint_fail_and_stale_stamp_refuse(self):
        self.add("r1", H3)
        A.lint_gate = lambda *a: (2, ["nids FAIL: STALE"])
        self.assertEqual(self.go()["verdict"], "REFUSED")
        A.lint_gate = lambda *a: (0, ["ok"])
        A.S.check_file = lambda p: (2, ["shim table changed since translate"])
        d = self.go(stamp="/x/bringup.stamp")
        self.assertEqual(d["verdict"], "REFUSED")
        self.assertIn("stale", d["why"][0])

    def test_upto_replays_history(self):
        self.add("r1", H1 % "1000000001"); self.add("r2", H3)
        self.assertEqual(self.go(upto="r1")["classification"]["class"], "H1")
        self.assertEqual(self.go()["classification"]["class"], "H3")

    def test_live_mode_refused(self):
        self.assertEqual(A.main(["TST1"]), 3)


if __name__ == "__main__":
    unittest.main()
