#!/usr/bin/env python3
"""scripts/build.sh keel with stub tools: own build folder, ThinLTO / PGO only when asked, refusals, `all` builds it (a failure is reported, not fatal). Nothing is compiled."""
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

    def _all(self, **env):
        """`all` with every other step stubbed out (recomp/kosmickrisp/kyty/anyps5 replaced by echo lines): only the keel part is real."""
        src = open(os.path.join(ROOT, "scripts", "build.sh")).read()
        stub = "\n".join("%s() { echo step-%s; }" % (n, n) for n in ("recomp", "kosmickrisp", "kyty", "anyps5"))
        src = src.replace("\nfor step in ", "\n" + stub + "\nfor step in ", 1)
        p = os.path.join(self.d, "build_all.sh"); self.w("build_all.sh", src, 0o755)
        os.makedirs(os.path.join(self.d, "scripts"), exist_ok=True)
        for n in ("nps5-env.sh", "check-minos.sh"):
            shutil.copy(os.path.join(ROOT, "scripts", n), os.path.join(self.d, "scripts", n))
        shutil.copy(p, os.path.join(self.d, "scripts", "build.sh"))
        open(self.log, "w").close()
        e = {"PATH": os.path.join(self.d, "bin") + ":/usr/bin:/bin:/usr/sbin:/sbin", "HOME": self.d, "NPS5_CONF": os.path.join(self.d, "none"), "NPS5_ROOT": self.d,
             "NPS5_KYTY_DIR": os.path.join(self.d, "kyty"), "NPS5_BREW_PREFIX": os.path.join(self.d, "brew"), "NPS5_BUILD_JOBS": "2", "NPS5_SELF_MEM_LIMIT_MB": "1000", "LOG": self.log}
        e.update(env)
        return subprocess.run(["bash", os.path.join(self.d, "scripts", "build.sh"), "all"], capture_output=True, text=True, env=e)

    def test_all_builds_keel_between_kyty_and_anyps5(self):
        r = self._all(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.d, "kyty", "build-keel", "keel_gpu.dylib")))
        out = r.stdout.splitlines(); self.assertEqual([l for l in out if l.startswith("step-")], ["step-recomp", "step-kosmickrisp", "step-kyty", "step-anyps5"])
        self.assertLess(next(i for i, l in enumerate(out) if l.startswith("built:") and "keel_gpu" in l), out.index("step-anyps5"))
        self.assertNotIn("NO KEEL LIBRARY", r.stderr)

    def test_all_goes_on_when_keel_fails(self):
        r = self._all(NOLIB="1"); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("was not produced", r.stderr); self.assertIn("NO KEEL LIBRARY", r.stderr); self.assertIn("step-anyps5", r.stdout)
        self.w("kyty/CMakeLists.txt", "project(x)\n"); r = self._all()                          # a Kyty without the target: same, reported
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("no keel_gpu target", r.stderr); self.assertIn("step-anyps5", r.stdout)


if __name__ == "__main__":
    unittest.main()
