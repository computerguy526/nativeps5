#!/usr/bin/env python3
"""Tests of scripts/nps5lib/profdrift.py (promotion register vs the composed profile; env.dump diff). Synthetic words only; no title, no GPU."""
import os, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "scripts", "nps5lib"))
import profdrift as P  # noqa: E402

HEAD = "format\tnps5-promotions\t1\n"


def reg(*rows):
    return HEAD + "".join("\t".join(r) + "\n" for r in rows)


def row(word, verdict="KEEP", status="pending", title="PPSA00001", ev="doc-x tag1", date="2026-11-25", owner="o"):
    return (title, word, verdict, ev, date, status, owner)


class RowRuntime(unittest.TestCase):
    def test_a_note_that_names_the_keel_runtime(self):
        self.assertEqual(P.row_runtime({"note": "Keel runtime only (runtime=keel row); x"}), "keel")
        self.assertEqual(P.row_runtime({"note": "runtime=keel"}), "keel")
        self.assertIsNone(P.row_runtime({"note": "renderer=metal; the Kyty runtime"})); self.assertIsNone(P.row_runtime({}))


class Register(unittest.TestCase):
    def test_parse_ok(self):
        rows, bad = P.parse_register(reg(row("A_B=1"), row("NPS5_UECVAR_SET[r.X.Y]=0", status="landed abc1234")))
        self.assertEqual(bad, [])
        self.assertEqual((rows[1]["name"], rows[1]["item"], rows[1]["value"], rows[1]["commit"]), ("NPS5_UECVAR_SET", "r.X.Y", "0", "abc1234"))

    def test_problems(self):
        _, bad = P.parse_register(reg(row("A=1", verdict="WIN"), row("B=1", status="landed"), row("C=1", date="11-25"), row("nonsense"), row("D=1", ev="-")))
        self.assertEqual(len(bad), 5)

    def test_bad_head_and_path(self):
        _, bad = P.parse_register("x\ty\tz\n")
        self.assertTrue(bad)
        _, bad = P.parse_register(reg(row("A=1", ev="see ~/work/x")))
        self.assertTrue(any("path" in b for b in bad))

    def test_unresolved(self):
        rows, bad = P.parse_register(reg(row("?later-words")))
        self.assertEqual(bad, []); self.assertTrue(rows[0]["unresolved"])


class Check(unittest.TestCase):
    def rows(self, *r):
        rows, bad = P.parse_register(reg(*r)); self.assertEqual(bad, []); return rows

    def test_present_value_and_item(self):
        env = {"A": "1", "NPS5_UECVAR_SET": "r.X=0, r.Y.Z=2.5"}
        rows = self.rows(row("A=1"), row("NPS5_UECVAR_SET[r.Y.Z]=2.5"), row("NPS5_UECVAR_SET[r.X]=0"))
        e, w, i = P.check_rows(rows, env)
        self.assertEqual((e, w, len(i)), ([], [], 3))

    def test_missing_pending_warns_release_fails(self):
        rows = self.rows(row("A=1"))
        e, w, _ = P.check_rows(rows, {})
        self.assertEqual((len(e), len(w)), (0, 1))
        e, w, _ = P.check_rows(rows, {}, release=True)
        self.assertEqual((len(e), len(w)), (1, 0))

    def test_row_for_a_named_mac_is_checked_on_that_composition(self):
        # a word gated by a profile condition (ram<=16) is decided for that Mac: the note names it (hw=<class>)
        rows, bad = P.parse_register(HEAD + "\t".join(row("M=0", status="landed abc1234")) + "\thw=m5-16g (16 GB only)\n" +
                                     "\t".join(row("A=1", status="landed abc1234")) + "\n")
        self.assertEqual(bad, []); self.assertEqual([P.row_hw(r) for r in rows], ["m5-16g", None])
        envs = {"m5-16g": {"M": "0", "A": "1"}, None: {"A": "1"}}
        e, w, i = P.check_rows(rows, lambda r: envs[P.row_hw(r)])
        self.assertEqual((e, w, len(i)), ([], [], 2))
        e, _, _ = P.check_rows(rows, lambda r: envs[None])      # checked on a 24 GB Mac's composition it would be a regression
        self.assertEqual(len(e), 1)

    def test_row_of_the_metal_renderer_is_checked_on_its_composition(self):
        rows, bad = P.parse_register(HEAD + "\t".join(row("M=1", status="landed abc1234")) + "\trenderer=metal (a preset word)\n" +
                                     "\t".join(row("A=1", status="landed abc1234")) + "\n" + "\t".join(row("B=1")) + "\tthe renderer=metallic one\n")
        self.assertEqual(bad, []); self.assertEqual([P.row_renderer(r) for r in rows], ["metal", None, None])
        envs = {"metal": {"M": "1"}, None: {"A": "1", "B": "1"}}
        self.assertEqual(P.check_rows(rows, lambda r: envs[P.row_renderer(r)])[:2], ([], []))
        self.assertEqual(len(P.check_rows(rows, lambda r: envs[None])[0]), 1)      # a Metal word is not expected of a Vulkan run

    def test_landed_missing_fails_and_wrong_value(self):
        rows = self.rows(row("A=1", status="landed abc1234"))
        e, _, _ = P.check_rows(rows, {"A": "2"})
        self.assertEqual(len(e), 1); self.assertIn("'2'", e[0])

    def test_item_missing_or_other_value(self):
        rows = self.rows(row("NPS5_UECVAR_SET[r.X]=0", status="landed abc1234"))
        self.assertEqual(len(P.check_rows(rows, {"NPS5_UECVAR_SET": "r.X=1"})[0]), 1)
        self.assertEqual(len(P.check_rows(rows, {"NPS5_UECVAR_SET": "r.Q=0"})[0]), 1)

    def test_rejected_loss_present_fails(self):
        rows = self.rows(row("A=1", verdict="LOSS", status="rejected"))
        self.assertEqual(len(P.check_rows(rows, {"A": "1"})[0]), 1)
        self.assertEqual(P.check_rows(rows, {"A": "0"})[0], [])
        self.assertEqual(P.check_rows(rows, {})[0], [])

    def test_neutral_and_optin_ignored(self):
        rows = self.rows(row("A=1", verdict="NEUTRAL", status="optin"), row("B=1", status="rejected"))
        self.assertEqual(P.check_rows(rows, {}, release=True), ([], [], []))

    def test_unresolved_release(self):
        rows = self.rows(row("?words"))
        self.assertEqual((len(P.check_rows(rows, {})[0]), len(P.check_rows(rows, {})[1])), (0, 1))
        self.assertEqual(len(P.check_rows(rows, {}, release=True)[0]), 1)


