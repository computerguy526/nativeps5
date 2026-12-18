#!/usr/bin/env python3
"""patterns: engine / middleware rows (patterns/<engine>.tsv) that apply to any title the detector recognises them in.

Resolution order of one run's environment, lowest to highest (games/game.py compose_env):
  preset < hardware defaults < PATTERN rows < the profile's own words (direct_mem_mib, schema keys) < the profile's `env`
  rows < titles/<id>.env ...
so a title row for the same KEY always wins (the pattern row is then reported as `shadowed`). A pattern row is dropped, and
reported, when
  - NPS5_PATTERNS is not on (default OFF: no pattern row is applied at all),
  - its engine is not detected (or below the confidence it asks for), or a `feature:` it requires is missing,
  - the title opted out: `pattern_optout <engine|KEY ...>` in game.tsv or NPS5_PATTERNS_OFF=<engine|KEY,...>,
  - its `when` conditions do not hold, or the profile's env_forbidden refuses it.

NPS5_PATTERNS=1 applies candidate and validated rows; NPS5_PATTERNS=validated only the validated ones.

Detection (tools/engine_detect.py) comes from the profile's `engines <name ...>` row (declared, taken as high confidence)
plus a scan of the game folder when one is known (cached in the scratch dir by file sizes and times).

usage: patterns.py check [DIR]            validate patterns/*.tsv (exit 1 on an error)
       patterns.py list [DIR]             one line per row
       patterns.py resolve TITLE --engines wwise,unity [--features ajm,acm] [--mode 1|validated]   print the rows that would apply
"""
import importlib.util, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PATTERNS_DIR = os.path.join(REPO, "patterns")
ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
CONF = {"low": 1, "medium": 2, "high": 3}
DEFAULT_CONF = "medium"
ENGINE_FILE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
STATUS = re.compile(r"^(candidate|validated-on)((?:\s+[A-Z]{4}\d{5})*)$")
FEATURES = {"ajm", "acm", "ngs2", "audioout2", "audio3d", "avplayer", "np_cppwebapi", "np_webapi", "savedata", "playgo",
            "fios2", "np_toolkit", "ime", "usb_pad", "sysmodule", "playerdata"}


def mode(environ=None):
    """NPS5_PATTERNS -> 'off' | 'all' | 'validated'."""
    v = ((environ if environ is not None else os.environ).get("NPS5_PATTERNS") or "").strip().lower()
    if v in ("", "0", "off", "no", "false"):
        return "off"
    return "validated" if v == "validated" else "all"


def _parse_requires(s):
    """-> (conf, features, error)"""
    conf, feats = None, []
    for w in ([] if s in ("", "-") else s.split(",")):
        m = re.fullmatch(r"conf>=(low|medium|high)", w)
        if m:
            conf = m.group(1); continue
        m = re.fullmatch(r"feature:([a-z0-9_]+)", w)
        if m and m.group(1) in FEATURES:
            feats.append(m.group(1)); continue
        return None, None, "bad requirement %r (conf>=low|medium|high, feature:<%s>)" % (w, "|".join(sorted(FEATURES)))
    return conf, feats, None


