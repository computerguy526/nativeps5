#!/usr/bin/env python3
"""upstream_search: look for prior art in the upstream clones (Kyty, AnyPS5) before a bring-up fix (USER rule 2026-12-18: upstream first).

usage: upstream_search.py TERM [TERM...] [--repo NAME=DIR]... [--title PPSAxxxxx] [--crash crash.txt] [--log stderr.txt]
                          [--max-age-h 24] [--no-fetch] [--top 5] [--json]
For each repo: `git fetch` (read-only) when the last fetch is older than --max-age-h, then `git log --all --grep TERM` (subject/body)
and `git grep TERM` at HEAD (file:line). Prints the top hits (repo, commit, date, subject / file:line). --crash/--log take the search
terms from a report (symbols, exception text, NIDs, imports). Standard library only; writes to a repo only through the fetch.
Default repos: repos/KytyPS5 and repos/AnyPS5 under the workspace root.
"""
import argparse, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))


def _ws():
    if os.environ.get("NPS5_WORKSPACE"):
        return os.environ["NPS5_WORKSPACE"]
    d = HERE
    while d != os.path.dirname(d):  # walk up to the workspace root (the dir holding repos/); works from a worktree too
        if os.path.isdir(os.path.join(d, "repos", "KytyPS5")):
            return d
        d = os.path.dirname(d)
    return os.path.dirname(os.path.dirname(HERE))


WS = _ws()
DEFAULT_REPOS = {"KytyPS5": "repos/KytyPS5", "AnyPS5": "repos/AnyPS5"}
GENERIC = {"abort", "main", "unknown", "none", "error", "exception", "std", "runtime_error"}


def git(repo, *args, timeout=60):
    try:
        p = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout
    except Exception as e:  # missing git / timeout: a search helper never breaks its caller
        return 1, str(e)


def fetch_age_h(repo):
    p = os.path.join(repo, ".git", "FETCH_HEAD")
    return (time.time() - os.path.getmtime(p)) / 3600.0 if os.path.exists(p) else 1e9


def maybe_fetch(repo, max_age_h):
    """-> note string. Fetch only when older than max_age_h; a failed fetch (offline) is a note, not an error."""
    age = fetch_age_h(repo)
    if age <= max_age_h:
        return "fetch skipped (last %.1f h ago)" % age
    rc, out = git(repo, "fetch", "--quiet", "--all", timeout=180)
    return "fetched" if rc == 0 else "fetch FAILED (offline?): " + out.strip()[:80]


def extract_terms(text, title_id=None):
    """Search terms out of a crash.txt / stderr text: symbols, function names, NIDs, error text, title id."""
    t = []
    for pat in (r"^(?:hle_function|host_symbol)[^:\n]*:\s*(\S+)", r"unresolved import (\w+)", r"NID\s+([A-Za-z0-9+\-]{11})",
                r"(?:cxx_exception|objc_exception):\s*(?:std::\w+:\s*)?(.+)$", r"FATAL:\s*(.{8,80})$", r"\b(sce[A-Z]\w{6,})\b"):
        for m in re.finditer(pat, text, re.M):
            v = re.sub(r"\+0x[0-9a-f]+$", "", m.group(1).strip().strip("'\""))
            v = re.sub(r"^shim_(?:aps5_|ps4_)?", "", v)
            if v.startswith(("__pthread", "_pthread", "__abort", "abort", "libsystem")):
                continue
            if len(v) >= 4 and v.lower() not in GENERIC and not re.fullmatch(r"(fn_|0x)[0-9a-f]+", v) and v not in t:
                t.append(v)
    if title_id:
        t.append(title_id)
    return t[:10]


def search_repo(name, repo, terms, top):
    hits = []
    for term in terms:
        rc, out = git(repo, "log", "--all", "-i", "-F", "--grep=" + term, "-n", "%d" % top, "--format=%h%x09%as%x09%s")
        for ln in out.splitlines() if rc == 0 else []:
            c = ln.split("\t", 2)
            if len(c) == 3:
                hits.append({"repo": name, "term": term, "kind": "commit", "commit": c[0], "date": c[1], "subject": c[2]})
        rc, out = git(repo, "grep", "-n", "-I", "-F", "-m", "1", "-e", term, "HEAD", timeout=120)
        for ln in (out.splitlines() if rc == 0 else [])[:top]:
            m = re.match(r"^HEAD:(.+?):(\d+):(.*)$", ln)
            if m:
                hits.append({"repo": name, "term": term, "kind": "source", "file": m.group(1), "line": int(m.group(2)), "text": m.group(3).strip()[:100]})
    return hits


def search(terms, repos=None, max_age_h=24.0, fetch=True, top=5):
    """-> {"terms": [...], "notes": [...], "hits": [...]} (commits first, then source; at most 2*top per repo)."""
    repos = repos or {n: (p if os.path.isabs(p) else os.path.join(WS, p)) for n, p in DEFAULT_REPOS.items()}
    res = {"terms": list(terms), "notes": [], "hits": []}
    for name, repo in repos.items():
        if not os.path.isdir(repo):
            res["notes"].append("%s: no clone at %s" % (name, repo))
            continue
        if fetch:
            res["notes"].append("%s: %s" % (name, maybe_fetch(repo, max_age_h)))
        h = search_repo(name, repo, list(terms), top)
        h.sort(key=lambda x: (list(terms).index(x["term"]), x["kind"] != "commit"))  # earlier terms (symbols, messages) first; title id last
        res["hits"] += h[:top * 2]
    return res


def render(res):
    out = ["upstream search terms: " + (", ".join(res["terms"]) or "(none)")] + ["  note: " + n for n in res["notes"]]
    for h in res["hits"]:
        if h["kind"] == "commit":
            out.append("  %s %s %s  %s  [%s]" % (h["repo"], h["commit"], h["date"], h["subject"], h["term"]))
        else:
            out.append("  %s %s:%d  %s  [%s]" % (h["repo"], h["file"], h["line"], h["text"], h["term"]))
    if not res["hits"]:
        out.append("  no hits")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("terms", nargs="*")
    ap.add_argument("--repo", action="append", default=[], help="NAME=DIR")
    ap.add_argument("--title"); ap.add_argument("--crash"); ap.add_argument("--log")
    ap.add_argument("--max-age-h", type=float, default=24.0); ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--top", type=int, default=5); ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    txt = "".join(open(p, errors="replace").read() for p in (a.crash, a.log) if p and os.path.exists(p))
    terms = list(a.terms) + (extract_terms(txt, a.title) if (txt or a.title) else [])
    res = search(terms, dict(r.split("=", 1) for r in a.repo) or None, a.max_age_h, not a.no_fetch, a.top)
    print(json.dumps(res, indent=1) if a.json else render(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
