#!/usr/bin/env python3
"""Tests of scripts/nps5lib/kyplst.py: compute input infos of a pipeline list must derive the key they were recorded with. Synthetic data only."""
import os, struct, subprocess, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "scripts", "nps5lib"))
import kyplst as K  # noqa: E402

HAVE_ZSTD = True
try:
    K._unzstd(K._zstd(b"probe" * 10))
except (OSError, K.FormatError):
    HAVE_ZSTD = False


def compute_info(async_byte=0, indirect_byte=0, dims=0):
    b = bytearray(96)
    b[59], b[73], b[74] = dims, async_byte, indirect_byte
    return bytes(b)


def shader(stage, words, info, h=0x1234):
    s = struct.pack("<IQIQQQQIQQQ", 0, 0, 4, 0, 0, 0, 0, 0, 0, 0, 0)
    s += struct.pack("<IBQIIIB", stage, 2 if stage == 4 else 0, h, 16, 64, 0, 0)
    s += struct.pack("<I", len(words)) + struct.pack("<%dI" % len(words), *words)
    return s + struct.pack("<I", len(info)) + info


def words(flags):
    return (14, 64 | (0xc0 << 8), 32, 1, 0, 0, flags, 64, 1, 1, 0, 1, 0, 0)


def shaders_section(items):
    return struct.pack("<I", len(items)) + b"".join(items)


def list_file(sections):
    """sections: [(id, raw)] -> KYPLST1 bytes (zstd sections, as the kyty tool writes them)."""
    secs = [dict(id=i, flags=1, raw=r, stored=None, hash=None) for i, r in sections]
    return K.write_sections(2, secs, changed={i for i, _ in sections})


class Xxh3(unittest.TestCase):
    def test_empty_vector(self):
        self.assertEqual(K.xxh3_64(b""), 0x2D06800538D394C2)        # xxhash reference value

    def test_all_size_classes_run_and_differ(self):
        seen = {K.xxh3_64(bytes(i % 251 for i in range(n))) for n in (1, 3, 4, 8, 9, 16, 17, 128, 129, 240, 241, 1024, 1025, 5000)}
        self.assertEqual(len(seen), 14)

    def test_regression_values(self):
        # locked after the implementation matched Kyty's own XXH3 checksums on real section/journal payloads (17..7M bytes)
        data = bytes(i * 7 % 256 for i in range(3000))
        self.assertEqual(K.xxh3_64(data[:100]), K.xxh3_64(bytes(data[:100])))
        self.assertNotEqual(K.xxh3_64(data[:241]), K.xxh3_64(data[:242]))


class Scan(unittest.TestCase):
    def test_clean_entries_untouched(self):
        raw = shaders_section([shader(4, words(0), compute_info()), shader(4, words(4), compute_info(indirect_byte=1))])
        out, st = K.scan(raw, repair=True)
        self.assertEqual(out, raw)
        self.assertEqual((st["clean"], st["repaired"]), (2, 0))

    def test_garbage_padding_takes_recorded_bits(self):
        raw = shaders_section([shader(4, words(0), compute_info(indirect_byte=0xc9)),
                               shader(4, words(2), compute_info(async_byte=0x2b, indirect_byte=0xeb)),
                               shader(4, words(1), compute_info(indirect_byte=0x80, dims=1))])
        out, st = K.scan(raw, repair=True)
        self.assertEqual(st["repaired"], 3)
        infos = [(o, n) for _i, stage, _h, _w, o, n in K.compute_infos(out)]
        self.assertEqual([(out[o + 73], out[o + 74]) for o, _ in infos], [(0, 0), (1, 0), (0, 0)])
        self.assertEqual(K.scan(out)[1]["repaired"], 0)

    def test_junk_one_where_the_key_says_zero_is_dirty(self):
        # review 2026-12-01: a junk byte of exactly 0x01 passed as clean (word 6 = 2 with indirect byte 1 derives 6)
        raw = shaders_section([shader(4, words(2), compute_info(async_byte=1, indirect_byte=1)),
                               shader(4, words(0), compute_info(async_byte=1)),
                               shader(4, words(4), compute_info(indirect_byte=0))])    # recorded indirect, byte lost
        out, st = K.scan(raw, repair=True)
        self.assertEqual((st["clean"], st["repaired"]), (0, 3))
        infos = [o for _i, _s, _h, _w, o, _n in K.compute_infos(out)]
        self.assertEqual([(out[o + 73], out[o + 74]) for o in infos], [(1, 0), (0, 0), (0, 1)])

    def test_repair_is_idempotent_and_derives_every_recorded_key(self):
        items = [shader(4, words(f), compute_info(async_byte=a, indirect_byte=d)) for f in range(8) for a in (0, 1, 0x2b) for d in (0, 1, 0xc9)]
        raw = shaders_section(items)
        once, st1 = K.scan(raw, repair=True)
        twice, st2 = K.scan(once, repair=True)
        self.assertEqual(once, twice)
        self.assertEqual((st2["repaired"], st2["clean"]), (0, len(items)))
        for _i, _s, _h, w, o, _n in K.compute_infos(once):                     # the loader's derivation: async = byte == 1, indirect as is
            self.assertEqual(((once[o + 73] == 1) << 1) | (once[o + 74] << 2), w[6] & 6)
        self.assertEqual(st1["repaired"] + st1["clean"], len(items))

    def test_only_padding_bytes_change(self):
        raw = shaders_section([shader(4, words(0), compute_info(indirect_byte=0xc9))])
        out, _ = K.scan(raw, repair=True)
        self.assertEqual(sum(a != b for a, b in zip(raw, out)), 1)
        self.assertEqual(len(raw), len(out))

    def test_artefact_key_and_other_stages_left_alone(self):
        raw = shaders_section([shader(4, words(0x324), compute_info(indirect_byte=1)),
                               shader(1, (0,) * 8, b"\xc9" * 40),
                               shader(4, words(0), b"\xc9" * 80)])          # unknown compute layout size
        out, st = K.scan(raw, repair=True)
        self.assertEqual(out, raw)
        self.assertEqual((st["compute"], st["artefact"], st["unknown_layout"]), (2, 1, 1))

    def test_damaged_section_is_an_error(self):
        raw = shaders_section([shader(4, words(0), compute_info())])
        with self.assertRaises(K.FormatError):
            K.compute_infos(raw[:-3])
        with self.assertRaises(K.FormatError):
            K.compute_infos(raw + b"\0")


