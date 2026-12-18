#!/usr/bin/env python3
"""stampcheck: the stale-build check ("both binaries stale", the wv9 trap: a shim was committed, the run used old tables).

  stampcheck.py write STAMP [--translator F] [--nps5 F] [--shim PATH]... [--runtime PATH]... [--recomp DIR]
  stampcheck.py check STAMP [--warn] [--quiet]
  exit: 0 current, 2 stale (check), 3 no stamp (a note: nothing to compare), 4 usage

A stamp is a small JSON file written next to a translation (default name `nps5.stamp`, or `bringup.stamp`). It holds the
sha256 of: the translator binary (ps4-recomp / ps5recomp), the nps5 Go binary, the emitter shim table sources (what the
translator binary was built from) and the runtime library sources, plus the mtime of each source tree. `check` re-hashes
the recorded paths and says which part moved, e.g.
    shim table changed since translate: re-translate (delete nps5.stamp)
It also catches the binary being OLDER than its sources (source committed, binary not rebuilt) so a re-translate with a
stale binary is not blessed. `--warn` prints but exits 0 (the loud-warning mode); the runner refuses on exit 2 unless
NPS5_STAMP_WARN=1 (nps5 run) / `--warn` (run.sh). --recomp DIR fills the defaults from a ps5recomp / ps4-recomp tree:
translator bin/ps4-recomp|bin/ps5recomp|out/..., nps5 bin/nps5|out/nps5, shim pkg/emitter/*.go (no tests), runtime pkg/runtime.
Standard library only; reads file bytes and names, no game content.
"""
import argparse, hashlib, json, os, sys

SRC_EXT = (".go", ".c", ".h", ".cc", ".cpp", ".hpp", ".m", ".mm", ".s", ".S", ".tsv", ".json", ".inc", ".def")
SKIP = {".git", "vendor", "node_modules", "__pycache__", "testdata"}
LABEL = {"translator": "translator binary", "nps5": "nps5 binary", "shim": "shim table", "runtime": "runtime lib sources"}
REMEDY = {"translator": "re-translate (delete nps5.stamp)", "nps5": "rebuild nps5, re-translate (delete nps5.stamp)",
          "shim": "re-translate (delete nps5.stamp)", "runtime": "rebuild the runtime lib, re-translate (delete nps5.stamp)"}


def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def files_of(path):
    if os.path.isfile(path):
        return [path]
    out = []
    for dp, dns, fns in os.walk(path):
        dns[:] = sorted(d for d in dns if d not in SKIP)
        for fn in sorted(fns):
            if fn.endswith(SRC_EXT) and not fn.endswith("_test.go"):
                out.append(os.path.join(dp, fn))
    return out


def hash_paths(paths, flat=False):
    """-> (sha, newest mtime) over the source files of the paths (flat: a directory's own files only)."""
    h, newest = hashlib.sha256(), 0.0
    for p in sorted(paths):
        fl = [os.path.join(p, f) for f in sorted(os.listdir(p)) if f.endswith(SRC_EXT) and not f.endswith("_test.go")
              and os.path.isfile(os.path.join(p, f))] if flat and os.path.isdir(p) else files_of(p)
        for f in fl:
            h.update(os.path.relpath(f, os.path.dirname(p) or ".").encode() + b"\0" + sha_file(f).encode() + b"\n")
            newest = max(newest, os.path.getmtime(f))
    return h.hexdigest(), newest


def component(name, paths):
    paths = [os.path.abspath(p) for p in paths]
    missing = [p for p in paths if not os.path.exists(p)]
    if name in ("translator", "nps5"):
        return {"paths": paths, "sha": sha_file(paths[0]) if not missing else None, "mtime": os.path.getmtime(paths[0]) if not missing else 0}
    sha, newest = hash_paths(paths, flat=(name == "shim"))
    return {"paths": paths, "sha": sha, "mtime": newest}


def first_existing(base, *rels):
    for r in rels:
        if os.path.exists(os.path.join(base, r)):
            return os.path.join(base, r)
    return None


