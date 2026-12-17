"""Add-on (DLC) label finder, for any title, and the local test switch `nps5 run ... --dlc-test` (NPS5_ADDCONT_EXTRA).

  nps5 dlc labels <TITLE> [<location>] [--dlc DIR] [--no-scan] [--json]

Lists the entitlement labels worth trying for a title, from two places, both read from the player's own files at run time (nothing
about any title is kept in this repository):
  - the add-on packages in the DLC folder (the same discovery `nps5 build` uses): real ones, with the name from the package's plain
    param.json where it has one, and whether the package CARRIES CONTENT or is an UNLOCK KEY only (judged by its size: the
    packages that only hold a licence are about a megabyte; the PFS image of one with data is far larger and encrypted, so the
    file list cannot be shown);
  - label-shaped literals (16 characters of A-Z 0-9) in the game's own metadata and eboot (read from the folder, or through the
    package helper for a package): STRONG when the first 6 characters are those of a real package label (same family),
    WEAK when only the shape fits (letters then digits, e.g. NAMEPART123). Literals prove the game knows the label, not that any
    package exists.
Each candidate says if a package is on disk. A label WITHOUT a content package is an unlock key at best: a game that finds the
entitlement and then enters content that was never installed can hang on loading. This tool never says a label "works".

`nps5 run <id> --dlc-test [all|LABEL,LABEL...]` (scripts/nps5lib/run.py) sets NPS5_ADDCONT_EXTRA from here. LOCAL TEST ONLY: never
written into a profile, titles file, build or preset. Python 3, standard library only."""
import json, os, re, struct, sys, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
LABEL_RE = re.compile(rb"(?<![A-Za-z0-9_])[A-Z0-9]{16}(?![A-Za-z0-9_])")
LABEL_STR = re.compile(r"^[A-Z0-9]{16}$")
FAMILY = 6                                   # leading characters shared with a real label = same family (strong)
KEY_ONLY_MAX = 4 << 20                       # a package at most this big holds a licence, not game data
SCAN_NAMES = ("eboot.bin", "param.json")     # plus any *metadata*.dat (Unity IL2CPP strings)
SCAN_MAX = 256 << 20                         # bytes read per file
WARNING = ("WARNING: a label without a content package is an unlock key at best. A game that sees the entitlement and then enters "
           "content that is not installed can hang on loading. This is a local test; it does not show that the add-on works.")


