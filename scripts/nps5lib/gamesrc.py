"""Where a title's game comes from, whatever form the player's dump has, and which build of the game it is (`nps5 gamesrc`).

One answer for every tool that needs the game: give a title ID and a location (a game folder, a package file, an eboot.bin,
or a directory holding any of them) and get back
  - app0: a folder the translator and the runtime read (the folder itself; for a package the game folder nps5 makes from it,
    scripts/nps5lib/pkgsource.py; for a base folder plus an update folder a link view of both, the update's files first),
  - the parts: base, update, add-ons (DLC packages or folders), each with its title ID and content version,
  - the identity record: title ID, content version (sce_sys/param.json contentVersion, or param.sfo APP_VER / VERSION),
    eboot SHA-256 and canonical build ID (scripts/nps5lib/buildid.py: the same for the SELF, the fake-signed SELF and the
    plain ELF of one build) and the build row of games/<id>/game.tsv it matches,
  - the version check: every game-specific artefact that records the build it was made for (game.tsv build / package / cache
    app_ver rows, patches.py BUILDS, the translator's profiles/patches and funcrepl files, save records) is compared with
    the dump; a dump of another build stops with the list of what has to be ported (exit 3), never a silent run.

The rules are those of the player path: a package is known by its first bytes (FIH / CNT), not its name; a game folder by
its eboot.bin (or its package stubs); nothing is decrypted or extracted beyond what `nps5 build` does itself (the
executables and the stubs, pkgsource.make_game_folder). Choices are deterministic and each one is said in a note:
inside a directory, a folder and a package of the same version -> the folder (no helper needed); several of one kind ->
the first by name; the lowest content version is the base, a higher one the update.

  nps5 gamesrc <title id> [<location>] [--make] [--json | --sh] [--files [--hashes]] [--recomp DIR] [--save DIR]...
               [--dlc DIR | --no-dlc] [--allow-mismatch]
  exit 0 = usable and every artefact matches; 2 = the location cannot be used (the reason is printed); 3 = another build
  than the artefacts were made for (what to port is printed). <location> defaults to titles/<id>.env GAME (or APP0).
Python 3, stdlib only. No game data is read beyond the package headers, param files and the eboot (for its hashes)."""
import ast, hashlib, importlib.util, json, os, re, shlex, stat, struct, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
FORMAT = "nps5gamesrc/1"
FIH, CNT = b"\x7fFIH", b"\x7fCNT"
ENTRY_PARAM_SFO, ENTRY_PARAM_JSON = 0x1000, 0x2000
MAX_META, MAX_ENTRIES = 1 << 20, 4096
JUNK_FILES = {"ampr_emu.index", "playgo_stub.dat", ".DS_Store"}     # dumper / Finder leftovers, never part of the game
JUNK_DIRS = {"fakelib"}
SEG = ".nps5seg"
EXE_MAGICS = (bytes.fromhex("4f153d1d"), bytes.fromhex("5414f5ee"), b"\x7fELF")
SAVE_RECORD = "nps5-save.json"
PROCEDURE = "procedures: 'Porting to a new game version' (.claude/skills/nps5-perf/procedures.md, local)"


class Stop(Exception):
    """The location cannot be used (exit 2)."""
    code = 2


class VersionStop(Stop):
    """Another build than the artefacts were made for (exit 3). .items = [dict(kind, made_for, port)]."""
    code = 3

    def __init__(self, msg, items):
        Stop.__init__(self, msg)
        self.items = items


