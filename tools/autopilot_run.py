#!/usr/bin/env python3
"""autopilot_run: the auto-retry runner for bring-up (design: work/research/bringup-autopilot-2026-12-18.md 2.4). dry run, and live mode (--live, tools/autopilot_live.py).

usage: autopilot_run.py TITLE --live [--max-runs 4] [--no-launch] [--live-table F] [--state F]   (live: tools/autopilot_live.py)
       autopilot_run.py TITLE --dry-run [--upto RUNTAG] [--runs-dir D] [--applied W=V,...] [--allow-title-scope] [--cap 3]
                        [--hle-report F] [--stamp F] [--registry F] [--json]

Reads the runs of TITLE (tools/autopilot/titles.tsv), classifies the last one (or the one named by --upto, with only the
runs before it as history: a replay) through tools/crash_classify.py, picks a switch from tools/autopilot/switches.tsv
and PRINTS the next run command with the env added. It never runs anything. Live mode is not implemented: `--dry-run`
is required and a run without it is refused (USER/main enables it after reading dry runs).

It stops (STOP, exit 1) at: the first unknown class; a class that needs a code fix; a switch with safe=no; a switch already
applied that still crashes; a title-scope switch without --allow-title-scope; the run cap (default 3 runs in a row of one class).
It refuses (REFUSED, exit 2) when bringup_lint FAILs on the title's bring-up dir or stampcheck says the build is stale
(no stamp = a note only, as in run.sh). Exit 0 = a next command is proposed.
Applied switches of earlier runs: env.txt of a run dir, the title's applied_file (`runtag<TAB>WORD=V WORD=V`, cumulative per
run), or --applied. Standard library only.
"""
import argparse, glob, json, os, sys, types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import crash_classify as C  # noqa: E402
import bringup_lint as L    # noqa: E402
import stampcheck as S      # noqa: E402

def _ws():
    if os.environ.get("NPS5_WORKSPACE"):
        return os.environ["NPS5_WORKSPACE"]
    d = HERE
    while d != os.path.dirname(d):  # the workspace root holds work/bringup (also found from a worktree)
        if os.path.isdir(os.path.join(d, "work", "bringup")):
            return d
        d = os.path.dirname(d)
    return os.path.dirname(os.path.dirname(HERE))


WS = _ws()
TITLES = os.path.join(HERE, "autopilot", "titles.tsv")


def load_titles(path=None):
    t = {}
    for ln in C.read(path or TITLES).splitlines():
        c = ln.split("\t")
        if ln.startswith("#") or len(c) < 7:
            continue
        t[c[0]] = dict(zip(("id", "runs", "bringup", "hle", "stamp", "applied", "cmd"), c))
    return t


def ws(p):
    return None if p in (None, "-", "") else (p if os.path.isabs(p) else os.path.join(WS, p))


def newest_glob(path):
    """A path with * (hle_report*.txt) -> the newest file by mtime (the report of the newest build); a plain path stays."""
    if path and any(ch in path for ch in "*?["):
        hits = glob.glob(path)
        return max(hits, key=os.path.getmtime) if hits else path
    return path


def list_runs(runs_dir):
    out = []
    for n in os.listdir(runs_dir):
        p = os.path.join(runs_dir, n)
        if os.path.isdir(p) and any(os.path.exists(os.path.join(p, f)) for f in ("crash.txt", "stderr.txt")):
            cf = os.path.join(p, "crash.txt")
            out.append((os.path.getmtime(cf if os.path.exists(cf) else os.path.join(p, "stderr.txt")), n, p))
    return [p for _, _, p in sorted(out)]


def read_applied_file(path):
    d = {}
    for ln in C.read(path).splitlines() if path else []:
        if ln.startswith("#") or "\t" not in ln:
            continue
        tag, words = ln.split("\t", 1)
        d[tag] = C.parse_applied(words)
    return d


def lint_gate(title, bringup, hle):
    a = types.SimpleNamespace(bringup_dir=bringup, analyze=None, hle_report=hle, translate_log=None, dump=None, modules_file=None, eboot=None,
                              profile=[], play_script=[], env=[], log=[], allow=[], ours=[], anyps5=None, kyty=None, top=3)
    rows, worst = L.lint(a)
    return worst, ["%s %s: %s" % (r["check"], r["status"], r["summary"]) for r in rows]


