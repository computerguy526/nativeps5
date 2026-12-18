#!/usr/bin/env python3
"""bringup_lint: one PASS / WARN / FAIL table right after translate / analyze, before any title run.

usage: bringup_lint.py [LABEL] [--bringup-dir DIR] [--analyze F] [--hle-report F] [--translate-log F]
                       [--dump DIR] [--modules-file F] [--eboot F] [--profile F]... [--play-script F]...
                       [--env F]... [--log F]... [--detect PATH]... [--allow WORD]... [--anyps5 DIR] [--kyty DIR] [--ours DIR]...
                       [--json] [--top N]
exit 0 = PASS, 1 = WARN, 2 = FAIL  (a check without input is SKIP and does not change the exit code)

Works for PS5 titles (ps5recomp / nps5: analyze + hle_report as in a bring-up dir) and PS4 titles (ps4-recomp analyze,
sm/build-*/hle_report.txt, translate log "Linked module" lines). Standard library only. Reads symbol names, NIDs,
switch names and counts: no game content (an eboot is only read for its process-parameter block: sizes).

Checks
  opcodes   FAIL on any unsupported mnemonic of the analyze text ("Missing Instructions Requiring Lifter Implementation"
            ranking, or "Missing / Unsupported: N"); each mnemonic with count (+ addresses when the text lists sites); the
            known handled flags (-cet-nop, -mwaitx-pause) are named. A profile that carries -allow-unsupported is called out.
  nids      unresolved imports of the hle_report through nid_match: MATCH (AnyPS5 / Kyty / ours file:line = port candidate),
            STALE (already in our tree: rebuild BOTH binaries, delete the stamp, re-translate) = FAIL, UNMATCHED; top libs.
  modules   modules shipped in the dump (sce_module/*, loose prx at the root, or a hlescan "== path:" list) vs the
            modules the translator linked (DT_NEEDED of the hle_report, "Linked module X" lines of the translate log):
            WARN for a shipped module nothing links (never loaded).
  memory    flexible memory from the eboot's process-parameter block, the direct-memory need (direct-memory API imports,
            "wanted X, total Y" lines of run logs) against the profile's PS4_DIRECT_MEM_SIZE / the default.
  profile   FAIL when a test-only word (PS4_BACKGROUND_WINDOW, PS4_HOST_PAD=0, PS4_PAD_SCRIPT, NPS5_UNRESOLVED_RET0, ...)
            sits in a title profile or a play script; WARN when the renderer is forced to Metal 3 (PS4_GNM_METAL=3, a
            "backend metal3" log line) or a pad word is gated off. --allow WORD exempts a word (bring-up phase).
  patterns  WARN when a pattern row (patterns/<engine>.tsv) applies to the detected engines / middleware (tools/engine_detect.py
            over the bring-up dir, the dump and --detect PATH) and the profile neither sets its word nor opts out
            (`pattern_optout <engine|KEY>` in game.tsv), unless NPS5_PATTERNS applies pattern rows automatically.
"""
import argparse, glob, importlib.util, json, os, re, struct, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import nid_match  # noqa: E402

PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"
RANK = {SKIP: 0, PASS: 0, WARN: 1, FAIL: 2}

# --- opcodes ---------------------------------------------------------------------------------------------------
OP_FLAGS = {"ENDBR64": "-cet-nop", "ENDBR32": "-cet-nop", "MONITORX": "-mwaitx-pause", "MWAITX": "-mwaitx-pause"}


