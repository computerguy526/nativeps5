#!/usr/bin/env python3
"""Tests for tools/nid_match.py. Synthetic symbol names and trees only (no game data)."""
import os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import nid_match as N  # noqa: E402


def write(root, rel, text):
    p = os.path.join(root, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write(text)


class NidMatch(unittest.TestCase):
    def test_compute_shape(self):
        n = N.compute_nid("sceFooBarBaz")
        self.assertEqual(len(n), 11)
        self.assertRegex(n, r"^[A-Za-z0-9+\-]{11}$")
        self.assertNotEqual(n, N.compute_nid("sceFooBarBaq"))

    def test_known_vector(self):
        # published public NIDs (libkernel): checks suffix, byte order and alphabet
        self.assertEqual(N.compute_nid("scePthreadAttrSetguardsize"), "El+cQ20DynU")
        self.assertEqual(N.compute_nid("sceKernelFchmod"), "UtszJWHrDcA")

    def test_parse_report(self):
        t = ("## libSceFoo (2)\n  %s#Q#R\trelocs=1\n  %s#F#G              -> sceBar\trelocs=1\n"
             "## libx (1)\n  aaaaaaaaaaa#A#B\trelocs=2\nImports: 3\n") % ("A" * 11, "B" * 11)
        it = N.parse_report(t)
        self.assertEqual([(i[0], i[1], i[2]) for i in it],
                         [("A" * 11, "libSceFoo", None), ("B" * 11, "libSceFoo", "sceBar"), ("aaaaaaaaaaa", "libx", None)])

    def test_match_three_sources_and_stale(self):
        with tempfile.TemporaryDirectory() as d:
            any_, kyty, ours = (os.path.join(d, x) for x in ("any", "kyty", "ours"))
            write(any_, "core/libs/Export.cpp", "int sceSynthOne(int a) { return a; }\n")
            write(kyty, "src/libs/lib.cpp", '  LIB_FUNC("%s", Lib::TwoImpl);\n' % N.compute_nid("sceSynthTwo"))
            write(ours, "pkg/shims.go", 'var names = []string{\n\t"sceSynthThree",\n}\nfunc shim_sceSynthFour() {}\n')
            rep = os.path.join(d, "r.txt")
            names = ["sceSynthOne", "sceSynthTwo", "sceSynthThree", "sceSynthFour", "sceSynthNone"]
            open(rep, "w").write("## libSynth (5)\n" + "".join("  %s#A#B\trelocs=1\n" % N.compute_nid(n) for n in names))
            res = {r["nid"]: r for r in N.match(N.parse_report(open(rep).read()),
                                                [("anyps5", any_), ("kyty", kyty), ("ours", ours)])}
            st = lambda n: res[N.compute_nid(n)]["status"]
            self.assertEqual(st("sceSynthOne"), "MATCH")
            self.assertEqual(res[N.compute_nid("sceSynthOne")]["hits"][0]["source"], "anyps5")
            self.assertEqual(st("sceSynthTwo"), "MATCH")
            self.assertEqual(res[N.compute_nid("sceSynthTwo")]["hits"][0]["via"], "nid")
            self.assertEqual(st("sceSynthThree"), "STALE")
            self.assertEqual(st("sceSynthFour"), "STALE")   # shim_ prefix stripped
            self.assertEqual(st("sceSynthNone"), "UNMATCHED")
            self.assertEqual(res[N.compute_nid("sceSynthOne")]["name"], "sceSynthOne")
            self.assertEqual(N.main([rep, "--anyps5", any_, "--fail-unmatched"]), 2)


if __name__ == "__main__":
    unittest.main()
