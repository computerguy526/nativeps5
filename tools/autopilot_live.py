#!/usr/bin/env python3
"""autopilot_live: live mode of the bring-up autopilot (design: work/research/bringup-autopilot-2026-12-18.md section 8).

Called by `autopilot_run.py TITLE --live [--max-runs N] [--no-launch]`. Pieces:
  State      work/bringup/<id>/autopilot-state.json: runs (tag, class, env, rc, crashed), applied switches, per-class retry counts, stop
             reason, upstream-search results. Replaces autopilot-applied.tsv (imported once).
  alloc_tag  ap<N>, unique against the state, the local runs dir and the host's run dir.
  Host       local shell or `ssh <args> "bash -s"` (commands go in on stdin: no quoting traps). Tests use a fake.
  preflight  refuses when a run of the title is live: LOCK held by someone else, a game/runner/build process (ps, bracket-trick regex),
             the runner's owner file, power check. Never two game windows.
  loop       decide (lint+stamp gates, classify, caps) -> launch via the title's real runner (env only through --env) -> wait on the
             PID (kill -0, never pgrep) -> fetch crash.txt + logs/last.log -> classify -> apply only safe=yes switches.
Stops: unknown class, code fix needed, safe=no, 3 retries per class, --max-runs (default 4), a run that reached the time cap without
a crash (= progress, reported), lint/stamp refusal, a run that ended early without crash.txt. At a "code fix needed" or unknown-class
stop, and before the first switch for a class, tools/upstream_search.py runs (Kyty + AnyPS5 clones) and its hits go in the report
and the state file.
"""
import json, os, re, shlex, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import upstream_search as U  # noqa: E402

LIVE = os.path.join(HERE, "autopilot", "live.tsv")
BASE_ENV = {"NPS5_HAPTICS": "0", "NPS5_RUMBLE_SCALE": "0", "KYTY_FLIGHTREC": "1", "NPS5_SHOW_FPS": "1"}
FORBIDDEN = re.compile(r"GUARD|MEM_LIMIT|MEMORY_LIMIT|AUDIO_MASTER_VOLUME=[1-9]")  # the memory guard is never raised from the runner
CLASS_CAP = 3


# ------------------------------------------------------------------ hosts
class Host:
    def __init__(self, ssh_args=None):
        self.ssh = shlex.split(ssh_args) if ssh_args else None

    def run(self, cmd, timeout=60):
        """-> (rc, stdout). The command goes in on stdin of `bash -s` (ssh) or `bash -c` (local)."""
        try:
            if self.ssh:
                p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15"] + self.ssh + ["bash -s"], input=cmd,
                                   capture_output=True, text=True, timeout=timeout)
            else:
                p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=timeout)
            return p.returncode, p.stdout
        except Exception as e:
            return 255, "host error: %s" % e


def host_from(spec):
    return Host(spec[4:]) if spec.startswith("ssh:") else Host()


def load_live(title, path=None):
    for ln in open(path or LIVE).read().splitlines():
        c = ln.split("\t")
        if ln.startswith("#") or len(c) < 9 or c[0] != title:
            continue
        row = dict(zip(("id", "host", "cmd", "rundir", "lock", "ps", "owner", "secs", "power", "log"), c))
        row.setdefault("log", "")
        return row
    return None


# ------------------------------------------------------------------ state
class State:
    def __init__(self, path):
        self.path = path
        self.d = {"version": 1, "title": None, "imported_applied": False, "applied": {}, "runs": [], "retries": {}, "stop_reason": None,
                  "upstream": [], "sessions": 0}
        if os.path.exists(path):
            self.d.update(json.load(open(path)))

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".new"
        json.dump(self.d, open(tmp, "w"), indent=1, sort_keys=True)
        os.replace(tmp, self.path)

    def import_applied(self, tsv):
        """One-time import of autopilot-applied.tsv (`tag<TAB>W=V W=V`, cumulative per run): the last row is the applied set."""
        if self.d["imported_applied"] or not tsv or not os.path.exists(tsv):
            return False
        last = {}
        for ln in open(tsv).read().splitlines():
            if ln.startswith("#") or "\t" not in ln:
                continue
            tag, words = ln.split("\t", 1)
            last = dict(w.split("=", 1) for w in words.split() if "=" in w)
            self.d["runs"].append({"tag": tag, "env": last, "imported": True})
        self.d["applied"] = last
        self.d["imported_applied"] = True
        return True

    def tags(self):
        return {r["tag"] for r in self.d["runs"]}


def ap_numbers(names):
    return [int(m.group(1)) for n in names for m in [re.fullmatch(r"ap(\d+)", n)] if m]