def next_tag(runs, base="ap"):
    return "%s%d" % (base, len(runs) + 1)


def env_args(env, cmd):
    pairs = " ".join("--env %s=%s" % kv for kv in sorted(env.items()))
    return cmd.replace("{env}", pairs).replace("{envs}", " ".join("%s=%s" % kv for kv in sorted(env.items())))


def decide(title, a):
    tt = load_titles(a.titles).get(title)
    if not tt:
        return {"verdict": "REFUSED", "why": ["unknown title %s (tools/autopilot/titles.tsv)" % title]}
    runs_dir = a.runs_dir or ws(tt["runs"])
    runs = list_runs(runs_dir)
    if a.upto:
        runs = runs[: [os.path.basename(r) for r in runs].index(a.upto) + 1]
    if not runs:
        return {"verdict": "REFUSED", "why": ["no runs in %s" % runs_dir]}
    out = {"title": title, "last_run": os.path.basename(runs[-1]), "gates": []}
    # ---- gates
    worst, rows = lint_gate(title, ws(tt["bringup"]), a.hle_report or newest_glob(os.path.join(ws(tt["bringup"]), tt["hle"]) if tt["hle"] != "-" else None))
    out["gates"] += ["bringup_lint: " + ("FAIL" if worst == 2 else "WARN" if worst == 1 else "PASS")] + ["  " + r for r in rows]
    if worst == 2:
        return dict(out, verdict="REFUSED", why=["bringup_lint FAILs: fix the lint first (no run is useful on a build it rejects)"])
    stamp = a.stamp or ws(tt["stamp"])
    if stamp:
        code, msgs = S.check_file(stamp)
        out["gates"].append("stampcheck: %s (%s)" % ({0: "current", 2: "STALE", 3: "no stamp"}[code], msgs[0]))
        if code == 2:
            return dict(out, verdict="REFUSED", why=["stale build: " + "; ".join(msgs)])
    else:
        out["gates"].append("stampcheck: no stamp configured for this title (note)")
    # ---- classify the last run, count the classes of the whole history
    rows_reg = C.load_registry(a.registry)
    af = read_applied_file(ws(tt["applied"]))
    applied = {}
    for r in runs:
        applied.update(af.get(os.path.basename(r), {}))
    applied.update(C.parse_applied(a.applied))
    roots = C.default_roots(types.SimpleNamespace(anyps5=None, kyty=None, ours=[]))
    counts, res, seq = {}, None, []
    for i in range(len(runs)):
        ap_i = {}
        for r in runs[: i + 1]:
            ap_i.update(af.get(os.path.basename(r), {}))
        if i == len(runs) - 1:
            ap_i.update(C.parse_applied(a.applied))
        res = C.classify(runs[: i + 1], ap_i, rows_reg, roots)
        counts[res["class"]] = counts.get(res["class"], 0) + 1
        seq.append(res["class"])
    out["classification"] = res
    out["class_counts"] = counts
    act = res["action"]
    why = []
    if res["class"] == "NEW":
        return dict(out, verdict="STOP", why=["unknown class: stop at the first unknown class, hand to a person"])
    fixed = getattr(a, "fixed", None) or {}
    if fixed:  # runs of a class up to its fixed-by-commit tag are history: they do not count towards the cap
        names = [os.path.basename(r) for r in runs]
        seq = [("FIXED" if (c in fixed and fixed[c] in names and i <= names.index(fixed[c]) and i < len(seq) - 1) else c)
               for i, c in enumerate(seq)]
        out["fixed_ignored"] = sum(1 for c in seq if c == "FIXED")
    streak = 0  # the cap counts the trailing runs of one class (a bring-up round), not every run ever of that class
    for c in reversed(seq):
        if c != res["class"]:
            break
        streak += 1
    out["class_streak"] = streak
    if streak >= a.cap:
        why.append("run cap: %d runs in a row of class %s (cap %d)" % (streak, res["class"], a.cap))
        return dict(out, verdict="STOP", why=why)
    if act["kind"] != "switch":
        return dict(out, verdict="STOP", why=["%s needs %s: %s" % (res["class"], "a code fix" if act["kind"] == "code" else "a person", act["text"])])
    reg = act["registry"]
    if not reg or not reg["safe"]:
        return dict(out, verdict="STOP", why=["switch %s is registry safe=no (a person decides): %s" % (act["switch"], act["text"])],
                    would_be=env_args(dict(applied, **dict([act["switch"].split("=", 1)])), tt["cmd"].replace("{tag}", next_tag(runs))))
    if reg["scope"] == "title" and not a.allow_title_scope:
        return dict(out, verdict="STOP", why=["switch %s is title-scope (proven on one title only): pass --allow-title-scope after a person agrees" % act["switch"]])
    if CONF_LOW(res):
        return dict(out, verdict="STOP", why=["confidence low"])
    k, v = act["switch"].split("=", 1)
    env = dict(applied)
    env[k] = v
    return dict(out, verdict="NEXT", why=["class %s (%s): add %s" % (res["class"], res["confidence"], act["switch"])], env_added={k: v},
                command=env_args(env, tt["cmd"].replace("{tag}", next_tag(runs))))


