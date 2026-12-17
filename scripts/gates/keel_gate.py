#!/usr/bin/env python3
"""keel_gate: the per-title regression gate of project Keel (design 2026-12-11, section 3.3), on two run folders. Python 3, standard library only.

  keel_gate.py CONTROL_RUN CANDIDATE_RUN [--title ID] [--gpu CLASS] [--route R]
               [--subsystem NAME]... | --no-shadow   [--min-compared N]
               [--aa RUN]... [--corr-min X] [--min-pairs N]
               [--wall-tol-pct P] [--no-perf]  [--mem-slack-mib N (default 16)]
               [--conformance FILE] [--conf-cases N] [--unit-tests FILE] [--rehearsal FILE]
               [--allow-diff KEY]... [--json]

CONTROL_RUN: the run of the Kyty runtime (`nps5 run <id> --runtime kyty`, kyty_gpu_psm.dylib of the same base commit), CANDIDATE_RUN: the same
profile, route and warm cache with `--runtime keel`. A run folder is what `nps5 run` writes (run.json, run.out, run.err, frames/*.bmp).
Nothing is started and nothing is written. One line per rule, then GATE PASS / FAIL / INCOMPLETE.

  ARMS   the candidate's run.json says runtime keel, the control's does not; same title; the two environments differ only in the library,
         the run-specific folders and files (RUN_SPECIFIC below: dump, flight recorder, frame-times log, exit reason, guard, runs and
         userdata dirs, run tag; they differ between any two runs and are listed on the line), and KEEL_* words (the test variable;
         --allow-diff KEY for anything else, said on the line).
  1 shadergate  the candidate's run is judged by shadergate.py `game --release` (0 live compiles, custom-shader counts at the floor); the
         control must pass it too, else the pair proves nothing (INVALID = FAIL). Runs of the Metal renderer (psm) print no `[kk-archive]`
         line: for them the rule reads `[psm] live builds 10s: ... N since the start` (the last one): 0 in both runs, and the candidate has
         no more `[psm] cache: not built` lines than the control.
  2 shadow      the candidate's log lines `[keel-shadow] <subsystem>: <N> compared, <M> mismatches` (written by keel_diag when KEEL_<X>=2):
         every --subsystem present, M = 0 everywhere, N >= --min-compared (default 1000000). --no-shadow: not part of this step (SKIP, no
         effect on the verdict).
  3 picture     frame dumps of both runs paired by present count; the mean luma correlation of the pairs must be >= the A/A value. --aa RUN may be
         given several times: only dumps taken at the same game moment count (the control-class runs, control + A/A, correlate >= 0.5 on them
         by median), and the floor is the worst mean pairwise correlation among the control-class runs on those dumps, minus 0.001.
         Without --aa the floor is --corr-min (default 0.995): at or above it PASS, below it SKIP (timing cannot be told from rendering
         without an A/A run: INCOMPLETE, never a silent pass or a false fail); >= --min-pairs (default 3) pairs.
         The sheet looked at by eye stays a person's step: `nps5 pics CONTROL CANDIDATE --out sheet.png` (printed).
  4 frame time  CpGaps wall ms a frame (median of the windows of >= 20 frames, run.out and run.err), never p50. The candidate may be slower than the
         control by at most max(--wall-tol-pct, the control-vs-A/A difference); default 2 % for PPSA21567 (a hard gate), 5 % otherwise. --no-perf: SKIP
         (a step that the design does not time for this title).
  5 memory      run.json timings.peak_footprint_mib: the candidate's peak not above the control's + the slack: max(--mem-slack-mib, the
         control-vs-A/A difference of the peaks when --aa is given; the reason is on the line: footprint differs between two runs of one library).
         Runs of this rule's frame-time sibling need KYTY_CP_GAP_STATS=1 in BOTH arms (the line says so when the windows are missing).
  6 conformance --conformance FILE holds `N/M` (all of M, M >= --conf-cases, default 288) and --unit-tests FILE ends with a passing line
         (`OK`, `PASSED`, `100% tests passed`).
  7 rehearsal   --rehearsal FILE: the JSON written by scripts/gates/keel_rehearse.py (ok: true) from the candidate's player path.
  8 crash       the candidate's run: verdict not CRASH / FAIL* / ERROR, no crash lines in its logs, no `[RED]` self-memory exit.
A rule with no evidence given is SKIP and makes the gate INCOMPLETE (exit 3), never a pass. Exit codes: 0 PASS, 1 FAIL, 2 usage, 3 INCOMPLETE."""
import importlib.util, json, os, re, statistics, sys

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "..", "nps5lib")
HARD_TITLES = ("PPSA21567",)                 # ASTRO: not slower than the control is a hard gate
SHADOW = re.compile(r"\[keel-shadow\] (\w+): (\d+) compared, (\d+) mismatches")
CRASH = re.compile(r"^(?:\[RED\] self memory limit|.*\b(?:SIGSEGV|SIGBUS|SIGABRT|SIGILL)\b|.*\bAssertion failed\b|.*\bfatal error\b)", re.M)
GOOD_VERDICTS = ("DONE_UNTIL", "DONE_FIXED", "TIMEOUT")  # any other run.json verdict (LOADED_MISMATCH, EARLY_BLACK, ...) fails rule 8
ARM_PATHLIKE = ("NPS5_KYTY_GPU_LIB",)
# Words that name where THIS run writes: they differ between any two runs, and are not the test variable.
RUN_SPECIFIC = ("KYTY_DUMP_DIR", "KYTY_FLIGHTREC_DIR", "KYTY_FRAME_TIMES_LOG", "NPS5_EXIT_REASON", "NPS5_PSM_GUARD_DIR", "NPS5_RUNS_DIR",
                "NPS5_RUN_TAG", "NPS5_USERDATA_DIR")
