#!/usr/bin/env python3
"""scripts/build.sh keel with stub tools: own build folder, ThinLTO / PGO only when asked, refusals, `all` leaves it out. Nothing is compiled."""
import os, shutil, subprocess, sys, tempfile, unittest
sys.dont_write_bytecode = True
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
CMAKE = """#!/bin/sh
echo "$*" >> "$LOG"
case "$*" in
  *"--target keel_gpu") [ "$NOLIB" = 1 ] || { mkdir -p build-keel; echo k > build-keel/keel_gpu.dylib; } ;;
esac
"""
OTOOL = "#!/bin/sh\nprintf 'cmd LC_BUILD_VERSION\\nminos %s\\n' \"${STUB_MINOS:-26.0}\"\n"


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
        self.log = os.path.join(self.d, "log")
        for n, t in (("cmake", CMAKE), ("otool", OTOOL), ("git", "#!/bin/sh\n"), ("ninja", "#!/bin/sh\n"), ("glslangValidator", "#!/bin/sh\n")): self.w("bin/" + n, t, 0o755)
        self.w("brew/lib/libSDL3.0.dylib", "x"); self.w("kyty/CMakeLists.txt", "add_library(keel_gpu SHARED a.cpp)\n")

    def w(self, rel, text, mode=0o644):
        p = os.path.join(self.d, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f: f.write(text)
        os.chmod(p, mode)

    def run_(self, *steps, **env):
        open(self.log, "w").close()
        e = {"PATH": os.path.join(self.d, "bin") + ":/usr/bin:/bin:/usr/sbin:/sbin", "HOME": self.d, "NPS5_CONF": os.path.join(self.d, "none"), "NPS5_ROOT": self.d,
             "NPS5_KYTY_DIR": os.path.join(self.d, "kyty"), "NPS5_BREW_PREFIX": os.path.join(self.d, "brew"), "NPS5_BUILD_JOBS": "2", "NPS5_SELF_MEM_LIMIT_MB": "1000", "LOG": self.log}
        e.update(env)
        r = subprocess.run(["bash", os.path.join(ROOT, "scripts", "build.sh")] + list(steps or ["keel"]), capture_output=True, text=True, env=e)
        with open(self.log) as f: self.calls = f.read().splitlines()
        return r

    def cfg(self): return next(c for c in self.calls if c.startswith("-S . -B build-keel"))

    def test_default_has_no_lto_or_pgo_and_its_own_folder(self):
        r = self.run_(); self.assertEqual(r.returncode, 0, r.stderr)
        c = self.cfg(); self.assertNotIn("-flto", c); self.assertNotIn("profile", c); self.assertNotIn("build-arm64", " ".join(self.calls))
        self.assertTrue(os.path.isfile(os.path.join(self.d, "kyty", "build-keel", "keel_gpu.dylib"))); self.assertIn("built:", r.stdout); self.assertNotIn("flags:", r.stdout)
        self.assertIn("-DKYTY_METAL_RENDERER=ON", c)

    def test_thin_lto(self):
        r = self.run_(KEEL_LTO="thin"); self.assertEqual(r.returncode, 0, r.stderr)
        for k in ("CMAKE_C_FLAGS", "CMAKE_CXX_FLAGS", "CMAKE_OBJCXX_FLAGS", "CMAKE_SHARED_LINKER_FLAGS"): self.assertIn("-D%s= -flto=thin" % k, self.cfg())

    def test_pgo_gen_and_use(self):
        self.assertIn("-fprofile-instr-generate", (self.run_(KEEL_PGO="gen"), self.cfg())[1])
        self.w("k.profdata", "x"); pd = os.path.join(self.d, "k.profdata")
        r = self.run_(KEEL_PGO="use=" + pd, KEEL_LTO="thin"); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("-fprofile-instr-use=" + pd, self.cfg()); self.assertIn("-flto=thin", self.cfg())

    def test_refusals(self):
        for env, word in ((dict(KEEL_LTO="full"), "KEEL_LTO is thin"), (dict(KEEL_PGO="on"), "KEEL_PGO is gen"), (dict(KEEL_PGO="use=/nowhere.profdata"), "not found")):
            r = self.run_(**env); self.assertEqual(r.returncode, 2); self.assertIn(word, r.stderr); self.assertEqual(self.calls, [])
        self.w("kyty/CMakeLists.txt", "project(x)\n"); r = self.run_(); self.assertEqual(r.returncode, 2); self.assertIn("no keel_gpu target", r.stderr)

    def test_no_library_and_newer_minos_fail(self):
        r = self.run_(NOLIB="1"); self.assertEqual(r.returncode, 1); self.assertIn("was not produced", r.stderr)
        r = self.run_(STUB_MINOS="27.0"); self.assertNotEqual(r.returncode, 0); self.assertIn("newer than", r.stderr)

    def test_all_does_not_build_keel(self):
        src = open(os.path.join(ROOT, "scripts", "build.sh")).read()
        self.assertIn("all) recomp; kosmickrisp; kyty; anyps5 ;;", src)


if __name__ == "__main__":
    unittest.main()