def parse_analyze(text):
    """-> dict(missing=int|None, ops={mnemonic: count}, sites={mnemonic: [addr]}, imports=str|None)"""
    out = {"missing": None, "ops": {}, "sites": {}, "imports": None}
    m = re.search(r"Missing\s*/\s*Unsupported:\s*(\d+)\s+instructions", text)
    if m:
        out["missing"] = int(m.group(1))
    in_rank = False
    for line in text.splitlines():
        if "Missing Instructions Requiring Lifter Implementation" in line:
            in_rank = True; continue
        if in_rank:
            m = re.match(r"\s*\[\s*\d+\s*\]\s+([A-Za-z0-9_.]+)\s+(\d+)\b", line)
            if m:
                out["ops"][m.group(1).upper()] = int(m.group(2)); continue
            if line.strip() and not line.lstrip().startswith(("Rank", "-", "=")):
                in_rank = False
        m = re.match(r"\s*(0x[0-9a-fA-F]+)[:\s]+.*\b(unsupported|missing)\b.*?\b([A-Z][A-Z0-9]{3,})\b", line)
        if m:
            out["sites"].setdefault(m.group(3), []).append(m.group(1))
    m = re.search(r"HLE imports:\s*(.+)", text)
    if m:
        out["imports"] = m.group(1).strip()
    return out


def check_opcodes(analyze_text, profile_texts):
    if analyze_text is None:
        return SKIP, "no analyze output (pass --analyze or --bringup-dir)", []
    a = parse_analyze(analyze_text)
    n = a["missing"]
    allow = any("-allow-unsupported" in t for t in profile_texts)
    if not n and not a["ops"]:
        det = []
        if allow:
            det.append("profile carries -allow-unsupported: harmless now (list empty) but it hides a late-found form")
        return PASS, "0 unsupported opcodes", det
    det = []
    for op, c in sorted(a["ops"].items(), key=lambda kv: -kv[1]):
        sites = a["sites"].get(op)
        f = OP_FLAGS.get(op)
        det.append("%s x%d%s%s" % (op, c, " at " + ",".join(sites) if sites else "", "  (handled by %s: the profile must carry it)" % f if f else ""))
    if allow:
        det.append("-allow-unsupported is the only reason the build passes: these sites trap when reached (lift the opcode before play)")
    return FAIL, "%s unsupported instruction(s), %d mnemonic(s)" % (n if n is not None else "?", len(a["ops"])), det


# --- NIDs ------------------------------------------------------------------------------------------------------
def check_nids(report_text, roots, top):
    if report_text is None:
        return SKIP, "no hle_report (pass --hle-report or --bringup-dir)", []
    items = nid_match.parse_report(report_text)
    if not items:
        return PASS, "0 unresolved imports", []
    live = [(s, d) for s, d in roots if d and os.path.isdir(d)]
    res = nid_match.match(items, live)
    c = {}
    for r in res:
        c[r["status"]] = c.get(r["status"], 0) + 1
    libs = {}
    for r in res:
        libs[r["lib"]] = libs.get(r["lib"], 0) + 1
    det = ["libs: " + ", ".join("%s %d" % kv for kv in sorted(libs.items(), key=lambda kv: -kv[1])[:top])]
    for st in ("STALE", "MATCH", "UNMATCHED"):
        rows = [r for r in res if r["status"] == st]
        for r in rows[:top]:
            where = "; ".join("%s %s" % (h["source"], h["where"]) for h in r["hits"][:2]) or "-"
            det.append("%s %s %s %s" % (st, r["nid"], r["name"] or "-", where))
        if len(rows) > top:
            det.append("%s ... %d more" % (st, len(rows) - top))
    summ = "%d unresolved: %s" % (len(res), ", ".join("%s %d" % (k, c[k]) for k in ("MATCH", "STALE", "UNMATCHED") if k in c))
    if not live:
        det.insert(0, "no source trees given/found (--anyps5/--kyty/--ours): everything shows UNMATCHED")
    if c.get("STALE"):
        det.append("STALE = a shim for it exists in our tree yet the report lists it unresolved: rebuild BOTH the translator and the nps5 binary, delete the stamp, re-translate")
        return FAIL, summ, det
    return WARN, summ, det


# --- modules ---------------------------------------------------------------------------------------------------
def _norm(n):
    n = os.path.basename(n.strip()).lower()
    return re.sub(r"\.(prx|sprx|dll)$", "", n)


