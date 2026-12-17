#!/usr/bin/env python3
"""Tests for scripts/nps5lib/gamesrc.py (`nps5 gamesrc`: where the game comes from, in any dump form, and which build it is).

Synthetic data only: the executables are the tiny ELF of tests/test_buildid.py (wrapped as a SELF and as a fake-signed SELF),
the packages are FIH/CNT headers holding a param.json (as tests/test_addcont.py makes them) whose files a fake nps5-pkgfsd
(written below, the helper's pipe protocol v1) serves from a folder beside the package. No game data, no title run."""
import importlib.util, io, json, os, shutil, stat, struct, subprocess, sys, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
LIB = os.path.join(REPO, "scripts", "nps5lib")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


GS = _load("nps5_gamesrc_t", os.path.join(LIB, "gamesrc.py"))
TB = _load("nps5_test_buildid_fx", os.path.join(HERE, "test_buildid.py"))
TA = _load("nps5_test_addcont_fx", os.path.join(HERE, "test_addcont.py"))

T = "PPSA00001"
CID = "UP0000-PPSA00001_00-FIXTUREGAME00001"
ELF1, PHS1 = TB.elf(seed=1)
ELF2, PHS2 = TB.elf(seed=2)
SELF1 = TB.self_of(ELF1, PHS1, magic="4f153d1d", sig=b"\x11")            # the console's SELF
FSELF1 = TB.self_of(ELF1, PHS1, magic="5414f5ee", sig=b"\x77", digest=b"\x33")   # fake-signed, other signature bytes
PRX_ELF, PRX_PHS = TB.elf(seed=9)
PRX = TB.self_of(PRX_ELF, PRX_PHS, magic="5414f5ee")
SHA = __import__("hashlib").sha256
CANON1 = None    # filled in setUpModule

FAKE_FSD = r'''#!%(py)s -I
# fake nps5-pkgfsd for tests: protocol v1 over stdin/stdout, files from <pkg>.content/
import os, sys
mode = os.environ.get("FAKEFSD_MODE", "")
if mode == "die":
    sys.exit(3)
args = sys.argv[1:]
if not args or args[0] != "serve":
    sys.exit(2)
root = args[1] + ".content"
files = []
for dp, dn, fn in os.walk(root):
    dn.sort()
    for f in sorted(fn):
        p = os.path.join(dp, f); files.append((os.path.relpath(p, root), os.path.getsize(p)))
out = sys.stdout.buffer
for line in sys.stdin:
    w = line.split()
    if not w:
        continue
    if w[0] == "hello":
        out.write(b"bad\n" if mode == "badhello" else b"ok proto=1 server=fake max_read=65536\n")
    elif w[0] == "list":
        out.write(b"ok %%d\n" %% len(files))
        for i, (p, s) in enumerate(files):
            out.write(b"%%d %%d %%s\n" %% (i, s, p.encode()))
    elif w[0] == "open":
        name = line[5:].rstrip("\n")
        hit = [i for i, (p, s) in enumerate(files) if p == name]
        out.write((b"ok %%d %%d\n" %% (hit[0], files[hit[0]][1])) if hit else b"err notfound\n")
    elif w[0] == "read":
        fid, off, n = int(w[1]), int(w[2]), int(w[3])
        with open(os.path.join(root, files[fid][0]), "rb") as f:
            f.seek(off); b = f.read(n)
        out.write(b"ok %%d\n" %% len(b) + b)
    elif w[0] == "quit":
        out.write(b"ok bye\n"); out.flush(); break
    out.flush()
'''


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)


def rd(path):
    with open(path, "rb") as f:
        return f.read()


def param(ver="01.000.000", tid=T, cid=CID, addon=False):
    j = {"titleId": tid, "contentId": cid, "contentVersion": ver}
    if not addon:
        j["applicationCategoryType"] = 0
    return json.dumps(j)


def game_files(eboot=SELF1, extra=None):
    """The game's files (logical names -> bytes) except sce_sys/param.json."""
    f = {"eboot.bin": eboot, "sce_module/libc.prx": PRX, "sce_sys/icon0.png": b"\x89PNG-fixture", "data/a.dat": b"A" * 1000,
         "data/sub/b.dat": b"B" * 77}
    f.update(extra or {})
    return f


def make_folder(d, ver="01.000.000", eboot=SELF1, extra=None, tid=T, junk=True):
    for rel, b in game_files(eboot, extra).items():
        put(os.path.join(d, rel), b)
    put(os.path.join(d, "sce_sys", "param.json"), param(ver, tid, CID.replace(T, tid)))
    if junk:                                            # dumper leftovers and AppleDouble twins: never part of the game
        put(os.path.join(d, "playgo_stub.dat"), b"x"); put(os.path.join(d, "._eboot.bin"), b"x")
        put(os.path.join(d, "fakelib", "x.prx"), b"x")
    return d