MEM_SLACK_FLOOR = 16.0                       # MiB: the smallest slack, whatever the A/A runs say (footprint wobbles between runs)
PSM_LIVE = re.compile(r"\[psm\] live builds 10s: .*?, (\d+) since the start")
PSM_CENSUS = re.compile(r"store=\d+ live=(\d+) failed=(\d+)")
PSM_NOT_BUILT = re.compile(r"^\[psm\] cache: not built", re.M)


def _load(name):
    spec = importlib.util.spec_from_file_location("kg_" + name, os.path.join(LIB, name + ".py"))
    m = importlib.util.module_from_spec(spec); sys.modules["kg_" + name] = m
    sys.path.insert(0, LIB)
    try:
        spec.loader.exec_module(m)
    finally:
        sys.path.pop(0)
    return m


def read(path):
    try:
        with open(path, errors="replace") as f: return f.read()
    except OSError:
        return ""


def run_json(d):
    try:
        with open(os.path.join(d, "run.json")) as f: return json.load(f)
    except (OSError, ValueError):
        return {}


def log_text(d):
    return "".join(read(os.path.join(d, n)) + "\n" for n in ("run.out", "run.err"))


class Rule:
    def __init__(self, name, status, detail): self.name, self.status, self.detail = name, status, detail
    def line(self): return "%-14s %-5s %s" % (self.name, self.status, self.detail)