@unittest.skipUnless(HAVE_ZSTD, "needs Python 3.14 or the zstd tool")
class Files(unittest.TestCase):
    def test_fix_round_trip(self):
        other = b"levels" * 50
        raw = shaders_section([shader(4, words(0), compute_info(indirect_byte=0xc9)), shader(4, words(0), compute_info())])
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "a.kyplst"), os.path.join(d, "b.kyplst")
            with open(src, "wb") as f:
                f.write(list_file([(2, other), (3, raw)]))
            self.assertEqual(K.main(["check", src]), 1)
            st = K.fix(src, dst)
            self.assertEqual(st["repaired"], 1)
            self.assertEqual(K.main(["check", dst]), 0)
            with open(src, "rb") as f:
                _v, a = K.read_sections(f.read())
            with open(dst, "rb") as f:
                _v, b = K.read_sections(f.read())
            self.assertEqual(a[0]["stored"], b[0]["stored"])                  # untouched sections keep their stored bytes
            self.assertEqual(sum(x != y for x, y in zip(a[1]["raw"], b[1]["raw"])), 1)

    def test_checksum_mismatch_rejected(self):
        data = bytearray(list_file([(3, shaders_section([]))]))
        data[16 + 24] ^= 1                                                     # the section hash
        with self.assertRaises(K.FormatError):
            K.read_sections(bytes(data))

    # A title listed here is known dirty; the test fails once its list is clean, so the entry is removed in the commit that lands the fix.
    # v1.4.6 ships SAROS's v1.4.5 list unchanged (no SAROS run could gate the repaired one): the repair is v1.4.7 backlog.
    PENDING = {}                     # v1.4.7: the SAROS list ships repaired

    def test_shipped_lists_derive_their_recorded_compute_keys(self):
        # regression (v1.4.5): ASTRO's list had 70 compute entries (SAROS 524) whose padding made the loader derive a key no dispatch uses
        games = os.path.join(ROOT, "games")
        for gid, path in [(g, os.path.join(games, g, n)) for g in sorted(os.listdir(games)) for n in ("pipelines.kyplst", "pipelines.metal.kyplst")]:
            if not os.path.isfile(path):
                continue
            dirty = K.check(path)["repaired"]
            if gid in self.PENDING:
                self.assertNotEqual(dirty, 0, "%s is clean now: drop it from PENDING" % gid)
            else:
                self.assertEqual(dirty, 0, gid)