def make_pkg(path, ver="01.000.000", eboot=FSELF1, extra=None, tid=T, addon=False, cid=None):
    cid = cid or CID.replace(T, tid)
    put(path, TA.ps5_pkg(cid, json.loads(param(ver, tid, cid, addon))))
    if not addon:
        for rel, b in game_files(eboot, extra).items():
            put(os.path.join(path + ".content", rel), b)
    return path


def fake_run(app0_holder):
    """Stands in for ps5recomp tools/pkgref_stubs.py: a stub for every package file not real yet + param.json from the CNT."""
    def run(cmd):
        helper, pkg, app0 = cmd[3], cmd[4], cmd[5]
        root = pkg + ".content"
        for dp, _dn, fn in os.walk(root):
            for f in fn:
                rel = os.path.relpath(os.path.join(dp, f), root)
                if os.path.exists(os.path.join(app0, rel)):
                    continue
                d = os.path.join(app0, rel + GS.SEG); os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "manifest.json"), "w") as m:
                    json.dump({"format": "nps5pkgref/1", "total_size": os.path.getsize(os.path.join(dp, f)), "pkg_path": rel}, m)
        prm = GS.package_param(pkg)
        put(os.path.join(app0, "sce_sys", "param.json"), param(prm["content_version"], prm["title_id"], prm["content_id"]))
        app0_holder.append(app0)
        class R: returncode = 0
        return R()
    return run


GAME_TSV = ("title_id\t%s\nname\tFixture\nbuild\t01.000.000\teboot=0000000000000000\tcanon=%s\tsize=1\npackage\t01.000.000\n"
            "cache\tkind=kyplst\tdir=player\tapp_ver=01.000.000\tcap_mb=10\tlimit_mb=9\n"
            "env\tNPS5_TICK=0x81c7928,0xa4\t-\taddress-keyed\nenv\tA=1\t-\tplain\n")


def setUpModule():
    global CANON1
    b = _load("nps5_bid_t", os.path.join(LIB, "buildid.py"))
    r = b.FileReader(_tmpfile(ELF1))
    try:
        CANON1 = b.identify(r)["canon"]
    finally:
        r.close(); os.remove(r.path)


def _tmpfile(b):
    fd, p = tempfile.mkstemp(); os.write(fd, b); os.close(fd); return p


class Base(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp(prefix="gamesrc t."))      # a space in every path
        self.addCleanup(shutil.rmtree, self.d, True)
        self.scratch = os.path.join(self.d, "scratch dir")
        self.helper = os.path.join(self.d, "bin", "nps5-pkgfsd")
        put(self.helper, FAKE_FSD % {"py": sys.executable})
        os.chmod(self.helper, 0o755)
        self.stubs_tool = os.path.join(self.d, "bin", "pkgref_stubs.py"); put(self.stubs_tool, "# stand-in\n")
        self.games = os.path.join(self.d, "games")
        put(os.path.join(self.games, T, "game.tsv"), GAME_TSV % (T, CANON1[:16]))
        self.pdir = os.path.join(self.games, T)
        self.env = {"NPS5_PKGFSD": self.helper, "NPS5_SCRATCH": self.scratch, "PATH": os.environ.get("PATH", "")}
        self.made = []

    def resolve(self, loc, **kw):
        kw.setdefault("pdir", self.pdir); kw.setdefault("stubs_tool", self.stubs_tool); kw.setdefault("run", fake_run(self.made))
        return GS.resolve(T if "title" not in kw else kw.pop("title"), loc, dict(self.env, **kw.pop("env", {})), **kw)

    def stop(self, loc, cls=GS.Stop, **kw):
        with self.assertRaises(cls) as c:
            self.resolve(loc, **kw)
        return str(c.exception)


