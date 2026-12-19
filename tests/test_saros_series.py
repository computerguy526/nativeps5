import json, os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import saros_series_summary as S


def make(root, tag, lib, wall, live_lines=()):
    d = os.path.join(root, tag); os.makedirs(d)
    log = os.path.join(d, "out.log")
    with open(log, "w") as f:
        f.write("CpGaps 40s: frames 100 wall 99.00 ms/frame | commit 9.0 | gap 90.0 = x 1.0 (1%)\n")   # before the steady window
        for s in (110, 130):
            f.write("CpGaps %ds: frames 100 wall %.2f ms/frame | commit 5.50 (800 draws/f) | gap 1.0 = idle 1.0 (50%%)\n" % (s, wall))
        for l in live_lines:
            f.write(l + "\n")
    json.dump({"verdict": "DONE_FIXED", "rc": 0, "env": {"NPS5_KYTY_GPU_LIB": lib}, "timings": {"peak_footprint_mib": 9000},
               "logs": {"out": log}}, open(os.path.join(d, "run.json"), "w"))


LA, LB = "/x/kyty-ssA/build-arm64/kyty_gpu_psm.dylib", "/x/kyty-ssB/build-arm64/kyty_gpu_psm.dylib"


class Summary(unittest.TestCase):
    def test_arms_delta_and_live(self):
        with tempfile.TemporaryDirectory() as r:
            make(r, "a1", LA, 20.0, ["[psm] live builds 10s: 3 (shaders 1 pipelines 2 kernels 0), 7 since the start",
                                     "[psm] live builds 10s: 0 (shaders 0 pipelines 0 kernels 0), 7 since the start"])
            make(r, "b1", LB, 18.0, ["[psm] live builds 10s: 0 (shaders 0 pipelines 0 kernels 0), 0 since the start"])
            make(r, "a2", LA, 20.4)
            text, rows = S.summarize(r, LA, LB, 100, [("a1", "A"), ("b1", "B"), ("a2", "A")])
            self.assertEqual(rows[0]["gaps"]["wall"], 20.0)           # the 40 s window is not steady
            self.assertEqual(rows[0]["live"], 7)
            self.assertEqual(rows[1]["live"], 0)
            self.assertIsNone(rows[2]["live"])
            self.assertNotIn("WRONG LIB", text)
            self.assertIn("B against A: -10.9 %", text)
            self.assertIn("outside noise", text)
            self.assertIn("live builds in scored runs: a1=7", text)

    def test_wrong_lib_is_flagged(self):
        with tempfile.TemporaryDirectory() as r:
            make(r, "b1", LA, 20.0)
            make(r, "a1", LB, 20.0)
            text, _ = S.summarize(r, LA, LB, 100, [("b1", "B"), ("a1", "A")])
            self.assertEqual(text.count("WRONG LIB"), 2)

    def test_missing_run(self):
        with tempfile.TemporaryDirectory() as r:
            make(r, "b1", LB, 20.0)
            text, _ = S.summarize(r, LA, LB, 100, [("b1", "B"), ("nope", "A")])
            self.assertIn("nope arm A: NO run.json", text)
            self.assertIn("live builds in scored runs: none", text)

    def test_cli_rejects_bad_spec(self):
        p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts/saros_series_summary.py"), "--runs", "/nonexistent",
                            "--lib-a", "a", "--lib-b", "b", "tag"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