# ---------------------------------------------------------------- ARMS
def check_arms(cd, kd, allow_diff=()):
    cj, kj = run_json(cd), run_json(kd)
    bad = []
    if not cj or not kj: return Rule("arms", "FAIL", "run.json missing in %s" % ("the control" if not cj else "the candidate"))
    if (kj.get("runtime") or {}).get("name") != "keel": bad.append("the candidate did not run with --runtime keel (run.json has no runtime: keel)")
    if (cj.get("runtime") or {}).get("name") == "keel": bad.append("the control ran with --runtime keel")
    if cj.get("title") != kj.get("title"): bad.append("different titles (%s, %s)" % (cj.get("title"), kj.get("title")))
    ce, ke = cj.get("env") or {}, kj.get("env") or {}
    crd, krd = os.path.realpath(cd), os.path.realpath(kd)
    def own(v, rd, raw): return isinstance(v, str) and (v.startswith(rd) or v.startswith(raw.rstrip("/") + "/") or raw.rstrip("/") in v)
    diff, run_specific = [], []
    for k in sorted(set(ce) | set(ke)):
        a, b = ce.get(k), ke.get(k)
        if a == b or k in ARM_PATHLIKE or k.startswith("KEEL_") or k in allow_diff: continue
        if k in RUN_SPECIFIC: run_specific.append(k); continue
        if own(a, crd, cd) and own(b, krd, kd): continue
        if a is not None and b is not None and (a.replace(cd.rstrip("/"), "") == b.replace(kd.rstrip("/"), "")): continue
        diff.append(k)
    if diff: bad.append("the environments differ in %s (not the test variable)" % ", ".join(diff[:8]) + (" ..." if len(diff) > 8 else ""))
    if cj.get("machine") != kj.get("machine"): bad.append("different machine class")
    if bad: return Rule("arms", "FAIL", "; ".join(bad))
    return Rule("arms", "PASS", "control %s / candidate %s on the same profile%s" % (os.path.basename(os.path.normpath(cd)), os.path.basename(os.path.normpath(kd)),
                                                                                  "; allowed differences: " + ",".join(allow_diff) if allow_diff else "") +
                (" (run-specific, ignored: %s)" % ",".join(run_specific) if run_specific else ""))


# ---------------------------------------------------------------- 1 shadergate
def psm_live(text):
    """-> (live builds since the start (the last '[psm] live builds' line) or None, '[psm] cache: not built' lines)"""
    m = PSM_LIVE.findall(text)
    return (int(m[-1]) if m else None), len(PSM_NOT_BUILT.findall(text))


def is_psm(text):
    return "[psm]" in text and "[kk-archive]" not in text


def check_shader_psm(cd, kd):
    (cl, cn), (kl, kn) = psm_live(log_text(cd)), psm_live(log_text(kd))
    if cl is None: return Rule("1 shadergate", "FAIL", "INVALID PAIR: no '[psm] live builds' line in the control: cannot prove 0 live compiles")
    if cl: return Rule("1 shadergate", "FAIL", "INVALID PAIR: the control itself built %d shaders/pipelines live" % cl)
    if kl is None: return Rule("1 shadergate", "FAIL", "no '[psm] live builds' line in the candidate: cannot prove 0 live compiles")
    if kl: return Rule("1 shadergate", "FAIL", "the candidate built %d shaders/pipelines live (control 0)" % kl)
    cen = [tuple(int(x) for x in m) for ln in log_text(kd).splitlines() if ln.startswith("[psm] cache: shaders") for m in PSM_CENSUS.findall(ln)]
    if any(l or f for l, f in cen): return Rule("1 shadergate", "FAIL", "the candidate's '[psm] cache:' census shows live %d / failed %d shaders, pipelines or kernels" % (sum(l for l, _ in cen), sum(f for _, f in cen)))
    if kn > cn: return Rule("1 shadergate", "FAIL", "the candidate has %d '[psm] cache: not built' lines, the control %d" % (kn, cn))
    return Rule("1 shadergate", "PASS", "psm: 0 live builds in both runs; cache 'not built' lines candidate %d, control %d" % (kn, cn))


def check_shader(cd, kd, title, gpu, route):
    if is_psm(log_text(cd)) and is_psm(log_text(kd)): return check_shader_psm(cd, kd)
    sg = _load("shadergate")
    allow_p = os.path.join(sg.ALLOW_DIR, "%s.tsv" % title) if title else None
    try:
        allow = sg.read_allow(allow_p) if allow_p and os.path.isfile(allow_p) else {}
        custom = sg.read_custom(os.path.join(sg.CUSTOM_DIR, title + ".tsv")) if title and os.path.isfile(os.path.join(sg.CUSTOM_DIR, title + ".tsv")) else []
    except (OSError, ValueError) as e:
        return Rule("1 shadergate", "FAIL", "allowlist or floor unreadable: %s" % e)
    cok, clines = sg.judge_game(log_text(cd), allow, custom, gpu, route, True)
    kok, klines = sg.judge_game(log_text(kd), allow, custom, gpu, route, True)
    if not cok:
        return Rule("1 shadergate", "FAIL", "INVALID PAIR: the control itself fails the game gate (%s)" % "; ".join(l.strip() for l in clines if "FAIL:" in l)[:300])
    live = [l.strip() for l in klines if l.strip().startswith("live compiles")]
    if not kok:
        return Rule("1 shadergate", "FAIL", "; ".join(l.strip()[6:] for l in klines if l.startswith("  FAIL:"))[:400])
    return Rule("1 shadergate", "PASS", (live[0] if live else "0 live compiles") + "; custom floors held")


