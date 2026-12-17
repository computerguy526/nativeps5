#!/usr/bin/env python3
"""Synthetic tests for scripts/nps5lib/addcont.py (add-on packages beside the game -> the nps5addcont/1 manifest of `nps5 build`)
and its use in scripts/nps5. Every package here is made by the test (headers and a param entry only); no game data, no title run."""
import importlib.util, json, os, shutil, struct, subprocess, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "..", "scripts", "nps5lib")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


ac = _load("nps5_addcont_t", os.path.join(LIB, "addcont.py"))
from importlib.machinery import SourceFileLoader
_cli_path = os.path.join(HERE, "..", "scripts", "nps5")
_spec = importlib.util.spec_from_loader("nps5_cli_t", SourceFileLoader("nps5_cli_t", _cli_path))
cli = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(cli)

GAME_CID = "UP0000-PPSA00001_00-FIXTUREGAME00001"


def cnt(content_id, entries):
    """A CNT header (big endian) with an entry table: entries = [(id, flags1, bytes)]."""
    table = 0x100
    data_at = table + 32 * len(entries)
    h = bytearray(0x100)
    h[0:4] = b"\x7fCNT"
    struct.pack_into(">I", h, 0x10, len(entries)); struct.pack_into(">I", h, 0x18, table)
    struct.pack_into(">I", h, 0x74, 0x21)
    h[0x40:0x40 + len(content_id)] = content_id.encode()
    t, body = bytearray(), bytearray()
    for eid, flags1, b in entries:
        t += struct.pack(">IIIIII", eid, 0, flags1, 0, data_at + len(body), len(b)) + b"\0" * 8
        body += b
    return bytes(h) + bytes(t) + bytes(body)


def ps5_pkg(content_id, param=None, flags1=0, at=0x400):
    """A FIH container whose header names the CNT offset (0x58), the CNT holding param.json (entry 0x2000)."""
    param = {"contentId": content_id, "titleId": content_id[7:16]} if param is None else param
    c = cnt(content_id, [(0x1200, 0x08000000, b"icon"), (0x2000, flags1, json.dumps(param).encode())])
    h = bytearray(at)
    h[0:4] = b"\x7fFIH"
    struct.pack_into("<Q", h, 0x58, at)
    return bytes(h) + c + b"\x5a" * 64


def sfo(kv):
    keys, data, idx = b"", b"", b""
    for k, v in kv.items():
        b = v.encode() + b"\0"
        idx += struct.pack("<HHIII", len(keys), 0x0204, len(b), len(b), len(data))
        keys += k.encode() + b"\0"; data += b
    kt = 20 + len(idx)
    return struct.pack("<4sIIII", b"\0PSF", 0x101, kt, kt + len(keys), len(kv)) + idx + keys + data


def put(path, data):
    with open(path, "wb") as f:
        f.write(data)


class PackageInfo(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="addcont_t.")
        self.addCleanup(shutil.rmtree, self.d, True)

    def p(self, name, data):
        path = os.path.join(self.d, name); put(path, data); return path

    def test_ps5_package(self):
        i = ac.package_info(self.p("a.pkg", ps5_pkg("UP0000-PPSA00001_00-ADDONA0000000001")))
        self.assertEqual(i, dict(content_id="UP0000-PPSA00001_00-ADDONA0000000001", title_id="PPSA00001", label="ADDONA0000000001",
                                 data=None, data_bytes=0))

    def test_ps4_package(self):
        data = cnt("UP0000-CUSA00001_00-ADDONB0000000002", [(0x1000, 0, sfo({"CATEGORY": "ac", "CONTENT_ID": "UP0000-CUSA00001_00-ADDONB0000000002"}))])
        self.assertEqual(ac.package_info(self.p("b.pkg", data))["label"], "ADDONB0000000002")
        game = cnt("UP0000-CUSA00001_00-GAME000000000000", [(0x1000, 0, sfo({"CATEGORY": "gd", "CONTENT_ID": "UP0000-CUSA00001_00-GAME000000000000"}))])
        with self.assertRaises(ac.NotAddon):
            ac.package_info(self.p("g.pkg", game))

    def test_refused(self):
        cid = "UP0000-PPSA00001_00-ADDONA0000000001"
        for name, data in (("app.pkg", ps5_pkg(cid, {"contentId": cid, "applicationCategoryType": 0})),   # the game itself
                           ("enc.pkg", ps5_pkg(cid, flags1=0x80000000)),                                    # encrypted param entry
                           ("bad.pkg", ps5_pkg("not-a-content-id")),
                           ("short.pkg", b"\x7fFIH" + b"\0" * 8),
                           ("off.pkg", b"\x7fFIH" + b"\0" * 0x54 + struct.pack("<Q", 1 << 40) + b"\0" * 0xa0),
                           ("noparam.pkg", b"\x7fFIH" + b"\0" * 0x54 + struct.pack("<Q", 0x100) + b"\0" * 0xa0 + cnt(cid, [(0x1200, 0, b"x")]))):
            with self.assertRaises(ac.NotAddon, msg=name):
                ac.package_info(self.p(name, data))