# ---------------------------------------------------------------- forms of one dump
class Forms(Base):
    def test_folder(self):
        f = make_folder(os.path.join(self.d, "game folder"))
        r = self.resolve(f)
        self.assertEqual((r["app0"], r["app0_kind"], r["pkg"], r["build_row"]), (f, "folder", None, "01.000.000"))
        self.assertEqual(r["identity"]["canon"], CANON1); self.assertEqual(r["identity"]["form"], "self")
        self.assertEqual(r["identity"]["content_version"], "01.000.000"); self.assertEqual(r["mismatches"], [])

    def test_folder_negative_no_eboot(self):
        f = make_folder(os.path.join(self.d, "g")); os.remove(os.path.join(f, "eboot.bin"))
        self.assertIn("holds no game folder or package", self.stop(f))

    def test_package_identity_without_making(self):
        p = make_pkg(os.path.join(self.d, "x y.pkg"))
        r = self.resolve(p)
        self.assertEqual((r["app0_kind"], r["pkg"], r["app0_ready"]), ("stubs", p, False))
        self.assertTrue(r["app0"].startswith(self.scratch)); self.assertEqual(self.made, [])
        self.assertEqual(r["identity"]["canon"], CANON1); self.assertEqual(r["build_row"], "01.000.000")

    def test_package_make_writes_the_game_folder(self):
        p = make_pkg(os.path.join(self.d, "x.pkg"))
        r = self.resolve(p, make=True)
        self.assertTrue(r["app0_ready"]); self.assertEqual(self.made, [r["app0"]])
        self.assertEqual(rd(os.path.join(r["app0"], "eboot.bin")), FSELF1)    # copied as it is
        self.assertTrue(os.path.isfile(os.path.join(r["app0"], "data", "a.dat" + GS.SEG, "manifest.json")))
        self.made.clear(); self.resolve(p, make=True); self.assertEqual(self.made, [])        # made once

    def test_package_negative_no_helper(self):
        p = make_pkg(os.path.join(self.d, "x.pkg"))
        env = {"NPS5_PKGFSD": "", "PATH": "/nonexistent"}
        self.assertIn("no nps5-pkgfsd helper", self.stop(p, env=env))

    def test_directory_holding_a_package(self):
        d = os.path.join(self.d, "dumps"); p = make_pkg(os.path.join(d, "game.pkg"))
        r = self.resolve(d)
        self.assertEqual((r["parts"][0]["form"], r["parts"][0]["path"], r["pkg"]), ("package", p, p))

    def test_directory_holding_a_folder(self):
        d = os.path.join(self.d, "dumps"); f = make_folder(os.path.join(d, "PPSA00001"))
        self.assertEqual(self.resolve(d)["app0"], f)

    def test_directory_negative_nothing_of_the_title(self):
        d = os.path.join(self.d, "dumps"); make_folder(os.path.join(d, "other"), tid="PPSA00002")
        m = self.stop(d)
        self.assertIn("holds no game folder or package of PPSA00001", m); self.assertIn("PPSA00002", m)

    def test_eboot_path_means_its_folder(self):
        f = make_folder(os.path.join(self.d, "g"))
        self.assertEqual(self.resolve(os.path.join(f, "eboot.bin"))["app0"], f)

    def test_symlinked_folder(self):
        f = make_folder(os.path.join(self.d, "real"))
        link = os.path.join(self.d, "link to game"); os.symlink(f, link)
        r = self.resolve(link)
        self.assertEqual(r["app0"], link); self.assertEqual(r["identity"]["canon"], CANON1)

    def test_link_view_of_a_folder_follows_links(self):
        f = make_folder(os.path.join(self.d, "real"), junk=False)
        view = os.path.join(self.d, "view")
        for rel in list(game_files()) + ["sce_sys/param.json"]:
            os.makedirs(os.path.dirname(os.path.join(view, rel)), exist_ok=True); os.symlink(os.path.join(f, rel), os.path.join(view, rel))
        r = self.resolve(view, files=True, hashes=True)
        self.assertEqual(r["files"]["digest"], self.resolve(f, files=True, hashes=True)["files"]["digest"])

    def test_dead_symlink_eboot_is_the_rayman_case(self):
        # the exact failure: a link view whose eboot.bin points into a folder that is gone, a package beside it now
        old = os.path.join(self.d, "T5", "PPSA00001"); make_folder(old)
        view = os.path.join(self.d, "view"); os.makedirs(os.path.join(view, "sce_sys"))
        os.symlink(os.path.join(old, "eboot.bin"), os.path.join(view, "eboot.bin"))
        os.symlink(os.path.join(old, "sce_sys", "param.json"), os.path.join(view, "sce_sys", "param.json"))
        shutil.rmtree(old); make_pkg(os.path.join(self.d, "T5", "PPSA00001-pkg", "game.pkg"))
        m = self.stop(view)
        self.assertIn("eboot.bin is a link to", m); self.assertIn("which is gone", m); self.assertIn("game.pkg", m)
        # negative control: the same view with the target present resolves
        make_folder(old); self.assertEqual(self.resolve(view)["app0"], view)

    def test_dead_symlink_location(self):
        link = os.path.join(self.d, "gone"); os.symlink(os.path.join(self.d, "nothing"), link)
        self.assertIn("which is gone", self.stop(link))

    def test_missing_location(self):
        self.assertIn("does not exist", self.stop(os.path.join(self.d, "none")))
        self.assertIn("no location", self.stop(""))


