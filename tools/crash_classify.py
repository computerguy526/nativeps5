#!/usr/bin/env python3
"""crash_classify: map a crash report (and the log tails of the same run) to a bring-up failure class and a proposed fix.

usage: crash_classify.py PATH [PATH...] [--applied WORD=V,...] [--registry F] [--json] [--anyps5 DIR] [--kyty DIR] [--ours DIR]...
PATH is a run directory (crash.txt, log.jsonl, summary.txt, stderr.txt, env.txt are read when present) or a crash.txt / stderr file.
Several PATHs = successive runs of one bring-up, oldest first: the LAST is classified, the earlier ones only give the
"same guest pc, different fault address every run" evidence (a host pointer, class H1). --applied = switches the run already
carried (also read from env.txt of the run dir); a switch already applied is never proposed again.

Classes (work/research/bringup-autopilot-2026-12-18.md section 1; registry = tools/autopilot/switches.tsv):
  H1 host pointer handed to the guest   H2 guest address used as host pointer   H3 HLE answers wrong for image addresses
  U1 unresolved import                  U2 stale tables (nid_match STALE)       M1 direct memory too small
  W1 write-watch probe fault (AGC)      X1 uncaught C++/ObjC exception           I1 unsupported guest instruction
  D1 guest data abort, garbage pointer  G3 live shader compiles (gate FAIL)  NEW anything else: stop, a person looks.
Output per run: class, confidence (high/medium/low), evidence lines, proposed action (switch to add | code-fix hint | stop),
and whether the action is auto-applicable (registry safe=yes and the switch is not applied yet and confidence >= medium).
Exit code: 0 classified, 1 NEW (unknown). Standard library only; reads report text, no game content.
"""
import argparse, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REGISTRY = os.path.join(HERE, "autopilot", "switches.tsv")
HOST_HEAP_MIN = 0x100000000        # a guest address above 4 GiB that is not mapped: where host heap pointers land
CONF = {"low": 0, "medium": 1, "high": 2}


# ---------------------------------------------------------------- parsing
def parse_crash(text):
    """crash.txt v1 -> dict of the top-level `key: value` lines (first one wins)."""
    d = {}
    for ln in text.splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_ ().\-]*?):\s?(.*)$", ln)
        if m and not ln.startswith(" ") and m.group(1) not in d:
            d[m.group(1)] = m.group(2).strip()
    return d


def hexint(v):
    try:
        return int(str(v).split()[0], 16) if v is not None else None
    except ValueError:
        return None


def read(p, tail=None):
    try:
        with open(p, errors="replace") as f:
            t = f.read()
    except OSError:
        return ""
    return t[-tail:] if tail else t


def load_run(path):
    """-> dict(crash=text, stderr=, log=, summary=, env=dict, name=)."""
    r = {"path": path, "name": os.path.basename(path.rstrip("/")) or path, "crash": "", "stderr": "", "log": "", "summary": "", "env": {}}
    if os.path.isdir(path):
        r["crash"] = read(os.path.join(path, "crash.txt"))
        r["stderr"] = read(os.path.join(path, "stderr.txt"), 600000)
        r["log"] = read(os.path.join(path, "log.jsonl"), 600000) or read(os.path.join(path, "run.out"), 600000)
        r["summary"] = read(os.path.join(path, "summary.txt"))
        for ln in read(os.path.join(path, "env.txt")).splitlines():
            if "=" in ln and re.match(r"^[A-Z][A-Z0-9_]*=", ln):
                k, v = ln.split("=", 1)
                r["env"][k] = v
    else:
        t = read(path)
        r["crash" if t.startswith("nps5 crash report") else "stderr"] = t
    r["fields"] = parse_crash(r["crash"]) if r["crash"] else {}
    return r


def load_registry(path=DEFAULT_REGISTRY):
    rows = []
    for ln in read(path).splitlines():
        if not ln.strip() or ln.startswith("#"):
            continue
        c = ln.split("\t")
        if len(c) >= 6:
            rows.append({"switch": c[0], "class": c[1], "signature": c[2], "safe": c[3] == "yes", "scope": c[4], "reason": c[5]})
    return rows


