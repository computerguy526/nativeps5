#!/usr/bin/env python3
"""Tests of tools/app_resolve_game.py (the launch hook of a packed .app): the game is found by content when it moved, the player is
asked only when it cannot be found, a wrong file is refused. Synthetic packages; no dialogs (NPS5_RESOLVE_NO_DIALOG / _PICK)."""
import importlib.util, json, os, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "scripts", "nps5lib"))
_spec = importlib.util.spec_from_file_location("app_resolve_game", os.path.join(REPO, "tools", "app_resolve_game.py"))
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)
import pkgsource


def make_pkg(path, body=b"PKGDATA" * 5000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(body)
    size = os.path.getsize(path)
    return {"title": "PPSA00000", "name": "Test Game", "kind": "package", "size": size, "sha": pkgsource._sample_sha(path, size), "search": []}


class Resolve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home"); os.makedirs(self.home)
        self.vols = os.path.join(self.tmp.name, "Volumes"); os.makedirs(self.vols)
        self.support = os.path.join(self.tmp.name, "support"); os.makedirs(self.support)
        self.orig = os.path.join(self.tmp.name, "gone", "EP9000-PPSA00000_00-0000000000000000.pkg")   # where it was packed: absent
        self.real = os.path.join(self.vols, "T5", "ps5", "PPSA00000", "EP9000-PPSA00000_00-0000000000000000.pkg")
        self.ident = make_pkg(self.real)
        for k in ("NPS5_RESOLVE_PICK",):
            os.environ.pop(k, None)
        os.environ["NPS5_RESOLVE_NO_DIALOG"] = "1"
        self.addCleanup(os.environ.pop, "NPS5_RESOLVE_NO_DIALOG", None)
        self.addCleanup(os.environ.pop, "NPS5_RESOLVE_PICK", None)
        # a ready stub folder for the real package, so the hook does not need the helper
        self.app0 = os.path.join(self.support, "game", "x", "app0")
        os.makedirs(self.app0)
        open(os.path.join(self.app0, "eboot.bin"), "w").write("e")
        with open(os.path.join(self.support, "game", "x", "game.json"), "w") as f:
            json.dump(pkgsource._pkg_stamp(self.real), f)

    def env(self, **kw):
        return dict({"NPS5_PKG": self.orig, "NPS5_SUPPORT_DIR": self.support, "NPS5_APP0_DIR": self.app0}, **kw)

    def test_stored_path_wins(self):
        code, words = R.resolve(self.ident, self.env(NPS5_PKG=self.real), self.home, self.vols)
        self.assertEqual((code, words["NPS5_PKG"]), (0, self.real))

    def test_found_by_content_on_a_volume(self):
        code, words = R.resolve(self.ident, self.env(), self.home, self.vols)
        self.assertEqual((code, words["NPS5_PKG"]), (0, self.real))
        self.assertEqual(words["PS4_APP_DIR"], self.app0)
        self.assertEqual(json.load(open(os.path.join(self.support, "game.json")))["path"], self.real)   # remembered

    def test_found_by_content_under_a_different_name_in_downloads(self):
        os.remove(self.real)
        moved = os.path.join(self.home, "Downloads", "renamed.pkg")
        make_pkg(moved)
        code, words = R.resolve(self.ident, self.env(), self.home, self.vols)
        self.assertEqual((code, words["NPS5_PKG"]), (0, moved))

    def test_remembered_path_comes_before_the_search(self):
        other = os.path.join(self.tmp.name, "elsewhere", "g.pkg"); make_pkg(other)
        json.dump({"path": other}, open(os.path.join(self.support, "game.json"), "w"))
        code, words = R.resolve(self.ident, self.env(), self.home, self.vols)
        self.assertEqual(words["NPS5_PKG"], other)

    def test_same_size_other_content_is_not_the_game(self):
        os.remove(self.real)
        fake = os.path.join(self.home, "Downloads", "fake.pkg")
        make_pkg(fake, b"OTHERXX" * 5000)
        self.assertEqual(os.path.getsize(fake), self.ident["size"])
        code, words = R.resolve(self.ident, self.env(), self.home, self.vols)
        self.assertEqual((code, words), (78, {}))                       # not found, no dialog allowed

    def test_chooser_answer_is_checked_and_remembered(self):
        os.remove(self.real)
        picked = os.path.join(self.tmp.name, "picked", "p.pkg"); make_pkg(picked)
        os.environ["NPS5_RESOLVE_PICK"] = picked
        code, words = R.resolve(self.ident, self.env(), self.home, self.vols)
        self.assertEqual((code, words["NPS5_PKG"]), (0, picked))
        self.assertEqual(json.load(open(os.path.join(self.support, "game.json")))["path"], picked)

    def test_wrong_file_from_the_chooser_is_refused(self):
        os.remove(self.real)
        wrong = os.path.join(self.tmp.name, "w.pkg"); make_pkg(wrong, b"short")
        os.environ["NPS5_RESOLVE_PICK"] = wrong
        self.assertEqual(R.resolve(self.ident, self.env(), self.home, self.vols)[0], 78)

    def test_cancel_is_exit_78(self):
        os.remove(self.real)
        os.environ["NPS5_RESOLVE_PICK"] = ""
        self.assertEqual(R.resolve(self.ident, self.env(), self.home, self.vols)[0], 78)

    def test_candidates_cheap_filter_is_by_size(self):
        d = os.path.join(self.tmp.name, "scan"); os.makedirs(d)
        make_pkg(os.path.join(d, "big.pkg")); make_pkg(os.path.join(d, "small.pkg"), b"x")
        names = [os.path.basename(p) for p in R.candidates(self.ident, [d])]
        self.assertEqual(names, ["big.pkg"])

    def test_search_dirs_order(self):
        ident = dict(self.ident, search=["/pack/games"])
        dirs = R.search_dirs(ident, self.home, self.vols)
        self.assertEqual(dirs[0], "/pack/games")
        self.assertEqual(dirs[-1], os.path.join(self.home, "Downloads"))
        self.assertIn(os.path.join(self.vols, "T5", "ps5", "PPSA00000"), dirs)

    def test_missing_stub_folder_is_made_again_from_the_package(self):
        calls = []
        orig = pkgsource.make_game_folder
        pkgsource.make_game_folder = lambda *a, **k: calls.append(a) or True
        self.addCleanup(setattr, pkgsource, "make_game_folder", orig)
        os.remove(os.path.join(self.support, "game", "x", "game.json"))      # no mark: not ready
        env = self.env(NPS5_PKGFSD="/h/nps5-pkgfsd", NPS5_PKG_CACHE_DIR="/c")
        code, words = R.resolve(self.ident, env, self.home, self.vols)
        self.assertEqual(code, 0)
        self.assertEqual(calls[0][0:3], (self.real, "/h/nps5-pkgfsd", self.app0))

    def test_dump_folder_game(self):
        dump = os.path.join(self.home, "Downloads", "dump")
        os.makedirs(os.path.join(dump, "sce_sys"))
        json.dump({"titleId": "PPSA00000"}, open(os.path.join(dump, "sce_sys", "param.json"), "w"))
        ident = {"title": "PPSA00000", "name": "G", "kind": "folder", "search": []}
        code, words = R.resolve(ident, {"NPS5_APP0_DIR": "/gone/app0", "NPS5_SUPPORT_DIR": self.support}, self.home, self.vols)
        self.assertEqual((code, words["NPS5_APP0_DIR"], words["PS4_APP_DIR"]), (0, dump, dump))
        self.assertNotIn("NPS5_PKG", words)


if __name__ == "__main__":
    unittest.main()