# ---------------------------------------------------------------- 2 shadow
def shadow_counts(text):
    """{subsystem: (compared, mismatches)}: the LAST line of each subsystem (a counter that only grows)."""
    out = {}
    for m in SHADOW.finditer(text): out[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    return out


def check_shadow(kd, subsystems, min_compared, no_shadow):
    if no_shadow: return Rule("2 shadow", "SKIP", "not part of this step (--no-shadow)")
    got = shadow_counts(log_text(kd))
    if not subsystems: subsystems = sorted(got)
    if not subsystems: return Rule("2 shadow", "FAIL", "no [keel-shadow] counters in the candidate's log (run the subsystem in mode 2: KEEL_<X>=2)")
    bad = []
    for s in subsystems:
        if s not in got: bad.append("%s: no counter line" % s); continue
        n, m = got[s]
        if m: bad.append("%s: %d mismatches in %d compared" % (s, m, n))
        elif n < min_compared: bad.append("%s: only %d compared (need %d)" % (s, n, min_compared))
    if bad: return Rule("2 shadow", "FAIL", "; ".join(bad))
    return Rule("2 shadow", "PASS", ", ".join("%s 0/%d" % (s, got[s][0]) for s in subsystems))


# ---------------------------------------------------------------- 3 picture
def correlation(a, b):
    """Pearson correlation of two equally long lists; 1.0 for two equal constant pictures, 0.0 when only one is constant."""
    n = len(a)
    if n == 0 or n != len(b): return 0.0
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a); vb = sum((y - mb) ** 2 for y in b)
    if va == 0 or vb == 0: return 1.0 if va == vb and abs(ma - mb) < 0.5 else 0.0
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) ** 0.5


def picture_pairs(run_a, run_b, max_px=60_000):
    """-> ({(series, count): luma vector} pairs of the two runs' dumps, unreadable pairs). Dumps pair by present count / index and name."""
    pics, bmp = _load("pics"), _load("bmp")
    pairs, _, _ = pics.pair_dumps(pics.list_dumps(pics.dump_dir(run_a)), pics.list_dumps(pics.dump_dir(run_b)))
    out, skipped = {}, 0
    for series, count, pa, pb in pairs:
        try:
            ia, ib = bmp.read_bmp(pa), bmp.read_bmp(pb)
        except (bmp.BmpError, OSError, ValueError):
            skipped += 1; continue
        if (ia.w, ia.h) != (ib.w, ib.h): skipped += 1; continue
        out[(series, count)] = correlation([v for r in bmp.luma(ia, max_px) for v in r], [v for r in bmp.luma(ib, max_px) for v in r])
    return out, skipped


def picture_corr(run_a, run_b, max_px=60_000):
    """-> (list of correlations of the paired dumps, pairs skipped as unreadable)."""
    c, sk = picture_pairs(run_a, run_b, max_px)
    return [c[k] for k in sorted(c, key=lambda k: (k[1], k[0]))], sk


def as_list(aa):
    return [aa] if isinstance(aa, str) else list(aa or [])


