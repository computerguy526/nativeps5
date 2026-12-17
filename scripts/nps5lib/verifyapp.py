"""nps5 verify-app: is a translated title (.app of `nps5 build`) correct for the game it is pointed at? Python 3, stdlib only.

  nps5 verify-app <app> [--game <location>] [--recomp DIR] [--json] [--full] [--make] [--save DIR]...
  nps5 verify-app <app> --seal [--game <location>] [--no-sign]      write the app seal (scripts/nps5lib/appseal.py), re-sign

<app>: the install folder holding the .app (and t1/ of a box build), the .app, its Contents or Contents/MacOS/nps5-title.
<location>: any dump form `nps5 gamesrc` takes (folder, .pkg, directory holding either); default the app's launch.env
PS4_APP_DIR (the game the app reads when started without one).

Checks (each PASS / FAIL / WARN / SKIP, with the reason):
  identity   the eboot the app was translated from (embedded nps5_input_sha256 = tier-1 manifest elf_sha256 = seal = box record)
             vs the game's eboot: same file, or another form of the same build (canonical build ID), else FAIL with what has
             to be rebuilt / ported (two builds of one version both having game.tsv rows is NOT enough: the Rayman 12-13 case)
  integrity  the app's files against its seal (sizes + hashes, cached by size/mtime/inode); no seal: codesign --verify --strict.
             The game files the seal recorded (param, modules in full, the largest data files sampled); --full: every game
             file's size + hash against the record made at the first full check of that build (baseline)
  patches    every translator patch site (profiles/patches) and function replacement (profiles/funcrepl) the app was built
             with: function SHA-256 + site bytes in THIS eboot and in the app's guest image; patch keys in nps5-title
  coverage   the app's guest image vs this eboot: every non-writable segment byte-equal (else the translated functions whose
             guest bytes differ are listed); every translated function address (tier-1 aot_funcs.bin) inside code of this
             eboot or of a module; every translated module vs the game's sce_module file
  rows       gamesrc's version check: game.tsv build/package/cache rows, patches.py BUILDS, translator profiles, saves
  tier1      the tier-1 fallback's eboot exists (not a dead link) and is the built-for file; translator present and the
             manifest's binary
Exit: 0 every check passed (warnings allowed); 1 a patch/coverage/rows/tier-1 check failed; 2 usage or unreadable app;
3 the game is another build than the app was made for; 4 integrity (app or game files corrupt / partial); 5 the game is
not found or unusable. A report is printed; --json prints the record instead. Nothing of the game is written anywhere."""
import argparse, bisect, hashlib, importlib.util, json, mmap, os, re, struct, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
FORMAT = "nps5verifyapp/1"
GUEST_MAGIC = b"NPS5IMG\x01"
PF_X, PF_W = 1, 2
EXIT_ORDER = (2, 5, 4, 3, 1)          # the first that applies is the exit code
CHECK_EXIT = {"identity": 3, "integrity": 4, "game": 5, "patches": 1, "coverage": 1, "rows": 1, "tier1": 1}