def alloc_tag(state, local_dir, host=None, remote_parent=None):
    """ap<N> with N above every ap tag in the state, the local runs dir and the host's run dir (so it is never reused)."""
    names = list(state.tags())
    if local_dir and os.path.isdir(local_dir):
        names += os.listdir(local_dir)
    if host and remote_parent:
        rc, out = host.run("ls %s 2>/dev/null" % remote_parent)
        names += out.split()
    return "ap%d" % (max(ap_numbers(names) + [0]) + 1)


def load_fixed(A, tt):
    """<bringup>/autopilot-fixed.tsv: `class<TAB>last_tag<TAB>commit`: crashes of <class> up to run <last_tag> were fixed by <commit>;
    they stay in the history but no longer count towards the run cap / streak (a class fixed by a newer commit must not block).
    -> {class: last_tag}"""
    d = {}
    bd = A.ws(tt["bringup"])
    p = os.path.join(bd, "autopilot-fixed.tsv") if bd else None
    for ln in open(p).read().splitlines() if p and os.path.exists(p) else []:
        c = ln.split("\t")
        if not ln.startswith("#") and len(c) >= 2:
            d[c[0]] = c[1]
    return d


# ------------------------------------------------------------------ preflight
def preflight(live, host, me):
    """-> list of reasons to refuse (empty = clear)."""
    why = []
    rc, out = host.run("cat %s 2>/dev/null" % live["lock"])
    if rc == 255:
        return ["host unreachable: " + out.strip()[:100]]
    if out.strip() and not out.strip().startswith(me):
        why.append("LOCK %s held: %s" % (live["lock"], out.strip()[:80]))
    rc, out = host.run("ps -axo pid,etime,command | grep -E %s | grep -v grep" % shlex.quote(live["ps"]))
    if out.strip():
        why.append("a process of the title is live: " + out.strip().splitlines()[0][:120])
    if live["owner"] not in ("-", ""):
        rc, out = host.run("cat %s 2>/dev/null" % live["owner"])
        if out.strip():
            why.append("runner owner file present: " + out.strip()[:80])
    if live["power"] not in ("-", ""):
        rc, out = host.run(live["power"])
        if rc != 0:
            why.append("power check failed (High Power required): " + live["power"])
    return why


def acquire_lock(live, host, me):
    rc, out = host.run("( set -C; echo %s > %s ) 2>&1" % (shlex.quote("%s %s" % (me, time.strftime("%c"))), live["lock"]))
    return rc == 0


def release_lock(live, host, me):
    host.run("grep -q ^%s %s 2>/dev/null && rm -f %s" % (shlex.quote(me), live["lock"], live["lock"]))


def check_env(env):
    bad = [k for k, v in env.items() if FORBIDDEN.search("%s=%s" % (k, v))]
    return ["env word not allowed from the runner (memory guard is never raised): " + ",".join(bad)] if bad else []


def env_pairs(env):
    return " ".join("--env %s" % shlex.quote("%s=%s" % kv) for kv in sorted(env.items()))


# ------------------------------------------------------------------ one run
def launch_and_wait(live, host, tag, env, poll=5, grace=120):
    """-> dict(pid, rc_wait, wall, timed_out). Waits on the PID with kill -0."""
    secs = int(live["secs"])
    inner = live["cmd"].replace("{tag}", tag).replace("{secs}", str(secs)).replace("{env}", env_pairs(env))
    t0 = time.time()
    rc, out = host.run("nohup bash -c %s >/dev/null 2>&1 </dev/null & echo $!" % shlex.quote(inner))
    pid = out.strip().splitlines()[-1] if out.strip() else ""
    if rc != 0 or not pid.isdigit():
        return {"pid": None, "wall": 0, "timed_out": False, "error": "launch failed: %s" % out.strip()[:100]}
    timed_out = False
    while True:
        rc, _ = host.run("kill -0 %s 2>/dev/null" % pid)
        if rc == 1:
            break
        if rc == 255:  # host unreachable: keep waiting a bit, the game is not ours to kill blindly
            pass
        if time.time() - t0 > secs + grace:
            host.run("kill %s 2>/dev/null" % pid)  # our own launched PID only
            timed_out = True
            break
        time.sleep(poll)
    return {"pid": int(pid), "wall": round(time.time() - t0, 1), "timed_out": timed_out}


CRASH_CMD = 'for f in %(rd)s/crash.txt %(rd)s/*/crash.txt; do if [ -s "$f" ]; then cat "$f"; break; fi; done 2>/dev/null'


def crash_text(host, rd):
    """crash.txt of a host run dir: <rd>/crash.txt, else <rd>/<stamp>-run/crash.txt (some runners nest it; the top one may be empty)."""
    return host.run(CRASH_CMD % {"rd": rd}, 120)[1]


