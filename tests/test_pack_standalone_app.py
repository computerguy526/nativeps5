#!/usr/bin/env python3
"""Tests of tools/pack_standalone_app.py: the composed environment is rewritten, checked and written without anything of this machine in it,
and the tool offers no way to move or embed the game dump. Synthetic environments only; no title, no build, no GPU."""
import importlib.util, os, subprocess, sys, tempfile, unittest
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "scripts", "nps5lib"))
_spec = importlib.util.spec_from_file_location("pack_standalone_app", os.path.join(REPO, "tools", "pack_standalone_app.py"))
P = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P)

DUMP = "/srv/user/Dumps/PPSA00000"


class AbsolutePath(unittest.TestCase):
    def test_values(self):
        cases = {"": "", "1": "", "${CONTENTS}/x": "", "${SUPPORT}/a:${SUPPORT}/b": "", "/usr/lib": "", "/System/Library/X": "",
                 "/srv/a/b": "/srv/a/b", "/srv/games/x": "/srv/games/x", "${SUPPORT}/a:/srv/b": "/srv/b",
                 "https://example.org/x": "", "/opt/local/lib": "/opt/local/lib",
                 "/var/folders/ab/cd/T/x": "/var/folders/ab/cd/T/x", "/private/var/folders/ab/T/x": "/private/var/folders/ab/T/x"}
        for value, want in cases.items():
            self.assertEqual(P.absolute_path(value), want, value)