# ---------------------------------------------------------------- same build, any form
class SameBuildAnyForm(Base):
    def rec(self, kind, eboot):
        if kind == "folder":
            loc = make_folder(os.path.join(self.d, "f-%s" % SHA(eboot).hexdigest()[:6]), eboot=eboot)
        elif kind == "pkg":
            loc = make_pkg(os.path.join(self.d, "p-%s.pkg" % SHA(eboot).hexdigest()[:6]), eboot=eboot)
        else:
            dd = os.path.join(self.d, "d-%s" % SHA(eboot).hexdigest()[:6]); loc = dd
            make_pkg(os.path.join(dd, "g.pkg"), eboot=eboot)
        return self.resolve(loc, make=True, files=True, hashes=True)

    def test_self_fself_elf_and_folder_pkg_dir_give_one_identity(self):
        recs = [self.rec(k, e) for k, e in (("folder", SELF1), ("folder", ELF1), ("folder", FSELF1), ("pkg", FSELF1), ("pkg", ELF1), ("dir", SELF1))]
        keys = [GS.identity_key(r) for r in recs]
        for k in keys[1:]:
            self.assertEqual(k, keys[0])
        self.assertEqual({r["identity"]["form"] for r in recs}, {"self", "elf"})
        self.assertEqual(len({r["identity"]["sha256"] for r in recs}), 3)        # three different files ...
        self.assertEqual(recs[0]["_file_list"], recs[3]["_file_list"])           # ... one file list, one content
        names = [x[0] for x in recs[0]["_file_list"]]
        self.assertIn("sce_sys/param.json", names); self.assertNotIn("playgo_stub.dat", names); self.assertNotIn("fakelib/x.prx", names)

    def test_negative_other_build_differs(self):
        a = self.rec("folder", SELF1)
        b = self.resolve(make_folder(os.path.join(self.d, "other"), eboot=ELF2), files=True, hashes=True, allow_mismatch=True)
        self.assertNotEqual(GS.identity_key(a)["canon"], GS.identity_key(b)["canon"])
        self.assertNotEqual(GS.identity_key(a)["files"], GS.identity_key(b)["files"])

    def test_negative_other_data_file_differs(self):
        a = self.rec("folder", SELF1)
        b = self.resolve(make_folder(os.path.join(self.d, "other"), extra={"data/a.dat": b"Z" * 1000}), files=True, hashes=True)
        self.assertEqual(GS.identity_key(a)["canon"], GS.identity_key(b)["canon"])
        self.assertNotEqual(GS.identity_key(a)["files"], GS.identity_key(b)["files"])


# ---------------------------------------------------------------- base, update, add-ons
class Parts(Base):
    def test_base_only(self):
        r = self.resolve(make_folder(os.path.join(self.d, "g")))
        self.assertEqual([p["role"] for p in r["parts"]], ["base"]); self.assertEqual(r["dlc"], [])

    def test_base_and_update_folders_make_a_view(self):
        d = os.path.join(self.d, "dumps")
        make_folder(os.path.join(d, "base"), "01.000.000")
        make_folder(os.path.join(d, "update"), "01.002.000", eboot=ELF1, extra={"data/a.dat": b"U" * 5, "data/new.dat": b"N"})
        r = self.resolve(d, make=True, files=True, allow_mismatch=True)
        self.assertEqual([(p["role"], p["content_version"]) for p in r["parts"]], [("base", "01.000.000"), ("update", "01.002.000")])
        self.assertEqual(r["app0_kind"], "overlay")
        self.assertEqual(rd(os.path.join(r["app0"], "data", "a.dat")), b"U" * 5)     # the update wins
        self.assertTrue(os.path.isfile(os.path.join(r["app0"], "data", "sub", "b.dat")))           # the base fills in
        self.assertTrue(os.path.isfile(os.path.join(r["app0"], "data", "new.dat")))
        self.assertEqual(r["identity"]["content_version"], "01.002.000"); self.assertEqual(r["identity"]["form"], "elf")
        self.assertTrue(r["mismatches"])                                                            # newer than the profile

    def test_base_package_and_update_folder(self):
        d = os.path.join(self.d, "dumps")
        make_pkg(os.path.join(d, "base.pkg"), "01.000.000")
        u = os.path.join(d, "patch")                         # an update folder holding only what changed
        put(os.path.join(u, "eboot.bin"), SELF1); put(os.path.join(u, "data", "a.dat"), b"P")
        put(os.path.join(u, "sce_sys", "param.json"), param("01.001.000"))
        r = self.resolve(d, make=True, allow_mismatch=True)
        self.assertEqual(r["app0_kind"], "overlay"); self.assertTrue(r["pkg"].endswith("base.pkg"))
        self.assertFalse(os.path.exists(os.path.join(r["app0"], "data", "a.dat" + GS.SEG)))         # the stub gives way
        self.assertEqual(rd(os.path.join(r["app0"], "data", "a.dat")), b"P")
        self.assertTrue(os.path.isdir(os.path.join(r["app0"], "data", "sub", "b.dat" + GS.SEG)))

    def test_base_and_update_packages_stop(self):
        d = os.path.join(self.d, "dumps")
        make_pkg(os.path.join(d, "a.pkg"), "01.000.000"); make_pkg(os.path.join(d, "b.pkg"), "01.003.000")
        self.assertIn("update package", self.stop(d))

    def test_update_without_base_stops(self):
        d = os.path.join(self.d, "upd"); make_folder(d)
        os.remove(os.path.join(d, "sce_sys", "param.json"))
        sfo = TA.sfo({"TITLE_ID": T, "APP_VER": "01.01", "CATEGORY": "gp", "CONTENT_ID": CID})
        put(os.path.join(d, "sce_sys", "param.sfo"), sfo)
        dd = os.path.join(self.d, "holder"); os.makedirs(dd); shutil.move(d, os.path.join(dd, "upd"))
        self.assertIn("update", self.stop(dd))

    def dlc_pkgs(self, d, n=2, tid=T):
        for i in range(n):
            make_pkg(os.path.join(d, "addon %d.pkg" % i), tid=tid, addon=True, cid="UP0000-%s_00-ADDON%011d" % (tid, i))

    def test_dlc_packages_inside(self):
        f = make_folder(os.path.join(self.d, "g")); self.dlc_pkgs(os.path.join(f, "DLC"))
        r = self.resolve(f)
        self.assertEqual(len(r["dlc"]), 2); self.assertEqual(r["dlc_dir"], os.path.join(f, "DLC"))

    def test_dlc_sibling_folder_beside_a_package_dir(self):
        d = os.path.join(self.d, "ps5", "PPSA00001-pkg"); make_pkg(os.path.join(d, "g.pkg"))
        self.dlc_pkgs(os.path.join(self.d, "ps5", "PPSA00001-DLC"), 3)
        r = self.resolve(d)
        self.assertEqual((len(r["dlc"]), os.path.basename(r["dlc_dir"])), (3, "PPSA00001-DLC"))

    def test_dlc_folders_and_case(self):
        f = make_folder(os.path.join(self.d, "g"))
        a = os.path.join(f, "dlc", "addonfolder"); put(os.path.join(a, "sce_sys", "param.json"),
                                                        param("", T, "UP0000-PPSA00001_00-ADDONFOLDER00001", addon=True))
        r = self.resolve(f)
        self.assertEqual([(x["form"], x["label"]) for x in r["dlc"]], [("folder", "ADDONFOLDER00001")])

    def test_dlc_negative_other_title_and_off(self):
        f = make_folder(os.path.join(self.d, "g")); self.dlc_pkgs(os.path.join(f, "DLC"), 1, tid="PPSA00002")
        r = self.resolve(f)
        self.assertEqual(r["dlc"], []); self.assertTrue(any("PPSA00002" in n for n in r["notes"]))
        self.dlc_pkgs(os.path.join(f, "DLC"), 1)
        self.assertEqual(self.resolve(f, no_dlc=True)["dlc"], [])
        self.assertIn("does not exist", self.stop(f, dlc=os.path.join(self.d, "nodlc")))

    def test_dlc_package_is_not_the_game(self):
        p = os.path.join(self.d, "a.pkg"); make_pkg(p, addon=True, cid="UP0000-PPSA00001_00-ADDON00000000001")
        self.assertIn("add-on package", self.stop(p))


