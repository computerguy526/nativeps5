#!/usr/bin/env python3
"""tests for tools/stampcheck.py: synthetic trees only. python3 -I tests/test_stampcheck.py"""
import os, subprocess, sys, tempfile, time, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import stampcheck as sc  # noqa: E402


def put(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f: f.write(text)


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); d = self.d
        put(d + "/bin/ps4-recomp", "translator-v1"); put(d + "/bin/nps5", "nps5-v1")
        put(d + "/pkg/emitter/shims.go", "var shims = []string{\"sceFoo\"}\n")
        put(d + "/pkg/emitter/shims_test.go", "x")
        put(d + "/pkg/runtime/core/rt.c", "int rt;\n")
        t = time.time() - 100
        for p in ("bin/ps4-recomp", "bin/nps5"): os.utime(d + "/" + p, (t + 50, t + 50))   # binaries newer than sources
        for p in ("pkg/emitter/shims.go", "pkg/runtime/core/rt.c"): os.utime(d + "/" + p, (t, t))
        self.st = d + "/nps5.stamp"
        self.assertEqual(sc.main(["write", self.st, "--recomp", d, "--quiet"]), 0)

    def test_current(self):
        self.assertEqual(sc.check_file(self.st)[0], 0)

    def test_shim_table_change_triggers(self):
        put(self.d + "/pkg/emitter/shims.go", "var shims = []string{\"sceFoo\", \"sceAmprAmmGiveDirectMemory\"}\n")   # the wv9 case
        code, msgs = sc.check_file(self.st)
        self.assertEqual(code, 2)
        self.assertTrue(any("shim table changed since translate: re-translate (delete nps5.stamp)" in m for m in msgs), msgs)

    def test_test_file_change_ignored(self):
        put(self.d + "/pkg/emitter/shims_test.go", "changed")
        self.assertEqual(sc.check_file(self.st)[0], 0)

    def test_translator_binary_change(self):
        put(self.d + "/bin/ps4-recomp", "translator-v2")
        code, msgs = sc.check_file(self.st)
        self.assertEqual(code, 2); self.assertTrue(any("translator binary changed" in m for m in msgs))

    def test_runtime_change(self):
        put(self.d + "/pkg/runtime/core/rt.c", "int rt2;\n")
        self.assertTrue(any("runtime lib sources changed" in m for m in sc.check_file(self.st)[1]))

    def test_binary_older_than_source(self):
        # shim committed after the binary was built, then the stamp re-written without rebuilding: the old binary must not be blessed
        put(self.d + "/pkg/emitter/shims.go", "var shims = []string{\"a\"}\n")
        os.utime(self.d + "/bin/nps5", (time.time() - 500, time.time() - 500))
        self.assertEqual(sc.main(["write", self.st, "--recomp", self.d, "--quiet"]), 0)
        code, msgs = sc.check_file(self.st)
        self.assertEqual(code, 2); self.assertTrue(any("older than its sources" in m for m in msgs), msgs)

    def test_runtime_newer_than_binary_is_current(self):
        # runtime edited after the translator was built, translation (and stamp) redone: runtime is compiled per
        # translation, so the translator binary is not stale (false positive seen 12-18 on spiderps4)
        put(self.d + "/pkg/runtime/core/rt.c", "int rt3;\n")
        for b in ("bin/ps4-recomp", "bin/nps5"):   # built after the shim table, before the runtime edit
            os.utime(self.d + "/" + b, (time.time() - 30, time.time() - 30))
        self.assertEqual(sc.main(["write", self.st, "--recomp", self.d, "--quiet"]), 0)
        self.assertEqual(sc.check_file(self.st), (0, ["stamp current"]))

    def test_no_stamp_is_a_note(self):
        self.assertEqual(sc.check_file(self.d + "/none.stamp")[0], 3)

    def test_warn_mode_exit_zero_cli(self):
        put(self.d + "/pkg/emitter/shims.go", "changed\n")
        r = subprocess.run([sys.executable, "-I", os.path.join(os.path.dirname(HERE), "tools", "stampcheck.py"), "check", self.st, "--warn"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0); self.assertIn("STALE", r.stderr)
        r = subprocess.run([sys.executable, "-I", os.path.join(os.path.dirname(HERE), "tools", "stampcheck.py"), "check", self.st], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
