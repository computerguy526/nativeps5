#!/usr/bin/env python3
"""Synthetic tests for scripts/nps5lib/dlclabels.py (`nps5 dlc labels`) and `nps5 run --dlc-test` (NPS5_ADDCONT_EXTRA). Every file is
made by the test; no game data, no title run."""
import importlib.util, json, os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LIB = os.path.join(HERE, "..", "scripts", "nps5lib")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


dl = _load("nps5_dlclabels_t", os.path.join(LIB, "dlclabels.py"))
import test_addcont as tac
import test_run as trun

CID = "UP0000-PPSA00001_00-"


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def game(root, with_pkgs=True, meta=b""):
    g = os.path.join(root, "game")
    put(os.path.join(g, "eboot.bin"), b"\x7fELF" + b"\0" * 64)
    put(os.path.join(g, "sce_sys", "param.json"), json.dumps({"contentId": CID + "GAME000000000000", "titleId": "PPSA00001", "contentVersion": "01.000.000",
                                                              "applicationCategoryType": 0}).encode())
    put(os.path.join(g, "Media", "Metadata", "global-metadata.dat"), meta)
    if with_pkgs:
        put(os.path.join(g, "DLC", "key.pkg"), tac.ps5_pkg(CID + "FIXTUREDLC000001",
                                                              {"contentId": CID + "FIXTUREDLC000001", "titleId": "PPSA00001",
                                                               "localizedParameters": {"defaultLanguage": "en-US", "en-US": {"titleName": "Fixture Pack"}}}))
        put(os.path.join(g, "DLC", "big.pkg"), tac.ps5_pkg(CID + "FIXTURECONTENT01") + b"\0" * (5 << 20))
    return g


class Literals(unittest.TestCase):
    def test_bounded_and_concatenated(self):
        self.assertEqual(dl.literal_labels(b"\0ABCDEFGHIJKL0001\0", ()), {"ABCDEFGHIJKL0001"})
        data = b"xxx" + b"FIXTUREDLC000000FIXTUREDLC000001FIXTUREDLC000002" + b"yy"
        self.assertEqual(dl.literal_labels(data, ("FIXTUREDLC",)), {"FIXTUREDLC000000", "FIXTUREDLC000001", "FIXTUREDLC000002"})  # no separator (Unity)
        self.assertEqual(dl.literal_labels(data, ()), {"FIXTUREDLC000000", "FIXTUREDLC000001", "FIXTUREDLC000002"})                 # a run of siblings, no stem
        self.assertEqual(dl.literal_labels(b"1234567890123456", ()), set())           # digits only: not a label

    def test_classify(self):
        self.assertEqual(dl.classify("FIXTUREDLC000002", ["FIXTUREDLC000001"]), "strong")
        self.assertEqual(dl.classify("ZZZZZZZZZZZZZ004", ["FIXTUREDLC000001"]), "weak")
        self.assertIsNone(dl.classify("ABC1234567890123", []))


class Find(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="dlcl_t."); self.addCleanup(shutil.rmtree, self.root, True)

    def test_real_and_literal(self):
        g = game(self.root, meta=b"\0" + b"FIXTUREDLC000001FIXTUREDLC000002FIXTUREDLC000003" + b"\0")   # concatenated, as Unity packs them
        rec = dl.find("PPSA00001", g, {}, None, True)
        real = {c["label"]: c for c in rec["candidates"] if c["strength"] == "real"}
        self.assertEqual(sorted(real), ["FIXTURECONTENT01", "FIXTUREDLC000001"])
        self.assertEqual(real["FIXTUREDLC000001"]["package_kind"], "unlock key only")
        self.assertEqual(real["FIXTURECONTENT01"]["package_kind"], "carries content")
        self.assertEqual(real["FIXTUREDLC000001"]["name"], "Fixture Pack")
        self.assertTrue(real["FIXTUREDLC000001"]["package"])
        lit = {c["label"]: c for c in rec["candidates"] if c["source"] == "literal"}
        self.assertEqual(sorted(lit), ["FIXTUREDLC000002", "FIXTUREDLC000003"])
        self.assertTrue(all(c["package_kind"] == "no package on disk" and c["package"] is None and c["strength"] == "strong" for c in lit.values()))
        self.assertTrue(all(c["content_id"] == CID + c["label"] for c in lit.values()))
        self.assertIn("hang", rec["warning"]); self.assertIn("hang", dl.render(rec))
        self.assertEqual(sorted(dl.labels_for_run(rec, "all")), sorted(list(real) + list(lit)))

    def test_no_scan_and_all(self):
        g = game(self.root)
        rec = dl.find("PPSA00001", g, {}, None, False)
        self.assertEqual(len(rec["candidates"]), 2)
        self.assertEqual(sorted(dl.labels_for_run(rec, "all")), sorted(c["label"] for c in rec["candidates"]))
        self.assertEqual(dl.labels_for_run(rec, "A,B C"), ["A", "B", "C"])

    def test_no_dlc_folder(self):
        g = game(self.root, with_pkgs=False)
        self.assertEqual(dl.find("PPSA00001", g, {}, None, False)["candidates"], [])