def check_picture(cd, kd, aa, corr_min, min_pairs, moment_min=0.5):
    """With A/A runs (--aa, repeatable): the dumps of two runs of one route are not always taken at the same game moment (loads, timing), so a
    dump pair only counts when the control-class runs (control + A/A runs) agree on it themselves (median pairwise correlation >= moment_min:
    'moment-matched'). The floor is the WORST mean pairwise correlation among the control-class runs on those pairs (control-vs-A/A and A/A-vs-A/A,
    so two A/A runs give three pairs) minus 0.001; the candidate's mean correlation with the control on the same pairs must reach it."""
    aas = as_list(aa)
    ck, sk = picture_pairs(cd, kd)
    if len(ck) < min_pairs: return Rule("3 picture", "FAIL", "%d readable dump pairs (need %d; %d unreadable or differently sized)" % (len(ck), min_pairs, sk))
    cs_all = [ck[k] for k in sorted(ck, key=lambda k: (k[1], k[0]))]
    if aas:
        runs = [cd] + aas
        pw = {}
        for i in range(len(runs)):
            for j in range(i + 1, len(runs)):
                pw[(i, j)] = picture_pairs(runs[i], runs[j])[0]
        keys = sorted(set(ck).intersection(*[set(v) for v in pw.values()]), key=lambda k: (k[1], k[0]))
        if len(keys) < min_pairs: return Rule("3 picture", "FAIL", "the A/A run pairs with the control in %d dumps only (need %d)" % (len(keys), min_pairs))
        match = [k for k in keys if statistics.median(v[k] for v in pw.values()) >= moment_min]
        if len(match) < min_pairs:
            return Rule("3 picture", "SKIP", "only %d of %d dumps are moment-matched (the control-class runs correlate < %.2f on the rest: they were taken at different game moments), need %d: cannot judge the picture; sheet: nps5 pics %s %s --out sheet.png" % (len(match), len(keys), moment_min, min_pairs, cd, kd))
        means = {pr: sum(v[k] for k in match) / len(match) for pr, v in pw.items()}
        worst = min(means.values())
        floor = worst - 0.001
        src = "worst control-class pair %.4f over %d moment-matched dumps of %d (%d A/A run%s) - 0.001" % (worst, len(match), len(keys), len(aas), "s" if len(aas) > 1 else "")
        cs = [ck[k] for k in match]
        mean = sum(cs) / len(cs)
    else:
        mean = sum(cs_all) / len(cs_all); cs = cs_all
        floor, src = corr_min, "--corr-min"
        if mean < floor:
            return Rule("3 picture", "SKIP", "mean correlation %.4f over %d pairs is below %.4f, but without an A/A run (--aa) timing differences cannot be told from rendering; worst pair %.4f; sheet: nps5 pics %s %s --out sheet.png" % (mean, len(cs), floor, min(cs), cd, kd))
    tail = "mean correlation %.4f over %d pairs (worst %.4f), floor %.4f (%s); sheet by eye: nps5 pics %s %s --out sheet.png" % (mean, len(cs), min(cs), floor, src, cd, kd)
    return Rule("3 picture", "PASS" if mean >= floor else "FAIL", tail)


# ---------------------------------------------------------------- 4 frame time
def wall_ms(d, min_frames=20):
    an = _load("analyze")
    w = [g["wall"] for g in an.cpgaps(log_text(d).splitlines()) if g["frames"] >= min_frames]
    return statistics.median(w) if w else None, len(w)


def check_perf(cd, kd, title, tol_pct, no_perf, aa):
    if no_perf: return Rule("4 frame time", "SKIP", "not timed for this title and step (--no-perf)")
    cw, cn = wall_ms(cd); kw, kn = wall_ms(kd)
    if cw is None or kw is None:
        side = "control" if cw is None else "candidate"
        gap = ((run_json(cd if cw is None else kd).get("env") or {}).get("KYTY_CP_GAP_STATS"))
        hint = "" if gap == "1" else "; KYTY_CP_GAP_STATS is %s there: set KYTY_CP_GAP_STATS=1 in BOTH arms" % ("not set" if gap is None else gap)
        return Rule("4 frame time", "FAIL", "no CpGaps windows of >= 20 frames in the %s run%s" % (side, hint))
    hard = title in HARD_TITLES
    tol = tol_pct if tol_pct is not None else (2.0 if hard else 5.0)
    noise = 0.0
    for r in as_list(aa):
        aw, an_ = wall_ms(r)
        if aw: noise = max(noise, abs(aw - cw) / cw * 100)
    allowed = max(tol, noise)
    delta = (kw - cw) / cw * 100
    ok = delta <= allowed
    return Rule("4 frame time", "PASS" if ok else "FAIL",
                "CpGaps wall %.2f ms/frame (%d windows) vs control %.2f (%d): %+.1f %%, allowed +%.1f %%%s%s" % (kw, kn, cw, cn, delta, allowed, " (A/A noise %.1f %%)" % noise if noise else "", " [HARD GATE: ASTRO not slower]" if hard and not ok else ""))


