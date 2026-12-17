#!/usr/bin/env python3
"""renderer: which renderer a title starts with, and what happens after the Metal renderer stopped. Standard library only.

v2.0 ships only the Metal renderer (kyty_gpu_psm.dylib; the Keel library under --runtime keel). `--renderer vulkan` and RENDERER=vulkan
are refused with "not in this build". Who decides, highest first (docs/renderers.md):
  flag      nps5 run <id> --renderer metal
  fallback  the Metal renderer stopped this title's last Metal run: the next start retries Metal; a second stop in a row is a clear error
  config    RENDERER=metal in titles/<id>.env, else NPS5_RENDERER in the environment or nps5.conf
  profile   the `renderer` rows of games/<id>/game.tsv (no row: vulkan, for a title with no Metal settings)
Metal also needs: a `metal_renderer` row in the profile, the hardware that row names, and the library.

The fallback marker is <scratch>/renderer/<id>.json. It counts stops in a row on one nps5 version (nps5_version()):
  1 stop   the next start retries Metal (with a line saying so); a good Metal session (GOOD_SESSION_S) clears it
  2 stops  Metal is off for the title: every start is refused with a clear error until `nps5 doctor --reset-renderer <id>`
What counts as a stop (classify): exit code 88 (the GPU stopped answering) or 89 (a GPU error), or an abnormal end with a new gpuEvent
report of macOS. Never: 86 (memory: Vulkan needs more of it), a crash without a GPU report, a run somebody stopped.

The exit reason (NPS5_EXIT_REASON=<run dir>/exit-reason.txt; Kyty src/hybrid/exitReason.h): right before it ends the process the
renderer writes one line, `v1 <reason> <code> <pid> <unix seconds> <words>`, reason = gpu-stall | gpu-error | gpu-memory | memory-limit.
It wins over the exit code.

  renderer.py show <id> [metal|vulkan]     what `nps5 run <id>` would choose now, and why
  renderer.py words <psm_settings.h> [<folder of <id>.play.env>]
                                           the profiles have exactly the words the library's source (and the presets it is played with)
                                           say; any difference, either way, is named and exit 1 (a check for developers)"""
import collections, importlib.util, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
RENDERERS = ("metal", "vulkan")
NAMES = {"metal": "Metal", "vulkan": "Vulkan"}
WORD = "NPS5_RENDERER"
REASON_WORD = "NPS5_EXIT_REASON"
REASON_NAME = "exit-reason.txt"
VULKAN_LIB, METAL_LIB = "kyty_gpu.dylib", "kyty_gpu_psm.dylib"
STATE_DIR = "renderer"
CACHE_NAME = "metal"                # <scratch>/cache/<id>/metal: the Metal renderer's shader cache, beside the Vulkan ones
MAX_STOPS = 2                       # this many stops in a row: Metal is off until a reset
GOOD_SESSION_S = 600                # a Metal session of at least this length without a stop ends the row
STOP_CODES = {88: "gpu-stall", 89: "gpu-error"}
MEMORY_CODE = 86
LEFTOVER_S = 3 * 3600
REPORT_WAIT_S = 5                   # macOS writes its gpuEvent report a moment after the process is gone
KINDS = {"gpu-stall": "the GPU stopped answering", "gpu-error": "the GPU reported an error",
         "gpu-event": "macOS reported a GPU problem while the game ran"}
REASONS = {"gpu-stall": "gpu-stall", "gpu-error": "gpu-error", "gpu-memory": "memory", "memory-limit": "memory"}


NO_VULKAN = "%s: the Vulkan renderer is not in this build (v2.0 ships only the Metal renderer). Start without it, or with --renderer metal"


class Bad(Exception):
    def __init__(self, msg, code=2):
        super().__init__(msg); self.code = code