# ---------------------------------------------------------------- the version check, per artefact kind
class Versions(Base):
    def items(self, loc, **kw):
        with self.assertRaises(GS.VersionStop) as c:
            self.resolve(loc, **kw)
        self.assertIn("Port them", str(c.exception)); self.assertIn("Porting to a new game version", str(c.exception))
        return {i["kind"].split(" (")[0]: i for i in c.exception.items}, str(c.exception)

    def test_matching_dump_has_no_mismatch(self):
        r = self.resolve(make_folder(os.path.join(self.d, "g")))
        self.assertEqual(r["mismatches"], [])

    def test_newer_app_ver_names_package_and_shader_list(self):
        it, msg = self.items(make_folder(os.path.join(self.d, "g"), "01.002.000"))
        self.assertIn("game.tsv package", it); self.assertIn("shader list", it); self.assertIn("game.tsv build row", it)
        self.assertIn("newer", it["shader list"]["port"]); self.assertEqual(it["shader list"]["made_for"], "01.000.000")

    def test_older_app_ver(self):
        put(os.path.join(self.pdir, "game.tsv"), (GAME_TSV % (T, CANON1[:16])).replace("01.000.000", "01.005.000"))
        it, _ = self.items(make_folder(os.path.join(self.d, "g"), "01.000.000"))
        self.assertIn("older", it["game.tsv package"]["port"])

    def test_same_version_written_differently_matches(self):
        put(os.path.join(self.pdir, "game.tsv"), (GAME_TSV % (T, CANON1[:16])).replace("01.000.000", "01.00"))
        self.assertEqual(self.resolve(make_folder(os.path.join(self.d, "g"), "01.000.000"))["mismatches"], [])

    def test_other_eboot_no_build_row_lists_address_rows(self):
        it, msg = self.items(make_folder(os.path.join(self.d, "g"), eboot=ELF2))
        b = it["game.tsv build rows"]
        self.assertIn("NPS5_TICK", b["port"]); self.assertNotIn("env A", b["port"]); self.assertIn("canon=", b["port"])

    def test_build_row_by_eboot_hash(self):
        put(os.path.join(self.pdir, "game.tsv"), (GAME_TSV % (T, "ffffffffffffffff")).replace("eboot=0000000000000000", "eboot=" + SHA(SELF1).hexdigest()[:16]))
        self.assertEqual(self.resolve(make_folder(os.path.join(self.d, "g")))["build_row"], "01.000.000")

    def test_patches_py_builds(self):
        put(os.path.join(self.pdir, "patches.py"), "BUILDS = {'01.000.000': 'aaaaaaaaaaaaaaaa'}\nCUTS = []\n")
        it, _ = self.items(make_folder(os.path.join(self.d, "g")))
        self.assertIn("binary patches", it)
        put(os.path.join(self.pdir, "patches.py"), "BUILDS = {'01.000.000': '%s'}\n" % SHA(SELF1).hexdigest()[:16])
        self.assertEqual(self.resolve(make_folder(os.path.join(self.d, "g2")))["mismatches"], [])

    def recomp(self, ver):
        r = os.path.join(self.d, "recomp %s" % ver)
        put(os.path.join(r, "profiles", "patches", T + ".json"), json.dumps({"title_id": T, "builds": [{"version": ver, "patches": []}]}))
        put(os.path.join(r, "profiles", "funcrepl", T + "-x.json"), json.dumps({"name": "x/%s-%s" % (T, ver), "funcs": []}))
        put(os.path.join(r, "profiles", T + ".json"), json.dumps({"translate": {"args": ["-hle-replace", "profiles/funcrepl/%s-x.json" % T]}}))
        return r

    def test_translator_profiles(self):
        f = make_folder(os.path.join(self.d, "g"))
        it, _ = self.items(f, recomp=self.recomp("01.001.000"))
        self.assertIn("translator patch profile", it); self.assertIn("translator function replacements", it)
        self.assertEqual(self.resolve(f, recomp=self.recomp("01.000"))["mismatches"], [])

    def test_save_records(self):
        f = make_folder(os.path.join(self.d, "g"))
        s = os.path.join(self.d, "save"); put(os.path.join(s, GS.SAVE_RECORD), json.dumps({"title_id": T, "content_version": "01.004.000"}))
        it, _ = self.items(f, saves=[s])
        self.assertIn("save", it); self.assertIn("older", it["save"]["port"])
        put(os.path.join(s, GS.SAVE_RECORD), json.dumps({"title_id": "PPSA00009"}))
        it, _ = self.items(f, saves=[s]); self.assertIn("another title", it["save"]["port"])
        put(os.path.join(s, GS.SAVE_RECORD), json.dumps({"title_id": T, "content_version": "01.000.000"}))
        self.assertEqual(self.resolve(f, saves=[s])["mismatches"], [])
        os.remove(os.path.join(s, GS.SAVE_RECORD))
        self.assertTrue(any("cannot be checked" in n for n in self.resolve(f, saves=[s])["notes"]))

    def test_allow_mismatch_returns_the_record(self):
        r = self.resolve(make_folder(os.path.join(self.d, "g"), "01.002.000"), allow_mismatch=True)
        self.assertTrue(r["mismatches"]); self.assertTrue(any("allow-mismatch" in n for n in r["notes"]))

    def test_no_profile_is_a_note(self):
        g = make_folder(os.path.join(self.d, "g2"), tid="PPSA00003")
        r = GS.resolve("PPSA00003", g, self.env, stubs_tool=self.stubs_tool)
        self.assertTrue(any("no profile" in n for n in r["notes"])); self.assertEqual(r["mismatches"], [])


