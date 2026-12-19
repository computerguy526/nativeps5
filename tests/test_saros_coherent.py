import json, os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import saros_coherent_summary as S

UEC = "r.Nanite.PersistentThreadsCulling=%d,r.RayTracing.Enable=0"


def make(root, tag, ptc, words, wall, loops_line=None):
    d = os.path.join(root, tag); os.makedirs(d)
    log = os.path.join(d, "out.log")
    with open(log, "w") as f:
        f.write("CpGaps 40s: frames 100 wall 99.00 ms/frame | commit 9.0 | gap 90.0 = x 1.0 (1%)\n")   # before the steady window
        for s in (110, 130):
            f.write("CpGaps %ds: frames 100 wall %.2f ms/frame | commit 5.50 (800 draws/f) | gap 1.0 = idle 1.0 (50%%)\n" % (s, wall))
        if loops_line:
            f.write(loops_line + "\n")
    env = {"NPS5_UECVAR_SET": UEC % ptc}; env.update(words)
    json.dump({"verdict": "DONE_FIXED", "rc": 0, "env": env, "timings": {"peak_footprint_mib": 9000}, "logs": {"out": log}},
              open(os.path.join(d, "run.json"), "w"))


B_WORDS = {"KYTY_INDIRECT_COHERENT": "1", "KYTY_COHERENT_BDA_ATOMIC": "1", "KYTY_COHERENT_BUFFER_ATOMIC": "1", "NPS5_PSM_LOOP_COUNT": "1"}


class Summary(unittest.TestCase):
    def test_arms_and_delta(self):
        with tempfile.TemporaryDirectory() as r:
            make(r, "a1", 0, {"NPS5_PSM_LOOP_COUNT": "1"}, 20.0)
            make(r, "b1", 1, B_WORDS, 18.0, "[psm] loops: ran out: threads 0, swaps 0, in 0 of 57 kernels | most work 2^37.2")
            make(r, "a2", 0, {"NPS5_PSM_LOOP_COUNT": "1"}, 20.4)
            text, rows = S.summarize(r, "/x/kyty_gpu_psm.dylib", "abcd", 100, [("a1", "A"), ("b1", "B"), ("a2", "A")])
            self.assertIn("LIB sha256_16=abcd kyty_gpu_psm.dylib", text)
            self.assertEqual(rows[0]["gaps"]["wall"], 20.0)           # the 40 s window is not steady
            self.assertEqual(rows[1]["loops"], (0, 0, 0, 57))
            self.assertNotIn("WRONG ARM", text)
            self.assertIn("B against A: -10.9 %", text)
            self.assertIn("outside noise", text)

    def test_wrong_arm_is_flagged(self):
        with tempfile.TemporaryDirectory() as r:
            make(r, "b1", 0, B_WORDS, 20.0)                            # B words but persistent culling off
            make(r, "a1", 0, {"KYTY_COHERENT_BDA_ATOMIC": "1"}, 20.0)  # A with a coherent word
            text, _ = S.summarize(r, "l", "s", 100, [("b1", "B"), ("a1", "A")])
            self.assertEqual(text.count("WRONG ARM"), 2)

    def test_missing_run_and_cut_kernels(self):
        with tempfile.TemporaryDirectory() as r:
            make(r, "b1", 1, B_WORDS, 20.0, "[psm] loops:   cs 0123456789abcdef ran out: threads 4096, swaps 0; most 2626 iterations")
            text, rows = S.summarize(r, "l", "s", 100, [("b1", "B"), ("nope", "A")])
            self.assertEqual(rows[0]["cut_kernels"], 1)
            self.assertIn("nope arm A: NO run.json", text)

    def test_cli_rejects_bad_spec(self):
        p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts/saros_coherent_summary.py"), "--runs", "/nonexistent",
                            "--lib", "l", "--lib-sha", "s", "tag"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