def shipped_modules(dump=None, modules_file=None):
    names = set()
    if dump and os.path.isdir(dump):
        for pat in ("*.prx", "*.sprx", os.path.join("sce_module", "*.prx"), os.path.join("sce_module", "*.sprx")):
            names |= {_norm(p) for p in glob.glob(os.path.join(dump, pat))}
    if modules_file and os.path.isfile(modules_file):
        with open(modules_file, errors="replace") as f:
            for line in f:
                m = re.match(r"==\s*(\S+\.s?prx)", line)
                if m:
                    names.add(_norm(m.group(1)))
    return names


def linked_modules(report_text, translate_log):
    names = set()
    if report_text:
        m = re.search(r"^DT_NEEDED:\n((?:[ \t]+\S+\n)+)", report_text, re.M)
        if m:
            names |= {_norm(x) for x in m.group(1).split()}
    if translate_log:
        names |= {_norm(m.group(1)) for m in re.finditer(r"Linked module\s+(\S+)", translate_log)}
    return names


def check_modules(shipped, linked, have_input):
    if not have_input:
        return SKIP, "no module list (pass --dump DIR or --modules-file)", []
    if not shipped:
        return PASS, "no modules shipped beside the eboot", []
    if not linked:
        return WARN, "%d module(s) shipped but no linked-module list to compare (hle_report DT_NEEDED / translate log)" % len(shipped), sorted(shipped)
    never = sorted(shipped - linked)
    if never:
        return WARN, "%d of %d shipped module(s) never loaded by the translation" % (len(never), len(shipped)), ["never loaded: " + ", ".join(never)]
    return PASS, "all %d shipped module(s) are linked" % len(shipped), sorted(shipped)


# --- memory ----------------------------------------------------------------------------------------------------
PT_LOAD, PT_SCE_PROCPARAM = 1, 0x61000001


def procparam_flex_bytes(path):
    """Best effort: flexible memory size from the ELF process-parameter block. -> (flex_bytes|None, sdk|None, why)"""
    try:
        with open(path, "rb") as f:
            d = f.read(4096)
            base, selfseg = 0, None
            if d[:4] == b"\x4f\x15\x3d\x1d":   # SELF: ELF header after the segment table; data at the table's offsets
                nseg = struct.unpack_from("<H", d, 0x18)[0]
                if nseg > 64:
                    return None, None, "SELF header not understood"
                selfseg = [struct.unpack_from("<QQQQ", d, 0x20 + 0x20 * i) for i in range(nseg)]
                base = 0x20 + 0x20 * nseg
                f.seek(base); d = f.read(4096)
            if d[:4] != b"\x7fELF":
                return None, None, "not an ELF/SELF"
            phoff, = struct.unpack_from("<Q", d, 0x20)
            phentsize, phnum = struct.unpack_from("<HH", d, 0x36)
            f.seek(base + phoff); ph = f.read(phentsize * phnum)
            segs, pp = [], None
            for i in range(phnum):
                t, _fl, off, va, _pa, fsz, _msz, _al = struct.unpack_from("<IIQQQQQQ", ph, i * phentsize)
                if selfseg is not None and t != PT_SCE_PROCPARAM:
                    ent = [e for e in selfseg if (e[0] >> 20) & 0xFFF == i and e[0] & 0x800]
                    if not ent:
                        continue
                    if ent[0][0] & 0x8:
                        if t in (PT_LOAD, PT_SCE_PROCPARAM):
                            return None, None, "SELF segments are compressed: unwrap the eboot first"
                        continue
                    off = ent[0][1]
                if t == PT_LOAD:
                    segs.append((va, off, fsz))
                elif t == PT_SCE_PROCPARAM:
                    pp = (va, fsz)

            def read_va(va, n):
                for v, o, s in segs:
                    if v <= va and va + n <= v + s:
                        f.seek(o + va - v); return f.read(n)
                return None
            if not pp:
                return None, None, "no process-parameter segment"
            b = read_va(pp[0], min(pp[1], 128) or 128) or b""
            if len(b) < 80:
                return None, None, "process-parameter block too short"
            magic = struct.unpack_from("<I", b, 8)[0]
            sdk = struct.unpack_from("<Q", b, 16)[0]
            mem_ptr = struct.unpack_from("<Q", b, 64)[0]
            if not mem_ptr:
                return None, sdk, "no memory-parameter block"
            mp = read_va(mem_ptr, 24)
            if not mp:
                return None, sdk, "memory-parameter block not mapped"
            fptr = struct.unpack_from("<Q", mp, 16)[0]
            v = read_va(fptr, 8) if fptr else None
            return (struct.unpack("<Q", v)[0] if v else None), sdk, "magic %08x" % magic
    except (OSError, struct.error) as e:
        return None, None, "unreadable (%s)" % e