# ---------------------------------------------------------------- broken inputs
class Broken(Base):
    def test_corrupt_package_as_location(self):
        p = os.path.join(self.d, "bad.pkg"); put(p, b"\x7fLIH" + b"\0" * 300)       # another container format
        self.assertIn("neither a package", self.stop(p))

    def test_corrupt_package_in_a_directory_is_skipped_with_a_note(self):
        d = os.path.join(self.d, "dumps"); put(os.path.join(d, "bad.pkg"), b"\x7fFIH" + b"\xff" * 300); make_pkg(os.path.join(d, "good.pkg"))
        r = self.resolve(d)
        self.assertTrue(r["pkg"].endswith("good.pkg")); self.assertTrue(any("bad.pkg" in n for n in r["notes"]))

    def test_truncated_package(self):
        p = make_pkg(os.path.join(self.d, "x.pkg")); b = rd(p)
        put(p, b[:200]); self.assertIn("cut short", self.stop(p))
        put(p, b[:0x480]); self.assertIn("cut short", self.stop(p))

    def test_wrong_title_in_package(self):
        p = make_pkg(os.path.join(self.d, "x.pkg"), tid="PPSA00002")
        self.assertIn("is PPSA00002, not PPSA00001", self.stop(p))

    def test_wrong_title_in_folder(self):
        self.assertIn("is PPSA00002, not PPSA00001", self.stop(make_folder(os.path.join(self.d, "g"), tid="PPSA00002")))

    def test_unreadable_param_sfo(self):
        f = make_folder(os.path.join(self.d, "g")); os.remove(os.path.join(f, "sce_sys", "param.json"))
        put(os.path.join(f, "sce_sys", "param.sfo"), b"\0PSF" + b"\xff" * 10)
        self.assertIn("param.sfo cannot be read", self.stop(f))
        put(os.path.join(f, "sce_sys", "param.sfo"), TA.sfo({"TITLE_ID": T, "APP_VER": "01.00", "CATEGORY": "gd"}))
        self.assertEqual(self.resolve(f)["identity"]["content_version"], "01.00")       # negative control: a good PS4 param

    def test_no_param_at_all(self):
        f = make_folder(os.path.join(self.d, "g")); os.remove(os.path.join(f, "sce_sys", "param.json"))
        self.assertIn("no readable sce_sys/param.json", self.stop(f))

    def test_helper_fails_to_start(self):
        p = make_pkg(os.path.join(self.d, "x.pkg"))
        self.assertIn("could not serve", self._with_mode(p, "die"))
        self.assertIn("could not serve", self._with_mode(p, "badhello"))

    def _with_mode(self, p, mode):
        os.environ["FAKEFSD_MODE"] = mode
        try:
            return self.stop(p)
        finally:
            del os.environ["FAKEFSD_MODE"]

    def test_failed_helper_is_not_left_running(self):
        p = make_pkg(os.path.join(self.d, "x.pkg")); seen = []
        import subprocess as sp
        def popen(*a, **k):
            q = sp.Popen(*a, **k); seen.append(q); return q
        os.environ["FAKEFSD_MODE"] = "badhello"
        try:
            with self.assertRaises(GS.Stop):
                GS.open_client(self.helper, p, popen=popen)
        finally:
            del os.environ["FAKEFSD_MODE"]
        self.assertEqual(len(seen), 1); self.assertIsNotNone(seen[0].poll())
        c = GS.open_client(self.helper, p, popen=popen)          # negative control: a good helper stays up until closed
        self.assertIsNone(seen[1].poll()); GS.close_client(c)

    def test_helper_not_executable(self):
        p = make_pkg(os.path.join(self.d, "x.pkg")); os.chmod(self.helper, 0o644)
        self.assertIn("not an executable", self.stop(p))

    def test_bad_title_argument(self):
        self.assertIn("no title ID", self.stop(self.d, title="rayman"))

    def test_case_of_the_path(self):
        f = make_folder(os.path.join(self.d, "Game"))
        other = os.path.join(self.d, "GAME")
        if os.path.exists(other):                         # case-insensitive volume (macOS default): the same folder
            self.assertEqual(self.resolve(other)["identity"]["canon"], CANON1)
        else:
            self.assertIn("case", self.stop(other))
        self.assertEqual(self.resolve(f)["identity"]["canon"], CANON1)