class Diff(unittest.TestCase):
    def test_parse_formats(self):
        d = P.parse_dump("# env dump x\nA=1\n  B=two words\n[nps5-config] C=3 (profile)\n[nps5-config] title=T tag=t\nnps5 run X: dry run\nD=\n")
        self.assertEqual(d, {"A": "1", "B": "two words", "C": "3", "D": ""})

    def test_diff_sections_and_ignored(self):
        dump = {"RIG": "1", "SAME": "1", "VAL": "a", "KYTY_FLIGHTREC": "1", "NPS5_WINDOW_X": "1", "NPS5_CACHE_DIR": "/a", "KYTY_DUMP_DIR": "/q", "P": "/one/x"}
        comp = {"SAME": "1", "VAL": "b", "ONLYP": "z", "P": "/two/y"}
        d = P.diff_env(dump, comp)
        self.assertEqual(d["rig_only"], [("RIG", "1")]); self.assertEqual(d["profile_only"], [("ONLYP", "z")]); self.assertEqual(d["value"], [("VAL", "a", "b")])
        for k in ("KYTY_FLIGHTREC", "NPS5_WINDOW_X", "NPS5_CACHE_DIR", "KYTY_DUMP_DIR", "P"):
            self.assertIn(k, d["ignored"])

    def test_extra_ignore(self):
        self.assertEqual(P.diff_env({"FOO": "1"}, {}, [r"FO+"])["rig_only"], [])


class PrivacyGate(unittest.TestCase):
    def test_check_py_accepts_registers_refuses_junk(self):
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        import nps5_check as C
        for t in P.titles_with_register(REPO):
            with open(os.path.join(REPO, "games", t, "promotions.tsv"), "rb") as f:
                self.assertEqual(C.check_promotions_list(f.read()), [])
        self.assertTrue(C.check_promotions_list(b"format\tnps5-promotions\t1\nfree text\n"))
        self.assertTrue(C.check_promotions_list(b"format\tnps5-promotions\t1\nPPSA00001\tA=1\tKEEP\t/Users/x/doc\t2026-11-25\tpending\to\n"))


EMPTY_OK = ("PPSA24096", "PPSA30552")