class RunSwitch(unittest.TestCase):
    setUp = trun.T.setUp
    titles = trun.T.titles
    plan = trun.T.plan
    refused = trun.T.refused

    def setUp(self):
        trun.T.setUp(self)
        self.addCleanup(shutil.rmtree, self.d, True)
        self.g = game(os.path.join(self.d, "src"))
        self.titles('GAME="%s"\n' % self.g)

    def test_off_by_default(self):
        p = self.plan([])
        self.assertNotIn("NPS5_ADDCONT_EXTRA", p.env)

    def test_explicit_labels(self):
        p = self.plan(["--dlc-test", "ABCDEFGHIJKL0001,ABCDEFGHIJKL0002"])
        self.assertEqual(p.env["NPS5_ADDCONT_EXTRA"], "ABCDEFGHIJKL0001,ABCDEFGHIJKL0002")
        self.assertEqual(p.layers["NPS5_ADDCONT_EXTRA"], "dlc-test")
        self.assertEqual(p.env["NPS5_ADDCONT_BASE_ID"], CID + "GAME000000000000")
        w = [x for x in p.warnings if "dlc-test" in x]
        self.assertTrue(w and "hang" in w[-1] and "ABCDEFGHIJKL0001" in w[-1] and "\033[1m" in w[-1])

    def test_all_uses_the_finder(self):
        p = self.plan(["--dlc-test"])
        self.assertEqual(sorted(p.env["NPS5_ADDCONT_EXTRA"].split(",")), ["FIXTURECONTENT01", "FIXTUREDLC000001"])

    def test_bad_usage(self):
        self.refused(["--dlc-test", "all", "--no-dlc"], 2)
        self.refused(["--dlc-test", "bad label!,x"], 2)

    def test_never_from_a_profile_or_titles_file(self):
        self.titles('GAME="%s"\nENV="NPS5_ADDCONT_EXTRA=ABCDEFGHIJKL0001"\n' % self.g)
        self.assertIn("local test word", self.refused([], 78))
        self.assertEqual(dl.check_layers(type("P", (), {"env": {"NPS5_ADDCONT_BASE_ID": "x"}, "layers": {"NPS5_ADDCONT_BASE_ID": "profile"}})()).count("local test word"), 1)

    def test_labelled_arm_layer_allowed(self):
        # rc-review 12-15: run.py names a labelled arm's layer "arm:<label>"; it is a command-line layer like "arm"
        class P: pass
        for layer, ok in (("arm:A", True), ("arm", True), ("dlc-test", True), ("profile", False), ("titles", False), ("armory", False), ("dlc-test:x", False), ("--env:y", False)):
            p = P(); p.env = {"NPS5_ADDCONT_EXTRA": "X"}; p.layers = {"NPS5_ADDCONT_EXTRA": layer}
            self.assertEqual(dl.check_layers(p) == "", ok, layer)

    def test_env_layer_allowed_and_old_binary_fallback(self):
        p = self.plan(["--env", "NPS5_ADDCONT_EXTRA=ABCDEFGHIJKL0001"])
        self.assertEqual(dl.check_layers(p), "")
        old = os.path.join(self.d, "old_bin"); put(old, b"\0" * 100)               # a binary without the switch
        p = self.plan(["--dlc-test", "ABCDEFGHIJKL0001", "--bin", old])
        m = p.env["NPS5_ADDCONT_MANIFEST"]
        self.assertNotIn("NPS5_ADDCONT_EXTRA", p.env)
        text = open(m).read()
        self.assertTrue(text.startswith("# nps5addcont/1") and "ABCDEFGHIJKL0001\t" in text and "FIXTUREDLC000001" in text)
        new = os.path.join(self.d, "new_bin"); put(new, b"\0NPS5_ADDCONT_EXTRA\0")
        self.assertIn("NPS5_ADDCONT_EXTRA", self.plan(["--dlc-test", "ABCDEFGHIJKL0001", "--bin", new]).env)

    def test_parse_dlc_test_value(self):
        self.assertEqual(trun.run.parse_args(["--dlc-test", "PPSA00001"])[1]["dlc_test"], "all")          # the title id is not a value
        self.assertEqual(trun.run.parse_args(["PPSA00001", "--dlc-test", "all", "--play"])[1]["dlc_test"], "all")
        self.assertEqual(trun.run.parse_args(["PPSA00001", "--dlc-test", "AAA,BBB"])[1]["dlc_test"], "AAA,BBB")


if __name__ == "__main__":
    unittest.main()