def find_row(rows, cls, switch):
    for r in rows:
        if r["class"] == cls and (r["switch"] == switch or r["switch"].split("=")[0] == switch.split("=")[0]):
            return r
    return None


# ---------------------------------------------------------------- rules
def result(cls, conf, evidence, action, also=()):
    return {"class": cls, "confidence": conf, "evidence": list(evidence), "action": action, "also": list(also)}


def act(kind, text, switch=None, row=None):
    return {"kind": kind, "text": text, "switch": switch, "registry": row}


def nid_hint(nid, lib, name, roots):
    """-> (status, text): nid_match against the source trees (when present), else the command to run."""
    try:
        sys.path.insert(0, HERE)
        import nid_match as N
        res = N.match([(nid, lib, name, nid)], [r for r in roots if r[1] and os.path.isdir(r[1])])[0] if any(os.path.isdir(r[1] or "") for r in roots) else None
    except Exception:  # nid_match is a helper: never let it break the classifier
        res = None
    if not res:
        return None, "run tools/nid_match.py on the hle_report (NID %s) to name the AnyPS5 / Kyty file:line" % nid
    if res["status"] == "UNMATCHED":
        return "UNMATCHED", "nid_match: no implementation of %s in AnyPS5 / Kyty / ours: needs RE or an offline-stub decision" % (name or nid)
    where = "; ".join("%s %s" % (h["source"], h["where"]) for h in res["hits"][:2])
    if res["status"] == "STALE":
        return "STALE", "nid_match: STALE, %s is already in our tree (%s): rebuild nps5 AND the translator, delete the stamp, re-translate" % (name or nid, where)
    return "MATCH", "nid_match: port %s from %s" % (name or nid, where)


