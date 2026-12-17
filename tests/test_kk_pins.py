"""KosmicKrisp pins: EXPECTED_TREE / MESA_COMMIT are full git hashes and the patch series is gap-free."""
import os
import re
import unittest

KK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kosmickrisp")


def _read(name):
    with open(os.path.join(KK, name)) as f:
        return f.read().strip()


class KkPins(unittest.TestCase):
    def test_hashes(self):
        for name in ("EXPECTED_TREE", "MESA_COMMIT"):
            self.assertRegex(_read(name), r"^[0-9a-f]{40}$", name)

    def test_patches_numbered_without_gaps(self):
        nums = sorted(int(m.group(1)) for m in
                      (re.match(r"(\d{4})-.*\.patch$", p) for p in os.listdir(os.path.join(KK, "patches"))) if m)
        self.assertEqual(nums, list(range(1, len(nums) + 1)))

    def test_archive_flush_patch_present(self):
        names = os.listdir(os.path.join(KK, "patches"))
        self.assertTrue(any(n.startswith("0041-") for n in names), "patch 0041 (nps5_kk_archive_flush) missing")

    def test_fx_plain_compiler_patch_present(self):
        names = os.listdir(os.path.join(KK, "patches"))
        self.assertTrue(any(n.startswith("0043-") for n in names), "patch 0043 (MetalFX plain compiler, archfix) missing")

    def test_canon_mesh_patch_present_and_default_off(self):
        names = [n for n in os.listdir(os.path.join(KK, "patches")) if n.startswith("0044-")]
        self.assertEqual(len(names), 1, "patch 0044 (KK_MSL_CANON_MESH, folfix) missing")
        body = open(os.path.join(KK, "patches", names[0])).read()
        # default off: the variable is read once, empty / unset / "0" leave `plain` exactly as before
        self.assertIn('getenv("KK_MSL_CANON_MESH")', body)
        self.assertIn('canon_mesh = e && e[0] && strcmp(e, "0") != 0;', body)
        self.assertIn("(canon_mesh && st == MESA_SHADER_MESH)", body)
        self.assertIn("st == MESA_SHADER_COMPUTE ||", body)       # the three plain stages are still accepted without the variable

    def test_nan_bits_patch_present_and_default_off(self):
        names = [n for n in os.listdir(os.path.join(KK, "patches")) if n.startswith("0053-")]
        self.assertEqual(len(names), 1, "patch 0053 (KK_NAN_BITS, kklight) missing")
        body = open(os.path.join(KK, "patches", names[0])).read()
        self.assertIn('debug_get_bool_option("KK_NAN_BITS", (settings->msl_opt & KK_MSL_OPT_NAN_BITS) != 0)', body)
        # off by default: the patch does not touch the default set, so a title without the word keeps its shader text
        self.assertFalse([l for l in body.splitlines() if l.startswith(("+#define KK_MSL_OPT_DEFAULT", "+   (0xfu"))])
        self.assertIn('CHECK(!(KK_MSL_OPT_DEFAULT & KK_MSL_OPT_NAN_BITS), "off by default");', body)

    def test_fast_trig_and_keep_inf_patches_present_and_default_off(self):
        for number, word, bit in (("0054", "KK_FAST_TRIG", "FAST_TRIG"), ("0055", "KK_KEEP_INF", "KEEP_INF")):
            names = [n for n in os.listdir(os.path.join(KK, "patches")) if n.startswith(number + "-")]
            self.assertEqual(len(names), 1, "patch %s (%s, kkgap) missing" % (number, word))
            body = open(os.path.join(KK, "patches", names[0])).read()
            self.assertIn('debug_get_bool_option("%s", (settings->msl_opt & KK_MSL_OPT_%s) != 0)' % (word, bit), body)
            # off by default: a title without the word keeps its shader text
            self.assertFalse([l for l in body.splitlines() if l.startswith(("+#define KK_MSL_OPT_DEFAULT", "+   (0xfu"))])
            self.assertIn('CHECK(!(KK_MSL_OPT_DEFAULT & KK_MSL_OPT_%s), "off by default");' % bit, body)


if __name__ == "__main__":
    unittest.main()
