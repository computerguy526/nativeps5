"""nps5 verify-app (scripts/nps5lib/verifyapp.py) and the app seal (scripts/nps5lib/appseal.py) on synthetic apps and games.
Each check has a passing case and its negative control. No game data: every eboot, module, image and data file is made here."""
import hashlib, importlib.util, io, json, os, plistlib, shutil, struct, sys, tempfile, time, unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import test_buildid as TB  # noqa: E402  (elf, macho, write helpers)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


VA = _load("nps5_verifyapp_t", os.path.join(REPO, "scripts", "nps5lib", "verifyapp.py"))
AS = _load("nps5_appseal_t", os.path.join(REPO, "scripts", "nps5lib", "appseal.py"))
T = "PPSA99901"
BIAS = 0x400000
MOD_AT = 0x500000


def put(p, b):
    with open(p, "wb" if isinstance(b, (bytes, bytearray)) else "w") as f:
        f.write(b)


def get(p):
    with open(p, "rb") as f:
        return f.read()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def guest_image(regions, segs):
    hdr = 16 + 24 * len(regions) + 24 * len(segs)
    out = bytearray(b"NPS5IMG\x01" + struct.pack("<II", len(regions), len(segs)))
    off = hdr
    for ga, data in regions:
        out += struct.pack("<QQQ", ga, len(data), off); off += len(data)
    for ga, msz, fl in segs:
        out += struct.pack("<QQII", ga, msz, fl, 0)
    for _ga, data in regions:
        out += data
    return bytes(out)


