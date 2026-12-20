#!/usr/bin/env python3
"""The .pkg helper nps5-pkgfsd as a pinned component: its components.lock entry is present and well formed, fetch-components.sh
verifies its tag and commit like the others, the helper is found where the build puts it (and in the documented order), and
scripts/build.sh pkgfsd says how to get cargo when it is missing. Synthetic repositories only; no game data."""
import importlib.util, os, re, shutil, stat, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
GIT_ENV = dict(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


def git(*a, cwd=None):
    return subprocess.run(["git"] + list(a), cwd=cwd, check=True, capture_output=True, text=True,
                          env=dict(os.environ, **GIT_ENV)).stdout.strip()


def lock_rows():
    rows = {}
    for line in open(os.path.join(REPO, "components.lock"), encoding="utf-8"):
        if line.strip() and not line.startswith("#"):
            f = [x.strip() for x in line.split("|")]
            rows[f[0]] = f
    return rows


class LockEntry(unittest.TestCase):
    def test_entry_is_pinned_by_annotated_tag_and_commit(self):
        f = lock_rows()["nps5-pkgfsd"]
        self.assertEqual(len(f), 7)
        self.assertEqual(f[1], "GPL-3.0-or-later")
        self.assertEqual(f[4], "${NPS5_FORK_BASE}/nps5-pkgfsd")
        self.assertRegex(f[5], r"^v[0-9]+(\.[0-9]+){1,3}$")
        self.assertRegex(f[6], r"^[0-9a-f]{40}$")

    def test_lock_checker_accepts_the_lock_and_requires_the_helper(self):
        chk = os.path.join(REPO, "scripts", "ci", "check_components_lock.py")
        r = subprocess.run([sys.executable, chk, os.path.join(REPO, "components.lock")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "components.lock")
        with open(p, "w") as o:
            o.writelines(l for l in open(os.path.join(REPO, "components.lock")) if not l.startswith("nps5-pkgfsd"))
        r = subprocess.run([sys.executable, chk, p], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0); self.assertIn("nps5-pkgfsd", r.stderr)

    def test_fetch_default_list_includes_the_helper(self):
        s = open(os.path.join(REPO, "scripts", "fetch-components.sh")).read()
        self.assertIn("ps5recomp kyty anyps5 nps5-pkgfsd", s)
        self.assertIn('nps5-pkgfsd) dir="$NPS5_PKGFSD_DIR"', s)


class FetchHelper(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); t = self.tmp
        os.makedirs(os.path.join(t, "pub", "scripts"))
        for f in ("fetch-components.sh", "nps5-env.sh"):
            shutil.copy(os.path.join(REPO, "scripts", f), os.path.join(t, "pub", "scripts", f))
        src = os.path.join(t, "src"); git("init", "-q", src)
        git("commit", "-q", "--allow-empty", "-m", "A", cwd=src); self.a = git("rev-parse", "HEAD", cwd=src)
        git("commit", "-q", "--allow-empty", "-m", "B", cwd=src); self.b = git("rev-parse", "HEAD", cwd=src)
        git("tag", "-a", "v1.0.0", "-m", "release", self.b, cwd=src)
        os.makedirs(os.path.join(t, "forks")); git("clone", "-q", "--bare", src, os.path.join(t, "forks", "nps5-pkgfsd"))
        self.dir = os.path.join(t, "root", "nps5-pkgfsd")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fetch(self, commit):
        with open(os.path.join(self.tmp, "pub", "components.lock"), "w") as f:
            f.write("nps5-pkgfsd | GPL-3.0-or-later | https://example.invalid/u.git | - | ${NPS5_FORK_BASE}/nps5-pkgfsd | v1.0.0 | %s\n" % commit)
        env = dict(HOME=self.tmp, PATH=os.environ["PATH"], NPS5_ROOT=os.path.join(self.tmp, "root"),
                   NPS5_FORK_BASE=os.path.join(self.tmp, "forks"), **GIT_ENV)
        r = subprocess.run(["bash", os.path.join(self.tmp, "pub", "scripts", "fetch-components.sh"), "nps5-pkgfsd"],
                           capture_output=True, text=True, env=env)
        return r.returncode, r.stdout + r.stderr

    def test_fetch_clones_to_the_default_folder_at_the_locked_commit(self):
        rc, out = self.fetch(self.b)
        self.assertEqual(rc, 0, out); self.assertIn("verified", out)
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.dir), self.b)

    def test_fetch_refuses_a_tag_that_is_not_the_locked_commit(self):
        rc, out = self.fetch(self.a)
        self.assertNotEqual(rc, 0, out); self.assertIn("refusing", out)
        self.assertFalse(os.path.exists(self.dir))


class Discovery(unittest.TestCase):
    def test_helper_search_order(self):
        spec = importlib.util.spec_from_file_location("pkgsource_t", os.path.join(REPO, "scripts", "nps5lib", "pkgsource.py"))
        ps = importlib.util.module_from_spec(spec); spec.loader.exec_module(ps)
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        root = os.path.join(d, "root")

        def put(*parts):
            p = os.path.join(root, *parts, "nps5-pkgfsd"); os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w").write("#!/bin/sh\n"); os.chmod(p, 0o755); return p
        env = dict(NPS5_ROOT=root, NPS5_RECOMP_DIR=os.path.join(root, "ps5recomp"), PATH=os.path.join(d, "empty"))
        self.assertIsNone(ps.find_helper(env))
        recomp = put("ps5recomp", "bin"); self.assertEqual(ps.find_helper(env), recomp)
        rbin = put("bin"); self.assertEqual(ps.find_helper(env), rbin)
        bare = put("nps5-pkgfsd"); self.assertEqual(ps.find_helper(env), bare)
        built = put("nps5-pkgfsd", "target", "release")      # where scripts/build.sh pkgfsd puts it
        self.assertEqual(ps.find_helper(env), built)
        self.assertEqual(ps.find_helper(dict(env, NPS5_PKGFSD="/given")), "/given")


class BuildStep(unittest.TestCase):
    def test_missing_cargo_says_how_to_install_it(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        env = dict(HOME=d, PATH="/usr/bin:/bin", NPS5_ROOT=os.path.join(d, "root"), NPS5_SELF_MEM_LIMIT_MB="8192")
        r = subprocess.run(["bash", os.path.join(REPO, "scripts", "build.sh"), "pkgfsd"], capture_output=True, text=True, env=env)
        if shutil.which("cargo", path="/usr/bin:/bin"):
            self.skipTest("cargo is in /usr/bin here")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("cargo", r.stderr); self.assertIn("brew install rust", r.stderr); self.assertIn("rustup.rs", r.stderr)
        self.assertIn("folder dump needs nothing", r.stderr)

    def test_all_does_not_fail_on_the_helper(self):
        s = open(os.path.join(REPO, "scripts", "build.sh")).read()
        self.assertRegex(s, r"\( pkgfsd \) \|\| echo")


if __name__ == "__main__":
    unittest.main()