def _load(name, path):
    spec = importlib.util.spec_from_file_location("nps5_r_" + name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


# ---------------------------------------------------------------- the choice (pure)
# lines: plain sentences for the player at the start
Choice = collections.namedtuple("Choice", "renderer source reason lines")


def hard_problem(tid, support, lib_problem=""):
    """Why Metal cannot run this title here at all ('' = it can)."""
    if support is None:
        return "%s has no settings for the Metal renderer" % tid
    if not support["ok"]:
        return "this Mac does not have what %s needs on Metal (%s)" % (tid, support["needs"])
    return lib_problem


def stop_text(state):
    return "%s%s" % (KINDS.get(state.get("kind"), "the GPU failed"), ", " + state["when"] if state.get("when") else "")


def decide(tid, gpu, support, row, flag=None, state=None, config=None, lib_problem=""):
    """-> Choice; raises Bad when --renderer metal cannot be done.
    support: games/game.py metal_renderer(); row: renderer_row(); state: the active fallback marker or None; config: (value, where) or
    None; lib_problem: why the Metal library cannot be used ('' = it is there)."""
    if flag is not None and flag not in RENDERERS:
        raise Bad("--renderer is metal or vulkan, not %r" % flag)
    if gpu != "kyty":
        if flag == "metal":
            raise Bad("--renderer metal needs the Kyty back end (this run: %s)" % gpu)
        return Choice("vulkan", "back end", "the %s back end has one renderer" % gpu, [])
    stops = int((state or {}).get("stops") or 0)
    hard = hard_problem(tid, support, lib_problem)
    reset = "nps5 doctor --reset-renderer %s" % tid

    def metal(source, reason):
        lines = []
        if source != "profile":                      # the player asked for it
            if support["note"]: lines.append("%s on the Metal renderer: %s" % (tid, support["note"]))
            if not row["tested"]: lines.append("the Metal renderer was not tested with %s on a Mac like this one" % tid)
        return Choice("metal", source, reason, lines)

    if flag == "vulkan":
        raise Bad(NO_VULKAN % "--renderer vulkan")
    if flag == "metal":
        if hard:
            raise Bad("--renderer metal: %s" % hard)
        if stops >= MAX_STOPS:
            raise Bad("--renderer metal: the Metal renderer stopped %d times in a row with %s (%s); it is off until `%s`" % (stops, tid, stop_text(state), reset))
        return metal("flag", "--renderer metal")
    if stops:                          # the Metal renderer stopped before: there is no Vulkan to fall back to
        if stops >= MAX_STOPS:
            raise Bad("%s: the Metal renderer stopped %d times in a row (%s) and is off for this title; there is no Vulkan renderer in this build. To allow Metal again: %s" % (tid, stops, stop_text(state), reset))
        if not hard and (row["renderer"] == "metal" or (config and config[0] == "metal")):
            return Choice("metal", "retry", "retrying the Metal renderer: it stopped last time (%s)" % stop_text(state),
                          ["%s: the Metal renderer stopped last time (%s); starting it again. If it stops once more it is off until %s" % (tid, stop_text(state), reset)])
    if config:
        value, where = config
        if value == "vulkan":
            raise Bad(NO_VULKAN % (where + "=vulkan"))
        why = hard or ("the profile allows Metal only with --renderer metal" if support["level"] == "flag" else "")
        if not why:
            return metal("config", "%s=metal" % where)
        raise Bad("%s=metal, but %s (there is no Vulkan renderer in this build to start instead)" % (where, why))
    if row["renderer"] == "metal":
        if hard:
            raise Bad("%s: the Metal renderer cannot start: %s (there is no Vulkan renderer in this build to start instead)" % (tid, hard))
        return metal("profile", row["why"] or "the profile chooses Metal")
    if row["why"]:
        return Choice("vulkan", "profile", row["why"], [])
    if support and not row["tested"]:
        return Choice("vulkan", "profile", "the Metal renderer was not tested with %s on a Mac like this one" % tid, [])
    return Choice("vulkan", "profile", "the profile does not choose Metal", [])


def config_of(titles, environ):
    """The player's own setting -> (value, where) or None. titles/<id>.env (one title) wins over the environment / nps5.conf (all)."""
    for value, where in ((titles.get("RENDERER"), "RENDERER"), (environ.get(WORD), WORD)):
        v = (value or "").strip().lower()
        if v in ("", "auto", "default"):
            continue
        if v not in RENDERERS:
            raise Bad("%s must be metal, vulkan or auto, not %r" % (where, value))
        return v, where
    return None


def metal_lib(vulkan_lib, environ, titles):
    """-> (path, problem): the Metal renderer's library: NPS5_KYTY_METAL_LIB, titles KYTY_METAL_LIB, else beside the Vulkan one or in
    the Kyty checkout's build folder. A file, or the folder that holds it."""
    named = titles.get("KYTY_METAL_LIB") or environ.get("NPS5_KYTY_METAL_LIB")
    if named:
        cands = [os.path.expanduser(named)]
    else:
        cands = [os.path.dirname(vulkan_lib)] if vulkan_lib else []
        if environ.get("NPS5_KYTY_DIR"):
            cands.append(os.path.join(environ["NPS5_KYTY_DIR"], "build-arm64"))
    cands = [c if c.endswith(".dylib") else os.path.join(c, METAL_LIB) for c in cands]
    for c in cands:
        if os.path.isfile(c):
            return c, ""
    return (cands or [METAL_LIB])[0], "the Metal renderer's library is not there (%s)" % ((cands or [METAL_LIB])[0])


# ---------------------------------------------------------------- the nps5 version a marker is for
def release_version(repo=None):
    """The release this is: the top version of CHANGELOG.md, e.g. v2.0.0 ("" when it has none). The one place it is written."""
    try:
        with open(os.path.join(repo or REPO, "CHANGELOG.md"), encoding="utf-8") as f:
            m = re.search(r"^## +(v\d[\w.]*)", f.read(), re.M)
            return m.group(1) if m else ""
    except OSError:
        return ""


def nps5_version(repo=None):
    """<release_version>+<Kyty commit of components.lock>: an update changes it, a local edit does not."""
    repo = repo or REPO
    version, kyty = release_version(repo), ""
    try:
        with open(os.path.join(repo, "components.lock"), encoding="utf-8") as f:
            for line in f:
                c = [x.strip() for x in line.split("|")]
                if c[0] == "kyty":
                    kyty = c[-1][:10]
    except OSError:
        pass
    return "%s+%s" % (version or "unknown", kyty or "unknown")


# ---------------------------------------------------------------- the marker
def state_path(scratch, tid):
    return os.path.join(scratch, STATE_DIR, tid + ".json")


def running_path(scratch, tid):
    return os.path.join(scratch, STATE_DIR, tid + ".running.json")


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _write(path, d):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1, sort_keys=True); f.write("\n")
    os.replace(path + ".tmp", path)


