#!/usr/bin/env python3
"""scripts/nps5 (the entry): a missing Go nps5 is a clear message and exit 2, never a traceback (a fresh Mac has no Go toolchain)."""
import importlib.machinery, importlib.util, io, os, stat, sys, tempfile, unittest
from contextlib import redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))


def load():
    p = os.path.join(HERE, "..", "scripts", "nps5")
    spec = importlib.util.spec_from_loader("nps5_entry", importlib.machinery.SourceFileLoader("nps5_entry", p))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


class GoMissing(unittest.TestCase):
    def setUp(self):
        self.m = load(); self.d = tempfile.mkdtemp()

    def exe(self, name):
        p = os.path.join(self.d, name); open(p, "w").write("#!/bin/sh\nexit 0\n"); os.chmod(p, 0o755); return p

    def test_named_binary_missing_or_not_executable(self):
        self.assertTrue(self.m.go_missing([os.path.join(self.d, "nope")], None))
        p = os.path.join(self.d, "plain"); open(p, "w").write("x"); os.chmod(p, stat.S_IRUSR | stat.S_IWUSR)
        self.assertTrue(self.m.go_missing([p], None))
        self.assertFalse(self.m.go_missing([self.exe("nps5")], None))

    def test_go_run_needs_go_and_the_checkout(self):
        old = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = self.d                      # no go on PATH
            self.assertTrue(self.m.go_missing(["go", "run", "./cmd/nps5"], self.d, self.d))
            self.exe("go")
            self.assertTrue(self.m.go_missing(["go", "run", "./cmd/nps5"], os.path.join(self.d, "no-checkout"), self.d))
            self.assertFalse(self.m.go_missing(["go", "run", "./cmd/nps5"], self.d, self.d))
            os.environ["PATH"] = "/usr/bin:/bin"             # the PATH given wins over the process's own
            self.assertFalse(self.m.go_missing(["go", "run", "./cmd/nps5"], self.d, self.d))
            self.assertTrue(self.m.go_missing(["go", "run", "./cmd/nps5"], self.d, os.path.join(self.d, "empty")))
        finally:
            os.environ["PATH"] = old

    def test_main_says_so_instead_of_a_traceback(self):
        env = dict(PATH=self.d, NPS5_GO_NPS5=os.path.join(self.d, "missing"), NPS5_SCRATCH=self.d)
        err = io.StringIO()
        with redirect_stderr(err):
            rc = self.m.main(["list"], env)
        self.assertEqual(rc, 2); self.assertIn("no Go nps5 found", err.getvalue())
        env = dict(PATH=self.d, NPS5_RECOMP_DIR=os.path.join(self.d, "no-ps5recomp"), NPS5_SCRATCH=self.d)
        with redirect_stderr(io.StringIO()) as e2:
            rc = self.m.main(["list"], env)
        self.assertEqual(rc, 2); self.assertIn("no Go nps5 found", e2.getvalue())


if __name__ == "__main__":
    unittest.main()