def classify_run(run, history, applied, rows, roots):
    """history = earlier runs (oldest first) of the same bring-up."""
    f, se, lg = run["fields"], run["stderr"], run["log"]
    reason, note = f.get("reason", ""), f.get("note", "")
    sig = f.get("signal", "")
    ev = []

    # ---- I1: the runtime's own FATAL line for an opcode the lifter does not know (PS4 stderr; PS5 as trap)
    m = re.search(r"FATAL: Unsupported guest instruction executed!\s*\n\s*Guest RIP:\s*(\S+)\s*\n\s*Function:\s*(.+?)\s*\n\s*Instruction:\s*(.+)", se)
    if m:
        mn = re.findall(r"\b([A-Z][A-Z0-9]{3,})\b", m.group(3))
        mnemonic = next((x for x in mn if not x.startswith("Prefix")), "?")
        row = find_row(rows, "I1", "-")
        return result("I1", "high", ["stderr: FATAL: Unsupported guest instruction executed", "guest rip %s in %s" % (m.group(1), m.group(2)),
                      "instruction: %s" % m.group(3).strip()],
                      act("code", "lift %s in the emitter (generic emitter unit test), or the matching flag (-cet-nop / -mwaitx-pause); bringup_lint opcodes lists every such site before a run" % mnemonic, None, row))

    # ---- D1: guest data abort at a garbage address (PS4 stderr)
    m = re.search(r"FATAL: Signal (\d+) at host address (0x[0-9a-fA-F]+) \(mem_base=(0x[0-9a-fA-F]+)\)", se)
    if m and not f:
        addr, base = int(m.group(2), 16), int(m.group(3), 16)
        fn = re.search(r"In recompiled guest code \((\S+?)\+(0x[0-9a-f]+)\)", se)
        row = find_row(rows, "D1", "-")
        e = ["stderr: FATAL: Signal %s at host address %s (mem_base=%s)" % (m.group(1), m.group(2), m.group(3))]
        wild = addr < base or addr >= base + (1 << 40)
        if wild:
            e.append("address is outside [mem_base, mem_base+1 TiB): a garbage pointer, not an unmapped guest page")
        if fn:
            e.append("in recompiled guest code %s+%s" % (fn.group(1), fn.group(2)))
        cause = re.search(r"Cause: (.+)", se)
        if cause:
            e.append("cause: " + cause.group(1).strip())
        return result("D1", "high" if wild else "medium", e,
                      act("stop", "garbage pointer in guest memory (heap/handle corruption or an untouched out-param): no switch; bisect by function%s" % (" " + fn.group(1) if fn else ""), None, row))

    # ---- G3: no crash, but the run's own gate says live shader compiles happened (cold pack)
    mg = re.findall(r"\[gnm-gate\] live=(\d+)[^\n]*verdict=(\w+)", se)
    if not f and mg and mg[-1][1] == "FAIL":
        return result("G3", "medium", ["stderr: [gnm-gate] live=%s verdict=FAIL (no crash)" % mg[-1][0]],
                      act("stop", "live compiles = shader pack not warm: prewarm (harvest this run's list, rerun); no env switch", None, find_row(rows, "G3", "-")))
    if not f:
        return result("NEW", "low", ["no crash.txt fields and no known stderr signature"], act("stop", "no crash report: read the run's log tail; record the signature"))

    # ---- U1/U2: runtime-reported unresolved import abort
    mi = re.search(r"unresolved import (\S+) \(NID (\S+), lib (\S+)\)(?: called from guest (0x[0-9a-fA-F]+))?", note)
    if mi and ("runtime-reported" in reason or sig.startswith("6")):
        name, nid, lib = mi.group(1), mi.group(2), mi.group(3).rstrip(")")
        status, text = nid_hint(nid, lib, name, roots)
        cls = "U2" if status == "STALE" else "U1"
        e = ["reason: " + reason, "note: " + note]
        if f.get("hle_function"):
            e.append("hle_function: " + f["hle_function"])
        return result(cls, "high", e, act("code", text, None, find_row(rows, cls, "-")))

    # ---- X1: uncaught exception
    ex = f.get("cxx_exception") or f.get("objc_exception")
    if ex or ("uncaught" in reason and sig.startswith("6")):
        kind = "cxx_exception" if f.get("cxx_exception") else "objc_exception" if f.get("objc_exception") else None
        e = ["reason: " + reason]
        if kind:
            e.append("%s: %s" % (kind, ex))
        else:
            e.append("no exception text in this crash.txt (built before the objc/cxx exception lines of f7c43d04 / 91a2fdfe): the type and message are lost")
        if f.get("hle_function"):
            e.append("hle_function: %s (the last HLE entered, not necessarily the cause)" % f["hle_function"])
        if f.get("guest_function"):
            e.append("guest_function: %s" % f["guest_function"])
        text = ("read the exception text above; no switch" if kind else
                "rerun once on a build with the exception diag (f7c43d04 objc + 91a2fdfe C++) to get the type and message; no switch exists for this class")
        return result("X1", "high" if kind else "medium", e, act("code" if kind else "stop", text, None, find_row(rows, "X1", "-")))

    fclass, frange = f.get("fault_class", ""), f.get("fault_range_name", "")
    fault_guest = hexint(f.get("fault_guest_addr"))
    hsym = f.get("host_symbol", "")
    in_hle = "runtime/HLE" in reason
    in_guest = "guest code" in reason

    # ---- W1: AGC write-watch probe (host symbol names it; beats H2, which has the same crash.txt shape)
    if in_hle and re.search(r"ProbeImportWriteProtection|WriteWatch", hsym):
        e = ["reason: " + reason, "host_symbol: " + hsym]
        if f.get("hle_function"):
            e.append("hle_function: " + f["hle_function"])
        e.append("fault_class: %s%s" % (fclass, " (%s)" % frange if frange else ""))
        sw = "APS5_WRITE_WATCH_IMPORTS=unwatch"
        row = find_row(rows, "W1", sw)
        if sw.split("=")[0] in applied:
            return result("W1", "high", e + ["%s is already applied and the probe still faults" % sw], act("stop", "the unwatch switch did not take: check the loaded AGC driver (DYLD_LIBRARY_PATH copy, not the app Frameworks one)", None, row))
        return result("W1", "high", e, act("switch", "skip the probe and compare host imports instead of watching them (costs CPU per submission)", sw, row))

    # ---- H2: guest address used as host pointer
    if in_hle and fclass.startswith("unmapped host") and f.get("fault_addr_as_guest_would_be_host"):
        e = ["reason: " + reason, "fault_class: " + fclass, "fault_addr %s; as a guest address it would be host %s" % (f.get("fault_addr"), f["fault_addr_as_guest_would_be_host"]),
             "hle_call_in_progress_host_fn: %s" % f.get("hle_call_in_progress_host_fn", "?")]
        if f.get("hle_function"):
            e.append("hle_function: " + f["hle_function"])
        return result("H2", "medium", e, act("code", "a guest address is used as a host pointer in the HLE call above: wrap it in G2H. CHECK FIRST that the address is not an mmap scratch of the faulting code (the wv11 lesson: it was a write-watch probe, class W1, host_symbol/disassembly names the owner)", None, find_row(rows, "H2", "-")))

    # ---- M1: null-guard fault after a failed direct-memory allocation
    mm = re.search(r"no free (\d+) MiB in \[[^)]*\) of (\d+) MiB", lg) or re.search(r"wanted (\d+) MiB,? total (\d+) MiB", lg)
    if in_guest and fclass.startswith("guest null guard") and mm:
        want, tot = int(mm.group(1)), int(mm.group(2))
        need = -(-int((tot + want) * 1.25) // 1024)  # total + the failed request + 25 % (later maps need more), GiB rounded up
        need += need % 2  # even GiB
        sw = "PS4_DIRECT_MEM_SIZE=%dG" % need
        e = ["reason: " + reason, "fault_class: " + fclass, "log: direct-memory allocation of %d MiB failed, total %d MiB" % (want, tot)]
        if "PS4_DIRECT_MEM_SIZE" in applied:
            return result("M1", "high", e + ["PS4_DIRECT_MEM_SIZE=%s is already applied" % applied["PS4_DIRECT_MEM_SIZE"]], act("stop", "size already raised and an allocation still fails: a person checks the memory guard", None, find_row(rows, "M1", "PS4_DIRECT_MEM_SIZE")))
        return result("M1", "high", e, act("switch", "raise direct memory (total + request = %d MiB, +25 %%, even GiB -> %dG; check it against the memory guard first)" % (tot + want, need), sw, find_row(rows, "M1", "PS4_DIRECT_MEM_SIZE")))

    # ---- H3: write into the loaded image that is PROT_NONE
    if in_guest and (fclass == "guest image" or frange == "image") and sig.startswith("10"):
        e = ["reason: " + reason, "fault_class: %s (%s %s-%s)" % (fclass, frange, f.get("fault_range_lo", "?"), f.get("fault_range_hi", "?")),
             "fault_guest_addr %s inside the loaded image, signal %s" % (f.get("fault_guest_addr"), sig)]
        if "NPS5_QMP_IMAGE" in applied:
            return result("H3", "medium", e + ["NPS5_QMP_IMAGE is already applied"], act("stop", "image fault with the QMP switch on: another HLE call answers wrong for image addresses (VirtualQuery / MemoryPool)", None, find_row(rows, "H3", "-")))
        return result("H3", "medium", e, act("switch", "the engine queried memory protection of an image address, the HLE failed, and it then mprotect()ed PROT_NONE; answer RW for the image range", "NPS5_QMP_IMAGE=1", find_row(rows, "H3", "NPS5_QMP_IMAGE=1")))

    # ---- H1: host pointer in a guest register (address varies per run at the same guest pc)
    if in_guest and fclass.startswith("unmapped guest") and fault_guest is not None and fault_guest >= HOST_HEAP_MIN:
        e = ["reason: " + reason, "fault_class: " + fclass, "fault_guest_addr %s is above 4 GiB and unmapped: host-heap-like" % f.get("fault_guest_addr"),
             "guest_function %s, guest_rip %s" % (f.get("guest_function", "?"), f.get("guest_rip", "?"))]
        conf = "medium"
        sibs = [h for h in history if h["fields"].get("guest_rip") == f.get("guest_rip") and h["fields"].get("fault_addr") not in (None, f.get("fault_addr"))]
        if sibs:
            conf = "high"
            e.append("same guest_rip as %s with a different fault_addr (%s vs %s): the address changes every run = a host pointer (ASLR)" % (sibs[-1]["name"], sibs[-1]["fields"].get("fault_addr"), f.get("fault_addr")))
        if note:
            e.append("note (earlier, bypassed): " + note)
        if "NPS5_PTHREAD_SELF_GUEST" in applied:
            return result("H1", conf, e + ["NPS5_PTHREAD_SELF_GUEST is already applied: the host pointer comes from another HLE out-handle"],
                          act("code", "another HLE call hands out a host pointer: look at the handle producers in summary.txt hle_calls_top20 (scePthreadCreate out handle, Open, Create...) and return a guest address (rule: no HLE call returns a host address)", None, find_row(rows, "H1", "-")),
                          ["U1 side finding: " + note] if note else [])
        return result("H1", conf, e, act("switch", "scePthreadSelf returns a host thread object: hand out the TCB, a guest address", "NPS5_PTHREAD_SELF_GUEST=1", find_row(rows, "H1", "NPS5_PTHREAD_SELF_GUEST=1")),
                      ["U1 side finding: " + note] if note else [])

    return result("NEW", "low", ["reason: " + reason, "signal: " + sig, "fault_class: %s" % fclass, "no rule matches"], act("stop", "unknown class: hand to a person and record the signature (reason / fault_class / host_symbol / hle_function)"))


def classify(paths, applied=None, rows=None, roots=()):
    runs = [load_run(p) for p in paths]
    rows = rows if rows is not None else load_registry()
    last = runs[-1]
    ap = dict(last["env"])
    ap.update(applied or {})
    res = classify_run(last, runs[:-1], ap, rows, list(roots))
    row = res["action"].get("registry")
    sw = res["action"].get("switch")
    res["run"] = last["name"]
    res["auto"] = bool(res["action"]["kind"] == "switch" and row and row["safe"] and CONF[res["confidence"]] >= CONF["medium"]
                       and sw and sw.split("=")[0] not in ap)
    res["applied"] = ap
    return res


def render(r):
    a = r["action"]
    out = ["run %s: class %s, confidence %s" % (r["run"], r["class"], r["confidence"])]
    out += ["  evidence: " + e for e in r["evidence"]]
    out += ["  also: " + e for e in r["also"]]
    out.append("  proposal: [%s] %s%s" % (a["kind"], a["switch"] + "  -- " if a["switch"] else "", a["text"]))
    out.append("  auto-applicable: %s%s" % ("yes" if r["auto"] else "no", "" if r["auto"] or not a.get("registry") else " (registry safe=%s)" % ("yes" if a["registry"]["safe"] else "no")))
    return "\n".join(out)


def default_roots(args):
    ws = os.environ.get("NPS5_WORKSPACE") or os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
    rs = [("anyps5", args.anyps5 or os.environ.get("NPS5_LINT_ANYPS5") or os.path.join(ws, "anyps5-arm64", "core")),
          ("kyty", args.kyty or os.environ.get("NPS5_LINT_KYTY") or os.path.join(ws, "repos", "KytyPS5", "src"))]
    ours = args.ours or ([os.environ["NPS5_LINT_OURS"]] if os.environ.get("NPS5_LINT_OURS") else [])
    return rs + [("ours", d) for d in ours]


def parse_applied(s):
    out = {}
    for w in (s or "").replace(" ", ",").split(","):
        if w:
            k, _, v = w.partition("=")
            out[k] = v or "1"
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--applied", default="")
    ap.add_argument("--registry", default=DEFAULT_REGISTRY)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--anyps5"); ap.add_argument("--kyty"); ap.add_argument("--ours", action="append", default=[])
    a = ap.parse_args(argv)
    r = classify(a.paths, parse_applied(a.applied), load_registry(a.registry), default_roots(a))
    print(json.dumps(r, indent=1, default=str) if a.json else render(r))
    return 1 if r["class"] == "NEW" else 0


if __name__ == "__main__":
    sys.exit(main())