# ---------------------------------------------------------------- 5 memory
def peak(d):
    v = (run_json(d).get("timings") or {}).get("peak_footprint_mib")
    return float(v) if isinstance(v, (int, float)) else None


def check_memory(cd, kd, slack, aa=None):
    c, k = peak(cd), peak(kd)
    if c is None or k is None: return Rule("5 memory", "FAIL", "no peak_footprint_mib in the %s run.json" % ("control" if c is None else "candidate"))
    why = ""
    for r in as_list(aa):
        a = peak(r)
        if a is None: return Rule("5 memory", "FAIL", "no peak_footprint_mib in the A/A run.json")
        spread = abs(a - c)
        if spread > slack: slack, why = spread, " (slack = the control-vs-A/A spread %.0f MiB: footprint differs between two runs of one library)" % spread
    return Rule("5 memory", "PASS" if k <= c + slack else "FAIL", "peak %.0f MiB vs control %.0f MiB (%+.0f, allowed +%.0f)%s" % (k, c, k - c, slack, why))


# ---------------------------------------------------------------- 6 conformance, 7 rehearsal, 8 crash
def check_conformance(conf, conf_cases, unit):
    if not conf or not unit:
        return Rule("6 conformance", "SKIP", "no %s given (--conformance FILE, --unit-tests FILE)" % ("conformance file" if not conf else "unit-test file"))
    bad = []
    t = read(conf); m = re.findall(r"(\d+)\s*/\s*(\d+)", t)
    if not m: bad.append("conformance file has no N/M line")
    else:
        n, tot = int(m[-1][0]), int(m[-1][1])
        if n != tot: bad.append("conformance %d/%d" % (n, tot))
        elif tot < conf_cases: bad.append("conformance ran %d cases, need %d" % (tot, conf_cases))
    u = [l for l in read(unit).splitlines() if l.strip()]
    if not u or not re.search(r"^(OK\b|PASSED\b|100% tests passed)|\bPASSED\b", u[-1]): bad.append("unit tests: last line is %r" % (u[-1][:60] if u else ""))
    return Rule("6 conformance", "FAIL" if bad else "PASS", "; ".join(bad) if bad else "conformance %s, unit tests passing" % (m[-1][0] + "/" + m[-1][1]))


def check_rehearsal(path):
    if not path: return Rule("7 rehearsal", "SKIP", "no --rehearsal FILE (scripts/gates/keel_rehearse.py)")
    try:
        d = json.loads(read(path))
    except ValueError:
        return Rule("7 rehearsal", "FAIL", "%s is not JSON" % path)
    return Rule("7 rehearsal", "PASS" if d.get("ok") is True else "FAIL", "; ".join("%s: %s" % (s.get("name"), s.get("detail", "")) for s in d.get("stages", []) if not s.get("ok"))[:300] or "player path ok (%d stages)" % len(d.get("stages", [])))


def check_crash(kd):
    j = run_json(kd); v = str(j.get("verdict") or "")
    bad = []
    if v and v not in GOOD_VERDICTS: bad.append("verdict %s" % v)
    if not v: bad.append("no verdict in run.json")
    m = CRASH.search(log_text(kd))
    if m: bad.append("log line: %s" % m.group(0).strip()[:100])
    return Rule("8 crash", "FAIL" if bad else "PASS", "; ".join(bad) if bad else "verdict %s, no crash lines" % v)