def content_pkg(path, content_id, plain, pfs_size=ac.CONTENT_MIN, at=0x400):
    """A sparse PS5 content add-on package: FIH header naming a PFS image of pfs_size bytes at 0x10000 (superblock at its start; mode
    0xd = signed + encrypted; seed PPRPLAIN-NOAUTH! for a debug package), then the CNT with param.json."""
    c = ps5_pkg(content_id, at=at)
    h = bytearray(c[:at]); struct.pack_into("<QQQ", h, 0x10, 0x10000, pfs_size, 0x10000)
    sb = bytearray(0x400); struct.pack_into("<QQ", sb, 0, 2, 20130315); struct.pack_into("<H", sb, 0x1c, 0xd)
    sb[0x370:0x380] = ac.PLAIN_SEED if plain else bytes(range(16))
    with open(path, "wb") as f:
        f.write(bytes(h) + c[at:]); f.seek(0x10000); f.write(sb); f.truncate(0x10000 + pfs_size)


def addon_folder(root, name, content_id, ps4=False):
    d = os.path.join(root, name); os.makedirs(os.path.join(d, "sce_sys"))
    if ps4:
        put(os.path.join(d, "sce_sys", "param.sfo"), sfo({"CATEGORY": "ac", "CONTENT_ID": content_id}))
    else:
        put(os.path.join(d, "sce_sys", "param.json"), json.dumps({"contentId": content_id, "titleId": content_id[7:16]}).encode())
    put(os.path.join(d, "stage.bundle"), b"synthetic")
    return d


