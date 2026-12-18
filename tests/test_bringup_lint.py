#!/usr/bin/env python3
"""tests for tools/bringup_lint.py and the run-path stale-build hook: synthetic inputs only. python3 -I tests/test_bringup_lint.py"""
import os, struct, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import bringup_lint as bl, nid_match as nm  # noqa: E402

ANALYZE_BAD = """Missing / Unsupported:  3 instructions (0.00%)
Missing Unique Opcodes: 2
-------------------------------------------------------------------
  Missing Instructions Requiring Lifter Implementation
-------------------------------------------------------------------
  Rank  Opcode                  Occurrences   Percentage
  -----------------------------------------------------------------
  [1 ]  VDPPD                   2             (0.000%)
  [2 ]  VMOVNTPD                1             (0.000%)

  Host shims
"""
ANALYZE_OK = "Missing / Unsupported:  0 instructions (0.00%)\nMissing Unique Opcodes: 0\n"


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f: f.write(text)
    return path


def report(*lines):
    return "DT_NEEDED:\n  libkernel.prx\n  libfoo.prx\n\nUnresolved symbols by library\n\n" + "\n".join(lines) + "\n"


class Opcodes(unittest.TestCase):
    def test_fail_lists_each_mnemonic(self):
        st, summ, det = bl.check_opcodes(ANALYZE_BAD, [])
        self.assertEqual(st, bl.FAIL); self.assertIn("VDPPD x2", det); self.assertIn("VMOVNTPD x1", det)

    def test_pass_and_allow_note(self):
        self.assertEqual(bl.check_opcodes(ANALYZE_OK, [])[0], bl.PASS)
        st, _, det = bl.check_opcodes(ANALYZE_OK, ["-allow-unsupported"])
        self.assertEqual(st, bl.PASS); self.assertTrue(det)

    def test_known_flag_named(self):
        st, _, det = bl.check_opcodes(ANALYZE_BAD.replace("VDPPD", "ENDBR64"), [])
        self.assertTrue(any("-cet-nop" in d for d in det))

    def test_skip_without_input(self):
        self.assertEqual(bl.check_opcodes(None, [])[0], bl.SKIP)