def log_cmd(live, rd):
    lg = live.get("log") or ""
    return 'tail -c 600000 "%s" 2>/dev/null' % (lg.replace("{rundir}", rd) if lg else rd + "/logs/last.log")


def mirror_run(live, host, tag, local_dir, env, with_log=True):
    """Copy crash.txt and the title's log (-> stderr.txt) of the host run dir into local_dir/<tag>; write env.txt. -> crashed (bool).
    The launcher log (last.log) is overwritten by every run, so it is only fetched for the newest run (with_log)."""
    rd = live["rundir"].replace("{tag}", tag)
    dst = os.path.join(local_dir, tag)
    os.makedirs(dst, exist_ok=True)
    crash = crash_text(host, rd)
    log = host.run(log_cmd(live, rd), 120)[1] if with_log else ""
    if crash.strip():
        open(os.path.join(dst, "crash.txt"), "w").write(crash)
    if log or not os.path.exists(os.path.join(dst, "stderr.txt")):
        open(os.path.join(dst, "stderr.txt"), "w").write(log)
    if env is not None:
        open(os.path.join(dst, "env.txt"), "w").write("".join("%s=%s\n" % kv for kv in sorted(env.items())))
    return bool(crash.strip())


SYNC_MAX = 4


def sync_from_host(live, host, state, local_dir, log=print):
    """Before deciding: mirror the newest run dirs of the host that the local runs dir does not hold yet (oldest first, so the local
    mtime order equals the host order), newest one with its log. A manual run between two autopilot sessions is thereby the state the
    decision starts from, not the old last crash. -> list of newly mirrored tags (oldest first)."""
    parent = os.path.dirname(live["rundir"].replace("{tag}", "x"))
    if live["owner"] not in ("-", ""):  # a run is in progress (runner owner file): its dir is not a finished run yet
        if host.run("cat %s 2>/dev/null" % live["owner"])[1].strip():
            log("SYNC skipped: a run is in progress on the host (owner file present)")
            return []
    rc, out = host.run("ls -t %s 2>/dev/null | head -%d" % (parent, SYNC_MAX + 8))
    names = [n for n in out.split() if re.fullmatch(r"[A-Za-z0-9_.-]+", n)]
    if rc == 255 or not names:
        return []
    have = set(os.listdir(local_dir)) if os.path.isdir(local_dir) else set()
    have |= state.tags()
    # a local "<tag>-crash.txt" file (hand-saved crash report) counts as having that run
    have |= {n[:-10] for n in have if n.endswith("-crash.txt")}
    new = [n for n in names if n not in have][:SYNC_MAX]
    mirrored = []
    for n in reversed(new):  # oldest first
        newest = (n == names[0])
        crashed = mirror_run(live, host, n, local_dir, None, with_log=newest)
        d_ = os.path.join(local_dir, n)
        if not crashed and os.path.isdir(d_) and not open(os.path.join(d_, "stderr.txt")).read().strip():
            import shutil
            shutil.rmtree(d_)  # nothing to classify (no crash.txt, no log): not a run record
            log("SYNC %s: nothing to mirror (no crash.txt, no log)" % n)
            continue
        state.d["runs"].append({"tag": n, "synced": True, "crashed": crashed, "env": {}})
        mirrored.append(n)
        log("SYNC %s from the host (%s)" % (n, "crash.txt" if crashed else "no crash.txt"))
    if mirrored:
        state.save()
    return mirrored


# ------------------------------------------------------------------ upstream
def upstream_step(state, trigger, crash_dir, title_id, search=None):
    texts = "".join(open(os.path.join(crash_dir, f), errors="replace").read() for f in ("crash.txt", "stderr.txt")
                    if crash_dir and os.path.exists(os.path.join(crash_dir, f)))
    terms = U.extract_terms(texts, title_id)
    res = (search or U.search)(terms)
    res = dict(res, trigger=trigger, at=time.strftime("%F %T"))
    state.d["upstream"].append(res)
    return res