def _remove(path):
    try: os.remove(path)
    except OSError: pass


def active(state, version):
    """The marker when it counts now: it names at least one stop, on this version. Anything else is no marker."""
    try:
        return state if state and state.get("version") == version and int(state.get("stops")) >= 1 else None
    except (TypeError, ValueError):
        return None


def with_stop(state, version, kind, rc=None, tag="", when=""):
    """The marker after one more stop."""
    old = active(state, version)
    return dict(version=version, stops=(int(old["stops"]) if old else 0) + 1, kind=kind, rc=rc, tag=tag, when=when)


def _proc(pid):
    """Identity of a running process (its start time), '' when there is none: a pid alone may belong to another process by now."""
    try:
        return subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True, text=True).stdout.strip()
    except (OSError, TypeError, ValueError):
        return ""


def report_dirs():
    return [os.path.expanduser("~/Library/Logs/DiagnosticReports"), "/Library/Logs/DiagnosticReports"]


def gpu_reports(since, dirs=None, panics=False, until=None):
    """Names of macOS's GPU problem reports written from `since` (to `until`): gpuEvent-*, with panics also panic-full-*."""
    out = []
    for d in report_dirs() if dirs is None else dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            if n.startswith("gpuEvent") or (panics and n.startswith("panic-full")):
                try:
                    if since <= os.stat(os.path.join(d, n)).st_mtime <= (until or float("inf")):
                        out.append(n)
                except OSError:
                    pass
    return sorted(out)


