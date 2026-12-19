#!/usr/bin/env python3
"""Summary of the SAROS shader-series A/B (scripts/test-saros-shader-series.sh). Standard library only.

  saros_series_summary.py --runs DIR --lib-a PATH --lib-b PATH [--steady-from S] TAG:ARM ...

ARM is A (the Kyty library without the upstream shader-translator series) or B (the same commit plus the series). Both
arms run the same profile and words; only the library differs. Reads DIR/<tag>/run.json and the run's out log (run.json
logs.out). Prints per run: verdict, peak footprint, the library the run planned (WRONG LIB if it is not the arm's),
live shader/pipeline builds since the start (the last "[psm] live builds" line; a scored run wants 0), CpGaps wall /
commit ms per frame over the steady windows (secs >= --steady-from, default 100: after boot, intro and the first level
load), then per arm the mean plus B against A with the A-A spread as the noise floor. No game content."""
import argparse, json, os, re, sys

GAP = re.compile(r"^CpGaps (?P<secs>\d+)s: frames (?P<frames>\d+) wall (?P<wall>[\d.]+) ms/frame \| commit (?P<commit>[\d.]+)")
LIVE = re.compile(r"\[psm\] live builds 10s: .*?, (\d+) since the start")


def gaps(lines, steady_from):
    w = c = f = n = 0
    for l in lines:
        m = GAP.match(l)
        if not m or int(m["secs"]) < steady_from:
            continue
        fr = int(m["frames"]); f += fr; w += float(m["wall"]) * fr; c += float(m["commit"]) * fr; n += 1
    return dict(windows=n, frames=f, wall=w / f if f else None, commit=c / f if f else None)


def live(lines):
    last = None
    for l in lines:
        m = LIVE.search(l)
        if m:
            last = int(m.group(1))
    return last


def read_lines(path):
    try:
        with open(path, errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        return []


def run_row(runs, tag, arm, steady_from):
    try:
        with open(os.path.join(runs, tag, "run.json")) as f:
            j = json.load(f)
    except (OSError, ValueError):
        return dict(tag=tag, arm=arm, missing=True)
    env = j.get("env") or {}
    lines = read_lines((j.get("logs") or {}).get("out", ""))
    return dict(tag=tag, arm=arm, verdict=j.get("verdict"), rc=j.get("rc"), peak=(j.get("timings") or {}).get("peak_footprint_mib"),
                lib=env.get("NPS5_KYTY_GPU_LIB", ""), gaps=gaps(lines, steady_from), live=live(lines), have_log=bool(lines))


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def fmt(x, nd=2):
    return "n/a" if x is None else ("%.*f" % (nd, x))


def lib_check(r, lib_a, lib_b):
    want = lib_a if r["arm"] == "A" else lib_b
    return "OK" if os.path.realpath(r["lib"] or "/nonexistent") == os.path.realpath(want) else "WRONG LIB (%s)" % (r["lib"] or "none")


def summarize(runs, lib_a, lib_b, steady_from, specs):
    rows = [run_row(runs, t, a, steady_from) for t, a in specs]
    out = ["arm A library: %s" % lib_a, "arm B library: %s" % lib_b, "steady windows: CpGaps at >= %d s" % steady_from]
    for r in rows:
        if r.get("missing"):
            out.append("%s arm %s: NO run.json" % (r["tag"], r["arm"])); continue
        g = r["gaps"]
        out.append("%s arm %s: verdict=%s rc=%s peak_footprint_mib=%s lib %s | live builds since the start %s | wall %s ms/frame (%s fps)"
                   " commit %s ms/frame over %d windows, %d frames%s" % (
                       r["tag"], r["arm"], r["verdict"], r["rc"], r["peak"], lib_check(r, lib_a, lib_b),
                       "n/a (no line)" if r["live"] is None else r["live"], fmt(g["wall"]),
                       fmt(1000.0 / g["wall"], 1) if g["wall"] else "n/a", fmt(g["commit"]), g["windows"], g["frames"],
                       "" if r["have_log"] else " | NO OUT LOG"))
    A = [r for r in rows if r["arm"] == "A" and not r.get("missing")]
    B = [r for r in rows if r["arm"] == "B" and not r.get("missing")]
    ma, mb = mean([r["gaps"]["wall"] for r in A]), mean([r["gaps"]["wall"] for r in B])
    out.append("arm A mean wall %s ms/frame (%d runs); arm B mean wall %s ms/frame (%d runs)" % (fmt(ma), len(A), fmt(mb), len(B)))
    walls = [r["gaps"]["wall"] for r in A if r["gaps"]["wall"]]
    if ma and mb:
        d = 100.0 * (mb - ma) / ma
        noise = 100.0 * abs(walls[0] - walls[1]) / ma if len(walls) >= 2 else None
        out.append("B against A: %+.1f %% wall ms/frame; A-to-A spread %s %% (noise floor)%s" % (
            d, fmt(noise, 1), "" if noise is None else (" -> within noise" if abs(d) <= noise else " -> outside noise")))
    lv = [r for r in A + B if r["live"]]
    out.append("live builds in scored runs: %s" % ("none" if not lv else ", ".join("%s=%d" % (r["tag"], r["live"]) for r in lv)))
    out.append("picture check: open pics/*.png (A against B) and pics/*-AA-control.png (A against A, what a clean pair looks like); "
               "missing geometry, wrong colours, flicker or shimmer in B only = FAIL")
    return "\n".join(out), rows


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--runs", required=True); ap.add_argument("--lib-a", required=True); ap.add_argument("--lib-b", required=True)
    ap.add_argument("--steady-from", type=int, default=100); ap.add_argument("specs", nargs="+")
    a = ap.parse_args(argv)
    specs = []
    for s in a.specs:
        t, _, arm = s.rpartition(":")
        if not t or arm not in ("A", "B"):
            ap.error("%r: expected TAG:A or TAG:B" % s)
        specs.append((t, arm))
    text, _ = summarize(a.runs, a.lib_a, a.lib_b, a.steady_from, specs)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