def CONF_LOW(res):
    return res["confidence"] == "low"


def notes_line(title, report, state):
    path = os.path.join(WS, "work", "kyty", "NOTES.md")
    if not os.path.isdir(os.path.dirname(path)):
        return
    line = "%s autopilot live %s: launched %s; stop: %s; applied %s; upstream searches %d\n" % (
        __import__("time").strftime("%F %H:%M"), title, ",".join(report.get("launched", [])) or "none", report.get("stop", "?"),
        ",".join("%s=%s" % kv for kv in sorted(state.d["applied"].items())) or "none", len(report.get("upstream", [])))
    open(path, "a").write(line)


def run_live(a, host=None, search=None, notes=notes_line, poll=5, log=print):
    import autopilot_live as LV
    tt = load_titles(a.titles).get(a.title)
    live = LV.load_live(a.title, a.live_table)
    if not tt or not live:
        print("autopilot_run: %s has no title/live table row" % a.title, file=sys.stderr)
        return 2
    state = LV.State(a.state or os.path.join(ws(tt["bringup"]), "autopilot-state.json"))
    code, rep = LV.live_loop(a.title, sys.modules[__name__], a, live, host or LV.host_from(live["host"]), state,
                             a.runs_dir or ws(tt["runs"]), tt, a.max_runs, not a.no_launch, poll, log, search, notes)
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("title")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--upto"); ap.add_argument("--runs-dir"); ap.add_argument("--applied", default="")
    ap.add_argument("--hle-report"); ap.add_argument("--stamp"); ap.add_argument("--registry", default=C.DEFAULT_REGISTRY)
    ap.add_argument("--allow-title-scope", action="store_true"); ap.add_argument("--cap", type=int, default=3)
    ap.add_argument("--json", action="store_true"); ap.add_argument("--titles")
    ap.add_argument("--live", action="store_true", help="launch runs through the title's real runner (tools/autopilot/live.tsv)")
    ap.add_argument("--max-runs", type=int, default=4); ap.add_argument("--no-launch", action="store_true", help="live plan only: every check, no launch")
    ap.add_argument("--live-table"); ap.add_argument("--state")
    a = ap.parse_args(argv)
    if a.live:
        return run_live(a)
    if not a.dry_run:
        print("autopilot_run: use --dry-run (proposal only) or --live (see tools/autopilot_live.py).", file=sys.stderr)
        return 3
    d = decide(a.title, a)
    if a.json:
        print(json.dumps(d, indent=1, default=str))
    else:
        print("autopilot dry-run %s (last run %s)" % (a.title, d.get("last_run", "?")))
        for g in d.get("gates", []):
            print("  " + g)
        if d.get("classification"):
            print("  " + C.render(d["classification"]).replace("\n", "\n  "))
        print("%s: %s" % (d["verdict"], "; ".join(d.get("why", []))))
        if d.get("would_be"):
            print("  (not auto) the command a person could run: " + d["would_be"])
        if d.get("command"):
            print("  next: " + d["command"])
    return {"NEXT": 0, "STOP": 1, "REFUSED": 2}[d["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