class ContentAddons(unittest.TestCase):
    """USER 12-14: content add-ons (a stage) entitled only when their data is reachable; optional: none / some present."""
    CID = "UP0000-PPSA00001_00-STAGE00000000002"

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="addcont_c.")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.game = os.path.join(self.root, "game.pkg"); put(self.game, cnt(GAME_CID, []))
        self.dlc = os.path.join(self.root, "DLC"); os.mkdir(self.dlc)
        put(os.path.join(self.dlc, "key.pkg"), ps5_pkg("UP0000-PPSA00001_00-KEYONLY000000001"))

    def test_kinds(self):
        content_pkg(os.path.join(self.dlc, "enc.pkg"), self.CID, plain=False)
        content_pkg(os.path.join(self.dlc, "dbg.pkg"), "UP0000-PPSA00001_00-STAGE00000000003", plain=True)
        self.assertEqual(ac.package_info(os.path.join(self.dlc, "enc.pkg"))["data"], "encrypted")
        self.assertEqual(ac.package_info(os.path.join(self.dlc, "dbg.pkg"))["data"], "plain")
        self.assertIsNone(ac.package_info(os.path.join(self.dlc, "key.pkg"))["data"])

    def test_cut_short_content_package_is_left_out(self):
        # rc-review 12-15: a content package whose data image runs past the end of the file was taken as licence-only
        # (entitled without data: the hang this module prevents). It is left out with a note.
        p = os.path.join(self.dlc, "cut.pkg")
        content_pkg(p, self.CID, plain=True)
        with open(p, "r+b") as f: f.truncate(0x10000 + 0x400)
        with self.assertRaises(ac.NotAddon): ac.package_info(p)
        e, notes = ac.discover(self.dlc, "PPSA00001")
        self.assertEqual([x["label"] for x in e], ["KEYONLY000000001"])
        self.assertTrue(any(n.startswith("cut.pkg:") and "out of range" in n for n in notes), notes)

    def test_small_content_package_counts_as_content_like_dlc_labels(self):
        content_pkg(os.path.join(self.dlc, "small.pkg"), self.CID, plain=True, pfs_size=6 << 20)
        self.assertEqual(ac.package_info(os.path.join(self.dlc, "small.pkg"))["data"], "plain")
        spec = importlib.util.spec_from_file_location("dlclabels_t", os.path.join(os.path.dirname(ac.__file__), "dlclabels.py"))
        dl = importlib.util.module_from_spec(spec); spec.loader.exec_module(dl)
        self.assertEqual(ac.CONTENT_MIN, dl.KEY_ONLY_MAX)

    def test_encrypted_content_left_out_licences_kept(self):
        content_pkg(os.path.join(self.dlc, "enc.pkg"), self.CID, plain=False)
        e, notes = ac.discover(self.dlc, "PPSA00001")
        self.assertEqual([x["label"] for x in e], ["KEYONLY000000001"])          # the stage is NOT entitled: no hang in it
        self.assertTrue(any(n.startswith("enc.pkg: left out: content add-on STAGE00000000002") and "encrypted" in n for n in notes))
        self.assertEqual(ac.manifest_text(e).splitlines()[0], "# nps5addcont/1")   # no data rows: the old format, byte for byte

    def test_folder_dump_entitles_with_data(self):
        content_pkg(os.path.join(self.dlc, "enc.pkg"), self.CID, plain=False)
        d = addon_folder(self.dlc, "STAGE00000000002", self.CID)
        addon_folder(self.dlc, "ps4dump", "UP0000-PPSA00001_00-PSFOURDUMP000001", ps4=True)
        addon_folder(self.dlc, "foreign", "UP0000-PPSA00002_00-OTHERGAME0000001")
        e, notes = ac.discover(self.dlc, "PPSA00001")
        by = {x["label"]: x for x in e}
        self.assertEqual(sorted(by), ["KEYONLY000000001", "PSFOURDUMP000001", "STAGE00000000002"])
        self.assertEqual((by["STAGE00000000002"]["package_type"], by["STAGE00000000002"]["data"]), (ac.PSAC, d))
        self.assertIsNone(by["KEYONLY000000001"]["data"])
        self.assertFalse(any("enc.pkg" in n for n in notes))                     # the folder supplies its data: no complaint
        self.assertTrue(any("foreign/" in n and "PPSA00002" in n for n in notes))
        lines = ac.manifest_text(e).splitlines()
        self.assertEqual(lines[0], "# nps5addcont/2")
        self.assertIn("STAGE00000000002\t%s\t2\t4\t%s" % (self.CID, d), lines)
        self.assertIn("KEYONLY000000001\tUP0000-PPSA00001_00-KEYONLY000000001\t3\t4\t-", lines)

    def test_plain_content_package_left_out(self):
        content_pkg(os.path.join(self.dlc, "dbg.pkg"), self.CID, plain=True)
        e, notes = ac.discover(self.dlc, "PPSA00001")
        self.assertEqual([x["label"] for x in e], ["KEYONLY000000001"])
        self.assertTrue(any("dbg.pkg: left out" in n and "debug package" in n for n in notes))

    def test_optional_no_dlc_and_partial(self):
        logs = []
        lone = os.path.join(self.root, "lone"); os.mkdir(lone); put(os.path.join(lone, "g.pkg"), cnt(GAME_CID, []))
        self.assertIsNone(ac.build_step(os.path.join(lone, "g.pkg"), None, {}, log=logs.append))
        self.assertEqual(logs, [])                                                # no DLC folder: silent, as before
        empty = os.path.join(lone, "DLC"); os.mkdir(empty)
        self.assertIsNone(ac.build_step(os.path.join(lone, "g.pkg"), None, {}, log=logs.append))
        self.assertEqual(len(logs), 1)                                            # empty folder: one info line
        # partial: only the licence add-on present -> exactly it
        p = ac.build_step(self.game, None, {}, log=logs.append)
        try:
            rows = [l for l in open(p).read().splitlines() if not l.startswith("#")]
        finally:
            os.remove(p)
        self.assertEqual([r.split("\t")[0] for r in rows], ["KEYONLY000000001"])
        # present but switched off
        addon_folder(self.dlc, "STAGE00000000002", self.CID)
        self.assertIsNone(ac.build_step(self.game, "off", {}, log=logs.append))
        self.assertIsNone(ac.build_step(self.game, None, {"NPS5_DLC_DIR": "off"}, log=logs.append))