def _load(name):
    spec = importlib.util.spec_from_file_location("nps5va_" + name, os.path.join(HERE, name + ".py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


_mods = {}


def mod(name):
    if name not in _mods:
        _mods[name] = _load(name)
    return _mods[name]


class Unusable(Exception):
    pass


# ------------------------------------------------------------------ the app
def read_env_file(path):
    """launch.env: first KEY=VALUE wins (the launcher's setenv(..., 0))."""
    out = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\r\n")
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out.setdefault(k, v)
    except OSError:
        pass
    return out


def locate(path):
    """-> dict of the app's pieces. Raises Unusable."""
    p = os.path.abspath(path.rstrip("/"))
    if os.path.isfile(p) and os.path.basename(p) == "nps5-title":
        contents = os.path.dirname(os.path.dirname(p))
    elif os.path.isdir(os.path.join(p, "MacOS")) and os.path.basename(p) == "Contents":
        contents = p
    elif p.endswith(".app") and os.path.isdir(os.path.join(p, "Contents")):
        contents = os.path.join(p, "Contents")
    elif os.path.isdir(p):
        apps = sorted(x for x in os.listdir(p) if x.endswith(".app") and os.path.isdir(os.path.join(p, x, "Contents")))
        if not apps:
            raise Unusable("%s holds no .app" % p)
        contents = os.path.join(p, apps[0], "Contents")
    else:
        raise Unusable("%s is not an app (want the install folder, the .app, Contents or nps5-title)" % p)
    app = os.path.dirname(contents)
    install = os.path.dirname(app)
    a = dict(input=path, app=app, contents=contents, install=install,
             title_bin=os.path.join(contents, "MacOS", "nps5-title"),
             launch_env=read_env_file(os.path.join(contents, "Resources", "launch.env")),
             guest_image=os.path.join(contents, "Resources", "guest_image.bin"))
    if not os.path.isfile(a["title_bin"]):
        raise Unusable("%s has no Contents/MacOS/nps5-title" % app)
    try:
        with open(os.path.join(contents, "Resources", "profile.json")) as f:
            a["profile"] = json.load(f)
    except (OSError, ValueError):
        a["profile"] = {}
    try:
        with open(os.path.join(install, "b1build.json")) as f:
            txt = f.read()
        a["box_record"] = dict(re.findall(r'"([a-z_0-9]+)":\s*"([^"]*)"', txt))
    except OSError:
        a["box_record"] = {}
    pm = mod("patch")
    a.update(built_sha=None, input_path=None, manifest_embedded=None, patch_marks=None, macho_error=None)
    try:
        mo = pm.MachO(a["title_bin"])
    except pm.PatchError as e:
        mo, a["macho_error"] = None, str(e)       # a truncated / corrupted binary: the seal check says which file
    if mo is not None:
        try:
            a["built_sha"] = mo.build_id()
            a["input_path"] = mo.cstring("_nps5_input_path")
            a["manifest_embedded"] = mo.cstring("_nps5_tier1_manifest")
            a["patch_marks"] = mo
        except pm.PatchError as e:
            mo.close()
            a["macho_error"] = str(e)
    a["manifest_path"] = None
    for c in (a["manifest_embedded"], os.path.join(install, "t1", "build", "lifter_manifest.json")):
        if c and os.path.isfile(c):
            a["manifest_path"] = c
            break
    a["manifest"] = {}
    if a["manifest_path"]:
        try:
            with open(a["manifest_path"]) as f:
                a["manifest"] = json.load(f)
        except (OSError, ValueError):
            pass
    t = a["profile"].get("title") or {}
    a["title"] = a["launch_env"].get("NPS5_TITLE_ID") or t.get("id")
    a["version"] = t.get("version")
    return a


def close(a):
    mo = a.get("patch_marks")
    if mo is not None:
        mo.close()
        a["patch_marks"] = None


class GuestImage:
    """guest_image.bin (ps5recomp emitter EncodeGuestImage): regions of guest bytes + segment protections."""

    def __init__(self, path):
        self.f = open(path, "rb")
        self.m = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ)
        if self.m[:8] != GUEST_MAGIC:
            raise ValueError("%s is not a guest image" % path)
        nr, ns = struct.unpack_from("<II", self.m, 8)
        if 16 + 24 * (nr + ns) > len(self.m):
            raise ValueError("%s: truncated header" % path)
        p = 16
        self.regions = []
        for _ in range(nr):
            ga, sz, off = struct.unpack_from("<QQQ", self.m, p); p += 24
            if off + sz > len(self.m):
                raise ValueError("%s: region 0x%x beyond the end (truncated file?)" % (path, ga))
            self.regions.append((ga, sz, off))
        self.segs = []
        for _ in range(ns):
            ga, msz, fl = struct.unpack_from("<QQI", self.m, p); p += 24
            self.segs.append((ga, msz, fl))
        self.starts = [r[0] for r in self.regions]

    def read(self, ga, n):
        i = bisect.bisect_right(self.starts, ga) - 1
        if i < 0:
            return None
        rg, sz, off = self.regions[i]
        if ga + n > rg + sz:
            return None
        return self.m[off + ga - rg: off + ga - rg + n]

    def close(self):
        self.m.close(); self.f.close()


class Eboot:
    """Link-address access to an eboot (SELF / fSELF / ELF) through buildid's segment table."""

    def __init__(self, path, reader=None, closer=None):
        bid = mod("buildid")
        self.r = reader or bid.FileReader(path)
        self.closer = closer
        form = bid.form_of(self.r.read(0, 4))
        if form is None:
            self.r.close()
            raise ValueError("%s is no SELF or ELF" % path)
        (self.e_type, _m, _e, ph), segs = (bid._segments_self if form == "self" else bid._segments_elf)(self.r)
        self.segs = [(ph[i][3], ln, off, ph[i][1]) for i, off, ln in segs]       # (vaddr, filesz, file off, flags)
        self.segs.sort()

    def read(self, va, n):
        for v, ln, off, _fl in self.segs:
            if v <= va and va + n <= v + ln:
                try:
                    return self.r.read(off + va - v, n)
                except (OSError, ValueError, mod("buildid").Unreadable):
                    return None                       # a file cut short: its bytes are not there
        return None

    def close(self):
        self.r.close()
        if self.closer:
            self.closer()


def open_eboot(rec, environ):
    """The game's effective eboot as an Eboot: the plain file, else read through the package helper (game folder not made)."""
    eb = rec["identity"].get("eboot") or ""
    if os.path.isfile(eb):
        return Eboot(eb)
    if rec.get("pkg") and eb.endswith(":eboot.bin"):
        gs, ps = mod("gamesrc"), mod("pkgsource")
        c = gs.open_client(gs.helper_for(environ), eb[:-len(":eboot.bin")])
        try:
            return Eboot(eb, ps.PkgReader(c, "eboot.bin"), lambda: gs.close_client(c))
        except Exception:
            gs.close_client(c)
            raise
    return None


# ------------------------------------------------------------------ report
class Report:
    def __init__(self):
        self.checks = []

    def add(self, cid, state, text, items=None):
        self.checks.append(dict(id=cid, state=state, text=text, items=items or []))

    def exit_code(self):
        fails = {CHECK_EXIT.get(c["id"], 1) for c in self.checks if c["state"] == "FAIL"}
        return next((c for c in EXIT_ORDER if c in fails), 0)


# ------------------------------------------------------------------ checks
def built_for(a, rep):
    """The built-for eboot sha256 every record of the app agrees on (or None, with a FAIL when they disagree)."""
    seal = a.get("seal")
    t1 = (a["manifest"].get("tier1") or {})
    # the seal's eboot is the game FILE the app was built from: the translated file itself, or the SELF whose unwrapped ELF was
    # translated, so it is not one of the records that must agree (check_identity accepts it as the game file)
    srcs = [("nps5-title nps5_input_sha256", a.get("built_sha")), ("tier-1 manifest elf_sha256", t1.get("elf_sha256")),
            ("box record input_sha256", a["box_record"].get("input_sha256"))]
    have = [(n, s) for n, s in srcs if s]
    if a.get("macho_error"):
        rep.add("identity", "FAIL", "nps5-title is not a readable binary (%s): truncated or corrupted copy?" % a["macho_error"])
        return None
    if not have:
        rep.add("identity", "FAIL", "the app records no built-for eboot (no nps5_input_sha256, manifest or seal)")
        return None
    if len({s for _n, s in have}) > 1:
        rep.add("identity", "FAIL", "the app's own records disagree on the eboot it was built from (mixed copy?): %s"
                % "; ".join("%s %s" % (n, s[:16]) for n, s in have))
        return None
    return have[0][1]


def resolve_game(a, location, environ, recomp, make, saves, rep):
    gs = mod("gamesrc")
    try:
        rec = gs.resolve(a["title"], location, environ, make=make, recomp=recomp, saves=saves, allow_mismatch=True)
    except gs.Stop as e:
        rep.add("game", "FAIL", "the game at %s cannot be used: %s" % (location, e))
        return None
    return rec


def check_identity(a, built, rec, environ, cache, rep, built_from=None):
    ident = rec["identity"]
    gsha, gcanon = ident.get("sha256"), ident.get("canon")
    rows = []
    try:
        g = gs_game_profile(a["title"], environ)
        rows = g.build_rows() if g else []
    except Exception:
        rows = []
    bid = mod("buildid")
    brow, _h = bid.match_rows(rows, sha=built)
    grow = rec.get("build_row")
    seal_eb = (a.get("seal") or {}).get("eboot")
    if built in (gsha, ident.get("unwrap_sha256")) or (seal_eb and gsha == seal_eb[0]):
        rep.add("identity", "PASS", "the game's eboot is the file the app was translated from (%s%s)" % (built[:16], ", row %s" % grow if grow else ""))
        return "file"
    bcanon = (a.get("seal") or {}).get("canon") or next((c for _v, eb, c in rows if eb and c and built.startswith(eb)), None)
    if not bcanon:                                      # the built-for file itself, when it is still where it was (or given)
        for cand in (built_from, a.get("input_path"), (a["manifest"].get("tier1") or {}).get("elf")):
            if cand and os.path.isfile(cand):
                try:
                    i = bid.identify_file(cand)
                except (OSError, ValueError):
                    continue
                if built in (i.get("sha256"), i.get("unwrap_sha256")) and i.get("canon"):
                    bcanon = i["canon"]; break
    if bcanon and gcanon and gcanon.startswith(bcanon[:16]):
        rep.add("identity", "PASS", "the game holds another form of the app's build (canonical %s; file %s vs built-for %s)"
                % (bcanon[:16], (gsha or "?")[:16], built[:16]))
        if cache is not None and gsha:
            cache.accept(built, gsha, "canonical %s (nps5 verify-app)" % bcanon[:16])
        return "canon"
    rep.add("identity", "FAIL", "another build of the game: the app was translated from eboot %s (%s) but %s holds eboot %s "
            "(canonical %s, %s). Rebuild the app from this dump (nps5 build <the dump>) or point it at the dump it was built from; "
            "port the game-specific artefacts listed below first (procedures 'Porting to a new game version')"
            % (built[:16], "row %s" % brow if brow else "no build row", rec["location"], (gsha or "?")[:16], (gcanon or "?")[:16],
               "row %s" % grow if grow else "no build row"))
    return None


def gs_game_profile(title, environ):
    gs = mod("gamesrc")
    pdir = gs.profile_dir(title, environ)
    if not pdir:
        return None
    return gs.game_mod().Profile(pdir)


def check_integrity(a, rec, cache, full, environ, rep, codesign=True, run=subprocess.run):
    s = mod("appseal")
    seal = a.get("seal")
    if a.get("seal_error"):
        rep.add("integrity", "FAIL", "the app's seal is unreadable: %s" % a["seal_error"])
    elif seal:
        res = s.check_app(seal, a["contents"], cache)
        bad = [t for st, t in res if st == "FAIL"]
        rep.add("integrity", "FAIL" if bad else "PASS", "; ".join(bad[:6]) if bad else res[-1][1], bad)
        if rec and rec.get("app0_ready"):
            gres = s.check_game(seal, rec["app0"], cache)
            gbad = [t for st, t in gres if st == "FAIL"]
            notes = [t for st, t in gres if st == "NOTE"]
            if gbad:
                rep.add("integrity", "FAIL", "; ".join(gbad[:6]), gbad)
            else:
                rep.add("integrity", "PASS", "; ".join([gres[-1][1]] + notes))
    else:
        if codesign:
            r = run(["codesign", "--verify", "--strict", a["app"]], capture_output=True, text=True)
            if r.returncode:
                rep.add("integrity", "FAIL", "no seal, and codesign --verify --strict fails: %s" % (r.stderr or r.stdout).strip()[:300])
            else:
                rep.add("integrity", "WARN", "no seal (app built before 12-13): codesign --verify --strict passes (every bundle "
                        "file as signed); game files not checked. `nps5 verify-app --seal` records one")
        else:
            rep.add("integrity", "SKIP", "no seal and codesign not run")
    if full and rec and rec.get("app0_ready"):
        check_game_tree(rec, cache, environ, rep)


def check_game_tree(rec, cache, environ, rep):
    """--full: every file of the game folder (size + full hash) against the record of the first full check of this build."""
    gs = mod("gamesrc")
    app0 = rec["app0"]
    files = []
    for rel in sorted(r for r, _s in gs._walk_entries(app0)) if hasattr(gs, "_walk_entries") else []:
        p = os.path.join(app0, rel)
        if os.path.isfile(p):
            try:
                files.append((rel, os.path.getsize(p), cache.digest(p, "full")))
            except OSError as e:
                rep.add("integrity", "FAIL", "game file %s cannot be read: %s" % (rel, e)); return
    key = (rec["identity"].get("canon") or rec["identity"].get("sha256") or "unknown")[:16]
    base = os.path.join(os.path.dirname(mod("appseal").default_cache_path(environ)), "game-files")
    rp = os.path.join(base, "%s-%s.json" % (rec["title_id"], key))
    cur = {r: [sz, h] for r, sz, h in files}
    if not os.path.isfile(rp):
        os.makedirs(base, exist_ok=True)
        with open(rp, "w") as f:
            json.dump(cur, f, indent=0, sort_keys=True)
        rep.add("integrity", "WARN", "full: %d game files hashed; first full check of build %s, recorded as the baseline (%s)" % (len(files), key, rp))
        return
    with open(rp) as f:
        old = json.load(f)
    diff = sorted(set(old) ^ set(cur)) + sorted(r for r in set(old) & set(cur) if old[r] != cur[r])
    if diff:
        rep.add("integrity", "FAIL", "full: %d game file(s) differ from the baseline of build %s: %s" % (len(diff), key, ", ".join(diff[:6])), diff)
    else:
        rep.add("integrity", "PASS", "full: all %d game files equal the baseline of build %s" % (len(files), key))


def find_recomp(a, recomp, environ):
    cands = [recomp, environ.get("NPS5_RECOMP_DIR"), os.path.join(os.path.dirname(REPO), "ps5recomp")]
    t1 = a["manifest"].get("tier1") or {}
    for f in [t1.get("patches")] + list(t1.get("hle_replace") or []):
        if f:
            cands.append(os.path.dirname(os.path.dirname(os.path.dirname(f))))
    return next((c for c in cands if c and os.path.isdir(os.path.join(c, "profiles"))), None)


def translate_refs(a):
    args = ((a["profile"].get("profile") or {}).get("translate") or {}).get("args") or []
    pats, repl = [], []
    for i, x in enumerate(args[:-1]):
        if x == "-patches":
            pats += [y for y in args[i + 1].split(",") if y]
        elif x == "-hle-replace":
            repl += [y for y in args[i + 1].split(",") if y]
    return pats, repl


def _h(b):
    return hashlib.sha256(b).hexdigest() if b is not None else None


def bias_of(a, eb, gi):
    for fr in a["manifest"].get("func_replace") or []:
        if isinstance(fr, dict) and isinstance(fr.get("bias"), int):
            return fr["bias"]
    lo = min(v for v, _l, _o, _f in eb.segs)
    return min(gi.starts) - lo


def check_patches(a, eb, gi, bias, recomp, rep):
    pats, repl = translate_refs(a)
    if not pats and not repl:
        rep.add("patches", "PASS", "the app was built without translator patches or function replacements")
        return
    if not recomp:
        rep.add("patches", "SKIP", "translator patch files %s not found (give --recomp <ps5recomp>)" % ", ".join(pats + repl))
        return
    mo = a.get("patch_marks")
    for rel in pats:
        p = os.path.join(recomp, rel)
        try:
            with open(p) as f:
                pd = json.load(f)
        except (OSError, ValueError) as e:
            rep.add("patches", "SKIP", "%s unreadable: %s" % (rel, e)); continue
        best = None
        for b in pd.get("builds", []):
            sites = [s for pt in b.get("patches", []) for s in pt.get("sites", [])]
            okg = sum(1 for s in sites if _h(gi.read(int(s["func"], 16) + bias, int(s["func_size"]))) == s.get("func_sha256"))
            if best is None or okg > best[0]:
                best = (okg, b, sites)
        if not best or not best[2]:
            rep.add("patches", "WARN", "%s: no build with sites" % rel); continue
        _okg, b, sites = best
        bad, unsigned, keys_missing = [], [], []
        for pt in b.get("patches", []):
            if mo is not None and not mo.has_bytes(b"\0" + pt["key"].encode() + b"\0"):
                keys_missing.append(pt["key"])
            for s in pt.get("sites", []):
                if not s.get("func_sha256"):
                    unsigned.append("%s@%s" % (pt["key"], s["addr"])); continue
                fa, fz, sa, sb = int(s["func"], 16), int(s["func_size"]), int(s["addr"], 16), bytes.fromhex(s["bytes"])
                for where, rd, off in (("this eboot", eb.read, 0), ("the app's guest image", gi.read, bias)):
                    if _h(rd(fa + off, fz)) != s["func_sha256"]:
                        bad.append("%s site %s: function %s differs in %s" % (pt["key"], s["addr"], s["func"], where))
                    elif rd(sa + off, len(sb)) != sb:
                        bad.append("%s site %s: instruction bytes differ in %s" % (pt["key"], s["addr"], where))
        txt = "%s build %s: %d patch(es), %d site(s)" % (rel, b.get("version"), len(b.get("patches", [])), len(sites))
        if bad:
            rep.add("patches", "FAIL", "%s; %d signature mismatch(es): %s" % (txt, len(bad), "; ".join(bad[:5])), bad)
        else:
            rep.add("patches", "PASS", "%s: every function SHA-256 and site byte matches in this eboot and the app" % txt)
        if keys_missing:      # the app was built with an older profile (a patch added since) or the key is not there at all
            rep.add("patches", "WARN", "%s: patch keys not in the app's patch table (nps5-title): %s - built with an older profile? "
                    "Those settings do nothing in this app; rebuild it for them" % (rel, ", ".join(keys_missing)), keys_missing)
        if unsigned:
            rep.add("patches", "WARN", "%s: sites without a function signature: %s" % (rel, ", ".join(unsigned)))
    for rel in repl:
        p = os.path.join(recomp, rel)
        try:
            with open(p) as f:
                fr = json.load(f)
        except (OSError, ValueError) as e:
            rep.add("patches", "SKIP", "%s unreadable: %s" % (rel, e)); continue
        bad, unsigned = [], []
        vt = {int(c["func"], 16) for c in fr.get("vtable_checks", [])}
        for fn in fr.get("funcs", []):
            fa, fz = int(fn["addr"], 16), int(fn["size"])
            if not fn.get("sha256"):
                if fa not in vt:
                    unsigned.append(fn["addr"])
                continue
            for where, rd, off in (("this eboot", eb.read, 0), ("the app's guest image", gi.read, bias)):
                if _h(rd(fa + off, fz)) != fn["sha256"]:
                    bad.append("function %s (%d bytes) differs in %s" % (fn["addr"], fz, where))
        for c in fr.get("vtable_checks", []):
            w = gi.read(int(c["vtable"], 16) + bias + 8 * int(c["slot"]), 8)
            if w is None or struct.unpack("<Q", w)[0] != int(c["func"], 16) + bias:
                bad.append("vtable %s slot %d does not hold %s in the app's guest image" % (c["vtable"], int(c["slot"]), c["func"]))
        txt = "%s: %d function(s), %d vtable check(s)" % (rel, len(fr.get("funcs", [])), len(fr.get("vtable_checks", [])))
        if bad:
            rep.add("patches", "FAIL", "%s; %s" % (txt, "; ".join(bad[:5])), bad)
        else:
            rep.add("patches", "PASS", "%s match in this eboot and the app" % txt)
        if unsigned:
            rep.add("patches", "WARN", "%s: functions without sha256 or vtable check: %s" % (rel, ", ".join(unsigned)))


def _diff_ranges(x, y, base, cap=4096):
    """[(start, end)] of differing bytes between equal-length buffers, base-relative; page compare first."""
    out, n = [], len(x)
    for k in range(0, n, 4096):
        if x[k:k + 4096] == y[k:k + 4096]:
            continue
        i, e = k, min(k + 4096, n)
        while i < e:
            if x[i] != y[i]:
                j = i
                while j < e and x[j] != y[j]:
                    j += 1
                if out and out[-1][1] >= base + i - 16:
                    out[-1] = (out[-1][0], base + j)
                else:
                    out.append((base + i, base + j))
                if len(out) >= cap:
                    return out
                i = j
            else:
                i += 1
    return out


def aot_funcs(a):
    t1 = a["manifest"].get("tier1") or {}
    cands = []
    if t1.get("out_dir") and t1.get("aot_funcs"):
        cands.append(os.path.join(t1["out_dir"], t1["aot_funcs"]))
    if a["manifest_path"]:
        cands.append(os.path.join(os.path.dirname(a["manifest_path"]), "aot_funcs.bin"))
    for c in cands:
        if os.path.isfile(c):
            with open(c, "rb") as f:
                b = f.read()
            return c, sorted(struct.unpack("<%dQ" % (len(b) // 8), b[:len(b) // 8 * 8]))
    return None, []


def module_segments(app0):
    """{name: [(filesz, bytes-reader)]} of the executable segments of the game's sce_module files."""
    out = {}
    d = os.path.join(app0, "sce_module")
    if not os.path.isdir(d):
        return out
    for fn in sorted(os.listdir(d)):
        p = os.path.join(d, fn)
        if not os.path.isfile(p):
            continue
        try:
            e = Eboot(p)
        except (ValueError, OSError, Exception):
            continue
        out[fn] = e
    return out


def check_coverage(a, eb, gi, bias, rec, rep):
    diffs, total, nonw = [], 0, 0
    lo = min(v for v, _l, _o, _f in eb.segs) + bias
    hi = max(v + l for v, l, _o, _f in eb.segs) + bias
    for v, ln, _off, fl in eb.segs:
        if fl & PF_W:
            continue                                       # data: relocated in the image, compared through patches only
        nonw += 1
        x, y = eb.read(v, ln), gi.read(v + bias, ln)
        if y is None:
            rep.add("coverage", "FAIL", "the app's guest image has no bytes for eboot segment 0x%x (+%d): another layout" % (v, ln))
            return
        total += ln
        if x != y:
            diffs += _diff_ranges(x, y, v + bias)
    path, funcs = aot_funcs(a)
    if diffs:
        hit = set()
        for s, e in diffs:
            i = bisect.bisect_right(funcs, s) - 1
            while i < len(funcs) and (i < 0 or funcs[i] < e):
                if i >= 0:
                    hit.add(funcs[i])
                i += 1
        nb = sum(e - s for s, e in diffs)
        rep.add("coverage", "FAIL", "%d byte(s) in %d range(s) of this eboot's code/read-only segments differ from what the app "
                "translated; %d translated function(s) run code this eboot does not have (link addresses: %s)"
                % (nb, len(diffs), len(hit), ", ".join("0x%x" % (f - bias) for f in sorted(hit)[:8]) or "-"),
                ["0x%x" % (f - bias) for f in sorted(hit)])
    else:
        rep.add("coverage", "PASS", "all %d non-writable eboot segment(s) (%d bytes) are byte-equal to the app's guest image" % (nonw, total))
    # translated function addresses inside code
    exe = [(v + bias, v + bias + ln) for v, ln, _o, fl in eb.segs if fl & PF_X]
    exe += [(g, g + m) for g, m, fl in gi.segs if fl & PF_X and not (lo <= g < hi)]
    exe.sort()
    starts = [s for s, _e in exe]
    if funcs:
        out = []
        for f in funcs:
            i = bisect.bisect_right(starts, f) - 1
            if i < 0 or f >= exe[i][1]:
                out.append(f)
        if out:
            rep.add("coverage", "FAIL", "%d of %d translated function address(es) (%s) are outside code of this eboot and its modules: %s"
                    % (len(out), len(funcs), path, ", ".join("0x%x" % x for x in out[:8])), ["0x%x" % x for x in out])
        else:
            rep.add("coverage", "PASS", "all %d translated function addresses (%s) are inside code" % (len(funcs), os.path.basename(path)))
    else:
        rep.add("coverage", "WARN", "no tier-1 aot_funcs.bin beside the manifest: translated addresses not listed")
    # modules
    if not (rec and rec.get("app0_ready")):
        return
    mods = module_segments(rec["app0"])
    try:
        mex = [(g, m) for g, m, fl in gi.segs if fl & PF_X and not (lo <= g < hi)]
        ok, bad, unk = [], [], []
        for g, m in mex:
            gb = gi.read(g, m)
            same = [n for n, e in mods.items() for v, ln, _o, fl in e.segs if fl & PF_X and ln == m]
            if not same:
                unk.append("0x%x(+%d)" % (g, m)); continue
            match = [n for n in same if any(e_seg_eq(mods[n], ln_, gb) for ln_ in [m])]
            (ok if match else bad).append(match[0] if match else "%s at 0x%x" % ("/".join(same), g))
        if bad:
            rep.add("coverage", "FAIL", "translated module code differs from the game's sce_module: %s" % ", ".join(bad), bad)
        elif mex:
            rep.add("coverage", "PASS" if not unk else "WARN", "%d translated module(s) equal the game's sce_module files (%s)%s"
                    % (len(ok), ", ".join(ok), "; not found in sce_module: %s" % ", ".join(unk) if unk else ""))
    finally:
        for e in mods.values():
            e.close()


def e_seg_eq(e, ln, gb):
    for v, l2, _o, fl in e.segs:
        if fl & PF_X and l2 == ln and e.read(v, ln) == gb:
            return True
    return False


def check_rows(rec, rep):
    if not rec.get("build_row"):
        rep.add("rows", "FAIL", "the game's eboot %s has no build row in games/%s/game.tsv" % ((rec["identity"].get("sha256") or "?")[:16], rec["title_id"]))
    mm = rec.get("mismatches") or []
    if mm:
        rep.add("rows", "FAIL", "%d artefact(s) were made for another build: %s" % (len(mm), "; ".join("%s (made for %s)" % (m["kind"], m["made_for"]) for m in mm)),
                ["%s: %s" % (m["kind"], m["port"]) for m in mm])
    elif rec.get("build_row"):
        rep.add("rows", "PASS", "build row %s; game.tsv / list / patches.py / translator profiles / saves agree with the game's build" % rec["build_row"])


def check_tier1(a, built, cache, rep):
    t1 = a["manifest"].get("tier1") or {}
    if not t1:
        rep.add("tier1", "WARN", "no tier-1 manifest (embedded path %s, nothing in t1/): a jump to untranslated code is fatal"
                % (a.get("manifest_embedded") or "none"))
        return
    elf = t1.get("elf")
    if not elf:
        rep.add("tier1", "FAIL", "the tier-1 manifest names no eboot"); return
    if os.path.islink(elf) and not os.path.exists(elf):
        rep.add("tier1", "FAIL", "the tier-1 fallback reads %s, a dead link (to %s): a tier-1 miss would crash" % (elf, os.readlink(elf))); return
    if not os.path.isfile(elf):
        rep.add("tier1", "FAIL", "the tier-1 fallback reads %s, which does not exist: a tier-1 miss would crash" % elf); return
    try:
        have = cache.digest(elf, "full")
    except OSError as e:
        rep.add("tier1", "FAIL", "the tier-1 eboot %s cannot be read: %s" % (elf, e)); return
    if have != t1.get("elf_sha256") or (built and have != built):
        rep.add("tier1", "FAIL", "the tier-1 eboot %s is %s, the app was built from %s: tier-1 would translate other code" % (elf, have[:16], (t1.get("elf_sha256") or "?")[:16]))
        return
    tr = t1.get("translator")
    trs = None
    if tr and os.path.isfile(tr):
        try:
            trs = cache.digest(tr, "full")
        except OSError:
            trs = None
    if not tr or not os.path.isfile(tr):
        rep.add("tier1", "FAIL", "the tier-1 translator %s is missing" % tr); return
    if t1.get("translator_sha256") and trs != t1["translator_sha256"]:
        rep.add("tier1", "FAIL", "the tier-1 translator %s is %s, the manifest wants %s" % (tr, (trs or "?")[:16], t1["translator_sha256"][:16])); return
    rep.add("tier1", "PASS", "tier-1 fallback: eboot %s (= built-for) and translator present (%s)" % (elf, a["manifest_path"]))


# ------------------------------------------------------------------ driver
def verify(app_path, location=None, environ=None, recomp=None, full=False, make=False, saves=(), cache=None, codesign=True, built_from=None):
    environ = dict(os.environ if environ is None else environ)
    rep = Report()
    s = mod("appseal")
    a = locate(app_path)
    out = dict(format=FORMAT, app=a["app"], title=a["title"], built_for=None, game=None, checks=rep.checks)
    try:
        try:
            a["seal"] = s.read_seal(a["contents"])
        except s.SealError as e:
            a["seal"], a["seal_error"] = None, str(e)
        cache = cache or s.Cache(s.default_cache_path(environ), full=full)
        built = built_for(a, rep)
        out["built_for"] = built
        if not a["title"]:
            rep.add("identity", "FAIL", "the app names no title (launch.env NPS5_TITLE_ID / profile.json)")
        location = location or a["launch_env"].get("NPS5_APP0_DIR") or a["launch_env"].get("PS4_APP_DIR")
        rec = None
        if not location:
            rep.add("game", "FAIL", "no game location (give --game; the app's launch.env names none)")
        elif a["title"]:
            recomp = find_recomp(a, recomp, environ)
            rec = resolve_game(a, location, environ, recomp, make, saves, rep)
        if rec:
            out["game"] = dict(location=location, app0=rec["app0"], kind=rec["app0_kind"], version=rec["identity"].get("content_version"),
                               eboot_sha256=rec["identity"].get("sha256"), canon=rec["identity"].get("canon"), build_row=rec.get("build_row"))
            if built:
                check_identity(a, built, rec, environ, cache, rep, built_from)
        check_integrity(a, rec, cache, full, environ, rep, codesign=codesign)
        if rec:
            check_rows(rec, rep)
            eb = gi = None
            try:
                eb = open_eboot(rec, environ)
                gi = GuestImage(a["guest_image"]) if os.path.isfile(a["guest_image"]) else None
            except Exception as e:
                rep.add("coverage", "FAIL", "cannot read the eboot or the app's guest image: %s" % e)
            else:
                if eb is None or gi is None:
                    rep.add("coverage", "SKIP", "the game's eboot cannot be read here or the app has no guest image")
                else:
                    bias = bias_of(a, eb, gi)
                    check_patches(a, eb, gi, bias, find_recomp(a, recomp, environ), rep)
                    check_coverage(a, eb, gi, bias, rec, rep)
            finally:
                for x in (eb, gi):
                    if x is not None:
                        x.close()
        check_tier1(a, built, cache, rep)
        idf = [c for c in rep.checks if c["id"] == "identity" and c["state"] == "FAIL" and "another build" in c["text"]]
        cov = [c for c in rep.checks if c["id"] == "coverage"]
        if idf and cov and cov[0]["state"] == "PASS" and "byte-equal" in cov[0]["text"]:
            idf[0]["text"] += (" - but every code / read-only segment is byte-equal: if this is another form of the same build (another "
                               "unwrapper), give the eboot the app was translated from with --built-from <file> to prove it by canonical ID")
    finally:
        close(a)
    out["exit"] = rep.exit_code()
    out["hashed_files"] = len(cache.hashed) if cache else 0
    return out


def text_report(r):
    lines = ["verify-app %s" % r["app"], "  title %s, built for eboot %s" % (r["title"] or "?", (r["built_for"] or "?")[:16])]
    g = r.get("game")
    if g:
        lines.append("  game %s (%s, version %s, eboot %s, canonical %s, row %s)" % (g["location"], g["kind"], g["version"], (g["eboot_sha256"] or "?")[:16],
                                                                                 (g["canon"] or "?")[:16], g["build_row"] or "none"))
    for c in r["checks"]:
        lines.append("  %-4s %-9s %s" % (c["state"], c["id"], c["text"]))
    lines.append("RESULT %s (exit %d)" % ("ok" if r["exit"] == 0 else "FAIL", r["exit"]))
    return "\n".join(lines)


def seal(app_path, location=None, environ=None, sign=True, porting=False, run=subprocess.run):
    """Write the app's seal from the files as they are now, against the game it was built for; re-sign the bundle ad hoc."""
    environ = dict(os.environ if environ is None else environ)
    s = mod("appseal")
    a = locate(app_path)
    try:
        rep = Report()
        built = built_for(a, rep)
        if not built:
            raise Unusable(rep.checks[-1]["text"] if rep.checks else "no built-for eboot")
        location = location or a["launch_env"].get("NPS5_APP0_DIR") or a["launch_env"].get("PS4_APP_DIR")
        rec = resolve_game(a, location, environ, None, False, (), rep) if location else None
        if rec is None:
            raise Unusable("the game the app was built for is needed to seal it: %s" % (rep.checks[-1]["text"] if rep.checks else "give --game"))
        cache = s.Cache(s.default_cache_path(environ))
        how = check_identity(a, built, rec, environ, cache, rep)
        if not how and not porting:
            raise Unusable("refusing to seal against another build: %s" % rep.checks[-1]["text"])
        t1 = a["manifest"].get("tier1") or {}
        size = t1.get("elf_size") or rec["identity"].get("size") or 0
        canon = rec["identity"].get("canon") if how else None
        eb_sha = rec["identity"].get("sha256") if how == "file" else built
        if how == "file" and rec["identity"].get("size"):
            size = rec["identity"]["size"]
        text = s.make_seal(a["contents"], a["title"], eb_sha, size, rec["app0"] if rec.get("app0_ready") and how else None, canon, cache)
        p = s.write_seal(a["contents"], text)
    finally:
        close(a)
    if sign:
        for cmd in (["codesign", "--force", "--sign", "-", "--timestamp=none", a["app"]], ["codesign", "--verify", "--strict", a["app"]]):
            r = run(cmd, capture_output=True, text=True)
            if r.returncode:
                raise Unusable("%s failed: %s" % (" ".join(cmd[:2]), (r.stderr or r.stdout).strip()[:300]))
    return p, text


def main(argv, environ=None):
    environ = dict(os.environ if environ is None else environ)
    try:        # where nps5 keeps a package's game folder and its helper (the machine's nps5.conf), as `nps5 build` does
        environ.update({k: v for k, v in mod("run").machine_env(environ).items() if k.startswith("NPS5_")})
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="nps5 verify-app", description=__doc__.split("\n\n")[0])
    ap.add_argument("app")
    ap.add_argument("--game")
    ap.add_argument("--recomp")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--make", action="store_true")
    ap.add_argument("--save", action="append", default=[])
    ap.add_argument("--seal", action="store_true")
    ap.add_argument("--no-sign", action="store_true")
    ap.add_argument("--no-codesign", action="store_true", help="no codesign fallback for an app without a seal")
    ap.add_argument("--built-from", help="the eboot file the app was translated from (proves another form of the same build)")
    try:
        o = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        if o.seal:
            p, text = seal(o.app, o.game, environ, sign=not o.no_sign, porting=environ.get("NPS5_VERIFY") == "porting")
            print("sealed %s (%d app files, %d game files)" % (p, text.count("\napp "), text.count("\ngame ")))
            return 0
        r = verify(o.app, o.game, environ, o.recomp, o.full, o.make, o.save, codesign=not o.no_codesign, built_from=o.built_from)
    except Unusable as e:
        print("nps5 verify-app: %s" % e, file=sys.stderr)
        return 2
    print(json.dumps(r, indent=1) if o.json else text_report(r))
    return r["exit"]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
