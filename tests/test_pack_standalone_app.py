#!/usr/bin/env python3
"""Tests of tools/pack_standalone_app.py: the composed environment is rewritten, checked and written without anything of this machine in it,
and the tool offers no way to move or embed the game dump. Synthetic environments only; no title, no build, no GPU."""
import importlib.util, os, subprocess, sys, tempfile, unittest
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


if __name__ == "__main__":
    unittest.main()
