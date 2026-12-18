#!/usr/bin/env python3
"""Tests for tools/crash_classify.py. Synthetic crash.txt / stderr fixtures built from the signatures of real bring-up
runs (field names and shapes only; addresses and names are made up). No game data."""
import os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import crash_classify as C  # noqa: E402

REG = C.load_registry()


def crash(**kw):
    base = {"signal": "10 (SIGBUS)", "si_code": "1", "reason": "memory fault in guest code", "guest_rip": "0x1000100",
            "guest_function": "fn_1000000", "guest_function_entry": "0x1000000"}
    base.update(kw)
    return "nps5 crash report v1\n" + "".join("%s: %s\n" % kv for kv in base.items()) + "guest_registers: (live)\n  rax = 0x0\n"


def run(tmp, name, crash_text=None, stderr="", log="", env=""):
    d = os.path.join(tmp, name); os.makedirs(d)
    for fn, t in (("crash.txt", crash_text), ("stderr.txt", stderr), ("log.jsonl", log), ("env.txt", env)):
        if t:
            open(os.path.join(d, fn), "w").write(t)
    return d


class Classify(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()

    def cls(self, *dirs, applied=None):
        return C.classify(list(dirs), applied or {}, REG, [])

    def test_h1_switch_proposed_and_auto(self):
        d = run(self.t, "a", crash(fault_class="unmapped guest address", fault_addr="0x10129bf5fd8", fault_guest_addr="0x129bf5fd8"))
        r = self.cls(d)
        self.assertEqual((r["class"], r["confidence"]), ("H1", "medium"))
        self.assertEqual(r["action"]["switch"], "NPS5_PTHREAD_SELF_GUEST=1")
        self.assertTrue(r["auto"])

    def test_h1_high_when_address_varies_at_same_pc(self):
        a = run(self.t, "a", crash(fault_class="unmapped guest address", fault_addr="0x1000000001", fault_guest_addr="0x76d2021600"))
        b = run(self.t, "b", crash(fault_class="unmapped guest address", fault_addr="0x1000000002", fault_guest_addr="0x752c4a1800"))
        r = self.cls(a, b)
        self.assertEqual(r["confidence"], "high")
        self.assertTrue(any("different fault_addr" in e for e in r["evidence"]))

    def test_h1_with_switch_already_applied_is_a_code_fix(self):
        d = run(self.t, "a", crash(fault_class="unmapped guest address", fault_addr="0x1", fault_guest_addr="0x76d2021600",
                                   note="unresolved import sceFoo (NID AAAAAAAAAAA, lib libx) called from guest 0x1234"),
                env="NPS5_PTHREAD_SELF_GUEST=1\n")
        r = self.cls(d)
        self.assertEqual(r["class"], "H1")
        self.assertEqual(r["action"]["kind"], "code")
        self.assertFalse(r["auto"])
        self.assertTrue(r["also"] and "sceFoo" in r["also"][0])

    def test_h3_image_fault(self):
        d = run(self.t, "a", crash(fault_class="guest image", fault_range_name="image", fault_range_lo="0x400000", fault_range_hi="0xe7c8000", fault_guest_addr="0xb1f7ff8"))
        r = self.cls(d)
        self.assertEqual((r["class"], r["action"]["switch"]), ("H3", "NPS5_QMP_IMAGE=1"))
        self.assertTrue(r["auto"])
        r = self.cls(d, applied={"NPS5_QMP_IMAGE": "1"})
        self.assertEqual(r["action"]["kind"], "stop")

    def test_u1_abort_unresolved_import(self):
        d = run(self.t, "a", crash(signal="6 (SIGABRT)", reason="abort() after a runtime-reported error (see note)",
                                   note="unresolved import sceFooBar (NID Q07J7XpvhrU, lib libSceX) called from guest 0x417188d", hle_function="shim_sceKernelDebugRaise"))
        r = self.cls(d)
        self.assertEqual((r["class"], r["confidence"], r["auto"]), ("U1", "high", False))
        self.assertIn("nid_match", r["action"]["text"])

    def test_u2_when_nid_match_says_stale(self):
        import nid_match as N
        root = os.path.join(self.t, "ours"); os.makedirs(root)
        open(os.path.join(root, "t.go"), "w").write('var x = "sceFooBar"\n')
        nid = N.compute_nid("sceFooBar")
        d = run(self.t, "a", crash(signal="6 (SIGABRT)", reason="abort() after a runtime-reported error (see note)",
                                   note="unresolved import sceFooBar (NID %s, lib libx) called from guest 0x1" % nid))
        r = C.classify([d], {}, REG, [("ours", root)])
        self.assertEqual(r["class"], "U2")
        self.assertIn("rebuild", r["action"]["text"])

    def test_m1_null_guard_with_failed_direct_alloc(self):
        log = '{"msg":"sceKernelAllocateDirectMemory: no free 3034 MiB in [0x0, 0x150000000) of 5376 MiB"}\n'
        d = run(self.t, "a", crash(fault_class="guest null guard (null or near-null guest pointer)", fault_guest_addr="0x0"), log=log)
        r = self.cls(d)
        self.assertEqual(r["class"], "M1")
        self.assertEqual(r["action"]["switch"], "PS4_DIRECT_MEM_SIZE=12G")
        self.assertFalse(r["auto"])  # a size is a person's decision
        self.assertEqual(self.cls(d, applied={"PS4_DIRECT_MEM_SIZE": "12G"})["action"]["kind"], "stop")

    def test_null_guard_without_log_is_not_m1(self):
        d = run(self.t, "a", crash(fault_class="guest null guard (null or near-null guest pointer)", fault_guest_addr="0x0"))
        self.assertEqual(self.cls(d)["class"], "NEW")

    def test_w1_beats_h2(self):
        # the same crash.txt shape as an H2 (unmapped host address that is mapped with the bias) but the host symbol names the probe
        f = dict(reason="memory fault in runtime/HLE code", fault_class="unmapped host address", fault_addr="0x13bb14000",
                 fault_addr_as_guest_would_be_host="0x1013bb14000", host_symbol="_ZN9AgcDriver8Graphics26ProbeImportWriteProtectionERKNS0_7ContextE+0x9b4",
                 hle_function="shim_sceKernelWaitSema")
        r = self.cls(run(self.t, "a", crash(**f)))
        self.assertEqual((r["class"], r["action"]["switch"], r["auto"]), ("W1", "APS5_WRITE_WATCH_IMPORTS=unwatch", True))
        r = self.cls(run(self.t, "b", crash(**dict(f, host_symbol="__pthread_kill+0x8"))))
        self.assertEqual(r["class"], "H2")
        self.assertIn("wv11", r["action"]["text"])
        r = self.cls(run(self.t, "c", crash(**f)), applied={"APS5_WRITE_WATCH_IMPORTS": "unwatch"})
        self.assertEqual(r["action"]["kind"], "stop")

    def test_x1_exception_lines(self):
        base = dict(signal="6 (SIGABRT)", reason="abort() (uncaught C++ exception, assert, or runtime abort); see stderr/log for the message", hle_function="shim_x")
        r = self.cls(run(self.t, "a", crash(**dict(base, cxx_exception="std::out_of_range: vector"))))
        self.assertEqual((r["class"], r["confidence"]), ("X1", "high"))
        self.assertTrue(any("std::out_of_range" in e for e in r["evidence"]))
        r = self.cls(run(self.t, "b", crash(**dict(base, objc_exception="NSInvalidArgumentException: nil"))))
        self.assertTrue(any("objc_exception" in e for e in r["evidence"]))
        r = self.cls(run(self.t, "c", crash(**base)))
        self.assertEqual((r["class"], r["confidence"]), ("X1", "medium"))
        self.assertIn("rerun", r["action"]["text"])

    def test_i1_unsupported_instruction(self):
        se = ("\n=====\nFATAL: Unsupported guest instruction executed!\n  Guest RIP:   0x1455e84\n  Function:    fn_0x1455aa0 (offset +0x3e4)\n"
              "  Instruction: Prefix(0xc5) Prefix(0xf9) VMOVNTPD [RCX+0xb0], X1\n=====\n")
        r = self.cls(run(self.t, "a", stderr=se))
        self.assertEqual((r["class"], r["confidence"], r["auto"]), ("I1", "high", False))
        self.assertIn("VMOVNTPD", r["action"]["text"])

    def test_d1_data_abort_garbage_pointer(self):
        se = ("FATAL: Signal 11 at host address 0x6875020dc0001018 (mem_base=0x20000000000)\nRIP=0x28c6ee0\n"
              "In recompiled guest code (fn_0x1632340+0x6b0); live guest registers:\nCause: a fault of this thread (ESR 0x92000044: data abort, FAR 0x6875020dc0001018)\n")
        r = self.cls(run(self.t, "a", stderr=se))
        self.assertEqual((r["class"], r["confidence"]), ("D1", "high"))
        self.assertIn("fn_0x1632340", r["action"]["text"])

    def test_g3_gate_fail_and_clean_run(self):
        r = self.cls(run(self.t, "a", stderr="[gnm-gate] live=58 live_libs=11 verdict=FAIL\n"))
        self.assertEqual(r["class"], "G3")
        self.assertEqual(self.cls(run(self.t, "b", stderr="[gnm-gate] live=0 verdict=PASS\n"))["class"], "NEW")

    def test_unknown_is_new_and_exit_code(self):
        d = run(self.t, "a", crash(reason="something never seen"))
        r = self.cls(d)
        self.assertEqual((r["class"], r["auto"]), ("NEW", False))
        self.assertEqual(C.main([d]), 1)

    def test_crash_txt_path_and_registry_integrity(self):
        d = run(self.t, "a", crash(fault_class="guest image", fault_range_name="image"))
        self.assertEqual(self.cls(os.path.join(d, "crash.txt"))["class"], "H3")
        for r in REG:  # every switch row carries a class, a safe flag and a scope
            self.assertIn(r["scope"], ("title", "generic"))
        self.assertTrue(any(r["safe"] for r in REG) and any(not r["safe"] for r in REG))


if __name__ == "__main__":
    unittest.main()
