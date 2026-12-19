#!/usr/bin/env python3
"""Summary of the SAROS coherent-atomics A/B (scripts/test-saros-coherent.sh). Standard library only.

  saros_coherent_summary.py --runs DIR --lib PATH --lib-sha SHA16 [--steady-from S] TAG:ARM ...

ARM is A (standard profile) or B (persistent culling + the three coherent words). Reads DIR/<tag>/run.json and the
run's out log (run.json logs.out). Prints per run: verdict, peak footprint, the words that prove the arm, CpGaps wall /
commit ms per frame over the steady windows (secs >= --steady-from, default 100: after boot, intro and the first level
load), the "[psm] loops" cut counts, and per arm the mean plus B against A with the A-A spread as the noise floor.
GPU ms/frame needs the GPU_TS capture words, which are not in this library: the line says so. No game content."""
import argparse, json, os, re, sys

GAP = re.compile(r"^CpGaps (?P<secs>\d+)s: frames (?P<frames>\d+) wall (?P<wall>[\d.]+) ms/frame \| commit (?P<commit>[\d.]+)")
LOOPS = re.compile(r"\[psm\] loops: ran out: threads (\d+), swaps (\d+), in (\d+) of (\d+) kernels")
LOOPS_CS = re.compile(r"\[psm\] loops:\s+cs \S+ ran out: threads (\d+)")
WORDS = ("KYTY_INDIRECT_COHERENT", "KYTY_COHERENT_BDA_ATOMIC", "KYTY_COHERENT_BUFFER_ATOMIC", "NPS5_PSM_LOOP_COUNT", "NPS5_SELF_MEM_LIMIT_MB")


def ptc(env):
    m = re.search(r"r\.Nanite\.PersistentThreadsCulling=(\d)", env.get("NPS5_UECVAR_SET", ""))
    return m.group(1) if m else "?"


def gaps(lines, steady_from):
    w = c = f = n = 0
    for l in lines:
        m = GAP.match(l)
        if not m or int(m["secs"]) < steady_from:
            continue
        fr = int(m["frames"]); f += fr; w += float(m["wall"]) * fr; c += float(m["commit"]) * fr; n += 1
    return dict(windows=n, frames=f, wall=w / f if f else None, commit=c / f if f else None)


def loops(lines):
    last, cut_kernels = None, 0
    for l in lines:
        m = LOOPS.search(l)
        if m:
            last = tuple(int(x) for x in m.groups())
        m = LOOPS_CS.search(l)
        if m and int(m.group(1)) > 0:
            cut_kernels += 1
    return last, cut_kernels


def read_lines(path):
    try:
        with open(path, errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        return []


def run_row(runs, tag, arm, steady_from):
    d = os.path.join(runs, tag)
    try:
        with open(os.path.join(d, "run.json")) as f:
            j = json.load(f)
    except (OSError, ValueError):
        return dict(tag=tag, arm=arm, missing=True)
    env = j.get("env") or {}
    lines = read_lines((j.get("logs") or {}).get("out", ""))
    lp, cut = loops(lines)
    return dict(tag=tag, arm=arm, verdict=j.get("verdict"), rc=j.get("rc"), peak=(j.get("timings") or {}).get("peak_footprint_mib"),
                ptc=ptc(env), words={k: env.get(k) for k in WORDS}, gaps=gaps(lines, steady_from), loops=lp, cut_kernels=cut,
                have_log=bool(lines))


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def fmt(x, nd=2):
    return "n/a" if x is None else ("%.*f" % (nd, x))


def arm_check(r):
    """The words must prove the arm: A has PTC=0 and none of the coherent words; B has PTC=1 and all three."""
    w = r["words"]; on = [k for k in WORDS[:3] if w.get(k) == "1"]
    if r["arm"] == "A":
        return "OK" if r["ptc"] == "0" and not on else "WRONG ARM (ptc=%s words=%s)" % (r["ptc"], ",".join(on) or "none")
    return "OK" if r["ptc"] == "1" and len(on) == 3 else "WRONG ARM (ptc=%s words=%s)" % (r["ptc"], ",".join(on) or "none")


def summarize(runs, lib, lib_sha, steady_from, specs):
    rows = [run_row(runs, t, a, steady_from) for t, a in specs]
    out = ["LIB sha256_16=%s %s" % (lib_sha, os.path.basename(lib)),
           "GPU ms/frame (GPU_TS): n/a, the capture words are not in this library; CpGaps wall and commit are the speed numbers",
           "steady windows: CpGaps at >= %d s" % steady_from]
    for r in rows:
        if r.get("missing"):
            out.append("%s arm %s: NO run.json" % (r["tag"], r["arm"])); continue
        g = r["gaps"]; lp = r["loops"]
        out.append("%s arm %s: verdict=%s rc=%s peak_footprint_mib=%s %s | wall %s ms/frame (%s fps) commit %s ms/frame over %d windows, %d frames"
                   " | loops ran out: %s, kernels with ran-out threads %d | PTC=%s %s%s" % (
                       r["tag"], r["arm"], r["verdict"], r["rc"], r["peak"], arm_check(r), fmt(g["wall"]),
                       fmt(1000.0 / g["wall"], 1) if g["wall"] else "n/a", fmt(g["commit"]), g["windows"], g["frames"],
                       ("threads %d swaps %d in %d of %d kernels" % lp) if lp else "no line (log missing or word off)",
                       r["cut_kernels"], r["ptc"], " ".join("%s=%s" % (k, v) for k, v in r["words"].items()),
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
    out.append("picture check: open pics/*.png (A against B) and pics/*-AA-control.png (A against A, what a clean pair looks like); "
               "Nanite holes or flicker in B only = FAIL")
    return "\n".join(out), rows


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--runs", required=True); ap.add_argument("--lib", required=True); ap.add_argument("--lib-sha", required=True)
    ap.add_argument("--steady-from", type=int, default=100); ap.add_argument("specs", nargs="+")
    a = ap.parse_args(argv)
    specs = []
    for s in a.specs:
        t, _, arm = s.rpartition(":")
        if not t or arm not in ("A", "B"):
            ap.error("%r: expected TAG:A or TAG:B" % s)
        specs.append((t, arm))
    text, _ = summarize(a.runs, a.lib, a.lib_sha, a.steady_from, specs)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