class Shipped(unittest.TestCase):
    def test_registers_wellformed(self):
        for t in P.titles_with_register(REPO):
            rows, bad = P.read_register(REPO, t)
            self.assertEqual(bad, [], t)
            self.assertTrue(rows or t in EMPTY_OK, t)         # the bring-up titles carry an empty register (header only) so strict mode does not skip them

    def test_compose_real_profile(self):
        for t in P.titles_with_register(REPO):
            env = P.compose(REPO, t)
            self.assertEqual(env["NPS5_TITLE_ID"], t)

    # ASTRO BOT: PPSA21564 (01.007) and its EU package build PPSA21567 (01.019) are one game with two profiles (tests/test_game.py
    # ASTRO_IDS); the memgov words were promoted for that game, so both profiles carry them and no other title does.
    ASTRO_IDS = ("PPSA21564", "PPSA21567")
    # PPSA01325 carried the governor (kyty only) since its profile was added; it got a register only later (prlvl 2026-12-03)
    GOVERNOR_FROM_THE_START = ("PPSA01325",)

    def test_memgov_words_gated_to_kyty_and_never_raise_the_limit(self):
        # memgrow-2026-11-25: the footprint governor and the rscale load hold are profile words for the kyty back end only.
        for gid in memgov_titles(REPO, self.ASTRO_IDS):
            self.assertEqual(memgov_problems(REPO, gid), [], gid)
        for t in P.titles_with_register(REPO):
            if t in self.ASTRO_IDS:
                continue
            if t in self.GOVERNOR_FROM_THE_START:
                rows = [l.split("\t") for l in open(os.path.join(REPO, "games", t, "game.tsv")) if l.startswith("env\tKYTY_FOOTPRINT_GOVERNOR=")]
                self.assertEqual([(r[1], r[2]) for r in rows], [("KYTY_FOOTPRINT_GOVERNOR=1", "gpu=kyty")], t)
                continue
            self.assertNotIn("KYTY_FOOTPRINT_GOVERNOR", P.compose(REPO, t), t)

    def test_memgov_rule_on_a_synthetic_repo(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "games", "PPSA21567"))
            path = os.path.join(d, "games", "PPSA21567", "game.tsv")
            good = "env\tKYTY_FOOTPRINT_GOVERNOR=1\tgpu=kyty\tx\nenv\tKYTY_RSCALE_HOLD_ON_LOAD=1\tgpu=kyty\tx\n"
            with open(path, "w") as f:
                f.write(good)
            self.assertEqual(memgov_titles(d, self.ASTRO_IDS), ["PPSA21567"])
            self.assertEqual(memgov_problems(d, "PPSA21567"), [])
            for bad in (good.replace("gpu=kyty", "", 1), good.split("\n")[0] + "\n", good + "env\tNPS5_SELF_MEM_LIMIT_MB=20000\t\tx\n"):
                with open(path, "w") as f:
                    f.write(bad)
                self.assertTrue(memgov_problems(d, "PPSA21567"), bad)

    def test_cli_exit_codes(self):
        self.assertEqual(P.main([]), 2)
        self.assertEqual(P.main(["check", "--all"]), 0)     # pending rows only warn

    def test_register_title_matches_its_profile_folder(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "games", "PPSA21567"))
            path = os.path.join(d, "games", "PPSA21567", P.REGISTER)
            head = "format\tnps5-promotions\t1\n"
            line = "%s\tA=1\tKEEP\tdoc-2026-12-01\t2026-12-01\tpending\towner\n"
            with open(path, "w") as f:
                f.write(head + line % "PPSA21567")
            self.assertEqual(P.read_register(d, "PPSA21567")[1], [])
            with open(path, "w") as f:
                f.write(head + line % "PPSA21567" + line % "PPSA21564")
            bad = P.read_register(d, "PPSA21567")[1]
            self.assertEqual(len(bad), 1)
            self.assertIn("PPSA21564", bad[0])

    def test_shipped_registers_name_their_own_folder(self):
        for t in P.titles_with_register(REPO):
            rows, _bad = P.read_register(REPO, t)
            self.assertEqual(sorted({r["title"] for r in rows} - {t}), [], t)


def memgov_titles(repo, ids):
    """The ASTRO profiles present in this tree (the EU one exists only once its bring-up line is merged)."""
    return [g for g in ids if os.path.isfile(os.path.join(repo, "games", g, "game.tsv"))]


def memgov_problems(repo, gid):
    with open(os.path.join(repo, "games", gid, "game.tsv")) as f:
        rows = [l.rstrip("\n").split("\t") for l in f if l.startswith("env\t")]
    bad = []
    for word in ("KYTY_FOOTPRINT_GOVERNOR=1", "KYTY_RSCALE_HOLD_ON_LOAD=1"):
        hit = [r for r in rows if r[1] == word]
        if len(hit) != 1:
            bad.append("%s: %d rows" % (word, len(hit)))
        elif len(hit[0]) < 3 or "gpu=kyty" not in hit[0][2]:
            bad.append("%s: not gated to gpu=kyty" % word)
    if [r for r in rows if r[1].startswith("NPS5_SELF_MEM_LIMIT_MB")]:
        bad.append("the profile raises the memory limit")
    return bad


if __name__ == "__main__":
    unittest.main()