def _load(name):
    spec = importlib.util.spec_from_file_location("nps5gs_" + name, os.path.join(HERE, name + ".py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


_mods = {}


def mod(name):
    if name not in _mods:
        _mods[name] = _load(name)
    return _mods[name]


def game_mod():
    if "game" not in _mods:
        spec = importlib.util.spec_from_file_location("nps5gs_game", os.path.join(REPO, "games", "game.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        _mods["game"] = m
    return _mods["game"]


# ---------------------------------------------------------------- versions
def vkey(v):
    """'01.019.000' -> (1, 19); '01.019' -> (1, 19); '1.19' -> (1, 19). None for no version."""
    if not v or not re.fullmatch(r"\d+(\.\d+)*", str(v).strip()):
        return None
    k = [int(x) for x in str(v).strip().split(".")]
    while len(k) > 1 and k[-1] == 0:
        k.pop()
    return tuple(k)


def same_version(a, b):
    return vkey(a) is not None and vkey(a) == vkey(b)


def direction(dump, made_for):
    """'newer' / 'older' / 'the same version' of the dump against the artefact's version."""
    a, b = vkey(dump), vkey(made_for)
    if a is None or b is None or a == b:
        return "the same version" if a == b and a is not None else "a version that cannot be compared"
    return "newer" if a > b else "older"


# ---------------------------------------------------------------- param files (folder) and package headers
def _json(path):
    with open(path) as f:
        return json.load(f)


def _sfo(b):
    if b[:4] != b"\0PSF" or len(b) < 20:
        raise ValueError("no PSF magic")
    _, _, kt, dt, n = struct.unpack_from("<IIIII", b, 0)
    out = {}
    for i in range(min(n, 256)):
        ko, fmt, ln, _, do = struct.unpack_from("<HHIII", b, 20 + 16 * i)
        end = b.index(b"\0", kt + ko)
        k = b[kt + ko:end].decode("ascii", "replace")
        v = b[dt + do:dt + do + ln]
        out[k] = struct.unpack("<I", v[:4])[0] if fmt == 0x0404 and len(v) >= 4 else v.rstrip(b"\0").decode("utf-8", "replace")
    return out


def _from_json(j, where):
    if not isinstance(j, dict):
        raise Stop("%s is not a param.json object" % where)
    tid = j.get("titleId") or j.get("title_id")
    addon = "applicationCategoryType" not in j and bool(j.get("contentId") or tid)
    return dict(title_id=tid, content_version=j.get("contentVersion") or "", content_id=j.get("contentId") or "",
                category="addon" if addon else "app", param="param.json")


def _from_sfo(s, where):
    cat = str(s.get("CATEGORY", ""))
    ver = s.get("APP_VER") or s.get("VERSION") or ""
    return dict(title_id=s.get("TITLE_ID"), content_version=str(ver), content_id=s.get("CONTENT_ID") or "",
                category="addon" if cat.lower().startswith("ac") else ("update" if cat.lower() == "gp" else "app"), param="param.sfo")


def folder_param(app0):
    """sce_sys/param.json (PS5) or sce_sys/param.sfo (PS4) of a game folder -> dict(title_id, content_version, content_id,
    category, param). Raises Stop when neither can be read (a stub of it counts as missing)."""
    pj, ps = os.path.join(app0, "sce_sys", "param.json"), os.path.join(app0, "sce_sys", "param.sfo")
    for path, how in ((pj, "json"), (ps, "sfo")):
        if os.path.lexists(path) and not os.path.exists(path):
            raise Stop("%s is a link to %s, which is gone" % (path, os.readlink(path)))
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "rb") as f:
                b = f.read(MAX_META)
            return _from_json(json.loads(b.decode("utf-8")), path) if how == "json" else _from_sfo(_sfo(b), path)
        except (OSError, ValueError, UnicodeDecodeError, struct.error) as e:
            raise Stop("%s cannot be read (%s)" % (path, e))
    raise Stop("%s has no readable sce_sys/param.json or sce_sys/param.sfo: the title and its version are unknown" % app0)


def package_param(path):
    """The plain header of a package (PS5 FIH + CNT, PS4 CNT) -> dict as folder_param plus content_id from the header.
    Raises Stop for a file that is cut short, has no plain param entry or is no package."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(0x100)
            if len(head) < 0x100:
                raise Stop("%s is cut short (%d bytes): no package header" % (path, len(head)))
            if head[:4] == FIH:
                off = struct.unpack_from("<Q", head, 0x58)[0]
            elif head[:4] == CNT:
                off = 0
            else:
                raise Stop("%s is no package (first bytes %s)" % (path, head[:4].hex()))
            if not 0 <= off < size or off + 0x100 > size:
                raise Stop("%s is cut short or damaged: its CNT header at %#x lies outside the file (%d bytes)" % (path, off, size))
            f.seek(off); h = f.read(0x100)
            if h[:4] != CNT:
                raise Stop("%s is damaged: no CNT header at %#x" % (path, off))
            cid = h[0x40:0x64].split(b"\0")[0].decode("ascii", "replace")
            n, table = struct.unpack_from(">I", h, 0x10)[0], struct.unpack_from(">I", h, 0x18)[0]
            if n > MAX_ENTRIES or off + table + 32 * n > size:
                raise Stop("%s is cut short or damaged: entry table out of range" % path)
            f.seek(off + table); t = f.read(32 * n)
            meta = {}
            for i in range(n):
                eid, _, flags1, _, eoff, esize = struct.unpack_from(">IIIIII", t, 32 * i)
                if eid in (ENTRY_PARAM_SFO, ENTRY_PARAM_JSON) and not flags1 & 0x80000000:
                    if esize > MAX_META or off + eoff + esize > size:
                        raise Stop("%s is cut short: its param entry lies outside the file" % path)
                    f.seek(off + eoff); meta[eid] = f.read(esize)
    except OSError as e:
        raise Stop("%s cannot be read (%s)" % (path, e.strerror or e))
    try:
        if ENTRY_PARAM_JSON in meta:
            d = _from_json(json.loads(meta[ENTRY_PARAM_JSON].decode("utf-8")), path)
        elif ENTRY_PARAM_SFO in meta:
            d = _from_sfo(_sfo(meta[ENTRY_PARAM_SFO]), path)
        else:
            raise Stop("%s has no plain param.json / param.sfo entry: the title and its version are unknown" % path)
    except (ValueError, UnicodeDecodeError, struct.error) as e:
        raise Stop("%s: its param entry cannot be read (%s)" % (path, e))
    d["content_id"] = d["content_id"] or cid
    if not d.get("title_id") and re.match(r"^[A-Z]{2}\d{4}-([A-Z]{4}\d{5})_", cid):
        d["title_id"] = cid[7:16]
    return d


def is_package(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) in (FIH, CNT)
    except OSError:
        return False


def is_game_folder(d):
    """A folder with an eboot.bin entry (a file, a link (even a dangling one) or a package stub)."""
    return os.path.isdir(d) and (os.path.lexists(os.path.join(d, "eboot.bin")) or os.path.isdir(os.path.join(d, "eboot.bin" + SEG)))


def _dangling(path):
    return os.path.lexists(path) and not os.path.exists(path)


def check_folder(app0):
    """A game folder must have a real (readable) eboot.bin; a dangling link is the moved-dump case and says so."""
    eb = os.path.join(app0, "eboot.bin")
    if _dangling(eb):
        raise Stop("%s is a link to %s, which is gone (the dump was moved or changed form). Point the location at the dump "
                   "as it is now (its folder or its .pkg)%s" % (eb, os.readlink(eb), _nearby(eb)))
    if not os.path.isfile(eb):
        raise Stop("%s has no real eboot.bin (the executable must be a file, as in the dump)" % app0)


def _nearby(link):
    """'; packages nearby (not used): ...' for a dangling link: packages where its target used to be (the target's folder,
    the folder above it and that folder's subfolders), and beside the link itself. Said, never used."""
    hits, seen = [], set()
    tgt = os.readlink(link) if os.path.islink(link) else ""
    tgt = os.path.join(os.path.dirname(link), tgt) if tgt and not os.path.isabs(tgt) else tgt
    m = re.findall(r"[A-Z]{4}\d{5}", tgt or link)
    tid = m[-1] if m else None                         # the game the link was for: only its game packages are named
    bases = []
    for start in ([os.path.dirname(tgt)] if tgt else []) + [os.path.dirname(os.path.abspath(link).rstrip("/"))]:
        d = start
        for _ in range(3):
            if d and d not in bases:
                bases.append(d)
            d = os.path.dirname(d)
    for base in bases:
        try:
            names = sorted(os.listdir(base), key=str.casefold)[:200]
        except OSError:
            continue
        for n in names:
            p = os.path.join(base, n)
            if n.startswith("."):
                continue
            subs = [p]
            if os.path.isdir(p):
                try:
                    subs = [os.path.join(p, x) for x in sorted(os.listdir(p), key=str.casefold)[:50] if not x.startswith(".")]
                except OSError:
                    subs = []
            for q in subs:
                if q not in seen and os.path.isfile(q) and is_package(q):
                    seen.add(q)
                    try:
                        prm = package_param(q)
                    except Stop:
                        continue
                    if prm["category"] != "addon" and (not tid or prm.get("title_id") == tid):
                        hits.append(q)
        if hits:
            break
    return "; packages nearby (not used): %s" % ", ".join(hits[:5]) if hits else ""


# ---------------------------------------------------------------- parts of a location
def _part(role, form, path, param):
    return dict(role=role, form=form, path=path, title_id=param.get("title_id"), content_version=param.get("content_version", ""),
                content_id=param.get("content_id", ""), category=param.get("category"))


def _candidates(d, notes):
    """Game folders and packages directly inside d (and d itself when it is a game folder), sorted by name (case folded)."""
    out = []
    try:
        names = sorted(os.listdir(d), key=lambda n: (n.casefold(), n))
    except OSError as e:
        raise Stop("cannot list %s (%s)" % (d, e.strerror or e))
    for n in names:
        if n.startswith("."):
            continue
        p = os.path.join(d, n)
        if os.path.isfile(p) and is_package(p):
            out.append(("package", p))
        elif os.path.isdir(p) and is_game_folder(p):
            out.append(("folder", p))
    return out


def _dlc_dirs(container, title):
    """Where add-ons are looked for, in order: <container>/DLC (any case), then <parent>/<title>-DLC or _DLC (any case)."""
    out = []
    for base, want in ((container, ("dlc",)), (os.path.dirname(container.rstrip("/")), ("%s-dlc" % title.lower(), "%s_dlc" % title.lower()))):
        try:
            for n in sorted(os.listdir(base), key=str.casefold):
                if n.casefold() in want and os.path.isdir(os.path.join(base, n)):
                    out.append(os.path.join(base, n))
        except OSError:
            pass
    return out


def find_dlc(container, title, explicit=None, off=False, notes=None):
    """-> (dlc_dir or None, [parts]) for the first add-on folder that holds an add-on of the title (packages or folders)."""
    notes = notes if notes is not None else []
    if off:
        return None, []
    dirs = [explicit] if explicit else _dlc_dirs(container, title)
    ac = mod("addcont")
    for d in dirs:
        if not os.path.isdir(d):
            raise Stop("add-on folder %s does not exist" % d)
        parts = []
        ents, why = ac.discover(d, title)
        notes += ["add-ons: %s" % w for w in why]
        for e in ents:
            if e["file"].endswith("/"):
                continue                             # a folder dump: the folder scan below lists it (as a folder part)
            parts.append(dict(role="dlc", form="package", path=os.path.join(d, e["file"]), title_id=title, content_version="",
                              content_id=e["content_id"], category="addon", label=e["label"]))
        for n in sorted(os.listdir(d), key=str.casefold):
            p = os.path.join(d, n)
            if n.startswith(".") or not os.path.isdir(p):
                continue
            try:
                prm = folder_param(p)
            except Stop:
                continue
            if prm["category"] == "addon" and prm["title_id"] == title:
                parts.append(dict(_part("dlc", "folder", p, prm), label=(prm["content_id"] or n)[-16:]))
        if parts:
            notes.append("add-ons from %s: %d" % (d, len(parts)))
            return d, parts
    return None, []


def parts_of(title, location, notes, dlc=None, no_dlc=False):
    """-> (base, update or None, dlc_dir, dlc parts). Raises Stop with the reason for anything that cannot be used."""
    if not location:
        raise Stop("no location for %s: give one (a game folder, a .pkg, or a directory holding either) or set GAME in titles/%s.env"
                   % (title, title))
    if _dangling(location):
        raise Stop("%s is a link to %s, which is gone%s" % (location, os.readlink(location), _nearby(location)))
    if not os.path.exists(location):
        raise Stop("%s does not exist (is the disk attached? is the case of the path right?)" % location)
    loc = location.rstrip("/") or "/"
    if os.path.isfile(loc):
        if is_package(loc):
            prm = package_param(loc)
            _same_title(title, prm, loc)
            if prm["category"] == "addon":
                raise Stop("%s is an add-on package of %s, not the game" % (loc, prm["title_id"]))
            base, upd, container = _part("base", "package", loc, prm), None, os.path.dirname(loc)
        elif os.path.basename(loc) == "eboot.bin":
            return parts_of(title, os.path.dirname(loc), notes, dlc, no_dlc)
        else:
            with open(loc, "rb") as f:
                h = f.read(4)
            raise Stop("%s is neither a package (first bytes %s) nor a game folder" % (loc, h.hex()))
    elif is_game_folder(loc):
        check_folder(loc)
        prm = folder_param(loc)
        _same_title(title, prm, loc)
        base, upd, container = _part("base", "folder", loc, prm), None, loc
    else:
        base, upd = _choose(title, loc, notes)
        container = loc
    d, dparts = find_dlc(container, title, dlc, no_dlc, notes)
    return base, upd, d, dparts


def _same_title(title, prm, where):
    if prm.get("title_id") and prm["title_id"] != title:
        raise Stop("%s is %s, not %s (title ID in its %s)" % (where, prm["title_id"], title, prm.get("param", "header")))
    if not prm.get("title_id"):
        raise Stop("%s names no title ID: cannot tell that it is %s" % (where, title))


def _choose(title, d, notes):
    """A directory holding dumps: pick the base (lowest version) and the update (a higher version), folder before package."""
    apps = []
    for form, p in _candidates(d, notes):
        try:
            if form == "folder":
                check_folder(p)
                prm = folder_param(p)
            else:
                prm = package_param(p)
        except Stop as e:
            notes.append("skipped %s: %s" % (p, e)); continue
        if prm.get("title_id") != title:
            notes.append("skipped %s: it is %s" % (p, prm.get("title_id") or "an unknown title")); continue
        if prm["category"] == "addon":
            continue                                   # add-ons are found by find_dlc
        apps.append((form, p, prm))
    if not apps:
        raise Stop("%s holds no game folder or package of %s%s" % (d, title, (" (%s)" % "; ".join(notes[-3:])) if notes else ""))
    byver = {}
    for form, p, prm in apps:
        byver.setdefault(vkey(prm["content_version"]) or (0,), []).append((form, p, prm))
    vers = sorted(byver)

    def pick(v):
        c = sorted(byver[v], key=lambda x: (x[0] != "folder", x[1].casefold(), x[1]))
        if len(c) > 1:
            kinds = {x[0] for x in c}
            if kinds == {"folder", "package"}:
                notes.append("both a folder and a package of version %s in %s: the folder %s is used (%s not used)"
                             % (c[0][2]["content_version"], d, os.path.basename(c[0][1]), ", ".join(os.path.basename(x[1]) for x in c[1:])))
            else:
                notes.append("%d %ss of version %s in %s: %s is used (first by name)" % (len(c), c[0][0], c[0][2]["content_version"], d,
                                                                                         os.path.basename(c[0][1])))
        return c[0]

    f, p, prm = pick(vers[0])
    base = _part("base", f, p, prm)
    upd = None
    if len(vers) > 1:
        f2, p2, prm2 = pick(vers[-1])
        upd = _part("update", f2, p2, prm2)
        if len(vers) > 2:
            notes.append("versions %s found in %s: base %s, update %s (the ones between are not used)"
                         % (", ".join(".".join(map(str, v)) for v in vers), d, base["content_version"], upd["content_version"]))
    elif prm.get("category") == "update":
        raise Stop("%s is an update (param category gp) without its base game" % p)
    return base, upd


# ---------------------------------------------------------------- app0 access
def _stamp_of(paths):
    h = hashlib.sha256()
    for p in paths:
        st = os.stat(p)
        h.update(("%s|%d|%d\n" % (os.path.abspath(p), st.st_size, st.st_mtime_ns)).encode())
    return h.hexdigest()[:16]


def overlay_view(base_app0, update_app0, dest):
    """A link view: every file of the base folder, then every file of the update folder over it (the update wins; a base
    package stub of a file the update holds is left out). Remade when either folder's stamp changes. -> dest."""
    stamp = _stamp_of([base_app0, update_app0, os.path.join(update_app0, "eboot.bin")])
    mark = os.path.join(os.path.dirname(dest), "overlay.json")
    try:
        with open(mark) as f:
            if json.load(f).get("stamp") == stamp and os.path.isdir(dest):
                return dest
    except (OSError, ValueError):
        pass
    if os.path.islink(dest):
        raise Stop("overlay folder %s is a link: refused" % dest)
    if os.path.isdir(dest):
        import shutil
        shutil.rmtree(dest)
    files = {}
    for root in (base_app0, update_app0):
        for rel, src in _walk_entries(root):
            if rel.endswith(SEG):
                if rel[:-len(SEG)] in files:
                    continue
            else:
                files.pop(rel + SEG, None)
            files[rel] = src
    for rel, src in sorted(files.items()):
        p = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        os.symlink(os.path.abspath(src), p)
    os.makedirs(os.path.dirname(mark), exist_ok=True)
    with open(mark + ".part", "w") as f:
        json.dump(dict(format=FORMAT, stamp=stamp, base=os.path.abspath(base_app0), update=os.path.abspath(update_app0)), f, indent=1)
    os.replace(mark + ".part", mark)
    return dest


def _walk_entries(root):
    """(rel, path) of every file of a game folder (links followed), a package stub (<name>.nps5seg) as one entry; junk left out."""
    for dp, dns, fns in os.walk(root, followlinks=True):
        rel_dir = os.path.relpath(dp, root)
        keep = []
        for dn in sorted(dns):
            if dn.startswith("._") or (rel_dir == "." and dn in JUNK_DIRS):
                continue
            if dn.endswith(SEG):
                yield (os.path.normpath(os.path.join(rel_dir, dn)), os.path.join(dp, dn)); continue
            keep.append(dn)
        dns[:] = keep
        for fn in sorted(fns):
            if fn.startswith("._") or fn in JUNK_FILES:
                continue
            yield (os.path.normpath(os.path.join(rel_dir, fn)), os.path.join(dp, fn))


def helper_for(environ):
    ps = mod("pkgsource")
    h = ps.find_helper(environ)
    if not h:
        raise Stop("no nps5-pkgfsd helper found (beside the toolkit, in ps5recomp/bin or on PATH; or set NPS5_PKGFSD): a package "
                   "cannot be read without it")
    if not (os.path.isfile(h) and os.access(h, os.X_OK)):
        raise Stop("NPS5_PKGFSD %s is not an executable file (the nps5-pkgfsd helper)" % h)
    return h


def open_client(helper, pkg, cache_dir=None, popen=None):
    """A PkgClient, or Stop with the reason. A helper that dies or answers badly at hello is reaped (never left running)."""
    import subprocess
    ps = mod("pkgsource")
    procs = []

    def spawn(*a, **k):
        p = (popen or subprocess.Popen)(*a, **k); procs.append(p); return p
    try:
        return ps.PkgClient(helper, pkg, cache_dir, popen=spawn)
    except (OSError, ValueError) as e:
        for p in procs:
            for f in (getattr(p, "stdin", None), getattr(p, "stdout", None)):
                try:
                    f and f.close()
                except OSError:
                    pass
            try:
                p.kill(); p.wait(timeout=10)
            except Exception:
                pass
        raise Stop("the package helper %s could not serve %s: %s" % (helper, pkg, str(e) or type(e).__name__))


def close_client(c):
    c.close()
    try:
        c.p.stdout.close()
    except (OSError, AttributeError):
        pass


def app0_of(base, upd, environ, scratch, make=False, stubs_tool=None, run=None, notes=None):
    """-> dict(app0, kind folder|stubs|overlay, pkg, ready). make=True makes a package's game folder (once) and an overlay."""
    notes = notes if notes is not None else []
    ps = mod("pkgsource")
    if upd and upd["form"] == "package":
        raise Stop("an update package (%s, version %s) beside the base: the runtime reads one package, so a base + update in "
                   "package form is not supported yet. Use the update as a folder dump, or a package that holds the whole game "
                   "at that version" % (upd["path"], upd["content_version"]))
    pkg = base["path"] if base["form"] == "package" else None
    if pkg:
        if not scratch:
            raise Stop("a package needs NPS5_SCRATCH (where nps5 keeps its game folder)")
        app0 = ps.game_folder(pkg, scratch)
        ready = ps.folder_ready(pkg, app0)
        if make and not ready:
            helper = helper_for(environ)
            import subprocess                       # the stubs tool's own output goes to stderr: stdout is the answer (--sh / --json)
            kw = {"run": run or (lambda cmd: subprocess.run(cmd, stdout=sys.stderr))}
            cache = os.path.join(os.path.dirname(app0), "pkgidx")
            c = open_client(helper, pkg, cache)
            try:
                ps.make_game_folder(pkg, helper, app0, cache, stubs_tool or ps.stubs_tool(environ), log=lambda m: notes.append(m),
                                    client=c, **kw)
            except OSError as e:
                raise Stop("cannot make the game folder of %s: %s" % (pkg, e))
            finally:
                close_client(c)
            ready = True
        kind = "stubs"
    else:
        app0, ready, kind = base["path"], True, "folder"
    if upd:
        check_folder(upd["path"])
        if not scratch:
            raise Stop("a base + update needs NPS5_SCRATCH (where the link view of both is kept)")
        dest = os.path.join(scratch, "gamesrc", base["title_id"], "%s-%s" % (upd["content_version"] or "update",
                                                                             _stamp_of([base["path"], upd["path"]])[:8]), "app0")
        if make or os.path.isdir(dest):
            if not ready:
                raise Stop("the base package's game folder is not made yet: run with --make")
            overlay_view(app0, upd["path"], dest); ready = True
        else:
            ready = False
        app0, kind = dest, "overlay"
    return dict(app0=app0, kind=kind, pkg=pkg, ready=ready)


# ---------------------------------------------------------------- identity
def eboot_identity(app, base, upd, environ, popen=None):
    """buildid.identify of the effective eboot: the update's, else the game folder's (when made), else read from the package."""
    bid = mod("buildid")
    if upd:
        return bid.identify_file(os.path.join(upd["path"], "eboot.bin")), os.path.join(upd["path"], "eboot.bin")
    eb = os.path.join(app["app0"], "eboot.bin")
    if app["ready"] and os.path.isfile(eb):
        try:
            return bid.identify_file(eb), eb
        except OSError as e:
            raise Stop("%s cannot be read (%s)" % (eb, e))
    ps = mod("pkgsource")
    helper = helper_for(environ)
    c = open_client(helper, base["path"], popen=popen)
    try:
        r = ps.PkgReader(c, "eboot.bin")
        return bid.identify(r), "%s:eboot.bin" % base["path"]
    except OSError as e:
        raise Stop("eboot.bin cannot be read from %s: %s" % (base["path"], e))
    finally:
        close_client(c)


def file_list(app0, hashes=False, client=None):
    """The logical files of app0 -> [(rel, size, content id or None)]: real files as they are, package stubs by their
    manifest's name and size. content id (hashes=True): executables by canonical build ID ('canon:<16>', the same for every
    form of one build), other files by SHA-256 (through the package client for stubs; 'stub' without one)."""
    bid = mod("buildid")
    out = []
    for rel, path in _walk_entries(app0):
        if rel.endswith(SEG):
            try:
                with open(os.path.join(path, "manifest.json")) as f:
                    m = json.load(f)
            except (OSError, ValueError) as e:
                raise Stop("package stub %s cannot be read (%s)" % (path, e))
            name, size = rel[:-len(SEG)], int(m.get("total_size", 0))
            cid = None
            if hashes:
                if client is None:
                    cid = "stub"
                else:
                    try:
                        fid, sz = client.open(m.get("pkg_path") or name)
                        b = client.read(fid, 0, sz)
                    except OSError as e:
                        raise Stop("%s cannot be read from the package: %s" % (name, e))
                    cid = _content_id(b, bid)
            out.append((name, size, cid)); continue
        if not os.path.exists(path):
            raise Stop("%s is a link to %s, which is gone" % (path, os.readlink(path)))
        size = os.path.getsize(path)
        cid = None
        if hashes:
            with open(path, "rb") as f:
                cid = _content_id(f.read(), bid)
        out.append((rel, size, cid))
    out.sort()
    return out


def _content_id(b, bid):
    if b[:4] in EXE_MAGICS:
        class R:
            size = len(b)
            def read(self, off, n):
                if off < 0 or off + n > len(b):
                    raise bid.Unreadable("range")
                return b[off:off + n]
        try:
            c, _f = bid.canonical(R())
            if c:
                return "canon:" + c[:16]
        except Exception:
            pass
    return "sha256:" + hashlib.sha256(b).hexdigest()


def files_digest(files):
    h = hashlib.sha256()
    for rel, size, cid in files:       # an executable named by its canonical ID: its size differs between SELF / fSELF / ELF
        h.update(("%s\t%s\t%s\n" % (rel, "-" if (cid or "").startswith("canon:") else size, cid or "-")).encode())
    return h.hexdigest()


# ---------------------------------------------------------------- the version check
def profile_dir(title, environ):
    g = game_mod()
    try:
        return g.find_profile(title, environ)[0]
    except Exception:
        return None


def _addr_rows(p):
    """Rows of a profile that name guest addresses or builds (what a new build must re-check): env / envrow values with a
    0x address, addrbuild rows, rows conditioned on build=."""
    out = []
    for _n, c in p.rows:
        k, rest = c[0], c[1:]
        text = "\t".join(rest)
        if k.startswith("#"):
            continue
        if "build=" in text and k not in ("build", "package"):
            out.append("%s %s" % (k, text.split("\t")[0][:80]))
        elif k in ("env", "envrow") and re.search(r"0x[0-9a-fA-F]{4,}", rest[0] if rest else ""):
            out.append("%s %s" % (k, (rest[0] if rest else "").split("=")[0]))
        elif k in ("framerate_block",) or "addrbuild" in k:
            out.append("%s %s" % (k, text[:80]))
    return out


def check_versions(ident, title, environ, recomp=None, saves=(), pdir=None):
    """-> (findings, notes). A finding: dict(kind, made_for, port) for an artefact made for another build than the dump."""
    find, notes = [], []
    ver, e16, c16 = ident.get("content_version", ""), (ident.get("sha256") or "")[:16], (ident.get("canon") or "")[:16]
    dump = "version %s, build %s (canonical %s)" % (ver or "?", e16 or "?", c16 or "?")
    pdir = pdir or profile_dir(title, environ)
    if pdir:
        g = game_mod()
        p = g.Profile(pdir)
        rows = p.build_rows()
        hit, how = mod("buildid").match_rows(rows, sha=ident.get("sha256"), canon=ident.get("canon"))
        if not hit and ident.get("unwrap_sha256"):
            hit, how = mod("buildid").match_rows(rows, sha=ident["unwrap_sha256"])
        ident["build_row"] = hit
        if not hit:
            addr = _addr_rows(p)
            find.append(dict(kind="game.tsv build rows", made_for=", ".join("%s eboot=%s canon=%s" % (v, e or "-", c or "-") for v, e, c in rows) or "none",
                             port="add `build\t%s\teboot=%s\tcanon=%s\tsize=%s` to games/%s/game.tsv once the build is brought up, after "
                                  "re-checking every row that names a guest address or a build (%d: %s)"
                                  % (ver or "?", e16, c16 or "?", ident.get("size", "?"), title, len(addr), "; ".join(addr[:12]) or "none")))
        elif ver and not same_version(hit, ver):
            find.append(dict(kind="game.tsv build row", made_for=hit,
                             port="the build row %s matches the eboot but the dump says version %s: fix the row's version" % (hit, ver)))
        pk = p.one("package")
        if pk and ver and not same_version(pk, ver):
            find.append(dict(kind="game.tsv package (the tables, list and note)", made_for=pk,
                             port="the dump is %s than %s: re-make the version-keyed tables and move `package` to %s" % (direction(ver, pk), pk, ver)))
        for c in p.get("cache"):
            av = next((w[8:] for w in " ".join(c).split() if w.startswith("app_ver=")), None)
            if av and ver and not same_version(av, ver):
                find.append(dict(kind="shader list (game.tsv cache app_ver, pipelines.kyplst)", made_for=av,
                                 port="the dump is %s: harvest + verify a pipeline list for %s (whole-corpus shader pipeline), then set app_ver=%s"
                                      % (direction(ver, av), ver, ver)))
        pp = os.path.join(pdir, "patches.py")
        if os.path.isfile(pp):
            try:
                with open(pp) as f:
                    tree = ast.parse(f.read())
                builds = next((ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                               and any(getattr(t, "id", "") == "BUILDS" for t in n.targets)), None)
            except (OSError, SyntaxError, ValueError) as e:
                builds = None; notes.append("patches.py unreadable: %s" % e)
            if isinstance(builds, dict) and builds:
                ids = [str(x) for v in builds.values() for x in (v if isinstance(v, (list, tuple)) else [v])]
                if not any(e16 and (e16.startswith(i[:16]) or i.startswith(e16)) for i in ids):
                    find.append(dict(kind="binary patches (patches.py BUILDS)", made_for=", ".join("%s=%s" % kv for kv in builds.items()),
                                     port="every CUT asserts the original word at its site: re-find each site in build %s and add it to BUILDS" % e16))
    else:
        notes.append("no profile games/%s: no game.tsv rows to check" % title)
    if recomp:
        find += _check_recomp(recomp, title, ver, notes)
    for s in saves or ():
        find += _check_save(s, title, ver, notes)
    return find, notes


def _check_recomp(recomp, title, ver, notes):
    out = []
    pj = os.path.join(recomp, "profiles", "patches", title + ".json")
    if os.path.isfile(pj):
        try:
            vs = [b.get("version") for b in _json(pj).get("builds", [])]
        except (OSError, ValueError, AttributeError) as e:
            vs = []; notes.append("%s unreadable: %s" % (pj, e))
        if vs and ver and not any(same_version(v, ver) for v in vs):
            out.append(dict(kind="translator patch profile (profiles/patches/%s.json)" % title, made_for=", ".join(map(str, vs)),
                            port="add a builds[] entry for %s with every patch re-found in that build" % ver))
    prof = os.path.join(recomp, "profiles", title + ".json")
    refs = []
    if os.path.isfile(prof):
        try:
            args = _json(prof).get("translate", {}).get("args", [])
            refs = [args[i + 1] for i, a in enumerate(args[:-1]) if a == "-hle-replace"]
        except (OSError, ValueError, AttributeError) as e:
            notes.append("%s unreadable: %s" % (prof, e))
    for r in refs:
        fp = os.path.join(recomp, r)
        try:
            name = _json(fp).get("name", "")
        except (OSError, ValueError, AttributeError) as e:
            notes.append("%s unreadable: %s" % (fp, e)); continue
        m = re.search(r"%s-(\d+(?:\.\d+)+)" % re.escape(title), name)
        if m and ver and not same_version(m.group(1), ver):
            out.append(dict(kind="translator function replacements (%s)" % r, made_for=m.group(1),
                            port="every function's address and code SHA-256 is asserted: re-find each in %s and name the file %s-%s" % (ver, title, ver)))
    return out


def _check_save(save, title, ver, notes):
    rec = os.path.join(save, SAVE_RECORD)
    if not os.path.isdir(save):
        notes.append("save %s does not exist" % save); return []
    if not os.path.isfile(rec):
        notes.append("save %s carries no %s: its version cannot be checked" % (save, SAVE_RECORD)); return []
    try:
        r = _json(rec)
    except (OSError, ValueError) as e:
        notes.append("save record %s unreadable: %s" % (rec, e)); return []
    out = []
    if r.get("title_id") and r["title_id"] != title:
        out.append(dict(kind="save (%s)" % save, made_for=r["title_id"], port="this save belongs to another title"))
    elif r.get("content_version") and ver and not same_version(r["content_version"], ver):
        out.append(dict(kind="save (%s)" % save, made_for=r["content_version"],
                        port="the dump is %s: check the game accepts this save (keep a *.bak-MASTER copy first) and record %s" % (direction(ver, r["content_version"]), ver)))
    return out


# ---------------------------------------------------------------- the whole answer
def resolve(title, location, environ=None, scratch=None, make=False, recomp=None, saves=(), files=False, hashes=False,
            dlc=None, no_dlc=False, allow_mismatch=False, stubs_tool=None, run=None, popen=None, pdir=None):
    """-> the record (dict). Raises Stop (2) / VersionStop (3)."""
    environ = dict(os.environ if environ is None else environ)
    if not re.fullmatch(r"[A-Z]{4}\d{5}", title or ""):
        raise Stop("%r is no title ID (like PPSA12345)" % title)
    notes = []
    base, upd, dlc_dir, dparts = parts_of(title, location, notes, dlc, no_dlc)
    app = app0_of(base, upd, environ, scratch or environ.get("NPS5_SCRATCH"), make, stubs_tool, run, notes)
    info, eb_src = eboot_identity(app, base, upd, environ, popen)
    eff = upd or base
    ident = dict(title_id=title, content_version=eff["content_version"], content_id=eff["content_id"], sha256=info.get("sha256"),
                 canon=info.get("canon"), form=info.get("form"), unwrap_sha256=info.get("unwrap_sha256"), eboot=eb_src)
    if info.get("problem"):
        notes.append("eboot: no canonical build ID (%s)" % info["problem"])
    try:
        ident["size"] = os.path.getsize(eb_src) if os.path.isfile(eb_src) else None
    except OSError:
        ident["size"] = None
    find, vnotes = check_versions(ident, title, environ, recomp, saves, pdir)
    notes += vnotes
    rec = dict(format=FORMAT, title_id=title, location=location, app0=app["app0"], app0_kind=app["kind"], app0_ready=app["ready"],
               pkg=app["pkg"], parts=[base] + ([upd] if upd else []), dlc_dir=dlc_dir, dlc=dparts, identity=ident,
               build_row=ident.get("build_row"), mismatches=find, notes=notes)
    if files:
        client = None
        if hashes and app["pkg"]:
            client = open_client(helper_for(environ), app["pkg"], popen=popen)
        try:
            if not app["ready"]:
                raise Stop("the file list needs the game folder: run with --make")
            fl = file_list(app["app0"], hashes, client)
        finally:
            if client:
                close_client(client)
        rec["files"] = dict(count=len(fl), digest=files_digest(fl), hashes=bool(hashes))
        rec["_file_list"] = fl
    if find and not allow_mismatch:
        raise VersionStop(mismatch_text(rec), find)
    if find:
        notes.append("--allow-mismatch: %d artefact(s) were made for another build (see mismatches); results are not comparable" % len(find))
    return rec


def mismatch_text(rec):
    i = rec["identity"]
    lines = ["%s: the dump at %s is version %s, build %s (canonical %s); %d artefact(s) were made for another build. Port them "
             "before a run (%s):" % (rec["title_id"], rec["location"], i.get("content_version") or "?", (i.get("sha256") or "?")[:16],
                                      (i.get("canon") or "?")[:16], len(rec["mismatches"]), PROCEDURE)]
    for m in rec["mismatches"]:
        lines.append("  - %s: made for %s -> %s" % (m["kind"], m["made_for"], m["port"]))
    return "\n".join(lines)


def identity_key(rec):
    """The form-independent part of a record: equal for every dump form of one build."""
    i = rec["identity"]
    return dict(title_id=i["title_id"], content_version=i["content_version"], canon=i.get("canon"), build_row=rec.get("build_row"),
                files=(rec.get("files") or {}).get("digest"))


def sh_words(rec):
    """GS_* shell assignments for scripts (eval "$(nps5 gamesrc ... --sh)")."""
    i = rec["identity"]
    w = [("GS_TITLE", rec["title_id"]), ("GS_APP0", rec["app0"]), ("GS_KIND", rec["app0_kind"]), ("GS_PKG", rec["pkg"] or ""),
         ("GS_VERSION", i["content_version"]), ("GS_EBOOT_SHA", i.get("sha256") or ""), ("GS_CANON", i.get("canon") or ""),
         ("GS_FORM", i.get("form") or ""), ("GS_BUILD", rec.get("build_row") or ""), ("GS_DLC_DIR", rec["dlc_dir"] or ""),
         ("GS_UPDATE", rec["parts"][1]["path"] if len(rec["parts"]) > 1 else ""), ("GS_BASE", rec["parts"][0]["path"]),
         ("GS_MISMATCHES", str(len(rec["mismatches"])))]
    return "\n".join("%s=%s" % (k, shlex.quote(str(v))) for k, v in w) + "\n"


def default_location(title, environ):
    run = mod("run")
    t = run.parse_titles_env(os.path.join(REPO, "titles", title + ".env"), environ)
    return t.get("GAME") or t.get("APP0") or ""


def main(argv, environ=None):
    import argparse
    environ = dict(os.environ if environ is None else environ)
    ap = argparse.ArgumentParser(prog="nps5 gamesrc", description=__doc__.split("\n\n")[0])
    ap.add_argument("title"); ap.add_argument("location", nargs="?")
    ap.add_argument("--make", action="store_true", help="make a package's game folder / the update view (as nps5 build does)")
    ap.add_argument("--json", action="store_true"); ap.add_argument("--sh", action="store_true")
    ap.add_argument("--files", action="store_true", help="add the logical file list digest"); ap.add_argument("--hashes", action="store_true")
    ap.add_argument("--recomp", help="ps5recomp tree: also check its profiles/patches and funcrepl files")
    ap.add_argument("--save", action="append", default=[], help="a save folder to check (its nps5-save.json)")
    ap.add_argument("--dlc"); ap.add_argument("--no-dlc", action="store_true")
    ap.add_argument("--scratch"); ap.add_argument("--allow-mismatch", action="store_true")
    a = ap.parse_args(argv)
    loc = a.location or default_location(a.title, environ)
    try:
        rec = resolve(a.title, loc, environ, a.scratch, a.make, a.recomp, a.save, a.files, a.hashes, a.dlc, a.no_dlc, a.allow_mismatch)
    except VersionStop as e:
        print("nps5 gamesrc: STOP\n%s" % e, file=sys.stderr); return 3
    except Stop as e:
        print("nps5 gamesrc: %s" % e, file=sys.stderr); return 2
    rec.pop("_file_list", None)
    for n in rec["notes"]:
        print("nps5 gamesrc: note: %s" % n, file=sys.stderr)
    if a.sh:
        sys.stdout.write(sh_words(rec))
    elif a.json:
        print(json.dumps(rec, indent=1, sort_keys=True))
    else:
        i = rec["identity"]
        print("%s %s build %s (row %s, canonical %s, %s eboot) from %s [%s]; app0 %s%s; add-ons %d"
              % (rec["title_id"], i["content_version"], (i.get("sha256") or "?")[:16], rec.get("build_row") or "-", (i.get("canon") or "?")[:16],
                 i.get("form") or "?", loc, "+".join("%s:%s" % (p["role"], p["form"]) for p in rec["parts"]), rec["app0"],
                 "" if rec["app0_ready"] else " (not made yet: --make)", len(rec["dlc"])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