def build_stamp(translator, nps5, shim, runtime):
    comps = {}
    if translator: comps["translator"] = component("translator", [translator])
    if nps5: comps["nps5"] = component("nps5", [nps5])
    if shim: comps["shim"] = component("shim", shim)
    if runtime: comps["runtime"] = component("runtime", runtime)
    return {"format": "nps5-stamp", "version": 1, "components": comps}


def compare(stamp):
    """-> list of (component, message). Empty = current."""
    out, comps = [], stamp.get("components", {})
    for name, rec in comps.items():
        cur = component(name, rec["paths"])
        if cur["sha"] is None:
            out.append((name, "%s is gone (%s): %s" % (LABEL[name], rec["paths"][0], REMEDY[name]))); continue
        if cur["sha"] != rec["sha"]:
            out.append((name, "%s changed since translate: %s" % (LABEL[name], REMEDY[name])))
    # the binary a source tree is built into must not be older than that tree (source committed, binary not rebuilt).
    # Only the shim table is built into the translator/nps5 binaries; runtime sources are compiled into each translation
    # at translate time (their sha above catches an edit since then), so a runtime edit never makes the binaries stale.
    if "shim" in comps:
        for b in ("translator", "nps5"):
            if b in comps and os.path.exists(comps[b]["paths"][0]):
                cur_src = component("shim", comps["shim"]["paths"])["mtime"]
                if os.path.getmtime(comps[b]["paths"][0]) + 1 < cur_src:
                    out.append((b, "%s is older than its sources (shim table edited after it was built): rebuild it, then re-translate (delete nps5.stamp)" % LABEL[b]))
    return out


def check_file(path):
    """-> (code, [messages]); 0 current, 2 stale, 3 no stamp."""
    if not os.path.isfile(path):
        return 3, ["no stamp %s: cannot tell whether this build is current (stampcheck.py write ... after translate)" % path]
    try:
        with open(path) as f:
            st = json.load(f)
        probs = compare(st)
    except (ValueError, OSError, KeyError) as e:
        return 2, ["stamp %s unreadable (%s): delete it and re-translate" % (path, e)]
    return (2, [m for _, m in probs]) if probs else (0, ["stamp current"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("write", "check")); ap.add_argument("stamp")
    ap.add_argument("--translator"); ap.add_argument("--nps5"); ap.add_argument("--recomp")
    ap.add_argument("--shim", action="append", default=[]); ap.add_argument("--runtime", action="append", default=[])
    ap.add_argument("--warn", action="store_true"); ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "write":
        r = a.recomp
        tr = a.translator or (r and first_existing(r, "bin/ps4-recomp", "bin/ps5recomp", "out/ps4-recomp", "out/ps5recomp"))
        n5 = a.nps5 or (r and first_existing(r, "bin/nps5", "out/nps5"))
        shim = a.shim or ([os.path.join(r, "pkg", "emitter")] if r and os.path.isdir(os.path.join(r, "pkg", "emitter")) else [])
        rt = a.runtime or ([os.path.join(r, "pkg", "runtime")] if r and os.path.isdir(os.path.join(r, "pkg", "runtime")) else [])
        st = build_stamp(tr, n5, shim, rt)
        if not st["components"]:
            print("stampcheck: nothing to stamp (give --recomp or --translator/--nps5/--shim/--runtime)", file=sys.stderr); return 4
        tmp = a.stamp + ".new"
        with open(tmp, "w") as f:
            json.dump(st, f, indent=1)
        os.replace(tmp, a.stamp)
        if not a.quiet:
            print("stampcheck: wrote %s (%s)" % (a.stamp, ", ".join(sorted(st["components"]))))
        return 0
    code, msgs = check_file(a.stamp)
    if not a.quiet or code:
        for m in msgs:
            print(("stampcheck: STALE: " if code == 2 else "stampcheck: ") + m, file=sys.stderr if code else sys.stdout)
    return 0 if (a.warn and code == 2) else code


if __name__ == "__main__":
    sys.exit(main())
