#!/usr/bin/env python3
"""scripts/build.sh kyty / metal with stub tools: the Vulkan library is built whatever happens to the Metal renderer's, one line says
what happened, and an old Metal library never stays beside a new Vulkan one. Nothing is compiled."""
import os, shutil, subprocess, sys, tempfile, unittest
sys.dont_write_bytecode = True
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
CMAKE = """#!/bin/sh
echo "$*" >> "$LOG"
case "$*" in
  "-S . -B build-arm64"*)
    case "$CONFIGURE" in
      always) echo "CMake Error: no SDL3"; exit 1;;
      metal) case "$*" in *KYTY_METAL_RENDERER=OFF*) ;; *) echo "CMake Error: Cannot find source file"; exit 1;; esac;;
    esac
    mkdir -p build-arm64;;
  *"--target kyty_gpu_psm")
    case "$METAL" in fail) echo "psm_x.mm:1: error: no such thing"; exit 1;; nolib) ;; *) echo new > build-arm64/kyty_gpu_psm.dylib;; esac;;
  *"--target kyty_gpu kyty_msl_dump")
    [ "$VULKAN" = fail ] && { echo "vk.cpp:1: error: no such thing"; exit 1; }
    echo v > build-arm64/kyty_gpu.dylib; echo m > build-arm64/kyty_msl_dump;;
  *) echo "unexpected: cmake $*"; exit 9;;
esac
"""
OTOOL = """#!/bin/sh
case "$2" in *kyty_gpu_psm*) v=${MINOS_METAL:-26.0};; *) v=26.0;; esac
printf 'cmd LC_BUILD_VERSION\\nminos %s\\n' "$v"
"""
HAS = "\tadd_library(kyty_gpu_psm SHARED EXCLUDE_FROM_ALL a.cpp)\n"
OPTION = 'option(KYTY_METAL_RENDERER "" ON)\n'