# ---------------------------------------------------------------- driver
def judge(cd, kd, o):
    title = o.get("title") or run_json(kd).get("title")
    rules = [check_arms(cd, kd, o.get("allow_diff", ())), check_shader(cd, kd, title, o.get("gpu"), o.get("route")),
             check_shadow(kd, o.get("subsystem", []), o.get("min_compared", 1_000_000), o.get("no_shadow", False)),
             check_picture(cd, kd, o.get("aa"), o.get("corr_min", 0.995), o.get("min_pairs", 3)),
             check_perf(cd, kd, title, o.get("wall_tol_pct"), o.get("no_perf", False), o.get("aa")),
             check_memory(cd, kd, o.get("mem_slack_mib", MEM_SLACK_FLOOR), o.get("aa")),
             check_conformance(o.get("conformance"), o.get("conf_cases", 288), o.get("unit_tests")),
             check_rehearsal(o.get("rehearsal")), check_crash(kd)]
    required_skip = [r for r in rules if r.status == "SKIP" and not r.detail.startswith(("not part", "not timed"))]
    verdict = "FAIL" if any(r.status == "FAIL" for r in rules) else "INCOMPLETE" if required_skip else "PASS"
    return verdict, rules


def parse(argv):
    o, pos, i = {"subsystem": [], "allow_diff": []}, [], 0
    val = {"--title": ("title", str), "--gpu": ("gpu", str), "--route": ("route", str), "--min-compared": ("min_compared", int), 
           "--corr-min": ("corr_min", float), "--min-pairs": ("min_pairs", int), "--wall-tol-pct": ("wall_tol_pct", float), "--mem-slack-mib": ("mem_slack_mib", float),
           "--conformance": ("conformance", str), "--conf-cases": ("conf_cases", int), "--unit-tests": ("unit_tests", str), "--rehearsal": ("rehearsal", str)}
    while i < len(argv):
        a = argv[i]
        if a in val:
            if i + 1 >= len(argv): raise ValueError("%s needs a value" % a)
            k, t = val[a]
            try: o[k] = t(argv[i + 1])
            except ValueError: raise ValueError("%s: bad value %r" % (a, argv[i + 1]))
            i += 1
        elif a == "--aa":
            if i + 1 >= len(argv): raise ValueError("--aa needs a value")
            o.setdefault("aa", []).append(argv[i + 1]); i += 1
        elif a in ("--subsystem", "--allow-diff"):
            if i + 1 >= len(argv): raise ValueError("%s needs a value" % a)
            o["subsystem" if a == "--subsystem" else "allow_diff"].append(argv[i + 1]); i += 1
        elif a in ("--no-shadow", "--no-perf", "--json"): o[a[2:].replace("-", "_")] = True
        elif a.startswith("--"): raise ValueError("unknown option %s" % a)
        else: pos.append(a)
        i += 1
    if len(pos) != 2: raise ValueError("two run folders are required: CONTROL_RUN CANDIDATE_RUN")
    if o.get("no_shadow") and o["subsystem"]: raise ValueError("--no-shadow and --subsystem exclude each other")
    return pos, o


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 0 if argv else 2
    try:
        (cd, kd), o = parse(argv)
    except ValueError as e:
        print("keel_gate: %s" % e, file=sys.stderr); return 2
    for d in (cd, kd):
        if not os.path.isdir(d): print("keel_gate: not a folder: %s" % d, file=sys.stderr); return 2
    verdict, rules = judge(cd, kd, o)
    if o.get("json"):
        print(json.dumps(dict(verdict=verdict, rules=[dict(name=r.name, status=r.status, detail=r.detail) for r in rules]), indent=1))
    else:
        print("keel gate: control %s, candidate %s" % (cd, kd))
        for r in rules: print(r.line())
        print("GATE %s" % verdict)
    return {"PASS": 0, "FAIL": 1, "INCOMPLETE": 3}[verdict]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
