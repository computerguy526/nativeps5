#!/usr/bin/env python3
"""Tests for tools/upstream_search.py on a synthetic git repo."""
import os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import upstream_search as U  # noqa: E402


def g(d, *a):
    subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t"] + list(a), check=True, capture_output=True)


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        g(self.d, "init", "-q")
        open(os.path.join(self.d, "vo.cpp"), "w").write("int a;\nvoid sceVideoOutOpen() {}\n")
        g(self.d, "add", "."); g(self.d, "commit", "-q", "-m", "VideoOut: fix sceVideoOutOpen handle for PPSA00000")

    def test_hits(self):
        r = U.search(["sceVideoOutOpen", "nomatchxyz"], {"Fake": self.d}, fetch=False)
        self.assertIn(("commit", "sceVideoOutOpen"), {(h["kind"], h["term"]) for h in r["hits"]})
        src = [h for h in r["hits"] if h["kind"] == "source"][0]
        self.assertEqual((src["file"], src["line"]), ("vo.cpp", 2))
        self.assertFalse([h for h in r["hits"] if h["term"] == "nomatchxyz"])
        self.assertIn("Fake", U.render(r))

    def test_title_id_in_commit(self):
        r = U.search(["PPSA00000"], {"Fake": self.d}, fetch=False)
        self.assertTrue(any(h["kind"] == "commit" for h in r["hits"]))

    def test_missing_repo_and_fetch_note(self):
        r = U.search(["x"], {"Gone": "/nonexistent/zz"}, fetch=False)
        self.assertIn("no clone", r["notes"][0])
        self.assertTrue(U.maybe_fetch(self.d, 24).startswith("fetch"))  # no remote: soft note, no exception

    def test_extract_terms(self):
        txt = "reason: x\nhle_function: sceFooBar\ncxx_exception: std::runtime_error: VideoOut: invalid output handle\nunresolved import sceBazQux (NID abc)\n"
        t = U.extract_terms(txt, "PPSA03671")
        for w in ("sceFooBar", "VideoOut: invalid output handle", "sceBazQux", "PPSA03671"):
            self.assertIn(w, t)


if __name__ == "__main__":
    unittest.main()