class Rewrite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.deny = os.path.join(self.tmp.name, "fast-math-deny.txt")
        self.write(self.deny)
        self.cache = os.path.join(self.tmp.name, "PPSA00000.programs.bin")
        self.write(self.cache)
        self.archive = os.path.join(self.tmp.name, "kk-archive")
        os.makedirs(self.archive)

    @staticmethod
    def write(path):
        with open(path, "w") as f:
            f.write("x\n")

    def env(self, **extra):
        e = {"NPS5_APP0_DIR": DUMP, "KYTY_PIPELINE_LIST_EXE": DUMP + "/eboot.bin", "KYTY_FAST_MATH_DENY": self.deny,
             "KYTY_PROGRAM_CACHE_PATH": self.cache, "KK_PIPELINE_ARCHIVE_DIR": self.archive,
             "KYTY_FLIGHTREC_DIR": "/srv/user/scratch/runs/x/flightrec", "KYTY_PLAIN": "1", "KYTY_RATIO": "0.5"}
        e.update(extra)
        return e

    def test_paths_become_bundle_and_support_forms(self):
        out, caches, resources = P.rewrite_env(self.env())
        self.assertEqual(out["KYTY_FAST_MATH_DENY"], "${CONTENTS}/Resources/fast-math-deny.txt")
        self.assertEqual(out["KYTY_PROGRAM_CACHE_PATH"], "${SUPPORT}/kyty-cache/PPSA00000.programs.bin")
        self.assertEqual(out["KK_PIPELINE_ARCHIVE_DIR"], "${SUPPORT}/kyty-cache/kk-archive")
        self.assertEqual(out["KYTY_FLIGHTREC_DIR"], "${SUPPORT}/runs/flightrec")
        self.assertEqual(resources, [(self.deny, "fast-math-deny.txt")])
        self.assertEqual(sorted(n for _, n in caches), ["PPSA00000.programs.bin", "kk-archive"])
        self.assertEqual(out["KYTY_PLAIN"], "1")

    def test_the_dump_stays_where_it_is(self):
        out, _, _ = P.rewrite_env(self.env())
        self.assertEqual(out["NPS5_APP0_DIR"], DUMP)
        self.assertEqual(out["KYTY_PIPELINE_LIST_EXE"], DUMP + "/eboot.bin")

    def test_nothing_of_the_machine_remains(self):
        out, _, _ = P.rewrite_env(self.env())
        for k, v in out.items():
            if k not in P.ABSOLUTE_ALLOWED:
                self.assertEqual(P.absolute_path(v), "", (k, v))

    def test_test_settings_and_build_written_keys_are_dropped(self):
        e = self.env(NPS5_RUN_TAG="t", NPS5_VPAD_SCRIPT="/srv/user/pad.txt", NPS5_OVERLAY_DIR="/srv/user/overlay",
                     HOME="/srv/user/h", TMPDIR="/srv/user/h", NPS5_USERDATA_DIR="/srv/user/ud",
                     NPS5_SAVEDATA_DIR="/srv/user/sd", PS4RECOMP_DATA_DIR="/srv/user/d", DYLD_LIBRARY_PATH="/srv/user/l",
                     VK_DRIVER_FILES="/srv/user/icd.json", NPS5_KYTY_GPU_LIB="/srv/user/kyty_gpu.dylib", NPS5_GPU="kyty")
        out, _, _ = P.rewrite_env(e)
        for k in ("NPS5_RUN_TAG", "NPS5_VPAD_SCRIPT", "NPS5_OVERLAY_DIR", "HOME", "TMPDIR", "NPS5_USERDATA_DIR", "NPS5_SAVEDATA_DIR",
                  "PS4RECOMP_DATA_DIR", "DYLD_LIBRARY_PATH", "VK_DRIVER_FILES", "NPS5_KYTY_GPU_LIB", "NPS5_GPU"):
            self.assertNotIn(k, out)

    def test_overlay_becomes_a_resource_when_it_exists(self):
        with tempfile.TemporaryDirectory() as d:
            e = self.env(NPS5_OVERLAY_DIR=d)
            out, _, res = P.rewrite_env(e)
            self.assertEqual(out["NPS5_OVERLAY_DIR"], "${CONTENTS}/Resources/overlay")
            self.assertIn((d, "overlay"), res)
        out, _, res = P.rewrite_env(self.env(NPS5_OVERLAY_DIR="/srv/user/not-generated"))
        self.assertNotIn("NPS5_OVERLAY_DIR", out)
        self.assertEqual([r for r in res if r[1] == "overlay"], [])

    def test_copy_overlay_follows_links_and_skips_meta(self):
        with tempfile.TemporaryDirectory() as d:
            gen, merged, dst = (os.path.join(d, x) for x in ("gen", "merged", "dst"))
            os.makedirs(os.path.join(gen, "data/prein"))
            os.makedirs(os.path.join(merged, "data/prein"))
            with open(os.path.join(gen, "data/prein/a.lvx"), "w") as f:
                f.write("A")
            os.symlink(os.path.join(gen, "data/prein/a.lvx"), os.path.join(merged, "data/prein/a.lvx"))
            open(os.path.join(merged, "x.meta.json"), "w").close()
            self.assertEqual(P.copy_overlay(merged, dst), 1)
            p = os.path.join(dst, "data/prein/a.lvx")
            self.assertFalse(os.path.islink(p))
            with open(p) as fh:
                self.assertEqual(fh.read(), "A")
            os.symlink(os.path.join(d, "gone"), os.path.join(merged, "dangling"))
            with self.assertRaises(SystemExit):
                P.copy_overlay(merged, os.path.join(d, "dst2"))
            with self.assertRaises(SystemExit):
                P.copy_overlay(gen + "/data/none", os.path.join(d, "dst3"))

    def test_tier1_translator_moves_into_the_app_and_is_signed(self):
        tr = os.path.join(self.tmp.name, "nps5")
        man = os.path.join(self.tmp.name, "tier1.manifest")
        for f in (tr, man):
            open(f, "w").close()
        out, _, res = P.rewrite_env(self.env(NPS5_TIER1_TRANSLATOR=tr, NPS5_TIER1_MANIFEST=man))
        self.assertEqual(out["NPS5_TIER1_TRANSLATOR"], "${CONTENTS}/Resources/nps5-tier1")
        self.assertEqual(out["NPS5_TIER1_MANIFEST"], "${CONTENTS}/Resources/tier1-manifest")
        self.assertIn((tr, "nps5-tier1"), res)
        self.assertIn((man, "tier1-manifest"), res)
        self.assertIn("nps5-tier1", P.EXECUTABLE_RESOURCES)
        self.assertNotIn("tier1-manifest", P.EXECUTABLE_RESOURCES)

    def test_tier1_manifest_folder_is_copied(self):
        d = os.path.join(self.tmp.name, "t1dir")
        os.makedirs(d)
        out, _, res = P.rewrite_env(self.env(NPS5_TIER1_MANIFEST=d))
        self.assertIn((d, "tier1-manifest"), res)
        self.assertEqual(out["NPS5_TIER1_MANIFEST"], "${CONTENTS}/Resources/tier1-manifest")

    def test_tier1_translator_missing_refuses_plainly(self):
        with self.assertRaises(P.ListMissing) as cm:
            P.rewrite_env(self.env(NPS5_TIER1_TRANSLATOR="/srv/user/ps5recomp/bin/nps5"))
        self.assertIn("tier-1 translator", str(cm.exception))

    def test_an_unknown_absolute_path_fails_and_is_named(self):
        with self.assertRaises(SystemExit) as cm:
            P.rewrite_env(self.env(KYTY_NEW_FILE="/srv/user/new.txt", KYTY_OTHER="a:/srv/x/y"))
        msg = str(cm.exception)
        self.assertIn("KYTY_NEW_FILE=/srv/user/new.txt", msg)
        self.assertIn("KYTY_OTHER=/srv/x/y", msg)

    def test_a_missing_support_file_is_not_silently_rewritten(self):
        # a resource variable whose file is gone keeps its absolute path, so the check fails
        with self.assertRaises(SystemExit):
            P.rewrite_env(self.env(KYTY_PIPELINE_LIST="/srv/user/missing.kyplst"))

    def test_title_list_files_are_copied_and_rewritten(self):
        games = os.path.join(self.tmp.name, "games", "PPSA00000")
        os.makedirs(games)
        lst = os.path.join(games, "pipelines.metal.kyplst")
        self.write(lst)
        out, _, res = P.rewrite_env(self.env(NPS5_PSM_LISTS_FILE=lst), "", os.path.join(self.tmp.name, "games"))
        self.assertEqual(out["NPS5_PSM_LISTS_FILE"], "${CONTENTS}/Resources/lists/pipelines.metal.kyplst")
        self.assertIn((lst, "lists/pipelines.metal.kyplst"), res)

    def test_a_missing_title_list_is_refused_as_not_prepared_text(self):
        games = os.path.join(self.tmp.name, "games")
        gone = os.path.join(games, "PPSA00000", "gone.kyplst")
        with self.assertRaises(P.ListMissing) as cm:
            P.rewrite_env(self.env(NPS5_PSM_LISTS_FILE=gone), "", games)
        self.assertIn("the shader list", str(cm.exception))
        self.assertIn("is not in the app", str(cm.exception))
        with self.assertRaises(P.ListMissing):
            P.rewrite_env(self.env(KYTY_PIPELINE_LIST="/srv/user/missing.kyplst"))

    def test_list_executable_follows_the_stub_folder(self):
        with tempfile.TemporaryDirectory() as d:
            pkg = os.path.join(d, "EP9000-PPSA00000_00-0000000000000000.pkg"); open(pkg, "wb").write(b"x")
            env = {"NPS5_APP0_DIR": "/srv/scratch/game/x/app0", "KYTY_PIPELINE_LIST_EXE": "/srv/scratch/game/x/app0/eboot.bin"}
            P.portable_game_words(env, pkg, "PPSA00000")
            self.assertEqual(env["KYTY_PIPELINE_LIST_EXE"], "${SUPPORT}/game/EP9000-PPSA00000_00-0000000000000000/app0/eboot.bin")

    def test_seed_folder_is_keyed_on_the_kyty_fingerprint(self):
        out, caches, _ = P.rewrite_env(self.env(), "0123456789ab")
        self.assertEqual(out["KYTY_PROGRAM_CACHE_PATH"], "${SUPPORT}/kyty-cache/0123456789ab/PPSA00000.programs.bin")
        self.assertEqual(out["KK_PIPELINE_ARCHIVE_DIR"], "${SUPPORT}/kyty-cache/0123456789ab/kk-archive")
        self.assertEqual(sorted(n for _, n in caches), ["0123456789ab/PPSA00000.programs.bin", "0123456789ab/kk-archive"])
        # another fingerprint (a Kyty update with new codegen) is another folder: the old seed is not reused
        other, _, _ = P.rewrite_env(self.env(), "ba9876543210")
        self.assertNotEqual(out["KYTY_PROGRAM_CACHE_PATH"], other["KYTY_PROGRAM_CACHE_PATH"])

    def test_fingerprint_follows_the_library_bytes(self):
        a, b = os.path.join(self.tmp.name, "a.dylib"), os.path.join(self.tmp.name, "b.dylib")
        for path, data in ((a, b"one"), (b, b"two")):
            with open(path, "wb") as f:
                f.write(data)
        self.assertEqual(len(P.kyty_fingerprint(a)), 12)
        self.assertEqual(P.kyty_fingerprint(a), P.kyty_fingerprint(a))
        self.assertNotEqual(P.kyty_fingerprint(a), P.kyty_fingerprint(b))
        self.assertEqual(P.kyty_fingerprint(""), "")
        self.assertEqual(P.kyty_fingerprint(os.path.join(self.tmp.name, "missing")), "")

    def test_cache_folders_are_created_at_launch(self):
        out, _, _ = P.rewrite_env(self.env(), "0123456789ab")
        lines = P.launch_env_text(out).splitlines()
        self.assertIn("NPS5_MKDIR=${SUPPORT}/kyty-cache/0123456789ab/kk-archive", lines)

    def test_launch_env_text_is_sorted_and_commented(self):
        text = P.launch_env_text({"B": "2", "A": "1"})
        self.assertEqual(text.splitlines()[1:], ["A=1", "B=2"])
        self.assertTrue(text.startswith("#"))