class Fixture:
    """A game folder (plain ELF eboot, one module, param, a large data file), its games/<id>/game.tsv, a translator tree
    (patch profile + function replacement) and an app (.app with nps5-title, guest image, profile, launch.env, Info.plist;
    t1/ with the tier-1 manifest, aot_funcs.bin and a translator)."""

    def __init__(self, d, game_seed=1, built_seed=None):
        self.d = d
        self.eboot, self.phs = TB.elf(seed=game_seed)
        built_eboot, bphs = TB.elf(seed=built_seed or game_seed)
        self.mod, _ = TB.elf(seed=9)
        self.game = os.path.join(d, "game")
        self.eb_path = TB.write(self.game, "eboot.bin", self.eboot)
        TB.write(self.game, "sce_module/libtest.prx", self.mod)
        TB.write(self.game, "sce_sys/param.json", json.dumps({"titleId": T, "contentVersion": "01.000.000", "contentId": "UP0000-%s_00-X" % T,
                                                                "applicationCategoryType": 0}).encode())
        TB.write(self.game, "data/big.sdf", bytes((i * 31) & 0xFF for i in range(2 << 20)))
        self.games = os.path.join(d, "games")
        e16, c16 = sha(self.eboot)[:16], TB.ident(self.eb_path)["canon"][:16]
        rows = "title_id\t%s\nname\tSynthetic\nbuild\t01.000.000\teboot=%s\tcanon=%s\n" % (T, e16, c16)
        if built_seed and built_seed != game_seed:      # the app's build has its own row too (two builds of one version)
            bp = TB.write(d, "builtsrc/eboot.bin", built_eboot)
            rows += "build\t01.000.000\teboot=%s\tcanon=%s\n" % (sha(built_eboot)[:16], TB.ident(bp)["canon"][:16])
        TB.write(self.games, "%s/game.tsv" % T, rows.encode())
        self.built = sha(built_eboot)
        self.text = built_eboot[0x1000:0x4000]               # PT_LOAD 0: vaddr 0, 0x3000 bytes, R+X
        self.data = built_eboot[0x4000:0x5800]               # PT_LOAD 1: vaddr 0x8000, writable
        # translator tree
        self.recomp = os.path.join(d, "recomp")
        site = 0x100
        self.patch = {"title_id": T, "builds": [{"version": "01.000", "patches": [{"key": "fast_x", "title": "X", "on": "a", "off": "b",
                      "description": "d", "default": True, "sites": [{"addr": hex(site), "bytes": self.text[site:site + 2].hex(), "op": "branch-always",
                      "func": "0x80", "func_size": 0x200, "func_sha256": sha(self.text[0x80:0x280])}]}]}]}
        self.repl = {"name": "x/%s-01.000.000" % T, "funcs": [{"name": "f", "addr": "0x800", "size": 0x100, "sha256": sha(self.text[0x800:0x900]), "shim": "s"}],
                     "vtable_checks": [{"vtable": "0x8100", "slot": 1, "func": "0x800"}]}
        self.write_recomp()
        # app
        self.inst = os.path.join(d, "apps", "x-1")
        self.app = os.path.join(self.inst, "X.app")
        self.contents = os.path.join(self.app, "Contents")
        self.title_bin = os.path.join(self.contents, "MacOS", "nps5-title")
        os.makedirs(os.path.dirname(self.title_bin))
        TB.macho(self.title_bin, self.built)
        with open(self.title_bin, "ab") as f:
            f.write(b"\0fast_x\0NPS5_X\0")                   # the patch table's strings
        TB.write(self.contents, "MacOS/X", b"launcher")
        with open(os.path.join(self.contents, "Info.plist"), "wb") as f:
            plistlib.dump({"CFBundleExecutable": "X"}, f)
        data = bytearray(self.data)
        struct.pack_into("<Q", data, 0x100 + 8, 0x800 + BIAS)    # vtable 0x8100 slot 1 -> replaced function (relocated)
        self.image_regions = [(BIAS, self.text + bytes(0x8000 - 0x3000) + bytes(data)), (MOD_AT, self.mod[0x1000:0x4000])]
        self.write_image()
        TB.write(self.contents, "Resources/profile.json", json.dumps({"title": {"id": T, "version": "01.000.000", "dump": self.game},
                 "profile": {"name": T, "translate": {"args": ["-patches", "profiles/patches/%s.json" % T, "-hle-replace", "profiles/funcrepl/%s-x.json" % T]}}}).encode())
        TB.write(self.contents, "Resources/launch.env", ("NPS5_TITLE_ID=%s\nPS4_APP_DIR=%s\n" % (T, self.game)).encode())
        tr = TB.write(self.inst, "t1/bin/nps5", b"translator")
        self.aot = [BIAS, BIAS + 0x80, BIAS + 0x800, MOD_AT]
        self.write_aot()
        self.manifest = {"func_replace": [{"bias": BIAS}], "tier1": {"elf": self.eb_path, "elf_sha256": self.built, "translator": tr, "translator_sha256": sha(b"translator"),
                         "out_dir": os.path.join(self.inst, "t1", "build"), "aot_funcs": "aot_funcs.bin"}}
        self.write_manifest()
        self.env = dict(os.environ, NPS5_GAMES_DIR=self.games, NPS5_GAMES_FIRST="1", NPS5_VERIFY_CACHE=os.path.join(d, "cache", "vc.txt"),
                        NPS5_SCRATCH=os.path.join(d, "scratch"), NPS5_RECOMP_DIR=self.recomp, HOME=d)
        self.env.pop("NPS5_VERIFY", None)

    def write_recomp(self):
        TB.write(self.recomp, "profiles/patches/%s.json" % T, json.dumps(self.patch).encode())
        TB.write(self.recomp, "profiles/funcrepl/%s-x.json" % T, json.dumps(self.repl).encode())

    def write_image(self):
        segs = [(BIAS, 0x3000, 5), (BIAS + 0x8000, 0x1c00, 6), (MOD_AT, 0x3000, 5)]
        TB.write(self.contents, "Resources/guest_image.bin", guest_image(self.image_regions, segs))

    def write_aot(self):
        TB.write(self.inst, "t1/build/aot_funcs.bin", struct.pack("<%dQ" % len(self.aot), *self.aot))

    def write_manifest(self):
        TB.write(self.inst, "t1/build/lifter_manifest.json", json.dumps(self.manifest).encode())

    def verify(self, **kw):
        kw.setdefault("codesign", False)
        return VA.verify(self.inst, kw.pop("location", None), self.env, **kw)


def states(r, cid):
    return [c["state"] for c in r["checks"] if c["id"] == cid]


def texts(r, cid):
    return " | ".join(c["text"] for c in r["checks"] if c["id"] == cid)


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)


