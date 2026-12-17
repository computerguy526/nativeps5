#!/usr/bin/env python3
"""scripts/keel_cfg_words.py on a synthetic checkout: every environment word of the profiles and the preset is registered in the
Keel word table (live, retired or unowned), the generated part is stable, hand-written entries are kept, and a new profile word that
nobody registered fails the check. Also the shipped table, when the Kyty fork's keel branch is at hand (KEEL_KYTY_SRC)."""
import os, re, shutil, subprocess, sys, tempfile, unittest
sys.dont_write_bytecode = True
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
P = "KYTY" + "_"   # spelled apart so that gen_env_switches does not list these synthetic names in the real table
HAND = '''// hand-written
KEEL_WORD(KEEL_DIAG, Bool, "0", "keel", "diagnostics")
KEEL_WORD_RETIRED(%sOLDWORD, "kyty", "gone since the seam")
''' % P
MARK_B = "// keel-cfg-generated-begin: scripts/keel_cfg_words.py, do not edit by hand"
MARK_E = "// keel-cfg-generated-end"


class Words(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="keelcfg.")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for d in ("repo/scripts", "repo/games/PPSA00001", "repo/games/PPSA00002", "repo/titles", "repo/docs", "kyty/src/graphics/psm",
                  "kyty/src/common", "recomp/src", "anyps5/src"):
            os.makedirs(os.path.join(self.tmp, d))
        for f in ("keel_cfg_words.py", "gen_env_switches.py"):
            shutil.copy(os.path.join(ROOT, "scripts", f), os.path.join(self.tmp, "repo", "scripts"))
        self.words = os.path.join(self.tmp, "words.inc")
        self.write("kyty/src/common/a.cpp", 'x = getenv("%sALPHA"); y = getenv("%sBETA");\n' % (P, P))
        self.write("kyty/src/graphics/psm/p.mm", 'z = getenv("%sPSMWORD");\n' % P)
        self.write("recomp/src/r.c", 'q = getenv("%sRECOMPWORD");\n' % P)
        self.write("anyps5/src/x.cpp", 'q = getenv("%sANYWORD");\n' % P)
        self.write("repo/games/PPSA00001/game.tsv",
                   "title_id\tPPSA00001\n"
                   "env\t%sALPHA=1\t-\tswitch\n" % P + "env\t%sBETA=12\t-\tnumber\n" % P + "env\t%sPSMWORD=a/b\t-\tpath\n" % P
                   + "env\t%sRECOMPWORD=0\tgpu=kyty\twhy\n" % P + "env_forbidden\t%sANYWORD=gpu\tbad\n" % P)
        self.write("repo/games/PPSA00002/game.tsv", "env\t%sALPHA=0\t-\t\nenv\t%sGHOST=1\t-\tnobody reads it\n" % (P, P)
                   + "env\t%sOLDWORD=1\t-\tretired but still set\n" % P)
        self.write("repo/titles/kyty-preset.env", "# preset\n%sFROMPRESET=2.5 %sALPHA=1\n" % (P, P))
        self.write("words.inc", HAND + MARK_B + "\n" + MARK_E + "\n")

    def write(self, rel, text):
        path = rel if os.path.isabs(rel) else os.path.join(self.tmp, rel)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def run_tool(self, *args):
        trees = ["kyty=" + os.path.join(self.tmp, "kyty"), "recomp=" + os.path.join(self.tmp, "recomp"), "anyps5=" + os.path.join(self.tmp, "anyps5")]
        return subprocess.run([sys.executable, "-I", os.path.join(self.tmp, "repo", "scripts", "keel_cfg_words.py"), "--words", self.words,
                               *args, *trees], capture_output=True, text=True)

    def text(self):
        with open(self.words, encoding="utf-8") as f:
            return f.read()

    def test_write_and_states(self):
        self.assertEqual(self.run_tool("--check").returncode, 1)            # stale: nothing generated yet
        r = self.run_tool("--write")
        self.assertEqual(r.returncode, 0, r.stderr)
        t = self.text()
        self.assertTrue(t.startswith(HAND))                                  # hand-written part untouched
        self.assertIn('KEEL_WORD(%sALPHA, Bool, "", "kyty"' % P, t)
        self.assertIn("KEEL_WORD(%sBETA, Int," % P, t)                       # 12 -> Int
        self.assertIn('KEEL_WORD(%sPSMWORD, Str, "", "psm"' % P, t)          # a file under graphics/psm
        self.assertIn('"recomp"', t.split("%sRECOMPWORD" % P)[1].split("\n")[0])
        self.assertIn('"anyps5"', t.split("%sANYWORD" % P)[1].split("\n")[0])
        self.assertIn("KEEL_WORD(%sFROMPRESET, Float," % P, t)              # 2.5 -> Float, the preset is read
        self.assertIn("KEEL_WORD_UNOWNED(%sGHOST, Bool," % P, t)             # no tree reads it
        self.assertEqual(t.count("%sOLDWORD" % P), 1)                        # a hand-written word is not generated twice
        self.assertEqual(t.count("KEEL_WORD(KEEL_DIAG"), 1)
        self.assertEqual(t.count(MARK_B), 1)
        self.assertEqual(t.count(MARK_E), 1)

    def test_check_stable_and_complete(self):
        self.assertEqual(self.run_tool("--write").returncode, 0)
        before = self.text()
        r = self.run_tool("--check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("retired but still set by a profile: %sOLDWORD" % P, r.stdout)
        self.assertEqual(self.run_tool("--write").returncode, 0)
        self.assertEqual(self.text(), before)                                # idempotent

    def test_new_profile_word_fails_until_written(self):
        self.run_tool("--write")
        with open(os.path.join(self.tmp, "repo/games/PPSA00002/game.tsv"), "a", encoding="utf-8") as f:
            f.write("env\t%sBRANDNEW=1\t-\tnew\n" % P)
        r = self.run_tool("--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("stale", r.stderr)
        self.assertEqual(self.run_tool("--write").returncode, 0)
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_missing_registration_reported(self):
        # A word dropped from the generated part by hand is "not registered" and "stale".
        self.run_tool("--write")
        t = "\n".join(l for l in self.text().splitlines() if ("%sBETA" % P) not in l) + "\n"
        self.write("words.inc", t)
        r = self.run_tool("--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not registered: %sBETA" % P, r.stderr)

    def test_report(self):
        self.run_tool("--write")
        r = self.run_tool("--report")
        self.assertEqual(r.returncode, 0)
        self.assertRegex(r.stdout, r"retired 1: %sOLDWORD" % P)
        self.assertRegex(r.stdout, r"unowned 1: %sGHOST" % P)
        self.assertRegex(r.stdout, r"live \d+:")

    def test_usage_errors(self):
        r = subprocess.run([sys.executable, "-I", os.path.join(self.tmp, "repo", "scripts", "keel_cfg_words.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        r = subprocess.run([sys.executable, "-I", os.path.join(self.tmp, "repo", "scripts", "keel_cfg_words.py"), "--bogus"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)

    def test_names_only_valid_identifiers(self):
        self.run_tool("--write")
        for line in self.text().splitlines():
            m = re.match(r"KEEL_WORD(?:_RETIRED|_UNOWNED)?\(([^,]+),", line)
            if m:
                self.assertRegex(m.group(1), r"^[A-Za-z0-9_]+$")


class Shipped(unittest.TestCase):
    """The shipped table against the real profiles: only when the Kyty fork's keel tree is given (KEEL_KYTY_SRC=<tree>)."""

    def test_profiles_registered(self):
        src = os.environ.get("KEEL_KYTY_SRC")
        if not src:
            self.skipTest("KEEL_KYTY_SRC not set")
        words = os.path.join(src, "src", "keel", "diag", "words.inc")
        self.assertTrue(os.path.isfile(words), words)
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts", "keel_cfg_words.py"), "--words", words, "--check",
                            "kyty=" + src] + [a for a in sys.argv[1:] if a.startswith(("recomp=", "anyps5="))], capture_output=True, text=True)
        # Trees other than kyty= are optional here: without them the states may differ, so only completeness is asserted.
        self.assertNotIn("not registered", r.stderr)


if __name__ == "__main__":
    unittest.main(argv=[a for a in sys.argv if not a.startswith(("recomp=", "anyps5="))])
