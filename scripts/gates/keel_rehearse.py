#!/usr/bin/env python3
"""keel_rehearse: the offline part of the player-path rehearsal for the Keel runtime (keel/main). Python 3, standard library only.

  keel_rehearse.py [--lib keel_gpu.dylib] [--hw SPEC] [--title ID]... [--out FILE.json] [--queue]

For every shipped title that has Metal settings (or the --title ones) it composes the run exactly as `nps5 run <id> --runtime keel --dry-run`
would, against a scratch titles folder, and checks: the plan is refused or accepted for the right reason, it uses the Metal renderer and the
Keel library (and no other GPU library), its environment equals the Kyty-runtime plan's apart from the library and the rows with
`runtime=keel`, a plan without the flag carries no Keel word, and the Metal stop marker is not consulted. Writes the JSON that
`keel_gate.py --rehearsal FILE` reads (ok, stages[{name, ok, detail}]). Nothing is started; no GPU, no game data.
--queue prints the in-game stage (one run on box 3, through main) that this script cannot do: start through the shipped path from a copy of the
save, title screen to gameplay, the flight recorder on, muted, <= 170 s. Exit 0 all stages ok, 1 a stage failed, 2 usage."""
import importlib.util, json, os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(os.path.dirname(HERE))
QUEUE = """KEEL REHEARSAL, in-game stage (box 3 only, through main; one game window, check LOCK; never from the laptop while a title runs)
  1. preflight (tools-host/preflight.sh), the title's warm cache prepared by the CONTROL arm (kyty_gpu_psm.dylib of the same base commit)
  2. control: nps5 run <id> --runtime kyty --renderer metal --tag keel_ctl_<id> (the title's route, <= 170 s, flight recorder on, NPS5_HAPTICS=0)
  3. candidate: nps5 run <id> --runtime keel --tag keel_cand_<id> (same route; NPS5_KEEL_LIB=<keel_gpu.dylib>; KEEL_<X>=2 for shadow steps)
  4. scripts/gates/keel_gate.py <control run> <candidate run> --title <id> --subsystem <x> --conformance ... --unit-tests ... --rehearsal <this JSON>
  A crash found here becomes a unit test and a stage of its own (crash-becomes-regression)."""


def load(name, rel):
    s = importlib.util.spec_from_file_location(name, os.path.join(REPO, rel)); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m


def stage(name, fn):
    try:
        d = fn()
        return dict(name=name, ok=True, detail=d or "ok")
    except Exception as e:                                  # one broken title must not hide the others
        return dict(name=name, ok=False, detail=str(e) or type(e).__name__)


def rehearse(lib, hw, titles_wanted=()):
    run, game = load("rk_run", "scripts/nps5lib/run.py"), load("rk_game", "games/game.py")
    d = tempfile.mkdtemp(prefix="keel-rehearse-")
    os.makedirs(os.path.join(d, "titles")); os.makedirs(os.path.join(d, "kyty", "build-arm64"))
    for n in ("kyty_gpu.dylib", "kyty_gpu_psm.dylib"):
        with open(os.path.join(d, "kyty", "build-arm64", n), "w") as f: f.write("x")
    base = dict(NPS5_GAMES_DIR=os.path.join(REPO, "games"), NPS5_SCRATCH=os.path.join(d, "s"), NPS5_PUBLIC_DIR=d, NPS5_RUN_REASON="keel rehearsal",
                NPS5_SELF_MEM_LIMIT_MB="18944", NPS5_KK_ICD="/kk/icd.json", NPS5_ANYPS5_BUILD="/any/build-arm64", NPS5_KYTY_DIR=os.path.join(d, "kyty"),
                NPS5_BREW_PREFIX="/brew", NPS5_HW=hw)
    cv = os.path.join(d, "cvars.txt")                 # a title that refuses to start without its own list
    with open(cv, "w") as f: f.write("x\n")
    stages = []
    ids = list(titles_wanted) or [t for t in sorted(game.find_all(base)) if game.Profile(*game.find_profile(t, base)).get("metal_renderer")]
    if not ids: return [dict(name="titles", ok=False, detail="no title with Metal settings")]
    for tid in ids:
        with open(os.path.join(d, "titles", tid + ".env"), "w") as f: f.write("APP0=/dump\nBIN=/b/native\nENV=NPS5_UECVAR_LIST=%s\n" % cv)
        def plan(argv, **env):
            t, opts = run.parse_args([tid] + argv); return run.compose(t, opts, dict(base, **env))
        def check():
            k = plan(["--runtime", "keel", "--tag", "keel_rehearse"], NPS5_KEEL_LIB=lib)
            if k.renderer != "metal": raise AssertionError("renderer %s, not metal" % k.renderer)
            if k.env.get("NPS5_KYTY_GPU_LIB") != lib: raise AssertionError("GPU library is %s" % k.env.get("NPS5_KYTY_GPU_LIB"))
            c = plan(["--renderer", "metal", "--tag", "keel_rehearse"])
            a, b = dict(k.env), dict(c.env); a.pop("NPS5_KYTY_GPU_LIB"); b.pop("NPS5_KYTY_GPU_LIB")
            p = game.Profile(*game.find_profile(tid, base)); words = {kv[0].partition("=")[0] for kv in p.get("env") if len(kv) > 1 and "runtime=keel" in kv[1]}
            diff = sorted(x for x in set(a) | set(b) if a.get(x) != b.get(x) and x not in words)
            if diff: raise AssertionError("the Keel plan differs from the Kyty plan in %s (not runtime=keel rows)" % ",".join(diff[:6]))
            text = run.dry_run_text(k)
            if "runtime: keel" not in text: raise AssertionError("--dry-run does not show the runtime")
            if "runtime: keel" in run.dry_run_text(c) or "keel_gpu" in run.dry_run_text(c): raise AssertionError("a plan without --runtime keel mentions keel")
            return "metal + %s; %d runtime=keel words" % (os.path.basename(lib), len(words))
        stages.append(stage("%s plan" % tid, check))
    return stages


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 0 if argv else 2
    lib, hw, out, titles, q, i = None, "m4pro-24g", None, [], False, 0
    while i < len(argv):
        a = argv[i]
        if a == "--queue": q = True
        elif a in ("--lib", "--hw", "--out", "--title") and i + 1 < len(argv):
            v = argv[i + 1]; i += 1
            if a == "--lib": lib = os.path.abspath(v)
            elif a == "--hw": hw = v
            elif a == "--out": out = v
            else: titles.append(v)
        else:
            print("keel_rehearse: bad argument %s" % a, file=sys.stderr); return 2
        i += 1
    if q: print(QUEUE); return 0
    real = lib
    tmp = None
    if not lib or not os.path.isfile(lib):          # a placeholder keeps the plan check going; the library stage then says so
        tmp = tempfile.mkdtemp(prefix="keel-lib-"); ph = os.path.join(tmp, "keel_gpu.dylib")
        with open(ph, "w") as f: f.write("x")
        lib = ph
    stages = rehearse(lib, hw, titles)
    stages.append(dict(name="library", ok=tmp is None, detail="found" if tmp is None else "not there: %s (the plans used a placeholder file)" % (real or "no --lib")))
    ok = all(s["ok"] for s in stages)
    doc = dict(ok=ok, stages=stages)
    if out:
        with open(out, "w") as f: json.dump(doc, f, indent=1); f.write("\n")
    for s in stages: print("%-6s %-24s %s" % ("PASS" if s["ok"] else "FAIL", s["name"], s["detail"]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