class BundleCheck(unittest.TestCase):
    """revfix 2026-12-03: an `nps5 build` that ignores NPS5_LAUNCH_ENV_FILE / NPS5_BUILD_KYTY_LIB (an older ps5recomp) makes an
    AnyPS5-only .app; the packer names that instead of printing Ready."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.app = os.path.join(self.tmp.name, "T.app")
        os.makedirs(os.path.join(self.app, "Contents", "Resources")); os.makedirs(os.path.join(self.app, "Contents", "Frameworks"))
        self.env = {"KYTY_PLAIN": "1", "KYTY_PROGRAM_CACHE_PATH": "${SUPPORT}/kyty-cache/ab/x.programs.bin"}
        self.lib = "/srv/user/kyty/kyty_gpu.dylib"

    def launch_env(self, lines):
        with open(os.path.join(self.app, "Contents", "Resources", "launch.env"), "w") as f:
            f.write("\n".join(["# fixed lines", "NPS5_TITLE_ID=PPSA00000"] + lines) + "\n")

    def test_complete_bundle_passes(self):
        self.launch_env(["NPS5_GPU=kyty", "NPS5_KYTY_GPU_LIB=${CONTENTS}/Frameworks/kyty_gpu.dylib"] + [f"{k}={v}" for k, v in self.env.items()])
        open(os.path.join(self.app, "Contents", "Frameworks", "kyty_gpu.dylib"), "w").write("x")
        self.assertEqual(P.bundle_problems(self.app, self.env, self.lib), [])
        self.assertEqual(P.bundle_problems(self.app, self.env, ""), [])

    def test_anyps5_only_bundle_is_named(self):
        self.launch_env([])                                   # what a build without the two variables writes
        bad = P.bundle_problems(self.app, self.env, self.lib)
        self.assertIn("launch.env lacks KYTY_PLAIN=1", bad)
        self.assertIn("Contents/Frameworks/kyty_gpu.dylib is missing", bad)
        self.assertIn("launch.env lacks NPS5_GPU=kyty", bad)
        self.assertIn("NPS5_LAUNCH_ENV_FILE", bad[-1])

    def test_changed_value_and_missing_file(self):
        self.launch_env(["KYTY_PLAIN=2", "KYTY_PROGRAM_CACHE_PATH=${SUPPORT}/kyty-cache/ab/x.programs.bin"])
        self.assertEqual(P.bundle_problems(self.app, self.env, "")[:1], ["launch.env lacks KYTY_PLAIN=1"])
        os.remove(os.path.join(self.app, "Contents", "Resources", "launch.env"))
        self.assertIn("is missing", P.bundle_problems(self.app, self.env, "")[0])


class KeelRuntime(unittest.TestCase):
    """v2.0: the Keel library on the Metal renderer; the game as a package (read by nps5-pkgfsd); the psm cache seeded."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        t = self.tmp.name
        self.psm = os.path.join(t, "cache", "PPSA00000", "metal")
        os.makedirs(os.path.join(self.psm, "guard"))
        for f in ("psm.premap", "psm.programs.bin"):
            open(os.path.join(self.psm, f), "w").write("x")
        self.helper = os.path.join(t, "nps5-pkgfsd"); open(self.helper, "w").write("x")
        self.fol = os.path.join(t, "foliage.tsv"); open(self.fol, "w").write("x")
        self.skip = os.path.join(t, "live.skip.tsv"); open(self.skip, "w").write("x")
        self.pkg = "/srv/user/ps5/PPSA00000/EP9000-PPSA00000_00-0000000000000000.pkg"

    def env(self):
        return {"NPS5_PSM_CACHE_DIR": self.psm, "NPS5_PSM_GUARD_DIR": self.psm + "/guard", "NPS5_PSM_PREMAP": self.psm + "/psm.premap",
                "NPS5_PKG": self.pkg, "NPS5_PKGFSD": self.helper, "NPS5_PKG_CACHE_DIR": "/srv/user/scratch/game/x/pkgidx",
                "NPS5_APP0_DIR": "/srv/user/scratch/game/x/app0", "KYTY_FOLIAGE_FILE": self.fol,
                "KYTY_SCENE_SKIP_FILE": self.skip,
                "NPS5_EXIT_REASON": "/srv/user/scratch/runs/x/exit-reason.txt", "KEEL_PAD": "1", "KYTY_FPS_LIMIT_MILLI": "60"}

    def test_psm_cache_is_seeded_under_the_fingerprint(self):
        out, caches, _ = P.rewrite_env(self.env(), "0123456789ab")
        self.assertEqual(out["NPS5_PSM_CACHE_DIR"], "${SUPPORT}/kyty-cache/0123456789ab/metal")
        self.assertEqual(out["NPS5_PSM_GUARD_DIR"], "${SUPPORT}/kyty-cache/0123456789ab/metal/guard")
        self.assertEqual(out["NPS5_PSM_PREMAP"], "${SUPPORT}/kyty-cache/0123456789ab/metal/psm.premap")
        self.assertEqual(caches, [(self.psm, "0123456789ab/metal")])       # one clone: guard and premap are inside it

    def test_package_helper_and_index(self):
        out, _, resources = P.rewrite_env(self.env(), "0123456789ab")
        self.assertEqual(out["NPS5_PKGFSD"], "${CONTENTS}/Resources/nps5-pkgfsd")
        self.assertIn((self.helper, "nps5-pkgfsd"), resources)
        self.assertIn("nps5-pkgfsd", P.EXECUTABLE_RESOURCES)
        self.assertEqual(out["NPS5_PKG_CACHE_DIR"], "${SUPPORT}/pkgidx")
        self.assertEqual(out["NPS5_PKG"], self.pkg)                       # the package stays where it is
        self.assertEqual(out["KYTY_FOLIAGE_FILE"], "${CONTENTS}/Resources/foliage.tsv")
        self.assertEqual(out["KYTY_SCENE_SKIP_FILE"], "${CONTENTS}/Resources/live.skip.tsv")
        self.assertEqual(out["NPS5_EXIT_REASON"], "${SUPPORT}/runs/exit-reason.txt")
        self.assertEqual((out["KEEL_PAD"], out["KYTY_FPS_LIMIT_MILLI"]), ("1", "60"))

    def test_nothing_of_the_machine_remains(self):
        out, _, _ = P.rewrite_env(self.env(), "0123456789ab")
        for k, v in out.items():
            if k not in P.ABSOLUTE_ALLOWED and k not in P.LATE_KEYS:
                self.assertEqual(P.absolute_path(v), "", (k, v))

    def test_the_package_line_goes_to_launch_env_after_the_build(self):
        out, _, _ = P.rewrite_env(self.env(), "0123456789ab")
        early, late = P.launch_env_text(out), P.launch_env_text(out, late=True)
        self.assertNotIn("NPS5_PKG=", early)                              # ps5recomp refuses an absolute path for it
        self.assertIn("NPS5_PKGFSD=${CONTENTS}/Resources/nps5-pkgfsd", early)
        self.assertEqual(late.splitlines()[1:], ["NPS5_PKG=" + self.pkg])

    def test_title_id(self):
        self.assertEqual(P.title_of(self.pkg, "PPSA11111"), "PPSA11111")
        pkg = os.path.join(self.tmp.name, "EP9000-PPSA00007_00-0000000000000000.pkg"); open(pkg, "w").write("x")
        self.assertEqual(P.title_of(pkg), "PPSA00007")
        anon = os.path.join(self.tmp.name, "game.pkg"); open(anon, "w").write("x")
        with self.assertRaises(SystemExit):
            P.title_of(anon)
        with self.assertRaises(SystemExit):
            P.title_of(anon, "nonsense")
        dump = os.path.join(self.tmp.name, "dump"); os.makedirs(os.path.join(dump, "sce_sys"))
        with self.assertRaises(SystemExit):
            P.title_of(dump)
        open(os.path.join(dump, "sce_sys", "param.json"), "w").write('{"titleId": "PPSA00009"}')
        self.assertEqual(P.title_of(dump), "PPSA00009")

    def test_runtime_problems(self):
        keel = os.path.join(self.tmp.name, "keel_gpu.dylib"); open(keel, "w").write("x")
        kyty = os.path.join(self.tmp.name, "kyty_gpu.dylib"); open(kyty, "w").write("x")
        self.assertEqual(P.runtime_problems("keel", "kyty", keel, {"NPS5_RENDERER": "metal"}), [])
        self.assertEqual(P.runtime_problems("kyty", "kyty", kyty, {}), [])
        self.assertTrue(P.runtime_problems("keel", "kyty", kyty, {}))      # no Keel library found: the plan fell back to Kyty
        self.assertTrue(P.runtime_problems("keel", "kyty", "", {}))
        self.assertTrue(P.runtime_problems("keel", "anyps5", keel, {}))
        self.assertTrue(P.runtime_problems("keel", "kyty", keel, {"NPS5_RENDERER": "vulkan"}))

    def test_package_problems(self):
        pkg = os.path.join(self.tmp.name, "a.pkg"); open(pkg, "w").write("x")
        ok = {"NPS5_PKG": pkg, "NPS5_PKGFSD": self.helper}
        self.assertEqual(P.pkg_problems(pkg, ok), [])
        self.assertEqual(P.pkg_problems(self.tmp.name, {}), [])           # a folder: nothing to check
        self.assertTrue(P.pkg_problems(pkg, {"NPS5_PKG": "/srv/other.pkg", "NPS5_PKGFSD": self.helper}))
        self.assertTrue(P.pkg_problems(pkg, {"NPS5_PKG": pkg}))

    def test_the_app_is_sealed_again_before_it_is_signed(self):
        cmd = P.seal_command("/x/T.app", self.pkg)
        self.assertEqual(cmd[1:], ["verify-app", "/x/T.app", "--seal", "--game", self.pkg, "--no-sign"])
        with open(os.path.join(REPO, "tools", "pack_standalone_app.py")) as f:
            src = f.read()
        self.assertLess(src.index("seal_command(app, game)"), src.index('["codesign", "--force", "--sign", "-", "--timestamp=none", app]'))
        self.assertLess(src.index('"\\n".join(late)'), src.index("seal_command(app, game)"))

    def test_launcher_line_cap(self):
        self.assertEqual(P.launcher_line_cap("char lines[256][1536]; int nl = 0;"), 256)
        self.assertEqual(P.launcher_line_cap("char lines[512][1536];"), 512)
        self.assertEqual(P.launcher_line_cap("enum { MAX_ENV_LINES = 1024 };\n static char lines[MAX_ENV_LINES][1536];"), 1024)
        self.assertEqual(P.launcher_line_cap("nothing"), 256)
        text = "# c\n" + "".join(f"K{i}=1\n" for i in range(257))
        self.assertIn("257 lines", P.line_cap_problem(text, 256))
        self.assertEqual(P.line_cap_problem(text, 512), "")
        self.assertEqual(P.line_cap_problem("# c\n" + "".join(f"K{i}=1\n" for i in range(256)), 256), "")

    def test_support_folder_is_where_a_double_click_looks(self):
        self.assertTrue(P.support_dir("PPSA00000").endswith("/Library/Application Support/nativeps5/PPSA00000"))
        self.assertEqual(P.support_dir("PPSA00000", "/x/y"), "/x/y")