class Identity(Base):
    def test_matching_build_passes_every_check(self):
        f = Fixture(self.d)
        r = f.verify()
        self.assertEqual(r["exit"], 0, VA.text_report(r))
        for cid in ("identity", "rows", "patches", "coverage", "tier1"):
            self.assertTrue(states(r, cid) and set(states(r, cid)) == {"PASS"}, "%s: %s" % (cid, texts(r, cid)))
        self.assertEqual(states(r, "integrity"), ["SKIP"])            # no seal, codesign off in tests

    def test_same_version_other_build_fails_identity(self):
        f = Fixture(self.d, game_seed=1, built_seed=2)
        r = f.verify()
        self.assertEqual(r["exit"], 3, VA.text_report(r))
        self.assertIn("another build of the game", texts(r, "identity"))
        self.assertIn("row 01.000.000", texts(r, "identity"))         # both builds have rows: still refused
        self.assertIn("FAIL", states(r, "coverage"))                   # and the translated code is not this eboot's

    def test_another_form_of_the_same_build_passes_and_is_accepted_for_the_start_guard(self):
        f = Fixture(self.d)
        selfp = TB.self_of(f.eboot, f.phs, "5414f5ee", b"\x99", b"\x77", tail=b"FAKE")
        with open(f.eb_path, "wb") as fh:
            fh.write(selfp)
        r = f.verify()
        self.assertIn("another form", texts(r, "identity"))
        self.assertEqual(states(r, "identity"), ["PASS"])
        c = AS.Cache(f.env["NPS5_VERIFY_CACHE"])
        self.assertTrue(c.accepted(f.built, sha(selfp)))

    def test_built_from_proves_another_form(self):
        # the app was translated from a file of another form that is no longer beside it: --built-from proves the build
        f = Fixture(self.d)
        selfp = TB.self_of(f.eboot, f.phs, "5414f5ee", b"\x99", b"\x77", tail=b"FAKE")
        built_file = TB.write(self.d, "elsewhere/eboot.bin", selfp)
        TB.macho(f.title_bin, sha(selfp)); put(f.title_bin, get(f.title_bin) + b"\0fast_x\0")
        f.manifest["tier1"]["elf_sha256"] = sha(selfp); f.write_manifest()
        # rows know only the plain ELF's whole-file ID, so the app's build has no row of its own
        TB.write(f.games, "%s/game.tsv" % T, ("title_id\t%s\nbuild\t01.000.000\teboot=%s\n" % (T, sha(f.eboot)[:16])).encode())
        r = f.verify()
        self.assertIn("byte-equal", texts(r, "identity"))                # unproven: hint, still a failure
        self.assertEqual(r["exit"], 3)
        r = f.verify(built_from=built_file)
        self.assertEqual(states(r, "identity"), ["PASS"], texts(r, "identity"))

    def test_app_records_that_disagree_fail(self):
        f = Fixture(self.d)
        TB.write(f.inst, "b1build.json", json.dumps({"input_sha256": "ab" * 32}).encode())
        r = f.verify()
        self.assertIn("disagree", texts(r, "identity"))
        self.assertEqual(r["exit"], 3)

    def test_game_not_found_is_exit_5(self):
        f = Fixture(self.d)
        r = f.verify(location=os.path.join(self.d, "nowhere"))
        self.assertEqual(r["exit"], 5, VA.text_report(r))