class Nids(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.nid = nm.compute_nid("sceFooBar"); self.nid2 = nm.compute_nid("sceStaleOne"); self.nid3 = nm.compute_nid("sceNobody")
        put(self.d + "/any/lib.cpp", 'void f(){ call("sceFooBar"); }\n')
        put(self.d + "/ours/shims.go", 'var x = "sceStaleOne"\n')
        self.rep = report("## libfoo (3)", "  %s#a#b -> sceFooBar relocs=1" % self.nid, "  %s#a#b -> sceStaleOne relocs=1" % self.nid2,
                          "  %s#a#b -> sceNobody relocs=1" % self.nid3)

    def test_match_unmatched_warn(self):
        st, summ, det = bl.check_nids(self.rep.replace("sceStaleOne", "x").replace(self.nid2, "AAAAAAAAAAA"), [("anyps5", self.d + "/any")], 5)
        self.assertEqual(st, bl.WARN); self.assertIn("MATCH 1", summ); self.assertIn("UNMATCHED 2", summ)

    def test_stale_is_fail(self):
        st, summ, det = bl.check_nids(self.rep, [("anyps5", self.d + "/any"), ("ours", self.d + "/ours")], 5)
        self.assertEqual(st, bl.FAIL); self.assertIn("STALE 1", summ); self.assertTrue(any("rebuild BOTH" in x for x in det))

    def test_none_unresolved(self):
        self.assertEqual(bl.check_nids(report("## libfoo (0)"), [], 5)[0], bl.PASS)


class Modules(unittest.TestCase):
    def test_never_loaded_warns(self):
        d = tempfile.mkdtemp(); put(d + "/sce_module/libc.prx", ""); put(d + "/libextra.prx", ""); put(d + "/eboot.bin", "")
        st, summ, det = bl.check_modules(bl.shipped_modules(d), bl.linked_modules(report(), "Linked module libc.prx (1 exports)\n"), True)
        self.assertEqual(st, bl.WARN); self.assertTrue(any("libextra" in x for x in det))

    def test_all_linked(self):
        f = put(tempfile.mkdtemp() + "/m.txt", "== a/app0/libfoo.prx: 3 imports\n== a/app0/sce_module/libc.prx: 1 imports\n")
        st, *_ = bl.check_modules(bl.shipped_modules(None, f), bl.linked_modules(report() + "", "Linked module libc.prx\n"), True)
        self.assertEqual(st, bl.PASS)   # libfoo is in DT_NEEDED of the report


class Memory(unittest.TestCase):
    def test_failed_request_vs_profile(self):
        log = "sceKernelAllocateDirectMemory failed: wanted 3034 MiB, only 5376 MiB total\nGiveDirectMemory failed: wanted 6000 MiB, 5376 MiB total\n"
        st, _, det = bl.check_memory(None, {}, [log], None)
        self.assertEqual(st, bl.FAIL)
        st, _, _ = bl.check_memory(None, {"PS4_DIRECT_MEM_SIZE": "12G"}, [log], None)
        self.assertEqual(st, bl.PASS)

    def test_amm_without_row_warns(self):
        st, _, det = bl.check_memory(None, {}, [], report("  X#a#b -> sceAmprAmmGiveDirectMemory relocs=1"))
        self.assertEqual(st, bl.WARN)

    def test_parse_size(self):
        self.assertEqual(bl.parse_size("12G"), 12 << 30); self.assertEqual(bl.parse_size("512m"), 512 << 20)

    def test_procparam_plain_elf(self):
        # ELF64 with one PT_LOAD (va 0x1000 at file 0x1000) holding procparam, mem param, a flex-size cell
        img = bytearray(0x2000)
        pp, mp, cell = 0x1000, 0x1100, 0x1200
        struct.pack_into("<QIIQ", img, pp, 0x50, 0x4942524F, 8, 0x5050001)
        struct.pack_into("<Q", img, pp + 64, mp)
        struct.pack_into("<QQQ", img, mp, 0x20, 0, cell)
        struct.pack_into("<Q", img, cell, 448 << 20)
        eh = bytearray(64); eh[:4] = b"\x7fELF"
        struct.pack_into("<Q", eh, 0x20, 64); struct.pack_into("<HH", eh, 0x36, 56, 2)
        ph1 = struct.pack("<IIQQQQQQ", PT := 1, 5, 0x1000, 0x1000, 0x1000, 0x1000, 0x1000, 0x1000)
        ph2 = struct.pack("<IIQQQQQQ", 0x61000001, 4, 0x1000, 0x1000, 0x1000, 0x50, 0x50, 8)
        img[:64 + 112] = bytes(eh) + ph1 + ph2
        f = tempfile.mkdtemp() + "/eboot.bin"
        with open(f, "wb") as fh: fh.write(img)
        flex, sdk, _ = bl.procparam_flex_bytes(f)
        self.assertEqual(flex, 448 << 20); self.assertEqual(sdk, 0x5050001)


class Profile(unittest.TestCase):
    def test_testonly_in_profile_fails(self):
        d = tempfile.mkdtemp()
        p = put(d + "/game.tsv", "env\tNPS5_UNRESOLVED_RET0=1\t-\tbring-up\nenv\tPS4_BACKGROUND_WINDOW=visible\t-\tx\nenv\tNPS5_FOO=1\t-\tx\n")
        st, _, det = bl.check_profile([p], [], [], [])
        self.assertEqual(st, bl.FAIL); self.assertIn("NPS5_UNRESOLVED_RET0=1", det[0]); self.assertNotIn("NPS5_FOO", det[0])

    def test_allow(self):
        p = put(tempfile.mkdtemp() + "/game.tsv", "env\tNPS5_UNRESOLVED_RET0=1\t-\tx\n")
        self.assertEqual(bl.check_profile([p], [], [], ["NPS5_UNRESOLVED_RET0"])[0], bl.PASS)

    def test_pad_gate_and_script(self):
        s = put(tempfile.mkdtemp() + "/play.sh", "export PS4_HOST_PAD=0 PS4_PAD_BACKGROUND=0 NPS5_SHOW_FPS=1\n./app\n")
        st, _, det = bl.check_profile([], [s], [], [])
        self.assertEqual(st, bl.FAIL)
        self.assertTrue(any("PS4_HOST_PAD=0" in x for x in det)); self.assertTrue(any("pad gated off" in x and "PS4_PAD_BACKGROUND=0" in x for x in det))
        self.assertFalse(any("NPS5_SHOW_FPS" in x for x in det))   # a play script may show fps

    def test_metal3(self):
        p = put(tempfile.mkdtemp() + "/t.env", "PS4_GNM_METAL=3\n")
        st, _, det = bl.check_profile([p], [], [], [])
        self.assertEqual(st, bl.WARN); self.assertTrue(any("Metal 3" in x for x in det))
        lg = put(tempfile.mkdtemp() + "/s.txt", "[gnm-draw] backend metal3 (PS4_GNM_METAL=3)\n")
        self.assertEqual(bl.check_profile([], [], [lg], [])[0], bl.WARN)

    def test_default_expansion(self):
        s = put(tempfile.mkdtemp() + "/r.sh", "PS4_BACKGROUND_WINDOW=${PS4_BACKGROUND_WINDOW:-visible} ./app\n")
        self.assertEqual(bl.read_words(s)["PS4_BACKGROUND_WINDOW"], "visible")


class Driver(unittest.TestCase):
    def test_exit_codes(self):
        d = tempfile.mkdtemp()
        a = put(d + "/analyze_eboot.txt", ANALYZE_BAD); h = put(d + "/hle_report.txt", report("## libfoo (0)"))
        self.assertEqual(bl.main(["T", "--bringup-dir", d]), 2)
        os.remove(a); put(d + "/analyze_eboot.txt", ANALYZE_OK)
        self.assertEqual(bl.main(["T", "--bringup-dir", d]), 0)
        g = put(d + "/m.tsv", "env\tPS4_GNM_METAL=3\n")
        self.assertEqual(bl.main(["T", "--bringup-dir", d, "--profile", put(d + "/p.env", "PS4_GNM_METAL=3\n")]), 1)


class RunHook(unittest.TestCase):
    def test_refuse_warn_ignore_and_missing(self):
        spec = __import__("importlib.util").util.spec_from_file_location("nps5_run", os.path.join(ROOT, "scripts", "nps5lib", "run.py"))
        run = __import__("importlib.util").util.module_from_spec(spec); sys.modules.setdefault("nps5_run", run)
        try: spec.loader.exec_module(run)
        except Exception as e: self.skipTest("run.py not importable standalone: %s" % e)
        d = tempfile.mkdtemp(); put(d + "/bin/app", ""); put(d + "/bringup.stamp", "{}")
        stale = lambda p: (2, ["shim table changed since translate: re-translate (delete nps5.stamp)"])
        notes, bad = run.stale_build_check(d + "/bin/app", {}, check=stale)
        self.assertIn("shim table changed", bad)
        notes, bad = run.stale_build_check(d + "/bin/app", {"NPS5_STAMP_WARN": "1"}, check=stale)
        self.assertIsNone(bad); self.assertTrue(notes)
        self.assertEqual(run.stale_build_check(d + "/bin/app", {"NPS5_STAMP_IGNORE": "1"}, check=stale), ([], None))
        os.remove(d + "/bringup.stamp")
        notes, bad = run.stale_build_check(d + "/bin/app", {}, check=stale)
        self.assertIsNone(bad); self.assertTrue(any("no bringup.stamp" in n for n in notes))


if __name__ == "__main__":
    unittest.main()