UNIT = {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30}


def parse_size(s):
    m = re.match(r"^\s*(\d+)\s*([kKmMgG]?)[iI]?[bB]?\s*$", s or "")
    return int(m.group(1)) * UNIT[m.group(2).lower()] if m else None


WANTED = re.compile(r"wanted[: ]+(\d+)\s*(MiB|GiB|KiB|bytes)?[, ]+(?:only\s+)?(\d+)\s*(MiB|GiB|KiB|bytes)?\s*total", re.I)
_U2 = {"mib": 1 << 20, "gib": 1 << 30, "kib": 1 << 10, "bytes": 1, None: 1 << 20}
DIRECT_API = re.compile(r"DirectMemory|AmmGive|AmprAmm", re.I)
DEFAULT_DIRECT_MIB = 5376   # observed default direct-memory total of the runtime (wv10: 5376 MiB)


def check_memory(eboot, env, logs, report_text):
    det, status = [], PASS
    flex = None
    if eboot:
        flex, sdk, why = procparam_flex_bytes(eboot)
        det.append("procparam: flexible memory %s, sdk %s (%s)" % ("%d MiB" % (flex >> 20) if flex else "unknown", "0x%x" % sdk if sdk else "?", why))
    want = parse_size(env.get("PS4_DIRECT_MEM_SIZE"))
    uses = bool(report_text and DIRECT_API.search(report_text))
    need = None
    for text in logs:
        for m in WANTED.finditer(text):
            w = int(m.group(1)) * _U2[(m.group(2) or "").lower() or None]
            t = int(m.group(3)) * _U2[(m.group(4) or "").lower() or None]
            if w > t:
                need = max(need or 0, w); det.append("run log: direct memory request of %d MiB failed, only %d MiB total (class M1)" % (w >> 20, t >> 20))
    if need and (not want or want < need):
        status = FAIL
        det.append("set PS4_DIRECT_MEM_SIZE >= %d MiB in the profile (now %s)" % ((need >> 20) + (need >> 20) // 2, env.get("PS4_DIRECT_MEM_SIZE", "unset = default %d MiB" % DEFAULT_DIRECT_MIB)))
    elif uses and not want:
        status = WARN
        det.append("title imports direct-memory / AMM calls and the profile has no PS4_DIRECT_MEM_SIZE: the %d MiB default failed a 3 GB AMM request once; add a row (e.g. 12G) or derive it" % DEFAULT_DIRECT_MIB)
    elif want:
        det.append("profile PS4_DIRECT_MEM_SIZE=%s" % env["PS4_DIRECT_MEM_SIZE"])
    if not eboot and not logs and not report_text:
        return SKIP, "no eboot / log / report to size memory from", []
    return status, ("direct memory need not shown by logs; " if not need else "") + ("flex %d MiB; " % (flex >> 20) if flex else "") + ("uses direct-memory APIs" if uses else "no direct-memory API imports") , det


# --- profile hygiene -------------------------------------------------------------------------------------------
TESTONLY_HARD = {  # word -> value predicate (None = any value) ; wrong in a title profile AND in a play script
    "PS4_BACKGROUND_WINDOW": None, "PS4_HOST_PAD": lambda v: v in ("0", "off", "false"), "PS4_PAD_SCRIPT": None,
    "PS4_PAD_AUTOPRESS": None, "PS4_PAD_AUTOPRESS_UNTIL": None, "NPS5_UNRESOLVED_RET0": None, "PS4_GNM_QUIT_AFTER_S": None,
    "PS4_NO_DIALOGS": None, "PS4_RECOMP_HEADLESS": None, "PS4_AUDIO_NULL": None, "PS4_SCREENSHOT_DIR": None,
    "PS4_SCREENSHOT_EVERY_SEC": None, "PS4_STALL_DUMP_S": None, "NPS5_SCRIPTED_PAD": None,
}
TESTONLY_SOFT = {  # rig words: wrong in a title profile, normal in a play script
    "NPS5_SHOW_FPS": None, "NPS5_HAPTICS": lambda v: v == "0", "NPS5_RUMBLE_SCALE": lambda v: v == "0",
    "NPS5_CRASH_REGDUMP": None, "KYTY_AUDIO_MASTER_VOLUME": None, "PS4_VIBRATION": lambda v: v == "0",
}
PAD_OFF = re.compile(r"PAD", re.I)
OFF = ("0", "off", "false", "no", "none", "disabled")


def read_words(path):
    """-> {word: value} from a game.tsv (env rows), a .env / run env.txt, a profile json ("env"), a shell script (KEY=VAL tokens)."""
    out = {}
    with open(path, errors="replace") as f:
        text = f.read()
    if path.endswith(".json"):
        try:
            j = json.loads(text)
            for k, v in (j.get("env") or {}).items():
                out[k] = str(v)
            return out
        except ValueError:
            pass
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        cols = line.split("\t")
        if cols[0] == "env" and len(cols) > 1:
            m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)$", cols[1])
            if m:
                out[m.group(1)] = m.group(2)
            continue
        if path.endswith(".tsv"):
            continue
        for m in re.finditer(r"(?:^|[\s;&(]|export\s+)([A-Z][A-Z0-9_]{2,})=([^\s;&)]*)", s):
            v = m.group(2).strip("'\"")
            if v.startswith("${") or v.startswith("$("):
                dm = re.match(r"\$\{[A-Za-z_0-9]+:-([^}]*)\}", v)   # ${X:-default}: the default is what a bare run gets
                v = dm.group(1) if dm else v
            out[m.group(1)] = v
    return out


def check_profile(profiles, scripts, logs, allow, envfiles=()):
    if not profiles and not scripts and not logs and not envfiles:
        return SKIP, "no profile / script / log given", []
    det, status = [], PASS
    allow = set(allow)

    def bump(s):
        nonlocal status
        if RANK[s] > RANK[status]:
            status = s
    for kind, files in (("profile", profiles), ("play script", scripts), ("run env", envfiles)):
        for p in files:
            w = read_words(p)
            bad, soft = [], []
            for k, v in sorted(w.items()):
                if k in allow:
                    continue
                for table, dst in ((TESTONLY_HARD, bad), (TESTONLY_SOFT, soft if kind == "profile" else None)):
                    if dst is None or k not in table:
                        continue
                    pred = table[k]
                    if pred is None or pred(v):
                        dst.append("%s=%s" % (k, v if len(v) < 30 else v[:27] + "..."))
            if bad or soft:
                bump(FAIL)
                det.append("FAIL test-only word(s) in %s %s: %s" % (kind, os.path.basename(p), ", ".join(bad + soft)))
            if w.get("PS4_GNM_METAL") == "3":
                bump(WARN); det.append("WARN renderer forced to Metal 3 in %s %s (PS4_GNM_METAL=3): use 4 / automatic" % (kind, os.path.basename(p)))
            gated = ["%s=%s" % (k, v) for k, v in sorted(w.items()) if PAD_OFF.search(k) and v.lower() in OFF and k not in allow
                     and k not in TESTONLY_HARD and k not in TESTONLY_SOFT]
            if gated:
                bump(WARN); det.append("WARN pad gated off in %s %s: %s" % (kind, os.path.basename(p), ", ".join(gated)))
    for p in logs:
        try:
            with open(p, errors="replace") as f:
                t = f.read()
        except OSError:
            continue
        if re.search(r"backend metal3\b", t):
            bump(WARN); det.append("WARN run log %s: renderer started as Metal 3 (backend metal3)" % os.path.basename(p))
    return status, ("%d issue(s)" % len(det)) if det else "clean", det


# --- patterns ---------------------------------------------------------------------------------------------------
def _load(name, *rel):
    path = os.path.join(os.path.dirname(HERE), *rel)
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def profile_rows(path):
    """-> (env words {KEY: value}, engines [name], optouts {word}) of a game.tsv."""
    words, engines, opt = {}, [], set()
    try:
        with open(path, errors="replace") as f: text = f.read()
    except OSError:
        return words, engines, opt
    for line in text.splitlines():
        c = line.split("\t")
        if c[0] == "env" and len(c) > 1 and "=" in c[1]:
            k, _, v = c[1].partition("="); words[k] = v
        elif c[0] == "engines":
            engines += " ".join(c[1:2]).split()
        elif c[0] == "pattern_optout":
            opt |= set(" ".join(c[1:2]).split())
    return words, engines, opt


def check_patterns(profiles, detect_paths, environ=None, registry=None):
    """WARN for each pattern row that applies to what engine_detect finds and that the profile neither sets nor opts out of."""
    pm, ed, g = _load("nps5_patterns", "scripts", "nps5lib", "patterns.py"), _load("nps5_engine_detect", "tools", "engine_detect.py"), \
        _load("nps5_game_pl", "games", "game.py")
    if not (pm and ed and g):
        return SKIP, "patterns / detector not in this tree", []
    paths = [p for p in detect_paths if p and os.path.exists(p)]
    if not paths and not profiles:
        return SKIP, "nothing to detect in", []
    words, declared, opt = {}, [], set()
    for p in profiles:
        w, e, o = profile_rows(p); words.update(w); declared += e; opt |= o
    res = ed.detect(paths) if paths else {"engines": [], "features": []}
    engines = {e: "high" for e in declared}
    for e in res["engines"]:
        if pm.CONF[e["confidence"]] > pm.CONF.get(engines.get(e["engine"]), 0):
            engines[e["engine"]] = e["confidence"]
    if not engines and not res["features"]:
        return SKIP, "no engine or middleware recognised", []
    rows, _ = pm.load(registry, g.parse_when)
    auto = pm.mode(environ) != "off"
    opt |= pm.optouts(type("P", (), {"get": lambda self, k: []})(), environ)
    r = pm.resolve(rows, engines, set(res["features"]), "all", lambda c: True, set(), opt)
    det = []
    for row in r["applied"]:
        if row["key"] in words or auto:
            continue
        det.append("WARN %s=%s (patterns/%s, %s) fits %s but is neither a row of the profile nor opted out (pattern_optout %s): %s" % (
            row["key"], row["value"], row["file"], row["status"], "/".join(sorted(engines)), row["key"], row["reason"][:90]))
    seen = ", ".join("%s(%s)" % kv for kv in sorted(engines.items())) or "-"
    return (WARN if det else PASS), ("%d unapplied pattern row(s); detected %s" % (len(det), seen)) if det else ("detected %s; all pattern rows applied or opted out" % seen), det


# --- driver ----------------------------------------------------------------------------------------------------
def slurp(p):
    if not p or not os.path.isfile(p):
        return None
    with open(p, errors="replace") as f:
        return f.read()


def discover(d):
    """files of a bring-up dir (ps5recomp: analyze_eboot.txt, hle_report.txt, hlescan_modules.txt; ps4: logs/, sm/build-*/)."""
    def first(*pats):
        for pat in pats:
            hits = sorted(glob.glob(os.path.join(d, pat)))
            if hits:
                return hits[-1] if "*" in pat else hits[0]
        return None
    return {
        "analyze": first("analyze_eboot.txt", "analyze*.txt", "analyze.log", "logs/analyze-a*.log", "logs/analyze*.log"),
        "hle": first("hle_report.txt", "sm/build-a/hle_report.txt", "sm/build-*/hle_report.txt", "build/hle_report.txt"),
        "tlog": first("logs/translate-a.log", "logs/translate*.log", "translate.log", "build.log"),
        "modules": first("hlescan_modules.txt"),
        "dump": first("sm/app0"),
    }


def default_roots(a):
    root = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))  # <workspace>/wt/autopilot/tools -> workspace
    ws = os.environ.get("NPS5_WORKSPACE") or root
    rs = [("anyps5", a.anyps5 or os.environ.get("NPS5_LINT_ANYPS5") or os.path.join(ws, "anyps5-arm64", "core")),
          ("kyty", a.kyty or os.environ.get("NPS5_LINT_KYTY") or os.path.join(ws, "repos", "KytyPS5", "src"))]
    ours = a.ours or ([os.environ["NPS5_LINT_OURS"]] if os.environ.get("NPS5_LINT_OURS") else [])
    return rs + [("ours", d) for d in ours]