class NoWayToMoveOrEmbedTheDump(unittest.TestCase):
    def test_options(self):
        out = subprocess.run([sys.executable, "-I", os.path.join(REPO, "tools", "pack_standalone_app.py"), "--help"],
                             capture_output=True, text=True).stdout
        for word in ("--assets", "--dedupe", "move", "clone"):
            self.assertNotIn(word, out)

    def test_source_never_moves_or_deletes_the_dump(self):
        with open(os.path.join(REPO, "tools", "pack_standalone_app.py")) as f:
            src = f.read()
        for word in ("shutil.move", "os.remove(", "shutil.rmtree(dump", "Resources/app0"):
            self.assertNotIn(word, src)


class Refusals(unittest.TestCase):
    def test_overlay(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(P.overlay_problem({}), "")                                         # profile expects none
            self.assertIn("./play", P.overlay_problem({"NPS5_OVERLAY_DIR": d}))                  # empty folder: not generated
            self.assertIn("not generated", P.overlay_problem({"NPS5_OVERLAY_DIR": d + "/nope"}))
            open(os.path.join(d, "x.meta.json"), "w").write("{}")
            self.assertTrue(P.overlay_problem({"NPS5_OVERLAY_DIR": d}))                          # only the generator's meta file
            open(os.path.join(d, "level.bin"), "w").write("x")
            self.assertEqual(P.overlay_problem({"NPS5_OVERLAY_DIR": d}), "")

    def test_prepared(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(P.prepared_problem({}, "kyty"), "")
            self.assertIn("--prepare-only", P.prepared_problem({"NPS5_PSM_CACHE_DIR": d}, "keel"))
            open(os.path.join(d, "psm.programs.bin"), "w").close()
            self.assertTrue(P.prepared_problem({"NPS5_PSM_CACHE_DIR": d}, "keel"))                # empty file
            open(os.path.join(d, "psm.programs.bin"), "w").write("x")
            self.assertEqual(P.prepared_problem({"NPS5_PSM_CACHE_DIR": d}, "keel"), "")

    def test_codes_are_the_contract(self):
        self.assertEqual(P.REFUSAL_CODES, ("not_built", "not_prepared", "no_overlay", "game_missing", "env_cap", "sign_failed"))
        with self.assertRaises(AssertionError):
            P.Refusal("other", "x")

    def test_json_lines(self):
        import json
        ok = json.loads(P.success_json("/a/B.app", "PPSA00000", "B", "keel", "aaaaaaaaaaaa", "bbbbbbbbbbbb", "cccccccccccc", ["w"]))
        self.assertEqual(list(ok), ["ok", "app", "title", "name", "runtime", "libs", "profile_sha", "warnings"])
        self.assertEqual((ok["ok"], ok["libs"]), (True, {"keel_gpu": "aaaaaaaaaaaa", "libnps5_gpu": "bbbbbbbbbbbb"}))
        no = json.loads(P.refusal_json("PPSA00000", "no_overlay", "words"))
        self.assertEqual(no, {"ok": False, "title": "PPSA00000", "error": "no_overlay", "message": "words"})
        self.assertNotIn("\n", P.success_json("/a", "t", "n", "keel", "", "", "", []))

    def test_cli_refuses_a_missing_game_with_json_and_exit_code(self):
        import json
        r = subprocess.run([sys.executable, "-I", os.path.join(REPO, "tools", "pack_standalone_app.py"), "--json", "/nonexistent/EP9000-PPSA00009_00-0.pkg"],
                           capture_output=True, text=True, env=dict(os.environ, NPS5_ROOT=REPO))
        self.assertNotEqual(r.returncode, 0)
        line = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual((line["ok"], line["error"], line["title"]), (False, "game_missing", "PPSA00009"))
        self.assertEqual(len(r.stdout.strip().splitlines()), 1)

    def test_profile_sha_is_the_game_tsv_hash(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "games", "PPSA00000"))
            self.assertEqual(P.profile_sha("PPSA00000", d), "")
            f = os.path.join(d, "games", "PPSA00000", "game.tsv")
            open(f, "w").write("a\n")
            a = P.profile_sha("PPSA00000", d)
            self.assertEqual(len(a), 12)
            self.assertEqual(a, P.sha12(f))
            open(f, "w").write("b\n")
            self.assertNotEqual(a, P.profile_sha("PPSA00000", d))

    def test_libnps5_gpu_source_is_the_dyld_folder_copy(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "libnps5_gpu.dylib"), "w").write("x")
            self.assertEqual(P.anyps5_gpu_source({"DYLD_LIBRARY_PATH": "/nope:" + d}), os.path.join(d, "libnps5_gpu.dylib"))
            self.assertEqual(P.anyps5_gpu_source({}), "")