def load_state(scratch, tid, version, proc=_proc, reports=gpu_reports):
    """-> (active marker or None, leftover). leftover: the marker that has to be written first, because the last Metal run never came
    to its end here (the Mac restarted or the session was closed under it) and macOS has a GPU report from that time; else None."""
    state = active(_read(state_path(scratch, tid)), version)
    run = _read(running_path(scratch, tid))
    if not run or not isinstance(run.get("start"), (int, float)):
        return state, None
    if run.get("proc") and proc(run.get("pid")) == run["proc"]:
        return state, None                                  # it is running now
    # (a run is two hours at most: a report from much later is about something else)
    if run.get("version") != version or not reports(run["start"], panics=True, until=run["start"] + LEFTOVER_S):
        return state, None
    new = with_stop(state, version, "gpu-event", tag=run.get("tag", ""), when=time.strftime("%Y-%m-%d %H:%M", time.localtime(run["start"])))
    return new, new


def reset(scratch, tid=None):
    """Forget the markers (one title, or all). -> the ids that had one."""
    d = os.path.join(scratch, STATE_DIR)
    try:
        names = os.listdir(d)
    except OSError:
        return []
    ids = sorted({n.split(".")[0] for n in names if n.endswith(".json")})
    hit = [i for i in ids if tid in (None, i)]
    for i in hit:
        _remove(state_path(scratch, i)); _remove(running_path(scratch, i))
    return hit