class Patches(Base):
    def test_patch_signature_mismatch_fails(self):
        f = Fixture(self.d)
        f.patch["builds"][0]["patches"][0]["sites"][0]["func_sha256"] = sha(b"made for another build")
        f.write_recomp()
        r = f.verify()
        self.assertIn("function 0x80 differs in this eboot", texts(r, "patches"))
        self.assertEqual(r["exit"], 1)

    def test_one_byte_changed_in_the_eboot_function_fails(self):
        f = Fixture(self.d)
        b = bytearray(f.eboot); b[0x1000 + 0x90] ^= 1
        with open(f.eb_path, "wb") as fh:
            fh.write(b)
        r = f.verify()
        self.assertIn("differs in this eboot", texts(r, "patches"))
        self.assertIn("FAIL", states(r, "identity"))

    def test_patched_bytes_in_the_app_must_be_what_the_patch_says(self):
        f = Fixture(self.d)
        site = f.patch["builds"][0]["patches"][0]["sites"][0]
        site["bytes"] = bytes(b ^ 0xFF for b in bytes.fromhex(site["bytes"])).hex()
        f.write_recomp()
        r = f.verify()
        self.assertIn("instruction bytes differ in this eboot", texts(r, "patches"))
        # the app's guest image itself holding other bytes in the patched function
        f2 = Fixture(os.path.join(self.d, "b"))
        text = bytearray(f2.image_regions[0][1]); text[0x100] ^= 1
        f2.image_regions[0] = (BIAS, bytes(text)); f2.write_image()
        r2 = f2.verify()
        self.assertIn("differs in the app's guest image", texts(r2, "patches"))

    def test_patch_key_missing_from_the_app(self):
        f = Fixture(self.d)
        f.patch["builds"][0]["patches"][0]["key"] = "other_key"
        f.write_recomp()
        r = f.verify()
        self.assertIn("patch keys not in the app's patch table", texts(r, "patches"))
        self.assertIn("WARN", states(r, "patches")); self.assertEqual(r["exit"], 0)      # an older profile: warned, not failed

    def test_function_replacement_and_vtable(self):
        f = Fixture(self.d)
        f.repl["vtable_checks"][0]["slot"] = 2
        f.write_recomp()
        r = f.verify()
        self.assertIn("vtable 0x8100 slot 2", texts(r, "patches"))
        f.repl["vtable_checks"][0]["slot"] = 1
        f.repl["funcs"][0]["sha256"] = sha(b"x")
        f.write_recomp()
        self.assertIn("function 0x800 (256 bytes) differs", texts(f.verify(), "patches"))

    def test_unsigned_sites_are_reported(self):
        f = Fixture(self.d)
        f.repl["funcs"][0]["sha256"] = ""
        f.repl["vtable_checks"] = []
        f.write_recomp()
        self.assertIn("without sha256 or vtable check", texts(f.verify(), "patches"))

    def test_without_translator_files_patches_are_skipped(self):
        f = Fixture(self.d)
        f.env["NPS5_RECOMP_DIR"] = os.path.join(self.d, "none")
        f.manifest["tier1"].pop("patches", None)
        r = VA.verify(f.inst, None, f.env, recomp=None, codesign=False)
        self.assertIn("SKIP", states(r, "patches"))


