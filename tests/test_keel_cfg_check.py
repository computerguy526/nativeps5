"""scripts/keel_cfg_check.sh locator: only a Kyty tree at the commit components.lock pins is picked up (never a stale
sibling); an explicit KEEL_KYTY_SRC wins; with KEEL_CFG_STRICT=1 no tree is a failure instead of a skip."""
import os, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]


def mkrepo(path, words):
    os.makedirs(os.path.join(path, "src/keel/diag"))
    with open(os.path.join(path, "src/keel/diag/words.inc"), "w") as f:
        f.write(words)
    subprocess.run(["git", "init", "-q", path], check=True)
    subprocess.run(GIT + ["-C", path, "add", "-A"], check=True)
    subprocess.run(GIT + ["-C", path, "commit", "-q", "-m", "x"], check=True)
    return subprocess.check_output(["git", "-C", path, "rev-parse", "HEAD"], text=True).strip()


class Locator(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        # layout: <d>/wt/<tree>/ and <d>/wt/nps5/scripts/ (the script's ../../ is wt/)
        self.wt = os.path.join(self.d, "wt")
        self.nps5 = os.path.join(self.wt, "nps5")
        os.makedirs(os.path.join(self.nps5, "scripts"))
        shutil.copy(os.path.join(ROOT, "scripts/keel_cfg_check.sh"), os.path.join(self.nps5, "scripts"))
        shutil.copy(os.path.join(ROOT, "scripts/keel_cfg_words.py"), os.path.join(self.nps5, "scripts"))
        self.lock = os.path.join(self.d, "components.lock")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def write_lock(self, sha):
        with open(self.lock, "w") as f:
            f.write(f"kyty | GPL-2.0-only | https://example.org/k.git | {'a' * 40} | ${{NPS5_FORK_BASE}}/k | v2.0 | {sha}\n")

    def run_check(self, env=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith("KEEL_")}
        e["KEEL_CFG_LOCATE"] = self.lock
        e.update(env or {})
        # no profiles in the sandbox: the python checker is replaced by a stub that prints the words file it was given
        stub = os.path.join(self.nps5, "scripts/keel_cfg_words.py")
        with open(stub, "w") as f:
            f.write("import sys\nprint('WORDS', sys.argv[2])\n")
        return subprocess.run(["bash", os.path.join(self.nps5, "scripts/keel_cfg_check.sh")], capture_output=True, text=True, env=e)

    def test_pinned_tree_chosen_over_newer_stale_one(self):
        pinned = mkrepo(os.path.join(self.wt, "pinned-kyty"), "A\n")
        mkrepo(os.path.join(self.wt, "v2rc9-kyty"), "B\n")  # the stale/newer-named sibling the old locator picked
        self.write_lock(pinned)
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pinned-kyty/src/keel/diag/words.inc", r.stdout)

    def test_no_pinned_tree_skips_loudly_but_strict_fails(self):
        mkrepo(os.path.join(self.wt, "v2rc9-kyty"), "B\n")
        self.write_lock("b" * 40)
        r = self.run_check()
        self.assertEqual(r.returncode, 0)
        self.assertIn("SKIPPED", r.stderr)
        self.assertNotIn("WORDS", r.stdout)
        r = self.run_check({"KEEL_CFG_STRICT": "1"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL", r.stderr)

    def test_explicit_tree_wins(self):
        pinned = mkrepo(os.path.join(self.wt, "pinned-kyty"), "A\n")
        other = os.path.join(self.wt, "other")
        mkrepo(other, "C\n")
        self.write_lock(pinned)
        r = self.run_check({"KEEL_KYTY_SRC": other})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("other/src/keel/diag/words.inc", r.stdout)

    def test_bringup_commit_wins_over_the_release_pin(self):
        pinned = mkrepo(os.path.join(self.wt, "pinned-kyty"), "A\n")
        bring = mkrepo(os.path.join(self.wt, "bringup-kyty"), "D\n")
        self.write_lock(pinned)
        f = os.path.join(self.d, "components.bringup")
        with open(f, "w") as fh:
            fh.write("# name | commit\nkyty | %s\n" % bring)
        r = self.run_check({"KEEL_CFG_BRINGUP": f})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("bringup-kyty/src/keel/diag/words.inc", r.stdout)
        os.remove(f)  # negative control: no file, the release pin again
        r = self.run_check({"KEEL_CFG_BRINGUP": f})
        self.assertIn("pinned-kyty/src/keel/diag/words.inc", r.stdout)


if __name__ == "__main__":
    unittest.main()
