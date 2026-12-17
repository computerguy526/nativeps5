#!/usr/bin/env python3
"""keelrt: the runtime choice of `nps5 run` (keel/main only; docs/runtime-keel.md). Python 3, standard library only.

  --runtime kyty|keel   which GPU library family starts the title. kyty (default) = today's: the Kyty fork's library (kyty_gpu_psm.dylib
                        for the Metal renderer). keel = the library of project Keel, NPS5_KEEL_LIB, on the Metal renderer.
  RUNTIME=keel          the same in titles/<id>.env;  NPS5_RUNTIME in the environment / nps5.conf. Order: --runtime > RUNTIME= > NPS5_RUNTIME.
  NPS5_KEEL_LIB         a keel_gpu*.dylib, or the folder that holds keel_gpu.dylib. KEEL_LIB= in titles/<id>.env names it per title.

Nothing here runs unless keel was asked for. A keel run never touches the Metal fallback marker of the title (renderer.py Session), so
an experimental library cannot switch a player's Metal renderer off, and profile rows with `runtime=keel` hold only in such a run."""
import os

RUNTIMES = ("kyty", "keel")
LIB_NAME = "keel_gpu.dylib"


class Bad(Exception):
    pass


def choose(opt, titles, environ, found=False):
    """-> (runtime, where). opt: the --runtime value or None. Raises Bad on a word that is neither kyty nor keel.
    Nothing said: keel when its library is found (`found`: lib_path(..., dirs) has no problem), the v2.0 default for every title; else kyty."""
    for value, where in ((opt, "--runtime"), (titles.get("RUNTIME"), "RUNTIME="), (environ.get("NPS5_RUNTIME"), "NPS5_RUNTIME")):
        if value:
            if value not in RUNTIMES:
                raise Bad("%s is kyty or keel, not %r" % (where, value))
            return value, where
    if found:
        return "keel", "default"
    return "kyty", "default (no Keel library found)"


def is_release(environ, here=None):
    """A release app bundle, not a checkout. NPS5_RELEASE=1|0 says it outright (tests, packaging); else the launcher's own folder sits inside
    a `<name>.app/Contents/` tree. The path is the most reliable signal: a bundle is always that layout, a checkout never is, and (unlike a
    missing .git, or a preset file the player can delete) nothing a player or a test sets by accident changes it."""
    v = environ.get("NPS5_RELEASE")
    if v in ("0", "1"):
        return v == "1"
    here = os.path.realpath(here or os.path.dirname(os.path.abspath(__file__)))
    return ".app" + os.sep + "Contents" + os.sep in here + os.sep


def lib_path(titles, environ, dirs=()):
    """-> (path, problem): NPS5_KEEL_LIB (titles KEEL_LIB wins), a file keel_gpu*.dylib or the folder that holds keel_gpu.dylib.
    problem is '' when the file is there. A Kyty library is never accepted: the control arm is the other runtime, not this one."""
    named = titles.get("KEEL_LIB") or environ.get("NPS5_KEEL_LIB")
    if not named:
        for d in dirs:                      # beside the Kyty library of the build: where a release puts it
            c = os.path.join(d, LIB_NAME)
            if d and os.path.isfile(c):
                return c, ""
        return "", "NPS5_KEEL_LIB is not set and no keel_gpu.dylib is beside the Kyty library (the keel_gpu.dylib to start; --runtime keel)"
    p = os.path.expanduser(named)
    if not p.endswith(".dylib"):
        p = os.path.join(p, LIB_NAME)
    base = os.path.basename(p)
    if not (base.startswith("keel_gpu") and base.endswith(".dylib")):
        return p, "the Keel library is called keel_gpu*.dylib, not %s (a Kyty library belongs to --runtime kyty)" % base
    if not os.path.isfile(p):
        return p, "the Keel library is not there (%s)" % p
    return p, ""


def describe(runtime, where, lib=""):
    """The dry-run line."""
    if runtime == "keel":
        return "runtime: keel (%s), library %s; profile rows with runtime=keel hold, the Metal fallback marker is not touched" % (where, lib or "-")
    return "runtime: kyty (%s)" % where


def doctor_lines(environ):
    """The doctor's lines about the runtime: [(key, text)]. Never raises."""
    try:
        path, problem = lib_path({}, environ)
        if not environ.get("NPS5_KEEL_LIB"):
            return [("Keel runtime", "not configured (NPS5_KEEL_LIB unset): every title uses the Kyty runtime; try one with --runtime keel")]
        return [("Keel runtime", problem or "found (%s); start a title with --runtime keel" % os.path.basename(path))]
    except Exception as e:
        return [("Keel runtime", "unknown (%s)" % (str(e) or type(e).__name__))]