class Build(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
        self.bin, self.kyty, self.log = os.path.join(self.d, "bin"), os.path.join(self.d, "kyty"), os.path.join(self.d, "log")
        for name, text in (("cmake", CMAKE), ("otool", OTOOL), ("git", "#!/bin/sh\n"), ("ninja", "#!/bin/sh\n"), ("glslangValidator", "#!/bin/sh\n")):
            self.write("bin/" + name, text, 0o755)
        self.write("brew/lib/libSDL3.0.dylib", "x"); self.write("kyty/CMakeLists.txt", HAS)
        self.lib = os.path.join(self.kyty, "build-arm64", "kyty_gpu_psm.dylib")

    def write(self, rel, text, mode=0o644):
        p = os.path.join(self.d, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f: f.write(text)
        os.chmod(p, mode)

    def run_(self, *steps, **env):
        open(self.log, "w").close()
        e = {"PATH": self.bin + ":/usr/bin:/bin:/usr/sbin:/sbin", "HOME": self.d, "NPS5_CONF": os.path.join(self.d, "none"), "NPS5_ROOT": self.d, "NPS5_KYTY_DIR": self.kyty,
             "NPS5_BREW_PREFIX": os.path.join(self.d, "brew"), "NPS5_BUILD_JOBS": "2", "NPS5_SELF_MEM_LIMIT_MB": "1000", "LOG": self.log}
        e.update(env)
        r = subprocess.run(["bash", os.path.join(ROOT, "scripts", "build.sh")] + list(steps or ["kyty"]), capture_output=True, text=True, env=e)
        with open(self.log) as f: self.calls = f.read().splitlines()
        return r

    def vulkan(self): return os.path.isfile(os.path.join(self.kyty, "build-arm64", "kyty_gpu.dylib"))
    def targets(self): return [c.split("--target ")[1] for c in self.calls if "--target" in c]

    def says_no_metal(self, r, *words):
        lines = [l for l in (r.stdout + r.stderr).splitlines() if "NO METAL RENDERER" in l]
        self.assertEqual(len(lines), 1, r.stdout + r.stderr)
        self.assertIn("The Vulkan renderer is built", lines[0])
        for w in words: self.assertIn(w, lines[0])
        self.assertEqual(r.stderr.strip().splitlines()[-1], lines[0])          # the last thing said

    def test_both_are_built(self):
        r = self.run_(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.vulkan() and os.path.isfile(self.lib)); self.assertEqual(self.targets(), ["kyty_gpu kyty_msl_dump", "kyty_gpu_psm"])     # Vulkan first
        self.assertIn("kyty_gpu_psm.dylib (the Metal renderer", r.stdout); self.assertNotIn("NO METAL", r.stdout + r.stderr)

    def test_vulkan_is_built_when_metal_does_not_build(self):
        r = self.run_(METAL="fail"); self.assertEqual(r.returncode, 0, r.stderr); self.assertTrue(self.vulkan())
        self.says_no_metal(r, "does not build on this Mac", "kyty_gpu_psm.log")
        with open(os.path.join(self.kyty, "build-arm64", "kyty_gpu_psm.log")) as f: self.assertIn("error: no such thing", f.read())
        self.assertIn("error: no such thing", r.stdout)                          # and it was seen

    def test_an_older_metal_library_does_not_stay(self):
        for k in (dict(METAL="fail"), dict(MINOS_METAL="27.0")):
            self.run_(); self.assertTrue(os.path.isfile(self.lib))
            r = self.run_(**k); self.assertEqual(r.returncode, 0); self.says_no_metal(r); self.assertFalse(os.path.exists(self.lib)); self.assertTrue(os.path.isfile(self.lib + ".old"))

    def test_library_for_a_newer_macos_only(self):
        self.says_no_metal(self.run_(MINOS_METAL="27.0"), "every macOS we support")

    def test_build_that_makes_nothing(self):
        self.says_no_metal(self.run_(METAL="nolib"), "no library")

    def test_kyty_without_the_metal_renderer(self):
        self.write("kyty/CMakeLists.txt", "project(x)\n"); r = self.run_()
        self.assertEqual(r.returncode, 0); self.assertTrue(self.vulkan()); self.says_no_metal(r, "does not have it"); self.assertEqual(self.targets(), ["kyty_gpu kyty_msl_dump"])

    def test_left_out(self):
        r = self.run_(NPS5_BUILD_METAL="0"); self.assertEqual(self.targets(), ["kyty_gpu kyty_msl_dump"]); self.assertNotIn("METAL RENDERER", r.stdout + r.stderr)

    def test_configure_that_fails_because_of_metal(self):
        self.write("kyty/CMakeLists.txt", OPTION + HAS)
        r = self.run_(CONFIGURE="metal", METAL="fail"); self.assertEqual(r.returncode, 0, r.stderr); self.assertTrue(self.vulkan()); self.says_no_metal(r)
        self.assertEqual([("RENDERER=ON" in c, "RENDERER=OFF" in c) for c in self.calls if c.startswith("-S")], [(True, False), (False, True)])
        self.run_(); self.assertIn("KYTY_METAL_RENDERER=ON", self.calls[0])       # said every time: a build folder remembers OFF

    def test_configure_that_fails_anyway_is_an_error(self):
        for text in (HAS, OPTION + HAS):
            self.write("kyty/CMakeLists.txt", text); r = self.run_(CONFIGURE="always"); self.assertNotEqual(r.returncode, 0); self.assertFalse(self.vulkan())

    def test_vulkan_that_does_not_build_is_an_error_and_metal_is_not_tried(self):
        r = self.run_(VULKAN="fail"); self.assertNotEqual(r.returncode, 0); self.assertEqual(self.targets(), ["kyty_gpu kyty_msl_dump"])

    def test_metal_alone(self):
        r = self.run_("metal"); self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.targets(), ["kyty_gpu_psm"])
        for k in (dict(METAL="fail"), dict(CONFIGURE="metal")):
            self.write("kyty/CMakeLists.txt", OPTION + HAS); self.run_("metal"); self.assertIn("KYTY_METAL_RENDERER=ON", self.calls[0]); self.assertNotEqual(self.run_("metal", **k).returncode, 0, k)

    def test_help_names_it(self):
        r = self.run_("help"); self.assertEqual(r.returncode, 2); self.assertIn("build.sh metal", r.stdout); self.assertIn("build.sh all", r.stdout)


if __name__ == "__main__":
    unittest.main()