# ---------------------------------------------------------------- choices inside a directory
class Choice(Base):
    def test_folder_and_package_same_version_folder_wins_with_a_note(self):
        for order in ("pkg-first", "folder-first"):
            d = os.path.join(self.d, order)
            if order == "pkg-first":
                make_pkg(os.path.join(d, "a.pkg")); make_folder(os.path.join(d, "z folder"))
            else:
                make_folder(os.path.join(d, "a folder")); make_pkg(os.path.join(d, "z.pkg"))
            r = self.resolve(d)
            self.assertEqual(r["app0_kind"], "folder", order)
            self.assertTrue(any("both a folder and a package" in n for n in r["notes"]), order)

    def test_two_packages_same_version_first_by_name(self):
        d = os.path.join(self.d, "d"); make_pkg(os.path.join(d, "B.pkg")); make_pkg(os.path.join(d, "a.pkg"))
        r = self.resolve(d)
        self.assertTrue(r["pkg"].endswith("a.pkg")); self.assertTrue(any("first by name" in n for n in r["notes"]))

    def test_dead_folder_beside_a_package_falls_to_the_package_with_a_note(self):
        d = os.path.join(self.d, "d"); make_pkg(os.path.join(d, "g.pkg"))
        v = os.path.join(d, "app0"); os.makedirs(v); os.symlink(os.path.join(self.d, "gone", "eboot.bin"), os.path.join(v, "eboot.bin"))
        r = self.resolve(d)
        self.assertEqual(r["app0_kind"], "stubs"); self.assertTrue(any("which is gone" in n for n in r["notes"]))