def lint(a):
    f = discover(a.bringup_dir) if a.bringup_dir else {}
    analyze = slurp(a.analyze or f.get("analyze"))
    hle = slurp(a.hle_report or f.get("hle"))
    tlog = slurp(a.translate_log or f.get("tlog"))
    dump = a.dump or f.get("dump")
    mfile = a.modules_file or f.get("modules")
    logs = [t for t in (slurp(p) for p in a.log) if t]
    profiles = list(a.profile)
    envs = {}
    for p in profiles + list(a.env):
        envs.update(read_words(p))
    rows = []

    def add(name, res):
        rows.append({"check": name, "status": res[0], "summary": res[1], "detail": res[2]})
    add("opcodes", check_opcodes(analyze, [t for t in (slurp(p) for p in profiles) if t] + ([tlog] if tlog else [])))
    add("nids", check_nids(hle, default_roots(a), a.top))
    add("modules", check_modules(shipped_modules(dump, mfile), linked_modules(hle, tlog), bool(dump or mfile)))
    add("memory", check_memory(a.eboot, envs, logs, hle))
    add("profile", check_profile(profiles, a.play_script, a.log, a.allow, a.env))
    add("patterns", check_patterns(profiles, list(a.detect) + [a.bringup_dir, dump]))
    worst = max((RANK[r["status"]] for r in rows), default=0)
    return rows, worst


def render(label, rows):
    out = ["bringup-lint %s" % label, "%-9s %-5s %s" % ("CHECK", "", "RESULT")]
    for r in rows:
        out.append("%-9s %-5s %s" % (r["check"], r["status"], r["summary"]))
        for d in r["detail"]:
            out.append("            %s" % d)
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("label", nargs="?", default="")
    ap.add_argument("--bringup-dir"); ap.add_argument("--analyze"); ap.add_argument("--hle-report"); ap.add_argument("--translate-log")
    ap.add_argument("--dump"); ap.add_argument("--modules-file"); ap.add_argument("--eboot")
    for k in ("profile", "play-script", "env", "log", "allow", "ours", "detect"):
        ap.add_argument("--" + k, action="append", default=[])
    ap.add_argument("--anyps5"); ap.add_argument("--kyty")
    ap.add_argument("--top", type=int, default=6); ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rows, worst = lint(a)
    print(json.dumps({"label": a.label, "exit": worst, "checks": rows}, indent=1) if a.json else render(a.label or a.bringup_dir or "", rows))
    return worst


if __name__ == "__main__":
    sys.exit(main())