class Coverage(Base):
    def test_translated_address_outside_code_fails(self):
        f = Fixture(self.d)
        f.aot.append(BIAS + 0x8010)              # inside the data segment
        f.write_aot()
        r = f.verify()
        self.assertIn("outside code", texts(r, "coverage"))
        self.assertIn("0x408010", texts(r, "coverage"))
        self.assertEqual(r["exit"], 1)

    def test_differing_code_names_the_translated_functions(self):
        f = Fixture(self.d)
        text = bytearray(f.image_regions[0][1]); text[0x900] ^= 1   # function 0x800 (next start: none -> the last before 0x900)
        f.image_regions[0] = (BIAS, bytes(text)); f.write_image()
        r = f.verify()
        self.assertIn("1 byte(s) in 1 range(s)", texts(r, "coverage"))
        self.assertIn("0x800", texts(r, "coverage"))

    def test_module_code_differs(self):
        f = Fixture(self.d)
        m = bytearray(f.mod); m[0x1000 + 5] ^= 1
        TB.write(f.game, "sce_module/libtest.prx", bytes(m))
        r = f.verify()
        self.assertIn("translated module code differs", texts(r, "coverage"))
        # a module file cut short differs too
        TB.write(f.game, "sce_module/libtest.prx", f.mod[:0x2000])
        self.assertIn("translated module code differs", texts(f.verify(), "coverage"))
        # control: a translated module the game does not hold is a warning, not a failure
        os.remove(os.path.join(f.game, "sce_module", "libtest.prx"))
        r = f.verify()
        self.assertNotIn("FAIL", states(r, "coverage")); self.assertIn("not found in sce_module", texts(r, "coverage"))

    def test_writable_data_is_not_compared(self):
        f = Fixture(self.d)
        reg = bytearray(f.image_regions[0][1]); reg[0x8000 + 0x500] ^= 1       # relocated data
        f.image_regions[0] = (BIAS, bytes(reg)); f.write_image()
        self.assertEqual(set(states(f.verify(), "coverage")), {"PASS"})

    def test_truncated_guest_image_fails_cleanly(self):
        f = Fixture(self.d)
        p = os.path.join(f.contents, "Resources", "guest_image.bin")
        with open(p, "rb") as fh:
            b = fh.read()
        with open(p, "wb") as fh:
            fh.write(b[:len(b) // 2])
        r = f.verify()
        self.assertIn("FAIL", states(r, "coverage"))


class Tier1(Base):
    def test_missing_tier1_eboot_fails(self):
        f = Fixture(self.d)
        f.manifest["tier1"]["elf"] = os.path.join(self.d, "gone", "eboot.bin")
        f.write_manifest()
        self.assertIn("does not exist", texts(f.verify(), "tier1"))

    def test_dead_link_tier1_eboot_names_its_target(self):
        f = Fixture(self.d)
        link = os.path.join(self.d, "view", "eboot.bin")
        os.makedirs(os.path.dirname(link)); os.symlink(os.path.join(self.d, "T5", "eboot.bin"), link)
        f.manifest["tier1"]["elf"] = link
        f.write_manifest()
        t = texts(f.verify(), "tier1")
        self.assertIn("dead link", t); self.assertIn("T5", t)

    def test_tier1_eboot_of_another_build_fails(self):
        f = Fixture(self.d)
        other = TB.write(self.d, "other/eboot.bin", TB.elf(seed=4)[0])
        f.manifest["tier1"]["elf"] = other
        f.write_manifest()
        self.assertIn("would translate other code", texts(f.verify(), "tier1"))

    def test_translator_changed_fails(self):
        f = Fixture(self.d)
        TB.write(f.inst, "t1/bin/nps5", b"another translator")
        self.assertIn("the manifest wants", texts(f.verify(), "tier1"))

    def test_no_manifest_is_a_warning(self):
        f = Fixture(self.d)
        os.remove(os.path.join(f.inst, "t1", "build", "lifter_manifest.json"))
        r = f.verify()
        self.assertEqual(states(r, "tier1"), ["WARN"])


class Rows(Base):
    def test_game_without_a_build_row_fails(self):
        f = Fixture(self.d)
        TB.write(f.games, "%s/game.tsv" % T, ("title_id\t%s\nbuild\t01.000.000\teboot=%s\n" % (T, "0" * 16)).encode())
        r = f.verify()
        self.assertIn("no build row", texts(r, "rows"))


class Seal(Base):
    def seal(self, f, **kw):
        return VA.seal(f.inst, None, f.env, sign=False, **kw)

    def test_seal_then_verify_passes_and_lists_the_files(self):
        f = Fixture(self.d)
        p, text = self.seal(f)
        self.assertTrue(p.endswith("Resources/nps5-seal.txt"))
        s = AS.parse_seal(text)
        rels = [r for _s, _z, r in s["app"]]
        self.assertIn("MacOS/nps5-title", rels); self.assertIn("Resources/guest_image.bin", rels)
        self.assertNotIn("MacOS/X", rels)                               # the bundle signature rewrites the launcher
        self.assertEqual(s["eboot"], (f.built, len(f.eboot)))
        self.assertEqual([(k, r) for k, _s, _z, r in s["game"]], [("full", "sce_module/libtest.prx"), ("full", "sce_sys/param.json"), ("sample", "data/big.sdf")])
        r = f.verify()
        self.assertEqual(set(states(r, "integrity")), {"PASS"}, texts(r, "integrity"))
        self.assertEqual(r["exit"], 0)

    def test_corrupted_app_blob_fails_integrity(self):
        f = Fixture(self.d); self.seal(f)
        p = os.path.join(f.contents, "Resources", "guest_image.bin")
        b = bytearray(get(p)); b[40] ^= 1
        put(p, b)
        r = f.verify()
        self.assertIn("guest_image.bin is corrupted", texts(r, "integrity"))
        self.assertEqual(r["exit"], 4)

    def test_truncated_and_missing_app_file(self):
        f = Fixture(self.d); self.seal(f)
        with open(f.title_bin, "r+b") as fh:
            fh.truncate(100)
        r = f.verify()
        self.assertIn("truncated", texts(r, "integrity"))
        self.assertEqual(r["exit"], 4)
        os.remove(f.title_bin)
        with self.assertRaises(VA.Unusable):                            # no nps5-title at all: not an app
            f.verify()

    def test_changed_game_file_fails(self):
        f = Fixture(self.d); self.seal(f)
        p = os.path.join(f.game, "data", "big.sdf")
        b = bytearray(get(p)); b[len(b) // 2 + 3] ^= 1
        put(p, b)
        r = f.verify()
        self.assertIn("big.sdf differs", texts(r, "integrity"))
        self.assertEqual(r["exit"], 4)

    def test_sample_absent_in_a_package_folder_is_a_note(self):
        f = Fixture(self.d); self.seal(f)
        os.remove(os.path.join(f.game, "data", "big.sdf"))
        r = f.verify()
        self.assertEqual(set(states(r, "integrity")), {"PASS"})
        self.assertIn("not plain files", texts(r, "integrity"))

    def test_unchanged_cache_fast_path(self):
        f = Fixture(self.d); self.seal(f)
        first = f.verify()
        self.assertEqual(first["exit"], 0)
        again = f.verify()
        self.assertEqual(again["hashed_files"], 0, "unchanged files must not be hashed again")
        os.utime(f.title_bin, (time.time() + 5, time.time() + 5))
        self.assertEqual(f.verify()["hashed_files"], 1)
        self.assertGreaterEqual(f.verify(full=True)["hashed_files"], 5)

    def test_seal_refuses_another_build_unless_porting(self):
        f = Fixture(self.d, game_seed=1, built_seed=2)
        with self.assertRaises(VA.Unusable):
            self.seal(f)
        p, text = self.seal(f, porting=True)
        self.assertNotIn("\ngame ", text)                               # no game files recorded against another build

    def test_unreadable_seal_fails(self):
        f = Fixture(self.d)
        TB.write(f.contents, "Resources/nps5-seal.txt", b"garbage\n")
        self.assertIn("unreadable", texts(f.verify(), "integrity"))

    def test_full_mode_baseline_then_change(self):
        f = Fixture(self.d); self.seal(f)
        r = f.verify(full=True)
        self.assertIn("baseline", texts(r, "integrity"))
        TB.write(f.game, "data/extra.bin", b"new file")
        self.assertIn("differ from the baseline", texts(f.verify(full=True), "integrity"))


class SealFormat(unittest.TestCase):
    def test_sample_vectors_shared_with_go_and_c(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        for n, want in ((300000, "032c110f4f675256465433feb384ec94f401638f25cdab5b2f29cc4edd53abd1"),
                        (1000, "c63038d899dfeeb2e4553acdb7740789f4d9927fc8fd2a20bdde00d06a9ec714")):
            p = os.path.join(d, "f"); put(p, bytes(i % 251 for i in range(n)))
            self.assertEqual(AS.sample_sha(p), want)

    def test_parse_rejects_bad_seals(self):
        for bad in ("", "nps5-seal 2\neboot a 1\n", "nps5-seal 1\ntitle X\n", "nps5-seal 1\neboot a 1\napp x\n", "nps5-seal 1\neboot a 1\ngame weird a 1 x\n"):
            with self.assertRaises(AS.SealError):
                AS.parse_seal(bad)
        s = AS.parse_seal("nps5-seal 1\neboot ab 5\napp cd 3 Resources/a b.bin\n")
        self.assertEqual(s["app"], [("cd", 3, "Resources/a b.bin")])

    def test_cache_survives_garbage_and_compacts(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        cp = os.path.join(d, "c.txt"); put(cp, "junk line\nfull zz notanumber 1 2 /x\n")
        p = os.path.join(d, "f"); put(p, b"abc")
        c = AS.Cache(cp)
        self.assertEqual(c.digest(p), sha(b"abc"))
        c.accept("a" * 64, "b" * 64, "test")
        c.compact()
        c2 = AS.Cache(cp)
        self.assertEqual(c2.digest(p), sha(b"abc")); self.assertEqual(c2.hashed, [])
        self.assertTrue(c2.accepted("a" * 64, "b" * 64))


class Cli(Base):
    def run_main(self, argv, env):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = VA.main(argv, env)
        return rc, out.getvalue(), err.getvalue()

    def test_json_and_exit_codes(self):
        f = Fixture(self.d)
        rc, out, _ = self.run_main([f.inst, "--json", "--no-codesign"], f.env)
        self.assertEqual(rc, 0)
        j = json.loads(out)
        self.assertEqual(j["format"], "nps5verifyapp/1"); self.assertEqual(j["built_for"], f.built)
        rc, out, _ = self.run_main([f.app, "--no-codesign"], f.env)            # the .app itself
        self.assertIn("RESULT ok", out)
        f2 = Fixture(os.path.join(self.d, "o"), game_seed=1, built_seed=2)
        rc, out, _ = self.run_main([f2.title_bin, "--no-codesign"], f2.env)   # nps5-title path
        self.assertEqual(rc, 3)

    def test_usage_and_not_an_app(self):
        rc, _o, err = self.run_main([self.d], dict(os.environ))
        self.assertEqual(rc, 2); self.assertIn("holds no .app", err)
        self.assertEqual(self.run_main([], dict(os.environ))[0], 2)

    def test_seal_cli(self):
        f = Fixture(self.d)
        rc, out, _ = self.run_main([f.inst, "--seal", "--no-sign"], f.env)
        self.assertEqual(rc, 0); self.assertIn("sealed", out)

    def test_dispatcher_routes_verify_app(self):
        import importlib.machinery
        ld = importlib.machinery.SourceFileLoader("nps5_disp_t", os.path.join(REPO, "scripts", "nps5"))
        nps5 = importlib.util.module_from_spec(importlib.util.spec_from_loader(ld.name, ld)); ld.exec_module(nps5)
        f = Fixture(self.d)
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            rc = nps5.main(["verify-app", f.inst, "--no-codesign"], f.env)
        self.assertEqual(rc, 0); self.assertIn("verify-app", out.getvalue())


class RunGuardSeal(Base):
    """nps5 run's start check of a sealed app (run.py check_app_seal)."""

    def setUp(self):
        Base.setUp(self)
        self.f = Fixture(self.d)
        VA.seal(self.f.inst, None, self.f.env, sign=False)

    def plan(self):
        class P:
            pass
        p = P(); p.titles = {"APP0": self.f.game}; p.env = {}
        return p

    def test_sealed_app_passes_and_corruption_is_refused(self):
        notes = []
        TB.RUN.check_app_seal(self.f.title_bin, self.plan(), self.f.env, notes)
        img = os.path.join(self.f.contents, "Resources", "guest_image.bin")
        b = bytearray(get(img)); b[50] ^= 1; put(img, b)
        with self.assertRaises(TB.RUN.Refuse) as c:
            TB.RUN.check_app_seal(self.f.title_bin, self.plan(), self.f.env, [])
        self.assertIn("corrupted", str(c.exception))
        env = dict(self.f.env, NPS5_VERIFY="porting"); notes = []
        TB.RUN.check_app_seal(self.f.title_bin, self.plan(), env, notes)
        self.assertTrue(any(n.startswith("WARNING (NPS5_VERIFY=porting)") for n in notes))

    def test_sealed_canon_lets_another_form_run(self):
        # app built from the plain ELF (no row names that file), the game now holds the fake-signed SELF of the same build:
        # the seal's canon line proves it (box 3 Playroom package vs the laptop T5 package, 12-13)
        f = self.f
        TB.write(f.games, "%s/game.tsv" % T, ("title_id\t%s\nbuild\t01.000.000\teboot=%s\n" % (T, "0" * 16)).encode())
        put(f.eb_path, TB.self_of(f.eboot, f.phs, "5414f5ee", b"\x99", b"\x77", tail=b"FAKE"))
        GAME = _load("nps5_game_t2", os.path.join(REPO, "games", "game.py"))
        prof = GAME.Profile(os.path.join(f.games, T))
        notes = []
        TB.RUN.check_dump_build(prof, f.built, self.plan(), dict(f.env, NPS5_SCRATCH=os.path.join(self.d, "s2")), notes, f.title_bin)
        self.assertTrue(any("another form" in n for n in notes), notes)
        os.remove(os.path.join(f.contents, "Resources", "nps5-seal.txt"))
        with self.assertRaises(TB.RUN.Refuse):
            TB.RUN.check_dump_build(prof, f.built, self.plan(), dict(f.env, NPS5_SCRATCH=os.path.join(self.d, "s3")), [], f.title_bin)

    def test_unsealed_binary_is_a_note(self):
        os.remove(os.path.join(self.f.contents, "Resources", "nps5-seal.txt"))
        notes = []
        TB.RUN.check_app_seal(self.f.title_bin, self.plan(), self.f.env, notes)
        self.assertTrue(any("no seal" in n for n in notes))

    def test_binary_outside_an_app_is_not_checked(self):
        b = TB.write(self.d, "native/native_x", b"x"); notes = []
        TB.RUN.check_app_seal(b, self.plan(), self.f.env, notes)
        self.assertEqual(notes, [])


if __name__ == "__main__":
    unittest.main()