class Fingerprint(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = self.root / "keel_gpu.dylib"
        self.anyps5 = self.root / "libnps5_gpu.dylib"
        self.lib.write_bytes(b"keel")
        self.anyps5.write_bytes(b"anyps5")
        profile = self.root / "games/PPSA00000/game.tsv"
        profile.parent.mkdir(parents=True)
        profile.write_bytes(b"profile")
        env = {"NPS5_KYTY_GPU_LIB": str(self.lib), "DYLD_LIBRARY_PATH": tmp.name}
        plan = SimpleNamespace(gpu="kyty", env=env)
        self.environ = {"NPS5_RECOMP_DIR": tmp.name}
        # enter + addCleanup by hand: TestCase.enterContext is Python 3.11+, and macOS's own python3 is 3.9
        def enter(cm):
            value = cm.__enter__()
            self.addCleanup(cm.__exit__, None, None, None)
            return value
        enter(patch.object(P, "_resolve_env", return_value=self.environ))
        self.compose = enter(patch.object(P, "_compose", return_value=plan))
        profile_sha = P.profile_sha
        enter(patch.object(P, "profile_sha", side_effect=lambda title: profile_sha(title, tmp.name)))

    def cli(self, *args, status=0):
        import json
        with patch.object(sys, "argv", ["pack", "--fingerprint", "--json", *args]), patch.object(sys, "stdout", new=StringIO()) as out, \
                patch.object(P, "pack") as pack, patch.object(P, "_run") as run:
            self.assertEqual(P.main(), status)
            pack.assert_not_called()
            run.assert_not_called()
        self.assertEqual(len(out.getvalue().splitlines()), 1)
        return json.loads(out.getvalue())

    def test_title_only_matches_pack(self):
        line = self.cli("--title", "PPSA00000")
        self.compose.assert_called_once_with("PPSA00000", self.environ, "keel")
        self.assertEqual(line, {"ok": True, "title": "PPSA00000", "runtime": "keel",
                                "libs": {"keel_gpu": P.sha12(self.lib), "libnps5_gpu": P.sha12(self.anyps5)},
                                "profile_sha": P.sha12(self.root / "games/PPSA00000/game.tsv")})

        # A synthetic build result. No build, copy or signing commands.
        launcher = self.root / "pkg/pack/assets/launcher.c"
        launcher.parent.mkdir(parents=True)
        launcher.write_text("NPS5_LAUNCH_HOOK")
        res = self.root / "Contents/Resources"
        res.mkdir(parents=True)
        (res / "launch.env").touch()
        (res / P.HOOK_NAME).touch()
        with patch.multiple(P, NPS5_BIN=str(launcher), HOOK_SUPPORT_FILES=(), prepared_problem=lambda *_: "",
                            rewrite_env=lambda *_: ({}, [], []), _find_app=lambda *_: str(self.root),
                            bundle_problems=lambda *_: [], _run=lambda *_args, **_kw: None):
            packed = P.pack(str(self.root), 1, title="PPSA00000", support=str(self.root), to=str(self.root))
        for key in ("title", "runtime", "profile_sha"):
            self.assertEqual(line[key], packed[key])
        self.assertEqual(line["libs"], {key: packed[key] for key in ("keel_gpu", "libnps5_gpu")})

    def test_game_supplies_title(self):
        pkg = self.root / "PPSA00001.pkg"
        pkg.touch()
        line = self.cli("--runtime", "kyty", str(pkg))
        self.assertEqual((line["title"], line["runtime"]), ("PPSA00001", "kyty"))
        self.compose.assert_called_once_with("PPSA00001", self.environ, "kyty")

    def test_readable_line(self):
        with patch.object(sys, "argv", ["pack", "--fingerprint", "--title", "PPSA00000"]), patch.object(sys, "stdout", new=StringIO()) as out:
            self.assertEqual(P.main(), 0)
        self.assertEqual(len(out.getvalue().splitlines()), 1)
        for word in ("PPSA00000", "keel", P.sha12(self.lib), P.sha12(self.anyps5), P.profile_sha("PPSA00000")):
            self.assertIn(word, out.getvalue())

    def test_compose_refusal(self):
        self.compose.side_effect = SystemExit("no runtime")
        line = self.cli("--title", "PPSA00000", status=1)
        self.assertEqual(line["error"], "not_built")
        self.assertIn("no runtime", line["message"])

    def test_missing_library(self):
        for lib in (self.anyps5, self.lib):
            with self.subTest(lib=lib.name):
                data = lib.read_bytes()
                lib.unlink()
                line = self.cli("--title", "PPSA00000", status=1)
                lib.write_bytes(data)
                self.assertEqual((line["ok"], line["title"], line["error"]), (False, "PPSA00000", "not_built"))

    def test_missing_id(self):
        self.assertEqual(self.cli(status=1), {"ok": False, "title": "", "error": "game_missing",
                                              "message": "give --title or the game"})
        self.compose.assert_not_called()


class Portable(unittest.TestCase):
    def test_package_words(self):
        with tempfile.TemporaryDirectory() as d:
            pkg = os.path.join(d, "EP9000-PPSA00000_00-0000000000000000.pkg"); open(pkg, "wb").write(b"x")
            env = {"NPS5_APP0_DIR": "/srv/scratch/game/x/app0"}
            P.portable_game_words(env, pkg, "PPSA00000")
            self.assertEqual(env["NPS5_APP0_DIR"], "${SUPPORT}/game/EP9000-PPSA00000_00-0000000000000000/app0")
            self.assertEqual(env["NPS5_HOOK_NEED"], pkg + ":" + env["NPS5_APP0_DIR"] + "/eboot.bin")
            self.assertEqual(env["NPS5_LAUNCH_HOOK"], "${CONTENTS}/Resources/nps5-resolve-game")
            self.assertIn("NPS5_HOOK_NEED", P.LATE_KEYS)

    def test_dump_folder_words(self):
        with tempfile.TemporaryDirectory() as d:
            env = {}
            P.portable_game_words(env, d, "PPSA00000")
            self.assertEqual((env["NPS5_APP0_DIR"], env["NPS5_HOOK_NEED"]), (d, d))

    def test_retarget(self):
        t = "A=1\nPS4_APP_DIR=/srv/scratch/game/x/app0\nB=2\n"
        self.assertEqual(P.retarget_launch_env(t, "${SUPPORT}/game/x/app0"), "A=1\nPS4_APP_DIR=${SUPPORT}/game/x/app0\nB=2\n")

    def test_identity_is_content_not_place(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a.pkg"), os.path.join(d, "b.pkg")
            for f in (a, b):
                open(f, "wb").write(b"PKGDATA" * 100)
            ia, ib = P.game_identity(a, "PPSA00000", "G", []), P.game_identity(b, "PPSA00000", "G", [])
            self.assertEqual((ia["size"], ia["sha"]), (ib["size"], ib["sha"]))
            self.assertEqual(ia["kind"], "package")
            self.assertEqual(P.game_identity(d, "PPSA00000", "G", ["/g"])["kind"], "folder")

    def test_support_mark(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            P.write_support_mark(d, {"title": "PPSA00000", "kind": "package", "pkg": "/p.pkg", "size": 5, "sha": "ab"})
            m = json.load(open(os.path.join(d, "game.json")))
            self.assertEqual((m["path"], m["size"], m["sha"]), ("/p.pkg", 5, "ab"))


if __name__ == "__main__":
    unittest.main()
