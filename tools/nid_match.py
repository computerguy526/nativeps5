#!/usr/bin/env python3
"""nid_match: for every unresolved import of an analyze / hle_report, find an implementation in AnyPS5, Kyty or our own HLE.

usage: nid_match.py REPORT [--anyps5 DIR] [--kyty DIR] [--ours DIR]... [--tsv|--json] [--fail-unmatched]

REPORT is an hle_report.txt / analyze output with a section per library and one line per unresolved import,
`NID#x#y[ -> name] relocs=N` (the NID is the part before the first '#'). Each source tree is scanned for
  * NIDs written literally (Kyty: LIB_FUNC("NID", fn))        -> kind "nid"
  * symbol names, whose NID is computed (AnyPS5, our shim lists, tests) -> kind "name"
NID = base64("+-" alphabet, 11 chars) of the first 8 bytes of sha1(name + 16 suffix bytes), reversed
(AnyPS5 core/libs/nid/src/NidCompute.cpp).
Result per NID: matches (source, file:line, name) or UNMATCHED. A NID found in "ours" yet reported unresolved
means a STALE table (rebuild the emitter AND the nps5 binary, then re-translate), printed as STALE.
Standard library only; game content is never read: the input is a list of public symbol names/NIDs.
"""
import argparse, base64, hashlib, json, os, re, sys

SUFFIX = bytes([0x51, 0x8D, 0x64, 0xA6, 0x35, 0xDE, 0xD8, 0xC1, 0xE6, 0xB0, 0x39, 0xB1, 0xC3, 0xE5, 0x52, 0x30])
_STD = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-"
EXTS = (".c", ".cc", ".cpp", ".h", ".hpp", ".go", ".tsv", ".txt", ".py", ".json")
TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
NID_LIT = re.compile(r'"([A-Za-z0-9+\-]{11})"')
STRIP = ("shim_", "ps4_")
SKIP_DIRS = {".git", "node_modules", "3rdparty", "build", "__pycache__"}


def compute_nid(name):
    d = hashlib.sha1(name.encode() + SUFFIX).digest()[:8][::-1]
    s = base64.b64encode(d).decode().rstrip("=")
    return s.replace("/", "-")  # 64-char alphabet "+-" instead of "+/"


def parse_report(text):
    """-> list of (nid, lib, hint_name or None, full_key)."""
    out, lib = [], "?"
    for line in text.splitlines():
        m = re.match(r"##\s+(\S+)", line)
        if m:
            lib = m.group(1); continue
        m = re.match(r"\s+([A-Za-z0-9+\-]{11})(#\S*)?\s*(?:->\s*(\S+))?\s*(?:relocs=\d+)?\s*$", line)
        if m and (m.group(2) or m.group(3) or "relocs=" in line):
            out.append((m.group(1), lib, m.group(3), m.group(1) + (m.group(2) or "")))
    return out


def _variants(tok):
    yield tok
    for p in STRIP:
        if tok.startswith(p):
            yield tok[len(p):]
    for sfx in ("_nid_postfix",):
        if tok.endswith(sfx):
            yield tok[:-len(sfx)]


def scan_tree(root, source, wanted):
    """-> {nid: [(source, 'relpath:line', via)]} for the wanted NIDs."""
    hits = {}
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            if not fn.endswith(EXTS):
                continue
            path = os.path.join(dp, fn)
            try:
                if os.path.getsize(path) > 8_000_000:
                    continue
                lines = open(path, errors="replace").read().splitlines()
            except OSError:
                continue
            rel = os.path.relpath(path, root)
            for n, line in enumerate(lines, 1):
                for m in NID_LIT.finditer(line):
                    if m.group(1) in wanted:
                        hits.setdefault(m.group(1), []).append((source, "%s:%d" % (rel, n), "nid"))
                for t in TOKEN.findall(line):
                    for v in _variants(t):
                        nid = compute_nid(v)
                        if nid in wanted:
                            hits.setdefault(nid, []).append((source, "%s:%d" % (rel, n), v))
                            break
    return hits


def match(items, roots):
    """items from parse_report, roots = [(source, dir)] -> list of result dicts."""
    wanted = {it[0] for it in items}
    found = {}
    for source, d in roots:
        if d and os.path.isdir(d):
            for nid, hs in scan_tree(d, source, wanted).items():
                found.setdefault(nid, []).extend(hs)
    res = []
    for nid, lib, hint, key in items:
        hs = found.get(nid, [])
        # implementation files first, tests/docs last; literal NIDs (Kyty LIB_FUNC) before name hits
        hs = sorted(hs, key=lambda h: ("/tests/" in h[1] or h[1].startswith("tests/") or "_test." in h[1], h[2] != "nid"))
        # dedupe: keep first 3 per source
        per, kept = {}, []
        for h in hs:
            per[h[0]] = per.get(h[0], 0) + 1
            if per[h[0]] <= 3:
                kept.append(h)
        srcs = {h[0] for h in kept}
        name = hint or next((h[2] for h in kept if h[2] != "nid"), None)
        status = "STALE" if "ours" in srcs else ("MATCH" if kept else "UNMATCHED")
        res.append({"nid": nid, "key": key, "lib": lib, "name": name, "status": status,
                    "hits": [{"source": s, "where": w, "via": v} for s, w, v in kept]})
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("report")
    ap.add_argument("--anyps5"); ap.add_argument("--kyty")
    ap.add_argument("--ours", action="append", default=[])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--fail-unmatched", action="store_true")
    a = ap.parse_args(argv)
    with open(a.report, errors="replace") as f:
        items = parse_report(f.read())
    roots = [("anyps5", a.anyps5), ("kyty", a.kyty)] + [("ours", d) for d in a.ours]
    res = match(items, roots)
    if a.json:
        print(json.dumps(res, indent=1))
    else:
        print("# nid\tlib\tname\tstatus\tsources")
        for r in res:
            print("\t".join([r["nid"], r["lib"], r["name"] or "-", r["status"],
                             "; ".join("%s %s" % (h["source"], h["where"]) for h in r["hits"]) or "-"]))
        c = {}
        for r in res:
            c[r["status"]] = c.get(r["status"], 0) + 1
        print("# %d unresolved: %s" % (len(res), ", ".join("%s %d" % kv for kv in sorted(c.items()))), file=sys.stderr)
    if a.fail_unmatched and any(r["status"] == "UNMATCHED" for r in res):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