def load(directory=None, parse_when=None):
    """-> (rows, errors). A row: dict(engine, key, value, when, conds, reason, conf, features, status, validated, file, line)."""
    d = directory or PATTERNS_DIR
    rows, errs = [], []
    if not os.path.isdir(d):
        return rows, errs
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".tsv"):
            continue
        engine = fn[:-4]
        if engine != "any" and not ENGINE_FILE.match(engine):
            errs.append("%s: bad engine name" % fn); continue
        with open(os.path.join(d, fn), encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                line = line.rstrip("\n")
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                c = line.split("\t")
                where = "%s:%d" % (fn, n)
                if c[0] != "env":
                    errs.append("%s: only env rows are allowed" % where); continue
                if len(c) != 6:
                    errs.append("%s: needs 6 columns (env, KEY=VALUE, when, reason, requires, status), has %d" % (where, len(c))); continue
                k, eq, v = c[1].partition("=")
                if not eq or not ENV_KEY.match(k):
                    errs.append("%s: KEY=VALUE expected" % where); continue
                conds = []
                if parse_when:
                    conds, e = parse_when(c[2])
                    if e:
                        errs.append("%s: %s" % (where, e)); continue
                if not c[3].strip():
                    errs.append("%s: needs a reason" % where); continue
                conf, feats, e = _parse_requires(c[4])
                if e:
                    errs.append("%s: %s" % (where, e)); continue
                m = STATUS.match(c[5].strip())
                if not m:
                    errs.append("%s: status is `candidate [ids]` or `validated-on <ids>`" % where); continue
                ids = m.group(2).split()
                if m.group(1) == "validated-on" and not ids:
                    errs.append("%s: validated-on needs title ids" % where); continue
                if engine == "any" and not feats:
                    errs.append("%s: a row in any.tsv needs a feature: requirement" % where); continue
                rows.append(dict(engine=engine, key=k, value=v, when=c[2], conds=conds or [], reason=c[3], conf=conf, features=feats,
                                 status=m.group(1), validated=ids if m.group(1) == "validated-on" else [], seen=ids,
                                 file=fn, line=n))
    return rows, errs


def present(row, engines, features):
    """Is what the row requires detected? engines: {name: confidence}; features: set. -> (ok, why-not)"""
    if row["engine"] != "any":
        have = engines.get(row["engine"])
        if not have:
            return False, "%s not detected" % row["engine"]
        need = row["conf"] or DEFAULT_CONF
        if CONF[have] < CONF[need]:
            return False, "%s detected only as %s (needs %s)" % (row["engine"], have, need)
    elif row["conf"]:
        pass
    miss = [f for f in row["features"] if f not in features]
    if miss:
        return False, "feature %s not found" % ",".join(miss)
    return True, ""


def resolve(rows, engines, features, md, holds, title_keys=(), optout=(), forbidden=None):
    """Which rows apply. engines {name: conf}, features set, md 'off'|'all'|'validated', holds(conds)->bool,
    title_keys: KEYs the title's own words set (they win), optout: engine names / KEYs, forbidden(key, value)->bool.
    -> dict(applied=[row], dropped=[(row, why)], detected={engine: conf}, features=[...], mode=md)"""
    out = dict(applied=[], dropped=[], detected=dict(engines), features=sorted(features), mode=md)
    seen = {}
    for r in rows:
        why = None
        ok, no = present(r, engines, features)
        if md == "off":
            why = "NPS5_PATTERNS is off"
        elif not ok:
            why = no
        elif r["engine"] in optout or r["key"] in optout or ("%s:%s" % (r["engine"], r["key"])) in optout:
            why = "opted out"
        elif md == "validated" and r["status"] != "validated-on":
            why = "candidate row (NPS5_PATTERNS=validated)"
        elif not holds(r["conds"]):
            why = "when=%s does not hold" % r["when"]
        elif forbidden and forbidden(r["key"], r["value"]):
            why = "refused by env_forbidden"
        elif r["key"] in title_keys:
            why = "shadowed by a title row"
        if why:
            out["dropped"].append((r, why)); continue
        if r["key"] in seen:                     # two engines say the same word: the later file wins, said once
            out["dropped"].append((seen[r["key"]], "replaced by %s" % r["file"]))
            out["applied"].remove(seen[r["key"]])
        seen[r["key"]] = r; out["applied"].append(r)
    return out


def layer(r):
    return "pattern %s [%s]" % (r["engine"], "validated" if r["status"] == "validated-on" else "candidate")


def report_lines(res):
    """Lines for the run log: what was detected, applied, and (only for detected engines) left out."""
    det = ", ".join("%s(%s)" % kv for kv in sorted(res["detected"].items())) or "-"
    lines = ["[nps5-patterns] mode=%s detected=%s features=%s" % (res["mode"], det, ",".join(res["features"]) or "-")]
    for r in res["applied"]:
        lines.append("[nps5-patterns] apply %s=%s (%s:%d, %s)" % (r["key"], r["value"], r["file"], r["line"], r["status"]))
    for r, why in res["dropped"]:
        if res["mode"] != "off" and (r["engine"] in res["detected"] or r["engine"] == "any") and not why.endswith("not detected") and not why.startswith("feature "):
            lines.append("[nps5-patterns] skip %s=%s (%s)" % (r["key"], r["value"], why))
    return lines


# ---------------------------------------------------------------- detection for a title
def _detector():
    path = os.path.join(REPO, "tools", "engine_detect.py")
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location("nps5_engine_detect", path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def _fingerprint(app0):
    parts = []
    for rel in ("eboot.bin", "sce_sys/param.sfo"):
        try:
            st = os.stat(os.path.join(app0, rel)); parts.append("%s:%d:%d" % (rel, st.st_size, int(st.st_mtime)))
        except OSError:
            parts.append(rel + ":-")
    try:
        parts.append("m:%s" % ",".join(sorted(os.listdir(os.path.join(app0, "sce_module")))))
    except OSError:
        pass
    return "|".join(parts)


def detect_for_title(declared, app0=None, scratch=None, tid="x", detector=None):
    """-> (engines {name: conf}, features set, source note). declared: engine names of the profile's `engines` row."""
    engines = {e: "high" for e in declared}
    features, note = set(), "declared"
    if app0 and os.path.isdir(app0):
        det = detector or _detector()
        cache = os.path.join(scratch, "engines-%s.json" % tid) if scratch and os.path.isdir(scratch) else None
        res, fp = None, _fingerprint(app0)
        if cache and os.path.isfile(cache):
            try:
                with open(cache) as f: j = json.load(f)
                if j.get("fp") == fp:
                    res = j["res"]; note = "detected (cached)"
            except (OSError, ValueError, KeyError):
                pass
        if res is None and det:
            res = det.detect([app0]); note = "detected"
            if cache:
                try:
                    with open(cache + ".tmp", "w") as f: json.dump({"fp": fp, "res": res}, f)
                    os.replace(cache + ".tmp", cache)
                except OSError:
                    pass
        if res:
            for e in res["engines"]:
                if CONF[e["confidence"]] > CONF.get(engines.get(e["engine"]), 0):
                    engines[e["engine"]] = e["confidence"]
            features = set(res["features"])
            if declared:
                note += " + declared"
    return engines, features, note


def declared_engines(p):
    out = []
    for c in p.get("engines"):
        out += [w for col in c for w in col.split()]
    return out


def optouts(p, environ=None):
    out = set()
    for c in p.get("pattern_optout"):
        out |= {w for col in c for w in col.split()}
    out |= {w for w in re.split(r"[,\s]+", (environ or os.environ).get("NPS5_PATTERNS_OFF", "")) if w}
    return out


# ---------------------------------------------------------------- CLI
def _game():
    path = os.path.join(REPO, "games", "game.py")
    spec = importlib.util.spec_from_file_location("nps5_game", path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def main(argv):
    if not argv or argv[0] not in ("check", "list", "resolve"):
        print(__doc__); return 64
    g = _game()
    if argv[0] in ("check", "list"):
        rows, errs = load(argv[1] if len(argv) > 1 else None, g.parse_when)
        if argv[0] == "list":
            for r in rows:
                print("%-8s %s=%s\t%s\t%s\t%s" % (r["engine"], r["key"], r["value"][:40], ",".join(r["features"]) or "-", r["status"], " ".join(r["seen"])))
        for e in errs:
            print("patterns: error: " + e)
        print("patterns: %d rows, %d errors" % (len(rows), len(errs)))
        return 1 if errs else 0
    tid = argv[1]
    opt = dict(zip(argv[2::2], argv[3::2]))
    rows, errs = load(None, g.parse_when)
    engines = {e: "high" for e in opt.get("--engines", "").split(",") if e}
    feats = {f for f in opt.get("--features", "").split(",") if f}
    res = resolve(rows, engines, feats, mode({"NPS5_PATTERNS": opt.get("--mode", "1")}), lambda c: True)
    print("\n".join(report_lines(res)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