# ---------------------------------------------------------------- how a Metal run ended
def read_reason(path, since=0):
    """The renderer's one line -> dict(kind, code, words) or None: no file, not such a line, or one from before `since`."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            c = f.read(4096).split("\n")[0].split(" ", 5)
    except OSError:
        return None
    if len(c) < 5 or c[0] != "v1" or c[1] not in REASONS or not (c[2].isdigit() and c[4].isdigit()) or int(c[4]) < int(since):
        return None
    return dict(kind=REASONS[c[1]], code=int(c[2]), words=c[5] if len(c) > 5 else "")


def log_tail(path, size=256 << 10):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END); n = f.tell(); f.seek(max(0, n - size))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def abnormal(rc, verdict="", interrupted=False):
    """The run did not end by itself with success, at its time limit or on its target."""
    if interrupted or verdict in ("EARLY_STALL", "EARLY_BLACK"):
        return True
    return verdict not in ("DONE_UNTIL", "TIMEOUT", "DONE_FIXED") and rc not in (0, 124)


def classify(rc, reason=None):
    """-> a kind of KINDS (a stop), "memory" (never a stop), or None (the run does not say), from the exit reason, else the exit code."""
    if rc == MEMORY_CODE:
        return "memory"
    if reason:
        return reason["kind"]
    return STOP_CODES.get(rc)


class Session:
    """One Metal run, from begin() to end(): keeps the note of a run in progress, judges how it ended and writes the marker."""
    def __init__(self, tid, scratch, version, run_dir, tag="", reports=gpu_reports, now=time.time, sleep=time.sleep, proc=_proc):
        self.tid, self.scratch, self.version, self.run_dir, self.tag = tid, scratch, version, run_dir, tag
        self.reports, self.now, self.sleep, self.proc = reports, now, sleep, proc
        self.start = None

    def settle(self, leftover):
        """Before any start, whichever renderer: the marker of a Metal run that never came to its end (load_state) is written, and what
        is left of such a run goes. The caller holds the title lock: no other run is in progress."""
        try:
            if leftover:
                _write(state_path(self.scratch, self.tid), leftover)
            _remove(running_path(self.scratch, self.tid))
        except OSError:
            pass
        return self

    def begin(self):
        _remove(os.path.join(self.run_dir, REASON_NAME))
        self.start = self.now()
        _write(running_path(self.scratch, self.tid), dict(pid=os.getpid(), proc=self.proc(os.getpid()), start=self.start, tag=self.tag, version=self.version))
        return self

    def _gpu_event(self, wait):
        for i in range(int(wait) + 1):
            if self.reports(self.start):
                return True
            if i < int(wait):
                self.sleep(1)
        return False

    def end(self, rc, verdict="", interrupted=False):
        """-> plain lines for the player. Writes or clears the marker. Never raises (a run's own result stands)."""
        if self.start is None:
            return []
        try:
            return self._end(rc, verdict, interrupted)
        except OSError as e:
            return ["the renderer marker of %s was not written: %s" % (self.tid, e)]
        finally:
            _remove(running_path(self.scratch, self.tid))

    def _end(self, rc, verdict, interrupted):
        seconds = self.now() - self.start
        reason = read_reason(os.path.join(self.run_dir, REASON_NAME), self.start)
        kind = classify(rc, reason)
        bad = abnormal(rc, verdict, interrupted)
        if kind is None and bad and self._gpu_event(0 if interrupted else REPORT_WAIT_S):
            kind = "gpu-event"
        path = state_path(self.scratch, self.tid)
        state = active(_read(path), self.version)
        if kind == "memory":
            return ["%s ended because of memory (%s). That is not a fault of the Metal renderer: the renderer stays as it is" % (self.tid, (reason or {}).get("words") or "it reached its limit")]
        if kind is None:
            if state and int(state["stops"]) < MAX_STOPS and not bad and seconds >= GOOD_SESSION_S:
                _remove(path)                   # a good session: the stops are not in a row any more
            return []
        new = with_stop(state, self.version, kind, rc, self.tag, time.strftime("%Y-%m-%d %H:%M", time.localtime(self.now())))
        _write(path, new)
        if new["stops"] >= MAX_STOPS:
            return ["the Metal renderer stopped %d times in a row with %s (%s): it is off now and the next starts are refused. To allow it again: nps5 doctor --reset-renderer %s"
                    % (new["stops"], self.tid, KINDS[kind], self.tid)]
        return ["the Metal renderer stopped (%s): the next start of %s tries Metal again; if it stops once more, Metal is off for the title until: nps5 doctor --reset-renderer %s" % (KINDS[kind], self.tid, self.tid)]


# ---------------------------------------------------------------- cache folder
def cache_dir(scratch, tid):
    return os.path.join(scratch, "cache", tid, CACHE_NAME)


def cache_words(directory):
    """The words that point a Metal run at its shader cache; the guard keeps its report and its list of refused shaders there too."""
    return [("NPS5_PSM_CACHE_DIR", directory), ("NPS5_PSM_GUARD_DIR", os.path.join(directory, "guard"))]


# ---------------------------------------------------------------- asking (doctor, cache, show)
def choose(tid, environ, flag=None, g=None, titles=None, gpu=None):
    """The choice `nps5 run <id>` would make -> (Choice or None, facts). facts: p, hw, support, row, state, lib, problem, error (why
    --renderer metal cannot be done: the Choice is None then)."""
    run = _load("run", os.path.join(HERE, "run.py"))
    environ = run.machine_env(environ)
    g = g or run._game()
    p = g.Profile(*g.find_profile(tid, environ))
    if titles is None:
        titles = run.parse_titles_env(os.path.join(environ.get("NPS5_PUBLIC_DIR", REPO), "titles", tid + ".env"), environ)
    hw = g.resolve_hw(None, environ)
    vulkan = run.kyty_lib(titles.get("KYTY_LIB"), environ)
    lib, problem = metal_lib(vulkan, environ, titles)
    state, _ = load_state(environ["NPS5_SCRATCH"], tid, nps5_version())
    gpu = gpu or titles.get("GPU") or p.one("gpu")
    facts = dict(p=p, hw=hw, environ=environ, support=g.metal_renderer(p, hw), row=g.renderer_row(p, hw, gpu=gpu), state=state, lib=lib, problem=problem,
                 error="", titles=titles)
    try:
        return decide(tid, gpu, facts["support"], facts["row"], flag, state, config_of(titles, environ), problem), facts
    except Bad as e:
        facts["error"] = str(e)
        return None, facts


def mb(n):
    return "%.1f GB" % (n / 1024.0 ** 3) if n >= 1024 ** 3 else "%d MB" % (n / 1024.0 ** 2)


def tree_size(path):
    """Bytes on disk below a folder (links are not followed)."""
    total = 0
    for dp, dn, fn in os.walk(path):
        for f in fn:
            try: total += os.lstat(os.path.join(dp, f)).st_blocks * 512
            except OSError: pass
    return total


def cache_line(directory):
    """One line about a Metal shader cache folder."""
    if not os.path.isdir(directory):
        return "no Metal shader cache yet: the first start on Metal prepares it"
    tid = os.path.basename(os.path.dirname(directory))
    kv = dict(l.rstrip("\n").partition("=")[::2] for l in log_tail(os.path.join(directory, "prepared.tsv")).splitlines() if "=" in l)
    done = kv.get("date") if kv.get("rc") == "0" else None
    if not done and os.path.isfile(os.path.join(directory, tid + ".prepared")):      # the renderer's own note, at the end of a first start
        done = time.strftime("%Y-%m-%d", time.localtime(os.stat(os.path.join(directory, tid + ".prepared")).st_mtime))
    return "Metal shader cache %s, %s" % (mb(tree_size(directory)), "prepared %s" % done if done else "not prepared yet")


def guard_line(directory):
    """The last report of the GPU guard in a Metal cache folder, or ''."""
    path = os.path.join(directory, "guard", "psm_guard.report")
    try:
        when = os.stat(path).st_mtime
    except OSError:
        return ""
    blocks = log_tail(path).split("\n--- ")
    first = next((l for l in blocks[-1].splitlines() if "guard:" in l), "")
    return "last GPU guard report %s: %s" % (time.strftime("%Y-%m-%d %H:%M", time.localtime(when)), re.sub(r"^\[psm\] guard: ", "", first) or "?")


def title_lines(tid, environ, g=None):
    """The doctor's lines for one title; [] when the title has no Metal settings."""
    choice, f = choose(tid, environ, g=g)
    if f["support"] is None:
        return []
    if choice is None:                         # a setting that is neither metal nor vulkan
        return [f["error"]]
    out = ["%s (%s)" % (NAMES[choice.renderer], "%s: %s" % (choice.source, choice.reason))]
    hard = hard_problem(tid, f["support"], f["problem"])
    if f["state"]:
        out.append("Metal stopped %d time(s) in a row (%s); reset: nps5 doctor --reset-renderer %s" % (int(f["state"]["stops"]), stop_text(f["state"]), tid))
    if choice.renderer == "vulkan":
        out.append("Metal: " + ("cannot run here: " + hard if hard else "only with --renderer metal" if f["support"]["level"] == "flag" else "can be chosen with --renderer metal"))
    d = cache_dir(f["environ"]["NPS5_SCRATCH"], tid)
    out.append(cache_line(d))
    if guard_line(d):
        out.append(guard_line(d))
    return out


def doctor(environ, out=None, g=None):
    """The renderer part of `nps5 doctor`. Never raises."""
    out = out or sys.stdout
    try:
        run = _load("run", os.path.join(HERE, "run.py"))
        environ = run.machine_env(environ)
        g = g or run._game()
        hw = g.resolve_hw(None, environ)
        lib, problem = metal_lib(run.kyty_lib(None, environ), environ, {})
        w = lambda k, v: out.write("  %-22s %s\n" % (k, v))
        out.write("renderers (docs/renderers.md)\n")
        w("Metal library", problem or "found (%s)" % os.path.basename(lib))
        w("this Mac", "unknown" if not hw else "%s, GPU %s, %d GB, macOS %s (%s)" % (hw["chip"], hw["gpufam"], hw["ram_gb"], hw["os"], hw["osbuild"]))
        w("nps5 version", nps5_version())
        for k, v in _load("keelrt", os.path.join(HERE, "keelrt.py")).doctor_lines(environ): w(k, v)
        ids = [t for t in sorted(g.find_all(environ)) if re.fullmatch(r"[A-Z]{4}\d{5}", t)]
        tested = [t for t in ids if g.mac_tested(t, hw)]
        w("tested with Metal here", ", ".join(tested) or "no title on a Mac like this one")
        for tid in ids:
            try:
                for n, line in enumerate(title_lines(tid, environ, g)):
                    w(tid if n == 0 else "", line)
            except Exception as e:                        # one title's broken file must not hide the others
                w(tid, "unknown (%s)" % (str(e) or type(e).__name__))
    except Exception as e:
        out.write("renderers: unknown (%s)\n" % (str(e) or type(e).__name__))


def cmd_reset(argv, environ, out=None):
    """nps5 doctor --reset-renderer [<id>]"""
    out = out or sys.stdout
    ids = [a for a in argv if not a.startswith("-") and a != "doctor"]
    if len(ids) > 1 or any(not re.fullmatch(r"[A-Z]{4}\d{5}", i) for i in ids):
        print("usage: nps5 doctor --reset-renderer [<title id>]", file=sys.stderr); return 2
    run = _load("run", os.path.join(HERE, "run.py"))
    hit = reset(run.machine_env(environ)["NPS5_SCRATCH"], ids[0] if ids else None)
    if hit:
        out.write("the Metal renderer is allowed again for %s\n" % ", ".join(hit))
    else:
        out.write("nothing to reset%s\n" % (" for " + ids[0] if ids else ""))
    return 0


# ---------------------------------------------------------------- the library's own presets against the profiles (developers)
WORD_ROW = re.compile(r'^\s*\{"([A-Z][A-Z0-9_]+)",\s*"([^"]*)"\}', re.M)


def preset_words(text):
    """psm_settings.h -> {table name: {word: value}} of its Word tables, and {title id: [table names]} of PlayTitles."""
    tables = {}
    def one_line(m):
        tables[m.group(1)] = dict(re.findall(r'\{"([A-Z][A-Z0-9_]+)",\s*"([^"]*)"\}', m.group(2)))
        return ""
    text = re.sub(r"constexpr[ \t]+Word[ \t]+(\w+)\[\][ \t]*=[ \t]*\{[ \t]*(\{[^\n]*\})[ \t]*\};", one_line, text)
    for m in re.finditer(r"constexpr\s+Word\s+(\w+)\[\]\s*=\s*\{(.*?)\n\s*\};", text, re.S):
        tables[m.group(1)] = {a: b for a, b in WORD_ROW.findall(m.group(2))}
    titles = {}
    m = re.search(r"PlayTitle\s+PlayTitles\[\]\s*=\s*\{(.*?)\n\s*\};", text, re.S)
    for tid, table in re.findall(r'\{"([A-Z]{4}\d{5})",\s*(\w+)\}', m.group(1) if m else ""):
        titles.setdefault(tid, []).append(table)
    return tables, titles


def preset_want(text, tid, env):
    """-> {word: value}: what the library's play preset makes of a title whose environment is env (it fills in what is not there)."""
    tables, titles = preset_words(text)
    want = collections.OrderedDict()
    for table in titles.get(tid, []) + ["PlaySafeWords", "PlayWords", "FastWords"]:
        for k, v in tables.get(table, {}).items():
            want.setdefault(k, v)
    pacer = env.get("KYTY_PACER", "")
    if "paced" in tables and pacer.isdigit() and int(pacer) >= 10:
        for k, v in tables["paced"].items():
            want.setdefault(k, v)
    return want


def play_env(path):
    """<id>.play.env -> {word: value}: what the title is played with, in the words of a shell (comments after blanks)."""
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = re.sub(r"\s#.*", "", line).strip()
            k, eq, v = line.partition("=")
            if eq and not line.startswith("#"):
                out[k] = v
    return out


SETTINGS_H = os.path.join("src", "graphics", "psm", "psm_settings.h")      # below a Kyty checkout
LAUNCHERS_OWN = ("MallocLargeCache", "KYTY_CP_GAP_STATS", "KYTY_CP_PASS_STATS", "KYTY_FPS_LIMIT_MILLI")     # Metal rows of profiles that no preset of the renderer knows
PLAY_ENV_NOT_OURS = ("NPS5_PSM_LISTS",)         # folders of the machine it is played on; a player's list comes from the launcher


def word_drift(want, env, rows):
    """-> [(word, what it should be or None, what the profile has or None)]. want: {word: value} of the library's presets and what it is
    played with; env: the composed environment of a Metal run; rows: {word: value} of the profile's renderer=metal rows."""
    out = [(k, v, env.get(k)) for k, v in want.items() if env.get(k) != v]
    return out + [(k, None, v) for k, v in rows.items() if k not in want and k not in PLAY_ENV_NOT_OURS + LAUNCHERS_OWN]


def title_drift(g, p, text, environ, play=None):
    """word_drift of one title. Without the presets it is played with (play: their folder), words of the profile that are not the
    renderer's own (NPS5_PSM_*) cannot be judged and are left out."""
    env = {k: v for k, v, _ in g.compose_env(p, hw=g.resolve_hw(None, environ), renderer="metal")}
    rows = dict(c[0].partition("=")[::2] for c in p.get("env") if len(c) > 1 and ("renderer", "metal") in (g.parse_when(c[1])[0] or []))
    want = preset_want(text, p.id, env)
    path = os.path.join(play, p.id + ".play.env") if play else ""
    if path and os.path.isfile(path):
        want.update({k: v for k, v in play_env(path).items() if k not in PLAY_ENV_NOT_OURS})
    else:
        rows = {k: v for k, v in rows.items() if k.startswith("NPS5_PSM_") and k != "NPS5_PSM_PLAY"}
    return word_drift(want, env, rows)


def cmd_words(path, environ, play=None):
    run = _load("run", os.path.join(HERE, "run.py")); g = run._game()
    with open(path, encoding="utf-8") as f:
        text = f.read()
    tables, titles = preset_words(text)
    miss = [t for t in ("PlayWords", "PlaySafeWords", "FastWords") if not tables.get(t)] + sorted({t for ts in titles.values() for t in ts if not tables.get(t)})
    if miss or not titles:                     # the source looks different: saying "ok" would be a lie
        print("renderer words: FAIL, %s is not read right: no %s" % (path, ", ".join(miss) or "PlayTitles")); return 1
    if play and not os.path.isdir(play):
        print("renderer words: FAIL, no folder %s" % play); return 1
    bad = 0
    ids = [t for t in sorted(g.find_all(environ)) if g.metal_renderer(g.Profile(*g.find_profile(t, environ))) is not None]
    for tid in ids:
        drift = title_drift(g, g.Profile(*g.find_profile(tid, environ)), text, environ, play)
        for k, v, have in drift:
            print("renderer words %s: %s: %s" % (tid, k, "the presets no longer have it, the profile has %s" % have if v is None else
                                                 "should be %s, %s" % (v, "the profile lacks it" if have is None else "the profile has %s" % have)))
        print("renderer words %s: %s" % (tid, "ok" if not drift else "FAIL (%d)" % len(drift)))
        bad += bool(drift)
    for tid in sorted(set(titles) - set(ids)):
        print("renderer words %s: FAIL, the library has words for a title whose profile has no Metal settings" % tid); bad += 1
    return 1 if bad else 0


def main(argv, environ=None):
    environ = dict(os.environ if environ is None else environ)
    if argv[:1] == ["words"] and len(argv) in (2, 3):
        return cmd_words(argv[1], environ, argv[2] if len(argv) > 2 else None)
    if argv[:1] == ["show"] and len(argv) in (2, 3):
        choice, f = choose(argv[1], environ, argv[2] if len(argv) > 2 else None)
        print("%s: %s" % (argv[1], f["error"] if choice is None else "%s (%s: %s)" % (choice.renderer, choice.source, choice.reason)))
        return 0 if choice else 1
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