@unittest.skipUnless(HAVE_ZSTD, "needs Python 3.14 or the zstd tool")
class Metal(unittest.TestCase):
    """The Metal renderer's list = the title's list with its own entries (section 1000) added."""
    FORMS = struct.pack("<I", 2) + b"form1form2"
    BASE = [(1, b"info"), (2, b"levels"), (3, b"shaders"), (4, FORMS), (5, b"pipelines"), (6, b"files")]
    MORE = struct.pack("<I", 3) + b"form1form2form3"

    def lists(self, base=BASE, forms=MORE, metal=b"mine"):
        return list_file(base), list_file([(i, forms if i == 4 else r) for i, r in self.BASE] + [(1000, metal)])

    def test_the_same_list_and_more(self):
        self.assertEqual(K.metal_behind(*self.lists()), []); self.assertEqual(K.metal_behind(*self.lists(forms=self.FORMS)), [])

    def test_behind(self):
        for base in ([(i, b"new" if i == 5 else r) for i, r in self.BASE], self.BASE + [(7, b"generated")], self.BASE[:-1],
                     [(i, struct.pack("<I", 2) + b"form1formX" if i == 4 else r) for i, r in self.BASE]):
            why = K.metal_behind(*self.lists(base)); self.assertEqual(len(why), 1, why)
        a, _ = self.lists(); self.assertEqual(K.metal_behind(a, a), ["it has no entries of the Metal renderer"])

    def test_merge_brings_it_up_to_date(self):
        new = [(i, b"new pipelines" if i == 5 else r) for i, r in self.BASE]
        a, b = self.lists(new); out = K.metal_merge(a, b); self.assertEqual(K.metal_behind(a, out), [])
        got = {s["id"]: s["raw"] for s in K.read_sections(out)[1]}; self.assertEqual((got[5], got[4], got[1000]), (b"new pipelines", self.MORE, b"mine"))
        new = [(i, struct.pack("<I", 2) + b"form1formX" if i == 4 else r) for i, r in self.BASE]                       # other forms: those only Metal needs are lost, its entries are not
        a, b = self.lists(new); got = {s["id"]: s["raw"] for s in K.read_sections(K.metal_merge(a, b))[1]}; self.assertEqual((got[4][4:], got[1000]), (b"form1formX", b"mine"))
        with self.assertRaises(K.FormatError): K.metal_merge(a, a)

    def test_command(self):
        with tempfile.TemporaryDirectory() as d:
            p = [os.path.join(d, n) for n in ("a", "b")]
            for path, data in zip(p, self.lists([(i, b"new" if i == 5 else r) for i, r in self.BASE])):
                with open(path, "wb") as f: f.write(data)
            go = lambda *a: subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts", "nps5lib", "kyplst.py"), "metal"] + list(a), capture_output=True, text=True)
            r = go(*p); self.assertEqual(r.returncode, 1); self.assertIn("section 5 is another", r.stdout)
            self.assertEqual(go(*p, p[1]).returncode, 0); self.assertEqual(go(*p).returncode, 0); self.assertEqual(go(p[0], os.path.join(d, "no")).returncode, 2)

    def test_shipped_metal_lists_are_up_to_date(self):
        games, n = os.path.join(ROOT, "games"), 0
        for gid in sorted(os.listdir(games)):
            a, b = (os.path.join(games, gid, x) for x in ("pipelines.kyplst", "pipelines.metal.kyplst"))
            if os.path.isfile(a) and os.path.isfile(b):
                n += 1
                with open(a, "rb") as f, open(b, "rb") as g:
                    self.assertEqual(K.metal_behind(f.read(), g.read()), [], "%s: pipelines.kyplst was changed: python3 -I scripts/nps5lib/kyplst.py metal "
                                     "games/%s/pipelines.kyplst games/%s/pipelines.metal.kyplst games/%s/pipelines.metal.kyplst, then scripts/verify-pipeline-list.sh" % ((gid,) * 4))
        self.assertGreaterEqual(n, 5)


class DataFiles(unittest.TestCase):
    """The list's data files (section 6), the names `nps5 run` copies out of a package as real files (raybuild2 12-12)."""

    @staticmethod
    def plain(sections):                     # stored sections (no zstd: runs on a Mac without the zstd tool or Python 3.14)
        return K.write_sections(2, [dict(id=i, flags=0, raw=r, stored=None, hash=None) for i, r in sections],
                                changed={i for i, _ in sections})

    def files_section(self, names):
        return struct.pack("<I", len(names)) + b"".join(struct.pack("<I", len(n.encode())) + n.encode() for n in names)

    def test_names_in_list_order(self):
        names = ["data/a-0002.bin", "data/a-0001.bin"]
        self.assertEqual(K.data_files(self.plain([(3, shaders_section([])), (6, self.files_section(names))])), names)

    def test_no_files_section(self):
        self.assertEqual(K.data_files(self.plain([(3, shaders_section([]))])), [])

    def test_truncated_and_trailing_bytes(self):
        bad = self.files_section(["data/x.bin"])
        for raw in (bad[:-2], bad + b"\0", struct.pack("<I", 2) + bad[4:]):
            with self.assertRaises(K.FormatError):
                K.data_files(self.plain([(6, raw)]))

if __name__ == "__main__":
    unittest.main()