# ------------------------------------------------------------------ the loop
def live_loop(title, A, a, live, host, state, local_dir, tt, max_runs=4, launch=True, poll=5, log=print, search=None, notes=None):
    """-> (exit_code, report dict). A = autopilot_run module, a = its args namespace for decide()."""
    me = "autopilot-" + title
    state.d["title"] = title
    state.d["sessions"] += 1
    state.d["stop_reason"] = None
    state.import_applied(A.ws(tt["applied"]) if tt["applied"] != "-" else None)
    launched, report = 0, {"title": title, "launched": [], "upstream": []}
    prev_class = None
    for r in reversed(state.d["runs"]):
        if r.get("class"):
            prev_class = r["class"]
            break
    synced = sync_from_host(live, host, state, local_dir, log)
    report["synced"] = synced

    def stop(code, why):
        state.d["stop_reason"] = why
        state.save()
        report["stop"] = why
        log("STOP: " + why)
        if notes:
            notes(title, report, state)
        return code, report

    while True:
        a.applied = ",".join("%s=%s" % kv for kv in sorted(state.d["applied"].items()))
        a.runs_dir = local_dir
        a.fixed = load_fixed(A, tt)
        d = A.decide(title, a)
        report["decision"] = d
        for g in d.get("gates", []):
            log("  " + g)
        if d.get("classification"):
            for r in reversed(state.d["runs"]):
                if r["tag"] == d["last_run"]:
                    r["class"] = d["classification"]["class"]; r["confidence"] = d["classification"]["confidence"]
                    break
        if d["verdict"] == "REFUSED":
            return stop(2, "refused: " + "; ".join(d["why"]))
        cls = d["classification"]["class"]
        if synced and d["last_run"] in synced and prev_class and cls != prev_class and any(state.d["retries"].values()):
            log("blocker moved %s -> %s (run %s from the host): retry counts of the old class(es) cleared" % (prev_class, cls, d["last_run"]))
            state.d["retries"] = {}
        for c in [c for c in state.d["retries"] if c in a.fixed and c != cls]:
            log("class %s was fixed (autopilot-fixed.tsv): its retry count is cleared" % c)
            state.d["retries"].pop(c)
        if d["verdict"] == "STOP":
            if cls == "NEW" or "code fix" in d["why"][0] or "needs" in d["why"][0]:
                res = upstream_step(state, "stop:%s" % cls, os.path.join(local_dir, d["last_run"]), tt["id"], search)
                report["upstream"].append(res)
                log(U.render(res))
            return stop(1, "; ".join(d["why"]))
        # NEXT: a switch is to be applied
        if state.d["retries"].get(cls, 0) >= CLASS_CAP:
            return stop(1, "run cap: %d retries of class %s (cap %d)" % (state.d["retries"][cls], cls, CLASS_CAP))
        if launched >= max_runs:
            return stop(1, "--max-runs %d reached" % max_runs)
        if state.d["retries"].get(cls, 0) == 0:  # first switch for this class: upstream first
            res = upstream_step(state, "new-class:%s" % cls, os.path.join(local_dir, d["last_run"]), tt["id"], search)
            report["upstream"].append(res)
            log(U.render(res))
        env = dict(state.d["applied"]); env.update(d["env_added"])
        runenv = dict(BASE_ENV); runenv.update(env)
        bad = check_env(runenv)
        if bad:
            return stop(2, "; ".join(bad))
        why = preflight(live, host, me)
        if why:
            return stop(2, "in-progress/preflight refusal: " + "; ".join(why))
        tag = alloc_tag(state, local_dir, host, os.path.dirname(live["rundir"].replace("{tag}", "x")))
        if not launch:
            log("NO-LAUNCH plan: tag %s, add %s, command: %s" % (tag, d["env_added"], live["cmd"].replace("{tag}", tag).replace("{secs}", live["secs"]).replace("{env}", env_pairs(runenv))))
            report["plan"] = {"tag": tag, "env": runenv}
            state.save()
            return 0, report
        if not acquire_lock(live, host, me):
            return stop(2, "could not take the LOCK (someone else got it)")
        try:
            state.d["applied"] = env
            state.d["retries"][cls] = state.d["retries"].get(cls, 0) + 1
            rec = {"tag": tag, "env": env, "started": time.strftime("%F %T"), "trigger": cls}
            state.d["runs"].append(rec)
            state.save()
            log("LAUNCH %s env +%s" % (tag, d["env_added"]))
            w = launch_and_wait(live, host, tag, runenv, poll)
            launched += 1
            report["launched"].append(tag)
            rec.update({"wall": w["wall"], "timed_out": w["timed_out"]})
            if w.get("error"):
                rec["note"] = w["error"]
                return stop(1, w["error"])
            crashed = mirror_run(live, host, tag, local_dir, runenv)
            rec["crashed"] = crashed
            state.save()
        finally:
            release_lock(live, host, me)
        if not crashed:
            if w["wall"] >= int(live["secs"]) - 15 or w["timed_out"]:
                report["progress"] = tag
                return stop(0, "PROGRESS: run %s reached the time cap (%ss) without a crash: report it; extend to <=8 min on a person's go" % (tag, live["secs"]))
            return stop(1, "run %s ended after %ss without crash.txt (unknown failure, see logs/last.log)" % (tag, w["wall"]))
        log("run %s crashed, classifying" % tag)