def _gs():
    spec = importlib.util.spec_from_file_location("nps5dl_gamesrc", os.path.join(HERE, "gamesrc.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


RUN_RE = re.compile(rb"[A-Z0-9]{32,}")


def literal_labels(data, stems=()):
    """Label-shaped literals of a byte string -> set of str. A label has at least 4 letters. Unity packs its string literals with no
    separator, so labels also come out of (a) the stem of each known real label (letters before the trailing digits) followed by the
    characters that complete 16, and (b) a run of 32+ capitals/digits that splits into 16-character pieces of which two share their
    first 8 characters."""
    out = set()
    for st in stems:
        if 4 <= len(st) < 16:
            for m in re.finditer(re.escape(st.encode()) + rb"[A-Z0-9]{%d}" % (16 - len(st)), data):
                out.add(m.group().decode("ascii"))
    for m in RUN_RE.finditer(data):
        r = m.group()
        if len(r) > 4096:
            continue
        pieces = [r[i:i + 16].decode("ascii") for i in range(0, len(r) - 15, 16)]
        for a in pieces:
            if sum(b[:8] == a[:8] for b in pieces) >= 2 and re.search(r"[A-Z]{4}", a):
                out.add(a)
    for m in LABEL_RE.findall(data):
        s = m.decode("ascii")
        if re.search(r"[A-Z]{4}", s) and re.search(r"[A-Z]", s):
            out.add(s)
    return out


def classify(label, real_labels):
    """'strong' (shares the family prefix of a real package label), 'weak' (shape only: >= 6 letters then 1-4 digits)."""
    if any(label[:FAMILY] == r[:FAMILY] for r in real_labels):
        return "strong"
    if re.fullmatch(r"[A-Z]{6,}[A-Z0-9]*?[0-9]{1,4}", label) and re.search(r"[0-9]$", label):
        return "weak"
    return None


def package_kind(path):
    """-> (kind, size): 'unlock key only' for a licence-sized package, 'carries content' for a large one."""
    size = os.path.getsize(path)
    return ("unlock key only" if size <= KEY_ONLY_MAX else "carries content"), size


def package_name(path):
    """The first plain localized title name of an add-on package's param.json, else None (header read only)."""
    try:
        ac = _gs().mod("addcont")
        with open(path, "rb") as f:
            head = f.read(0x100)
            size = os.path.getsize(path)
            off = struct.unpack_from("<Q", head, 0x58)[0] if head[:4] == ac.FIH else 0
            _, meta = ac._cnt_meta(f, off, size)
        pj = json.loads(meta[ac.ENTRY_PARAM_JSON].decode("utf-8"))
        names = pj.get("localizedParameters") or {}
        d = names.get(names.get("defaultLanguage", "")) or next((v for v in names.values() if isinstance(v, dict)), {})
        return d.get("titleName") if isinstance(d, dict) else None
    except Exception:
        return None


def _scan_package(pkg, environ, notes, stems=()):
    gs = _gs()
    try:
        client = gs.open_client(gs.helper_for(environ), pkg)
    except gs.Stop as e:
        notes.append("scan: package not read (%s)" % e)
        return set()
    found = set()
    try:
        for fid, size, path in client.list():
            base = os.path.basename(path).lower()
            if base in SCAN_NAMES or (base.endswith(".dat") and "metadata" in base):
                fid2, sz = client.open(path)
                found |= literal_labels(client.read(fid2, 0, min(sz, SCAN_MAX)), stems)
    except OSError as e:
        notes.append("scan: package read stopped (%s)" % e)
    finally:
        gs.close_client(client)
    return found


def _scan_folder(root, stems=()):
    found = set()
    for d, _, files in os.walk(root):
        for n in files:
            low = n.lower()
            if low in SCAN_NAMES or (low.endswith(".dat") and "metadata" in low):
                try:
                    with open(os.path.join(d, n), "rb") as f:
                        found |= literal_labels(f.read(SCAN_MAX), stems)
                except OSError:
                    pass
    return found


def find(title, location, environ, dlc=None, scan=True):
    """-> dict(title, base_content_id, candidates=[dict(label, source, strength, name, content_id, package, package_kind, package_bytes)],
    notes, dlc_dir). Raises gamesrc.Stop."""
    gs = _gs()
    notes = []
    base, upd, dlc_dir, parts = gs.parts_of(title, location, notes, dlc, False)
    real = {}
    for p in parts:
        if p.get("form") != "package":
            real[p["label"]] = dict(label=p["label"], source="package", strength="real", name=None, content_id=p.get("content_id"),
                                    package=p["path"], package_kind="folder (content unknown)", package_bytes=None)
            continue
        kind, size = package_kind(p["path"])
        real[p["label"]] = dict(label=p["label"], source="package", strength="real", name=package_name(p["path"]),
                                content_id=p.get("content_id"), package=os.path.basename(p["path"]), package_kind=kind, package_bytes=size)
    lits = set()
    stems = sorted({re.sub(r"[0-9]+$", "", l) for l in real})
    if scan:
        if base["form"] == "package":
            lits = _scan_package(base["path"], environ, notes, stems)
        else:
            lits = _scan_folder(base["path"], stems)
    cands = dict(real)
    prefix = None
    for r in real.values():
        if r["content_id"] and "-" in r["content_id"]:
            prefix = r["content_id"].rsplit("-", 1)[0] + "-"
    if prefix is None and base.get("content_id") and "-" in base["content_id"]:
        prefix = base["content_id"].rsplit("-", 1)[0] + "-"
    for s in sorted(lits):
        if s in cands:
            cands[s]["also_in_game"] = True
            continue
        k = classify(s, list(real))
        if k:
            cands[s] = dict(label=s, source="literal", strength=k, name=None, content_id=(prefix + s) if prefix else None,
                            package=None, package_kind="no package on disk", package_bytes=None)
    order = {"real": 0, "strong": 1, "weak": 2}
    rows = sorted(cands.values(), key=lambda c: (order[c["strength"]], c["label"]))
    return dict(title=title, base_content_id=base.get("content_id"), dlc_dir=dlc_dir, candidates=rows, notes=notes, warning=WARNING)


def labels_for_run(rec, which):
    """The labels `--dlc-test <which>` entitles: 'all' = the finder's real + strong candidates; else the comma list as given."""
    if which == "all":
        return [c["label"] for c in rec["candidates"] if c["strength"] in ("real", "strong")]
    return [w for w in re.split(r"[,\s]+", which) if w]


BOLD, PLAIN = "\033[1m", "\033[0m"
EXTRA_LAYERS = ("dlc-test", "--env", "arm")      # the only places NPS5_ADDCONT_EXTRA / NPS5_ADDCONT_BASE_ID may come from


def runtime_knows_extra(path):
    """True when the binary at path has the NPS5_ADDCONT_EXTRA switch compiled in (older apps do not: they only know a manifest file)."""
    import mmap
    try:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
            return m.find(b"NPS5_ADDCONT_EXTRA") >= 0
    except (OSError, ValueError):
        return True                                 # cannot tell (no binary yet): assume the switch


def manifest_for_test(rec, labels):
    """nps5addcont/1 text for a runtime without NPS5_ADDCONT_EXTRA: the real packages of the finder plus the test labels."""
    rows, seen = [], set()
    prefix = (rec.get("base_content_id") or "").rsplit("-", 1)[0] + "-" if "-" in (rec.get("base_content_id") or "") else ""
    for c in rec["candidates"]:
        if c["strength"] == "real":
            rows.append((c["label"], c.get("content_id") or "-")); seen.add(c["label"])
    for l in labels:
        if l not in seen and LABEL_STR.match(l):
            rows.append((l, prefix + l if prefix else "-")); seen.add(l)
    return "# nps5addcont/1\n# LOCAL TEST ONLY (nps5 run --dlc-test), never ship\n" + "".join("%s\t%s\t3\t4\n" % r for r in rows)


def apply(plan, which, tid, titles, environ, bin_path=None, scratch=None, find_fn=None):
    """`nps5 run --dlc-test [all|LABELS]`: sets NPS5_ADDCONT_EXTRA (+ NPS5_ADDCONT_BASE_ID) on the plan, layer "dlc-test", and adds the
    warning. A binary without the switch gets a temporary manifest instead (NPS5_ADDCONT_MANIFEST). Raises ValueError (usage)."""
    which = which or "all"
    loc = titles.get("GAME") or titles.get("APP0") or ""
    rec = None
    try:
        rec = (find_fn or find)(tid, loc, environ, None, True)
    except Exception as e:                           # gamesrc.Stop and friends: explicit labels still work without the finder
        if which == "all":
            raise ValueError("--dlc-test all needs the label finder, which failed: %s (give LABEL,LABEL... instead)" % e)
        plan.warnings.append("dlc-test: the label finder failed (%s); the labels are used as given" % e)
    labels = labels_for_run(rec, which) if rec else labels_for_run({"candidates": []}, which)
    bad = [l for l in labels if not re.fullmatch(r"[A-Za-z0-9_.-]{1,16}", l)]
    if bad:
        raise ValueError("--dlc-test: %s is not an entitlement label (1-16 of A-Z a-z 0-9 _ . -)" % bad[0])
    if not labels:
        raise ValueError("--dlc-test: no label to entitle (the finder found none; give LABEL,LABEL...)")
    real = {x["label"] for x in (rec or {}).get("candidates", []) if x["strength"] == "real"}
    nopkg = [l for l in labels if l not in real]
    if bin_path and os.path.isfile(bin_path) and not runtime_knows_extra(bin_path):
        d = os.path.join(scratch or environ.get("TMPDIR") or "/tmp", "dlctest")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "%s.tsv" % tid)
        with open(path, "w") as f:
            f.write(manifest_for_test(rec or {"candidates": [], "base_content_id": None}, labels))
        plan.put("NPS5_ADDCONT_MANIFEST", path, "dlc-test")
        plan.warnings.append("dlc-test: this binary has no NPS5_ADDCONT_EXTRA; a test manifest is passed instead: %s" % path)
    else:
        plan.put("NPS5_ADDCONT_EXTRA", ",".join(labels), "dlc-test")
        if rec and rec.get("base_content_id"):
            plan.put("NPS5_ADDCONT_BASE_ID", rec["base_content_id"], "dlc-test")
    plan.warnings.append("WARNING (dlc-test): %sLOCAL TEST: %d label(s) entitled%s. %s%s"
                         % (BOLD, len(labels), (" (%d without a package on disk: %s)" % (len(nopkg), " ".join(nopkg))) if nopkg else "",
                            WARNING, PLAIN))
    return labels


def check_layers(plan):
    """-> a refusal text when NPS5_ADDCONT_EXTRA / _BASE_ID came from a profile, titles file or preset, else ''."""
    for k in ("NPS5_ADDCONT_EXTRA", "NPS5_ADDCONT_BASE_ID"):
        layer = plan.layers.get(k) or ""
        if k in plan.env and layer not in EXTRA_LAYERS and not layer.startswith("arm:"):   # a labelled arm is "arm:<label>"
            return "%s (%s) is a local test word: only `nps5 run --dlc-test` (or --env) may set it, never a profile, titles file or preset" % (k, plan.layers.get(k))
    return ""


def render(rec):
    lines = ["%s add-on label candidates (base %s; DLC folder %s)" % (rec["title"], rec.get("base_content_id") or "?", rec.get("dlc_dir") or "none")]
    for c in rec["candidates"]:
        pk = c["package"] and "package %s, %s%s" % (c["package"], c["package_kind"],
                                                    " (%.1f MB)" % (c["package_bytes"] / 1e6) if c["package_bytes"] else "") or c["package_kind"]
        lines.append("  %-16s  %-6s  %s%s  [%s]" % (c["label"], c["strength"], c["name"] + "  " if c.get("name") else "", pk,
                                                    "in game files" if c["source"] == "literal" or c.get("also_in_game") else "package only"))
    if not rec["candidates"]:
        lines.append("  none found")
    lines.append(rec["warning"])
    return "\n".join(lines)


def main(argv, environ=None):
    import argparse
    environ = dict(os.environ if environ is None else environ)
    ap = argparse.ArgumentParser(prog="nps5 dlc labels", description=__doc__.split("\n\n")[0])
    ap.add_argument("title"); ap.add_argument("location", nargs="?")
    ap.add_argument("--dlc"); ap.add_argument("--no-scan", action="store_true"); ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    gs = _gs()
    loc = a.location or gs.default_location(a.title, environ)
    try:
        rec = find(a.title, loc, environ, a.dlc, not a.no_scan)
    except gs.Stop as e:
        print("nps5 dlc labels: %s" % e, file=sys.stderr); return 2
    for n in rec["notes"]:
        print("nps5 dlc labels: note: %s" % n, file=sys.stderr)
    print(json.dumps(rec, indent=1, sort_keys=True) if a.json else render(rec))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
