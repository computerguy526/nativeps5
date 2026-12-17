#!/usr/bin/env python3
"""scripts/gates/keel_rehearse.py: the offline plan rehearsal of every shipped Metal title, its JSON, and the gate reading it."""
import contextlib, importlib.util, io, json, os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.join(HERE, "..")
def load(n, p):
    s = importlib.util.spec_from_file_location(n, os.path.join(REPO, p)); m = importlib.util.module_from_spec(s); sys.modules[n] = m; s.loader.exec_module(m); return m
R = load("keel_rehearse_t", "scripts/gates/keel_rehearse.py"); G = load("keel_gate_r", "scripts/gates/keel_gate.py")


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
        self.lib = os.path.join(self.d, "keel_gpu.dylib")
        with open(self.lib, "w") as f: f.write("x")

    def run_(self, *a):
        with contextlib.redirect_stdout(io.StringIO()) as o: rc = R.main(list(a))
        return rc, o.getvalue()

    def test_every_shipped_metal_title_passes_with_the_library_there(self):
        out = os.path.join(self.d, "r.json"); rc, text = self.run_("--lib", self.lib, "--out", out)
        self.assertEqual(rc, 0, text); doc = json.load(open(out)); self.assertTrue(doc["ok"])
        names = [s["name"] for s in doc["stages"]]; self.assertGreaterEqual(len(names), 5); self.assertEqual(names[-1], "library")
        self.assertEqual(G.check_rehearsal(out).status, "PASS")

    def test_a_missing_library_fails_the_rehearsal_and_the_gate_rule(self):
        out = os.path.join(self.d, "r.json"); rc, text = self.run_("--lib", os.path.join(self.d, "nope.dylib"), "--out", out)
        self.assertEqual(rc, 1); self.assertIn("FAIL   library", text); self.assertEqual(G.check_rehearsal(out).status, "FAIL")
        self.assertEqual(self.run_("--out", out)[0], 1)                                  # no --lib at all

    def test_one_title_and_unknown_title(self):
        rc, text = self.run_("--lib", self.lib, "--title", "PPSA28997"); self.assertEqual(rc, 0); self.assertEqual(len(text.strip().splitlines()), 2)
        rc, text = self.run_("--lib", self.lib, "--title", "PPSA99999"); self.assertEqual(rc, 1); self.assertIn("PPSA99999", text)

    def test_a_kyty_library_name_is_a_failed_stage(self):
        bad = os.path.join(self.d, "kyty_gpu_psm.dylib")
        with open(bad, "w") as f: f.write("x")
        rc, text = self.run_("--lib", bad, "--title", "PPSA28997"); self.assertEqual(rc, 1); self.assertIn("keel_gpu*.dylib", text)

    def test_usage_and_queue(self):
        with contextlib.redirect_stderr(io.StringIO()): self.assertEqual(self.run_("--bogus")[0], 2); self.assertEqual(self.run_("--lib")[0], 2)
        rc, text = self.run_("--queue"); self.assertEqual(rc, 0); self.assertIn("box 3", text); self.assertIn("keel_gate.py", text)

    def test_gate_rule_with_a_bad_file(self):
        p = os.path.join(self.d, "x.json")
        with open(p, "w") as f: f.write("not json")
        self.assertEqual(G.check_rehearsal(p).status, "FAIL"); self.assertEqual(G.check_rehearsal(None).status, "SKIP")


if __name__ == "__main__":
    unittest.main()