# ---------------------------------------------------------------- the command line and the shell words
class Cli(Base):
    def cli(self, *argv, env=None):
        e = dict(self.env, NPS5_GAMES_DIR=self.games, NPS5_GAMES_FIRST="1", **(env or {}))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = GS.main(list(argv), e)
        return rc, out.getvalue(), err.getvalue()

    def test_exit_codes(self):
        f = make_folder(os.path.join(self.d, "g"))
        self.assertEqual(self.cli(T, f)[0], 0)
        rc, _o, err = self.cli(T, make_folder(os.path.join(self.d, "g2"), "01.009.000"))
        self.assertEqual(rc, 3); self.assertIn("STOP", err); self.assertIn("shader list", err)
        rc, _o, err = self.cli(T, os.path.join(self.d, "missing"))
        self.assertEqual(rc, 2); self.assertIn("does not exist", err)

    def test_json_record(self):
        rc, out, _ = self.cli(T, make_folder(os.path.join(self.d, "g")), "--json", "--files")
        j = json.loads(out)
        self.assertEqual((rc, j["format"], j["identity"]["canon"], j["files"]["count"]), (0, GS.FORMAT, CANON1, 6))

    def test_sh_words_survive_spaces_and_quotes(self):
        f = make_folder(os.path.join(self.d, "it's a game"))
        rc, out, _ = self.cli(T, f, "--sh")
        self.assertEqual(rc, 0)
        got = subprocess.run(["bash", "-c", 'eval "$1"; printf "%s\\n%s\\n%s" "$GS_APP0" "$GS_CANON" "$GS_BUILD"', "_", out],
                             capture_output=True, text=True).stdout.split("\n")
        self.assertEqual(got, [f, CANON1, "01.000.000"])

    def test_make_keeps_stdout_for_the_answer(self):
        # the real stubs tool prints counts on stdout; with --sh that would end up in the caller's eval
        rd_ = os.path.join(self.d, "recomp")
        put(os.path.join(rd_, "tools", "pkgref_stubs.py"),
            "import json, os, sys\nh, pkg, app0 = sys.argv[1:4]\nroot = pkg + '.content'\n"
            "for dp, dn, fn in os.walk(root):\n    for f in fn:\n        rel = os.path.relpath(os.path.join(dp, f), root)\n"
            "        if os.path.exists(os.path.join(app0, rel)): continue\n        d = os.path.join(app0, rel + '.nps5seg'); os.makedirs(d, exist_ok=True)\n"
            "        json.dump({'format': 'nps5pkgref/1', 'total_size': os.path.getsize(os.path.join(dp, f)), 'pkg_path': rel}, open(os.path.join(d, 'manifest.json'), 'w'))\n"
            "print('done: stubs written')\n")
        p = make_pkg(os.path.join(self.d, "g.pkg"))
        r = subprocess.run([sys.executable, "-I", os.path.join(LIB, "gamesrc.py"), T, p, "--make", "--sh"], capture_output=True, text=True,
                           env=dict(os.environ, **self.env, NPS5_RECOMP_DIR=rd_, NPS5_GAMES_DIR=self.games, NPS5_GAMES_FIRST="1"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("done:", r.stdout); self.assertIn("done: stubs written", r.stderr)
        self.assertTrue(all(line.startswith("GS_") for line in r.stdout.splitlines()), r.stdout)

    def test_default_location_from_titles_env(self):
        tit = os.path.join(REPO, "titles", T + ".env")
        self.assertFalse(os.path.exists(tit))
        rc, _o, err = self.cli(T)
        self.assertEqual(rc, 2); self.assertIn("no location", err)

    def test_nps5_routes_gamesrc(self):
        f = make_folder(os.path.join(self.d, "g"))
        e = dict(os.environ, **self.env, NPS5_GAMES_DIR=self.games, NPS5_GAMES_FIRST="1")
        r = subprocess.run([sys.executable, os.path.join(REPO, "scripts", "nps5"), "gamesrc", T, f], capture_output=True, text=True, env=e)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("01.000.000", r.stdout)


class Versions2(unittest.TestCase):
    def test_vkey(self):
        self.assertEqual(GS.vkey("01.019.000"), GS.vkey("01.019")); self.assertEqual(GS.vkey("1.19"), (1, 19))
        self.assertIsNone(GS.vkey("")); self.assertIsNone(GS.vkey("v1"))
        self.assertTrue(GS.same_version("01.000.000", "01.00")); self.assertFalse(GS.same_version("01.001", "01.000.000"))
        self.assertEqual(GS.direction("01.002", "01.001.000"), "newer"); self.assertEqual(GS.direction("01.000", "01.001"), "older")


class RealHelper(Base):
    """The real nps5-pkgfsd (if built here) behind the same client: its synthetic fixture package lists and reads."""

    def test_real_helper_fixture(self):
        h = os.environ.get("NPS5_PKGFSD_REAL") or shutil.which("nps5-pkgfsd")
        if not h:
            self.skipTest("no real nps5-pkgfsd here (set NPS5_PKGFSD_REAL)")
        p = os.path.join(self.d, "fx.pkg")
        subprocess.run([h, "make-fixture", p], check=True)
        c = GS.open_client(h, p)
        try:
            names = [x[2] for x in c.list()]
            self.assertIn("a.bin", names)
        finally:
            GS.close_client(c)
        with self.assertRaises(GS.Stop):            # negative: it is no game (no param entry)
            GS.package_param(p)


if __name__ == "__main__":
    unittest.main()