class FakeClient:
    """A stand-in for the helper's pipe client: the files of one image."""
    def __init__(self, files):
        self.files = files
    def list(self):
        return [(i, len(b), n) for i, (n, b) in enumerate(self.files.items())]
    def read(self, fid, off, n):
        return list(self.files.values())[fid][off:off + n]
    def close(self):
        pass


def ufs2_image(path, pad=70000):
    """A file whose UFS2 magic sits at a superblock offset (all discover() looks at; the helper does the rest)."""
    with open(path, "wb") as f:
        f.write(b"\0" * 65536 + b"\0" * 0x55c + ac.UFS2_MAGIC + b"\0" * pad)


class ServedImages(unittest.TestCase):
    """USER 12-14: a decrypted add-on image (.ffpkg, UFS2) is served in place through the helper: a folder of stubs is the row's data."""
    CID = "UP0000-PPSA00001_00-STAGE00000000002"

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="addcont_i.")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.dlc = os.path.join(self.root, "DLC"); os.mkdir(self.dlc)
        self.scratch = os.path.join(self.root, "scratch")
        self.img = os.path.join(self.dlc, "whatever.bin")                      # any name: found by its magic
        ufs2_image(self.img)
        self.tool = os.path.join(self.root, "pkgref_stubs.py"); put(self.tool, b"#")
        self.calls = []
        pj = json.dumps({"contentId": self.CID, "titleId": "PPSA00001"}).encode()
        self.files = {"sce_sys/param.json": pj, "Media/a.bundle": b"x" * 100}
        self.client = lambda p: FakeClient(self.files)

    def run_tool(self, cmd, **kw):
        self.calls.append(cmd)
        data = cmd[5]
        os.makedirs(os.path.join(data, "Media", "a.bundle.nps5seg"))
        put(os.path.join(data, "Media", "a.bundle.nps5seg", "manifest.json"), b"{}")
        return type("R", (), {"returncode": 0})()

    def disc(self, **kw):
        a = dict(helper="/h/nps5-pkgfsd", scratch=self.scratch, stubs_tool=self.tool, log=lambda m: None, run=self.run_tool, client_for=self.client)
        a.update(kw)
        return ac.discover(self.dlc, "PPSA00001", **a)

    def test_magic_not_name(self):
        self.assertTrue(ac.is_ufs2(self.img))
        put(os.path.join(self.root, "x.ffpkg"), b"\0" * 100000)
        self.assertFalse(ac.is_ufs2(os.path.join(self.root, "x.ffpkg")))        # the extension means nothing
        self.assertFalse(ac.is_ufs2(os.path.join(self.root, "missing")))

    def test_served_in_place(self):
        e, notes = self.disc()
        self.assertEqual(notes, [])
        self.assertEqual([x["label"] for x in e], ["STAGE00000000002"])
        data = os.path.join(self.scratch, "addcont", "STAGE00000000002", "data")
        self.assertEqual((e[0]["package_type"], e[0]["data"]), (ac.PSAC, data))
        self.assertEqual(notes, [])
        self.assertEqual(self.calls[0][-1], "--image")                           # the stubs name the image
        self.assertEqual(self.calls[0][3:5], ["/h/nps5-pkgfsd", self.img])
        self.assertEqual(ac.manifest_text(e).splitlines()[0], "# nps5addcont/2")
        self.assertIn("STAGE00000000002\t%s\t2\t4\t%s" % (self.CID, data), ac.manifest_text(e).splitlines())
        self.assertEqual(os.listdir(self.dlc), ["whatever.bin"])                 # nothing written beside the image
        n = len(self.calls)
        self.disc()                                                              # again: the folder is reused
        self.assertEqual(len(self.calls), n)
        os.utime(self.img, (1, 1))                                               # the image changed: stubs made again
        self.disc()
        self.assertEqual(len(self.calls), n + 1)

    def test_needs_helper_scratch_and_tool(self):
        for kw in (dict(helper=None), dict(scratch=None), dict(stubs_tool="/nope/pkgref_stubs.py")):
            e, notes = self.disc(**kw)
            self.assertEqual(e, [], kw)
            self.assertTrue(notes and notes[0].startswith("whatever.bin: left out"), (kw, notes))

    def test_other_title_not_an_addon_and_helper_failure(self):
        self.files["sce_sys/param.json"] = json.dumps({"contentId": "UP0000-PPSA00002_00-STAGE00000000002"}).encode()
        e, notes = self.disc()
        self.assertEqual(e, []); self.assertIn("PPSA00002", notes[0])
        self.files["sce_sys/param.json"] = json.dumps({"contentId": self.CID, "applicationCategoryType": 0}).encode()
        e, notes = self.disc(); self.assertEqual(e, []); self.assertIn("an application", notes[0])
        del self.files["sce_sys/param.json"]
        e, notes = self.disc(); self.assertEqual(e, []); self.assertIn("no sce_sys/param.json", notes[0])
        e, notes = self.disc(run=lambda cmd, **kw: type("R", (), {"returncode": 1})())
        self.assertEqual(e, [])

    def test_priority_folder_over_image_over_encrypted_package(self):
        content_pkg(os.path.join(self.dlc, "enc.pkg"), self.CID, plain=False)
        e, notes = self.disc()                                                   # the image supplies the data: no complaint about the package
        self.assertEqual(len(e), 1); self.assertEqual(notes, [])
        d = addon_folder(self.dlc, "STAGE00000000002", self.CID)
        e, notes = self.disc()                                                   # a folder dump wins over the image
        self.assertEqual((len(e), e[0]["data"]), (1, d))
        self.assertTrue(any("whatever.bin" in n and "folder dump" in n for n in notes))

    def test_damaged_or_truncated_image_is_left_out_with_one_line(self):
        """A truncated / corrupt .ffpkg: the helper fails in any way (error, short read, bad data): the build goes on, one note."""
        class Bad(FakeClient):
            def __init__(s, exc): s.exc = exc
            def list(s): raise s.exc
        for exc in (OSError("helper went away"), ValueError("bad"), KeyError("x"), struct.error("short"), RuntimeError("boom")):
            e, notes = self.disc(client_for=lambda p, exc=exc: Bad(exc))
            self.assertEqual(e, [], exc)
            self.assertEqual(len(notes), 1, (exc, notes))
            self.assertTrue(notes[0].startswith("whatever.bin: left out"), notes)
            self.assertNotIn("\n", notes[0])
        # a param.json that is cut short parses to nothing: left out, not entitled
        self.files["sce_sys/param.json"] = b'{"contentId": "UP0000-PPS'
        e, notes = self.disc(); self.assertEqual(e, []); self.assertIn("param.json does not parse", notes[0])

    def test_stub_tool_hang_or_crash_is_left_out(self):
        def hang(cmd, **kw): raise subprocess.TimeoutExpired(cmd, 1)
        e, notes = self.disc(run=hang)
        self.assertEqual(e, []); self.assertTrue(notes and "left out" in notes[0], notes)
        self.assertFalse(os.path.isdir(os.path.join(self.scratch, "addcont", "STAGE00000000002", "data")) and
                         os.path.exists(os.path.join(self.scratch, "addcont", "STAGE00000000002", "image.json")))   # no stamp: tried again next time

    def test_awkward_file_names(self):
        """The USER's real name: spaces, an underscore, brackets and a dash; the label comes from the content id, not the name."""
        name = "SHINOBI_ Art of Vengeance - SEGA Villains Stage [PPSA19461].ffpkg"
        os.rename(self.img, os.path.join(self.dlc, name))
        e, notes = self.disc()
        self.assertEqual((len(e), notes), (1, []))
        self.assertEqual(e[0]["file"], name)
        line = [l for l in ac.manifest_text(e).splitlines() if l.startswith("STAGE00000000002")][0]
        self.assertEqual(len(line.split("\t")), 5)                                # the name never reaches the manifest
        self.assertNotIn(name, ac.manifest_text(e))

    def test_no_dlc_folder_or_empty_folder(self):
        self.assertEqual(ac.discover(os.path.join(self.root, "nope"), "PPSA00001")[0], [])
        shutil.rmtree(self.dlc); os.mkdir(self.dlc)
        self.assertEqual(self.disc(), ([], []))

    def test_unreadable_image_never_entitled(self):
        """The image gone at build time (disk unplugged between listing and reading): nothing is entitled."""
        class Gone(FakeClient):
            def __init__(s): pass
            def list(s): raise FileNotFoundError("no such file")
        e, notes = self.disc(client_for=lambda p: Gone())
        self.assertEqual(e, []); self.assertEqual(len(notes), 1)

    def test_licence_and_encrypted_only_are_never_content(self):
        os.remove(self.img)
        put(os.path.join(self.dlc, "lic.pkg"), ps5_pkg(self.CID))                # licence only: entitled, no data
        e, notes = self.disc(); self.assertEqual([(x["label"], x["data"]) for x in e], [("STAGE00000000002", None)])
        os.remove(os.path.join(self.dlc, "lic.pkg"))
        content_pkg(os.path.join(self.dlc, "enc.pkg"), self.CID, plain=False)    # encrypted content, no readable data: left out
        e, notes = self.disc(); self.assertEqual(e, []); self.assertTrue("enc.pkg: left out" in notes[0] and "encrypted" in notes[0])

    def test_plain_package_served_too(self):
        content_pkg(os.path.join(self.dlc, "dbg.pkg"), "UP0000-PPSA00001_00-STAGE00000000003", plain=True)
        os.remove(self.img)
        self.files["sce_sys/param.json"] = json.dumps({"contentId": "UP0000-PPSA00001_00-STAGE00000000003"}).encode()
        e, notes = self.disc()
        self.assertEqual([(x["label"], x["package_type"]) for x in e], [("STAGE00000000003", ac.PSAC)])
        e, notes = self.disc(helper=None)
        self.assertEqual(e, []); self.assertTrue(any("dbg.pkg: left out" in n and "debug package" in n for n in notes))

    def test_build_step_uses_environment(self):
        game = os.path.join(self.root, "game.pkg"); put(game, cnt("UP0000-PPSA00001_00-FIXTUREGAME00001", []))
        logs = []
        p = ac.build_step(game, None, {"NPS5_PKGFSD": "/nope/nps5-pkgfsd", "PATH": ""}, log=logs.append)   # no scratch: left out, with a note
        self.assertIsNone(p)
        self.assertTrue(any("NPS5_SCRATCH" in l or "cannot read" in l or "helper" in l for l in logs), logs)


class Discover(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="addcont_t.")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.game = os.path.join(self.root, "game.pkg")
        put(self.game, cnt(GAME_CID, []))                       # a package file only needs its content id for the title id
        self.dlc = os.path.join(self.root, "DLC"); os.mkdir(self.dlc)
        put(os.path.join(self.dlc, "b.pkg"), ps5_pkg("UP0000-PPSA00001_00-ADDONB0000000002"))
        put(os.path.join(self.dlc, "a.pkg"), ps5_pkg("UP0000-PPSA00001_00-ADDONA0000000001"))
        put(os.path.join(self.dlc, "._a.pkg"), b"\0\5\26\7" + b"\0" * 60)          # macOS AppleDouble twin
        put(os.path.join(self.dlc, "other.pkg"), ps5_pkg("UP0000-PPSA00002_00-ADDONC0000000003"))
        put(os.path.join(self.dlc, "copy.pkg"), ps5_pkg("UP0000-PPSA00001_00-ADDONA0000000001"))
        put(os.path.join(self.dlc, "readme.txt"), b"not a package")
        os.mkdir(os.path.join(self.dlc, "sub"))

    def test_discover(self):
        self.assertEqual(ac.game_title_id(self.game), "PPSA00001")
        self.assertEqual(ac.default_dir(self.game), self.dlc)
        e, notes = ac.discover(self.dlc, "PPSA00001")
        self.assertEqual([x["label"] for x in e], ["ADDONA0000000001", "ADDONB0000000002"])
        self.assertEqual({(x["package_type"], x["download_status"]) for x in e}, {(3, 4)})
        self.assertEqual(len(notes), 2)
        self.assertTrue(any("other.pkg" in n and "PPSA00002" in n for n in notes))
        self.assertTrue(any("copy.pkg" in n and "already listed" in n for n in notes) or any("a.pkg" in n and "already listed" in n for n in notes))

    def test_manifest_is_ids_only(self):
        e, _ = ac.discover(self.dlc, "PPSA00001")
        text = ac.manifest_text(e)
        self.assertEqual(text.splitlines()[0], "# nps5addcont/1")
        self.assertIn("ADDONA0000000001\tUP0000-PPSA00001_00-ADDONA0000000001\t3\t4", text)
        self.assertNotIn(self.root, text); self.assertNotIn(".pkg", text)

    def test_game_folder(self):
        g = os.path.join(self.root, "folder"); os.makedirs(os.path.join(g, "sce_sys"))
        with open(os.path.join(g, "sce_sys", "param.json"), "w") as f:
            json.dump({"titleId": "PPSA00001", "contentId": GAME_CID, "applicationCategoryType": 0}, f)
        self.assertEqual(ac.game_title_id(g), "PPSA00001")
        self.assertEqual(ac.default_dir(g), os.path.join(g, "DLC"))
        g4 = os.path.join(self.root, "ps4"); os.makedirs(os.path.join(g4, "sce_sys"))
        put(os.path.join(g4, "sce_sys", "param.sfo"), sfo({"TITLE_ID": "CUSA00001", "CATEGORY": "gd"}))
        self.assertEqual(ac.game_title_id(g4), "CUSA00001")
        self.assertIsNone(ac.game_title_id(os.path.join(self.root, "missing")))

    def test_build_step(self):
        logs = []
        path = ac.build_step(self.game, None, {}, log=logs.append)
        try:
            with open(path) as f:
                self.assertEqual(len([l for l in f.read().splitlines() if not l.startswith("#")]), 2)
        finally:
            os.remove(path)
        self.assertTrue(any("2 entitled" in l for l in logs))
        self.assertIsNone(ac.build_step(self.game, "off", {}, log=logs.append))
        self.assertIsNone(ac.build_step(self.game, None, {"NPS5_DLC_DIR": "off"}, log=logs.append))
        with self.assertRaises(ValueError):
            ac.build_step(self.game, os.path.join(self.root, "nope"), {}, log=logs.append)
        lone = os.path.join(self.root, "lone"); os.mkdir(lone); put(os.path.join(lone, "g.pkg"), cnt(GAME_CID, []))
        self.assertIsNone(ac.build_step(os.path.join(lone, "g.pkg"), None, {}, log=logs.append))   # no DLC folder: as before
        p2 = ac.build_step(os.path.join(lone, "g.pkg"), self.dlc, {}, log=logs.append)            # --dlc names the folder
        self.assertIsNotNone(p2); os.remove(p2)

    def test_split_args(self):
        self.assertEqual(ac.split_args(["build", "g.pkg", "-o", "x"]), (["build", "g.pkg", "-o", "x"], None))
        self.assertEqual(ac.split_args(["build", "g.pkg", "--dlc", "/d", "-j", "4"]), (["build", "g.pkg", "-j", "4"], "/d"))
        self.assertEqual(ac.split_args(["build", "--dlc=/d", "g.pkg"]), (["build", "g.pkg"], "/d"))
        self.assertEqual(ac.split_args(["build", "g.pkg", "--no-dlc"]), (["build", "g.pkg"], "off"))
        with self.assertRaises(ValueError):
            ac.split_args(["build", "g.pkg", "--dlc"])

    def test_damaged_sfo_is_left_out_not_fatal(self):
        bad = bytearray(sfo({"CATEGORY": "ac", "CONTENT_ID": "UP0000-PPSA00001_00-ADDOND0000000004"}))
        for i in range(20 + 16, len(bad)):                      # no key terminator left: index() raises ValueError
            if bad[i] == 0:
                bad[i] = 0x41
        h = cnt("UP0000-PPSA00001_00-ADDOND0000000004", [(0x1000, 0, bytes(bad))])
        put(os.path.join(self.dlc, "d.pkg"), h)
        e, notes = ac.discover(self.dlc, "PPSA00001")
        self.assertEqual([x["label"] for x in e], ["ADDONA0000000001", "ADDONB0000000002"])
        self.assertTrue(any(n.startswith("d.pkg: left out") for n in notes))

    def test_manifest_file_removed_when_the_build_stops_early(self):
        env = dict(os.environ, NPS5_GO_NPS5=os.path.join(self.root, "missing-go"))
        orig_bfp = cli.build_from_package
        cli.build_from_package = lambda argv, environ: None     # the package could not be made into a folder
        self.addCleanup(setattr, cli, "build_from_package", orig_bfp)
        env.pop("NPS5_DLC_DIR", None)
        g = os.path.join(self.root, "folder3"); os.makedirs(os.path.join(g, "sce_sys"))
        with open(os.path.join(g, "sce_sys", "param.json"), "w") as f:
            json.dump({"titleId": "PPSA00001", "applicationCategoryType": 0}, f)
        shutil.copytree(self.dlc, os.path.join(g, "DLC"))
        tmpd = tempfile.mkdtemp(prefix="addcont_tmp.")
        self.addCleanup(shutil.rmtree, tmpd, True)
        tempfile.tempdir = tmpd
        try:
            rc = cli.main(["build", g], env)
        finally:
            tempfile.tempdir = None
        self.assertEqual(rc, 2)
        self.assertEqual(os.listdir(tmpd), [])

    def test_keep_build_copy_says_why_it_kept_nothing(self):
        # v152review finding 5: add-ons that the next `nps5 run` would not see are never dropped silently
        g = os.path.join(self.root, "folder3"); os.makedirs(os.path.join(g, "sce_sys"))
        m = os.path.join(self.root, "m.tsv")
        with open(m, "w") as f:
            f.write("# nps5addcont/1\n")
        said = []
        self.assertIsNone(ac.keep_build_copy(m, g, {"NPS5_SCRATCH": self.root}, log=said.append))      # no title id to be read
        self.assertEqual(len(said), 1, said); self.assertIn("title id", said[0])
        with open(os.path.join(g, "sce_sys", "param.json"), "w") as f:
            json.dump({"titleId": "PPSA00001", "applicationCategoryType": 0}, f)
        said = []
        self.assertIsNone(ac.keep_build_copy(m, g, {}, log=said.append))                               # no scratch folder known
        self.assertEqual(len(said), 1, said); self.assertIn("NPS5_SCRATCH", said[0])
        said = []
        self.assertIsNone(ac.keep_build_copy(None, g, {}, log=said.append)); self.assertEqual(said, [])   # no add-ons: nothing to say

    def test_cli_hands_the_manifest_to_the_go_build(self):
        """scripts/nps5 build: the Go build sees NPS5_ADDCONT_FILE (the manifest) and not the --dlc option; the file is gone afterwards."""
        fake = os.path.join(self.root, "fake-go-nps5")
        out = os.path.join(self.root, "seen.json")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\npython3 -I -c 'import json,os,sys; p=os.environ.get(\"NPS5_ADDCONT_FILE\"); "
                    "json.dump(dict(argv=sys.argv[2:], text=open(p).read() if p else None, path=p), open(sys.argv[1],\"w\"))' %s \"$@\"\n" % out)
        os.chmod(fake, 0o755)
        g = os.path.join(self.root, "folder2"); os.makedirs(os.path.join(g, "sce_sys"))
        with open(os.path.join(g, "sce_sys", "param.json"), "w") as f:
            json.dump({"titleId": "PPSA00001", "applicationCategoryType": 0}, f)
        env = dict(os.environ, NPS5_GO_NPS5=fake, NPS5_SCRATCH=os.path.join(self.root, "scratch"))
        env.pop("NPS5_DLC_DIR", None)
        kept = os.path.join(self.root, "scratch", "build", "PPSA00001", "addcont.tsv")
        rc = cli.main(["build", g, "--dlc", self.dlc, "-j", "2"], env)
        self.assertEqual(rc, 0)
        with open(kept) as f:                                           # the copy `nps5 run` passes as NPS5_ADDCONT_MANIFEST
            self.assertIn("ADDONB0000000002", f.read())
        with open(out) as f:
            seen = json.load(f)
        self.assertEqual(seen["argv"], ["build", g, "-j", "2"])
        self.assertIn("ADDONB0000000002", seen["text"])
        self.assertFalse(os.path.exists(seen["path"]))
        rc = cli.main(["build", g, "-j", "2"], env)                     # no DLC folder in the game folder: no manifest
        with open(out) as f:
            self.assertIsNone(json.load(f)["text"])
        self.assertFalse(os.path.exists(kept))                          # a build without add-ons drops the old copy
        self.assertEqual(cli.main(["build", g, "--dlc", os.path.join(self.root, "nope")], env), 2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
