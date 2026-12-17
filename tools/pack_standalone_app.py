#!/usr/bin/env python3
"""Build a title with `nps5 build` and make its .app run with the Keel runtime (v2.0: keel_gpu.dylib on the Metal renderer;
--runtime kyty: the Kyty library of the Vulkan renderer) and the title's composed environment.

`nps5 build` makes an AnyPS5-only .app: no GPU library, none of the profile, preset or title environment that
`nps5 run` composes. This tool composes that environment (scripts/nps5lib/run.py), checks it, and hands both to
`nps5 build` (NPS5_BUILD_KYTY_LIB, NPS5_LAUNCH_ENV_FILE: ps5recomp pkg/pack), which bundles the library and writes
launch.env. Afterwards it adds the title's small support files to Contents/Resources (for a package: the nps5-pkgfsd
helper that reads it), seeds the prepared shader caches (the Metal renderer's psm cache of a Keel run) into the support
folder, and signs the bundle last, so `codesign --verify --strict` passes.

The game is a package (.pkg) or an extracted dump folder. The composed environment comes from titles/<id>.env, as for
`nps5 run`: GAME= names the same game (`./play GAME --build-only` writes it).

What it does not do, on purpose:
  - the trophy viewer (tools/trophies) is built and bundled when the title runs with NPS5_TROPHIES=1
  - the game dump is never copied, moved or cloned into the .app: the .app points at it (PS4_APP_DIR, read-only);
  - nothing is deleted from the support folder or the build folder;
  - user data and saves stay where `nps5 run` and `nps5 build` put them (${SUPPORT}/userdata, ${SUPPORT}/savedata).

It fails when a value of the composed environment is still an absolute path of this machine after the rewrite
(only the dump and the user data folders may be), and names the variable.

Usage:
  python3 tools/pack_standalone_app.py <PKG_OR_DUMP_DIR> [--title PPSA12345] [--runtime keel|kyty] [-j 4]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NPS5_BIN = os.path.join(REPO, "scripts", "nps5")
NPS5_ENV_SH = os.path.join(REPO, "scripts", "nps5-env.sh")
sys.path.insert(0, os.path.join(REPO, "scripts", "nps5lib"))

# Test sessions and diagnostics of `nps5 run`: not part of a double-clickable .app.
SKIP_KEYS = {
    "NPS5_AUDIO_NULL", "NPS5_RUN_TAG", "NPS5_RUN_CLASS", "NPS5_TITLE_RUN", "NPS5_PERF", "NPS5_KYTY_STATS",
    "KYTY_CP_PASS_STATS", "KYTY_CP_GAP_STATS", "KK_COMPILE_STATS", "KYTY_DUMP_FRAMES", "KYTY_DUMP_FRAMES_EVERY",
    "KYTY_DUMP_DIR", "NPS5_VPAD_SCRIPT", "KYTY_VPAD_RECORD", "KYTY_SCENE_KEYS_SCRIPT",
}

# Machine-specific, or written by `nps5 build` itself with paths inside the bundle.
BUILD_WRITES = {
    "HOME", "TMPDIR", "DYLD_LIBRARY_PATH", "VK_DRIVER_FILES", "VK_ICD_FILENAMES", "SDL_VULKAN_LIBRARY", "NPS5_GPU",
    "NPS5_KYTY_GPU_LIB", "NPS5_RUNS_DIR", "PS4RECOMP_CACHE_DIR", "PS4RECOMP_DATA_DIR", "NPS5_USERDATA_DIR",
    "NPS5_SAVEDATA_DIR", "ANYPS5_SHADER_CACHE_DIR", "NPS5_GPU_CACHE_DIR", "NPS5_TIER1_CACHE", "NPS5_TITLE_ID",
    "NPS5_TITLE", "NPS5_MKDIR", "PS4_APP_DIR",
}

# Point outside the .app on purpose (the dump, read-only); everything else must be inside it or in ${SUPPORT}.
ABSOLUTE_ALLOWED = {"NPS5_APP0_DIR", "PS4_APP_DIR", "KYTY_PIPELINE_LIST_EXE"}

# /var and /private/var are not here: per-user temporary folders (/var/folders/...) live there and differ per machine.
SYSTEM_PREFIXES = ("/usr/", "/bin/", "/sbin/", "/System/", "/Library/", "/dev/")

# Prepared caches: variable -> copied into ${SUPPORT}/kyty-cache/<fingerprint>/<name> (seeded once, never overwritten).
# The folder is named by the fingerprint of the bundled Kyty library, so an update with new codegen starts from its own
# seed instead of the old one (the old folder stays; nothing is deleted).
CACHE_KEYS = (
    "NPS5_PSM_CACHE_DIR", "KYTY_PROGRAM_CACHE_PATH", "KYTY_PIPELINE_JOURNAL_PATH", "KYTY_PIPELINE_KNOWN_PATH", "KYTY_PIPELINE_CACHE_PATH",
    "KYTY_SHADER_PRECOMPILE_PATH", "KK_PIPELINE_ARCHIVE_DIR", "KK_LIBCACHE_DIR", "KK_MSL_OVERRIDE_DIR",
)
# Small support files of the title: copied into Contents/Resources/<name>.
RESOURCE_KEYS = {"KYTY_FAST_MATH_DENY": "fast-math-deny.txt", "KYTY_PIPELINE_LIST": "pipelines.kyplst",
                 "KYTY_FOLIAGE_FILE": "foliage.tsv", "NPS5_PKGFSD": "nps5-pkgfsd"}
# The level fixes `nps5 run` composes (scripts/nps5lib/scenery.py): one folder of patched level files made from the player's own
# dump. It is copied (links followed) into the player's own local .app, Contents/Resources/overlay; never into a repo or release.
OVERLAY_KEY = "NPS5_OVERLAY_DIR"
OVERLAY_NAME = "overlay"
# Resources that are programs: signed on their own (a bundle signature does not cover loose executables).
EXECUTABLE_RESOURCES = {"nps5-pkgfsd"}
# Files and folders inside the Metal renderer's cache folder (NPS5_PSM_CACHE_DIR): they follow it into the seed.
PSM_INSIDE_KEYS = ("NPS5_PSM_GUARD_DIR", "NPS5_PSM_PREMAP")
# The package of the game: points outside the .app on purpose (read-only, never copied). ps5recomp's launch.env check
# only lets the dump and user data folders through, so these lines are added to launch.env after `nps5 build`.
LATE_KEYS = ("NPS5_PKG",)
# The package index of the helper: a cache, kept in the support folder.
PKG_CACHE_KEY = "NPS5_PKG_CACHE_DIR"


def absolute_path(value: str) -> str:
    """The first element of a colon-separated value that is an absolute path outside the operating system's
    folders, "" if none (URLs are not paths)."""
    if "://" in value:
        return ""
    for part in value.split(":"):
        if part.startswith("/") and not part.startswith(SYSTEM_PREFIXES):
            return part
    return ""


def kyty_fingerprint(lib: str) -> str:
    """12 hex of the SHA-256 of the Kyty library that goes into the .app ("" when there is none): the key of the seed folder."""
    if not lib or not os.path.isfile(lib):
        return ""
    h = hashlib.sha256()
    with open(lib, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def rewrite_env(
    env: dict[str, str], fingerprint: str = ""
) -> tuple[dict[str, str], list[tuple[str, str]], list[tuple[str, str]]]:
    """The environment for launch.env, the cache files to seed [(source, name)] and the support files for
    Resources [(source, name)]. Raises SystemExit naming every variable that keeps an absolute path."""
    seed = (fingerprint + "/") if fingerprint else ""
    out: dict[str, str] = {}
    caches: list[tuple[str, str]] = []
    resources: list[tuple[str, str]] = []
    psm_dir = env.get("NPS5_PSM_CACHE_DIR", "").rstrip("/")
    for key, value in env.items():
        if key in SKIP_KEYS or key in BUILD_WRITES or "\n" in value:
            continue
        if key == PKG_CACHE_KEY:
            out[key] = "${SUPPORT}/pkgidx"
        elif key in PSM_INSIDE_KEYS and psm_dir and value.startswith(psm_dir + "/"):
            out[key] = "${SUPPORT}/kyty-cache/" + seed + os.path.basename(psm_dir) + value[len(psm_dir):]
        elif key == OVERLAY_KEY:
            if os.path.isdir(value):
                resources.append((value, OVERLAY_NAME))
                out[key] = "${CONTENTS}/Resources/" + OVERLAY_NAME
            # a folder that is not there (not generated yet): left out, the app starts without level fixes (pack() says so)
        elif key in RESOURCE_KEYS and os.path.isfile(value):
            resources.append((value, RESOURCE_KEYS[key]))
            out[key] = "${CONTENTS}/Resources/" + RESOURCE_KEYS[key]
        elif key in CACHE_KEYS and value:
            name = seed + os.path.basename(value.rstrip("/"))
            caches.append((value, name))
            out[key] = "${SUPPORT}/kyty-cache/" + name
        elif key == "KYTY_FLIGHTREC_DIR":
            out[key] = "${SUPPORT}/runs/flightrec"
        elif key == "NPS5_EXIT_REASON":      # the memory guard's last word of a run: kept in the support folder
            out[key] = "${SUPPORT}/runs/exit-reason.txt"
        else:
            out[key] = value
    left = sorted(k for k, v in out.items() if k not in ABSOLUTE_ALLOWED and k not in LATE_KEYS and absolute_path(v))
    if left:
        raise SystemExit(
            "these variables still hold an absolute path of this machine: "
            + ", ".join(f"{k}={absolute_path(out[k])}" for k in left)
            + "\nadd them to SKIP_KEYS (a test setting), or give them a ${SUPPORT} / ${CONTENTS} form"
        )
    return out, caches, resources


TROPHY_VIEWER_DIR = os.path.join(REPO, "tools", "trophies")
TROPHY_VIEWER_NAME = "NPS5Trophies"


def build_trophy_viewer() -> str:
    """Builds the SwiftUI trophy viewer (tools/trophies, release) and returns the path of its executable. The game's menu bar
    (Trophies Viewer) starts it from NPS5_TROPHY_VIEWER, so a title that runs with NPS5_TROPHIES=1 needs it inside the .app."""
    if shutil.which("swift") is None:
        raise SystemExit("NPS5_TROPHIES=1 needs the trophy viewer in the .app, and `swift` was not found (Xcode command line tools)")
    subprocess.run(["swift", "build", "-c", "release", "--quiet"], cwd=TROPHY_VIEWER_DIR, check=True)
    bin_dir = subprocess.check_output(["swift", "build", "-c", "release", "--show-bin-path"], cwd=TROPHY_VIEWER_DIR).decode().strip()
    exe = os.path.join(bin_dir, TROPHY_VIEWER_NAME)
    if not os.path.isfile(exe):
        raise SystemExit(f"{exe} was not built")
    return exe


def launch_env_text(env: dict[str, str], late: bool = False) -> str:
    """The lines for ps5recomp (late=False: without LATE_KEYS) or the LATE_KEYS lines alone, appended to launch.env afterwards."""
    lines = ["# composed by tools/pack_standalone_app.py"]
    lines += [f"{k}={env[k]}" for k in sorted(env) if (k in LATE_KEYS) == late]
    if late:
        return "\n".join(lines) + "\n"
    # a cache folder (KK_*_DIR) must exist when the app starts: the launcher creates it
    lines += [f"NPS5_MKDIR={env[k]}" for k in sorted(env) if k in CACHE_KEYS and k.endswith("_DIR")]
    return "\n".join(lines) + "\n"


def _resolve_env() -> dict[str, str]:
    out = subprocess.check_output(["bash", "-c", '. "$1" && env -0', "_", NPS5_ENV_SH], env=dict(os.environ)).decode(
        errors="replace"
    )
    env = dict(os.environ)
    for kv in out.split("\0"):
        k, eq, v = kv.partition("=")
        if eq and k.startswith("NPS5_"):
            env[k] = v
    return env


def _compose(title_id: str, environ: dict[str, str], runtime: str = "keel"):
    import run as runmod

    opts = {"play": True, "dry": True, "class": "func", "patch": "dr", "env": [], "secs": None, "until": None,
            "scene": None, "arm": None, "bin": None, "gpu": None, "workdir": None, "save": None, "scenery": None,
            "tag": "app-pack", "runtime": runtime,
            # keel: the Metal renderer of the Keel library (v2.0 default); kyty: the Vulkan library
            "renderer": "vulkan" if runtime == "kyty" else None}
    return runmod.compose(title_id, opts, environ)


def _clone(src: str, dst: str) -> None:
    """Copy src to dst, APFS copy-on-write when possible; never overwrites."""
    if os.path.exists(dst):
        return
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if subprocess.run(["cp", "-c", "-R", src, dst], stderr=subprocess.DEVNULL).returncode != 0:
        if os.path.exists(dst):
            shutil.rmtree(dst, ignore_errors=True)
        subprocess.run(["cp", "-R", src, dst], check=True)


def _find_app(apps_dir: str, title_id: str) -> str:
    for entry in sorted(os.listdir(apps_dir)):
        plist = os.path.join(apps_dir, entry, "Contents", "Info.plist")
        if entry.endswith(".app") and os.path.isfile(plist):
            with open(plist, errors="replace") as f:
                if f"com.nativeps5.{title_id}" in f.read():
                    return os.path.join(apps_dir, entry)
    raise SystemExit(f"no .app for {title_id} in {apps_dir} after nps5 build")


def bundle_problems(app: str, env: dict[str, str], kyty_lib: str) -> list[str]:
    """What the .app that `nps5 build` made lacks: every composed KEY=VALUE line in Contents/Resources/launch.env and, with a Kyty
    library, that library in Contents/Frameworks and the launch lines that select it. A ps5recomp without NPS5_LAUNCH_ENV_FILE /
    NPS5_BUILD_KYTY_LIB ignores both variables and builds an AnyPS5-only .app; this names that instead of printing "Ready"."""
    path = os.path.join(app, "Contents", "Resources", "launch.env")
    if not os.path.isfile(path):
        return [f"{path} is missing"]
    with open(path, encoding="utf-8", errors="replace") as f:
        have = {l.rstrip("\r") for l in f.read().split("\n")}
    out = [f"launch.env lacks {k}={v}" for k, v in sorted(env.items()) if f"{k}={v}" not in have]
    if kyty_lib:
        name = os.path.basename(kyty_lib)
        if not os.path.isfile(os.path.join(app, "Contents", "Frameworks", name)):
            out.append(f"Contents/Frameworks/{name} is missing")
        for line in ("NPS5_GPU=kyty", "NPS5_KYTY_GPU_LIB=${CONTENTS}/Frameworks/" + name):
            if line not in have:
                out.append(f"launch.env lacks {line}")
    if out:
        out.append("is the ps5recomp `nps5 build` one that reads NPS5_LAUNCH_ENV_FILE and NPS5_BUILD_KYTY_LIB?")
    return out


def title_of(game: str, title: str = "") -> str:
    """The title id of the game: --title, else the folder's sce_sys/param.json, else PPSAnnnnn in a package's file name."""
    if title:
        if not re.fullmatch(r"PPSA\d{5}", title):
            raise SystemExit(f"--title {title}: not a title id (PPSA12345)")
        return title
    if os.path.isdir(game):
        param = os.path.join(game, "sce_sys", "param.json")
        if not os.path.isfile(param):
            raise SystemExit(f"{param} not found: is {game} an extracted title folder? (a package: give the .pkg)")
        with open(param, encoding="utf-8") as f:
            return json.load(f)["titleId"]
    if os.path.isfile(game):
        m = re.search(r"PPSA\d{5}", os.path.basename(game))
        if m:
            return m.group(0)
        raise SystemExit(f"{game}: no title id in the file name; add --title PPSA12345")
    raise SystemExit(f"{game}: no such file or folder")


def runtime_problems(runtime: str, gpu: str, lib: str, env: dict[str, str]) -> list[str]:
    """What is wrong with the library of the composed plan for the chosen runtime ("" list: nothing)."""
    out = []
    if gpu != "kyty" or not lib:
        out.append(f"the composed plan has no GPU library (gpu={gpu or '-'}): is the library built (scripts/build.sh kyty / keel) and named in NPS5_KEEL_LIB?")
    elif runtime == "keel" and not os.path.basename(lib).startswith("keel_gpu"):
        out.append(f"--runtime keel, but the library is {os.path.basename(lib)}, not keel_gpu*.dylib (no Keel library found: NPS5_KEEL_LIB)")
    elif not os.path.isfile(lib):
        out.append(f"{lib} is not a file")
    if runtime == "keel" and env.get("NPS5_RENDERER") not in (None, "metal"):
        out.append(f"the Keel runtime runs on the Metal renderer, the plan has {env.get('NPS5_RENDERER')}")
    return out


def pkg_problems(game: str, env: dict[str, str]) -> list[str]:
    """A package must be the game the composed environment (titles/<id>.env GAME=) reads, with its helper."""
    if not os.path.isfile(game):
        return []
    out = []
    if os.path.realpath(env.get("NPS5_PKG", "")) != os.path.realpath(game):
        out.append(f"the composed environment reads {env.get('NPS5_PKG') or 'no package'}, not {game}: set GAME= in titles/<id>.env (./play GAME --build-only writes it)")
    if not os.path.isfile(env.get("NPS5_PKGFSD", "")):
        out.append("NPS5_PKGFSD (the nps5-pkgfsd helper that reads a package) is not set or not a file")
    return out


def support_dir(title_id: str, support: str = "") -> str:
    """The support folder of the .app as a double-click sees it: the launcher (assets/launcher.c) uses NPS5_HOME only when the
    environment has it, and LaunchServices (Finder, `open`) does not pass it on, so the seed goes where the launcher looks
    without it: ~/Library/Application Support/nativeps5/<id>. --support names another folder (an app started from a shell with
    NPS5_HOME set to its parent)."""
    return support or os.path.join(os.path.expanduser("~/Library/Application Support/nativeps5"), title_id)


LAUNCHER_LINES_DEFAULT = 256     # ps5recomp pkg/pack/assets/launcher.c: char lines[256][1536]; lines beyond it are silently dropped


def copy_overlay(src: str, dst: str) -> int:
    """Copies the overlay folder into the .app with links followed (a merged overlay is made of symlinks into the scratch folder), without
    hidden files and the .meta.json of the generator. -> number of files. Raises SystemExit when a link is dangling or nothing was copied."""
    n = 0
    for root, dirs, files in os.walk(src, followlinks=True):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for f in sorted(files):
            if f.startswith(".") or f.endswith(".meta.json"):
                continue
            from_ = os.path.join(root, f)
            if not os.path.isfile(from_):
                raise SystemExit(f"overlay {src}: {from_} is a dangling link")
            to = os.path.join(dst, os.path.relpath(from_, src))
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copy2(from_, to)
            n += 1
    if not n:
        raise SystemExit(f"overlay {src} holds no files")
    return n


def launcher_line_cap(launcher_c: str) -> int:
    """The number of launch.env lines the launcher source reads (`char lines[N][...]`, or `lines[MAX_ENV_LINES]` with the enum), the default
    when it cannot be told."""
    m = re.search(r"MAX_ENV_LINES\s*=\s*(\d+)", launcher_c)
    if m:
        return int(m.group(1))
    m = re.search(r"char\s+lines\[(\d+)\]\[\d+\]", launcher_c)
    return int(m.group(1)) if m else LAUNCHER_LINES_DEFAULT


def line_cap_problem(env_text: str, cap: int) -> str:
    """"" or the message: the launcher keeps only the first `cap` KEY=VALUE lines of launch.env, so the rest would never reach the game
    (v2.0 Keel profiles compose about 290 lines; the package line, the helper and psm words are at the end)."""
    n = sum(1 for l in env_text.splitlines() if l.strip() and not l.startswith("#") and "=" in l)
    if n <= cap:
        return ""
    return (f"launch.env has {n} lines, the launcher of this ps5recomp reads {cap}: the rest is dropped without a word. "
            "Raise `char lines[...]` and the loop bound in ps5recomp pkg/pack/assets/launcher.c (and rebuild nps5), then pack again")


def seal_command(app: str, game: str) -> list[str]:
    """Writes the app seal again (scripts/nps5lib/appseal.py): `nps5 build` sealed launch.env before this tool appended the
    package line, so the runtime's start guard would refuse the app ("launch.env has another size than the build wrote").
    --no-sign: the bundle is signed once, last, by this tool."""
    return [NPS5_BIN, "verify-app", app, "--seal", "--game", game, "--no-sign"]


def pack(game: str, jobs: int, title: str = "", runtime: str = "keel", support: str = "") -> str:
    environ = _resolve_env()
    title_id = title_of(game, title)

    plan = _compose(title_id, environ, runtime)
    kyty_lib = plan.env.get("NPS5_KYTY_GPU_LIB", "") if plan.gpu == "kyty" else ""
    bad = runtime_problems(runtime, plan.gpu, kyty_lib, plan.env) + pkg_problems(game, plan.env)
    if bad:
        raise SystemExit("cannot pack:\n  " + "\n  ".join(bad))
    env, caches, resources = rewrite_env(plan.env, kyty_fingerprint(kyty_lib))
    viewer = ""
    if plan.env.get("NPS5_TROPHIES") == "1" and kyty_lib:
        viewer = build_trophy_viewer()
        env["NPS5_TROPHY_VIEWER"] = "${CONTENTS}/Resources/" + TROPHY_VIEWER_NAME

    support = support_dir(title_id, support)
    apps_dir = os.path.join(environ["NPS5_SCRATCH"], "apps")
    os.makedirs(apps_dir, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="nps5-pack-") as tmp:
        env_file = os.path.join(tmp, "launch.env")
        with open(env_file, "w", encoding="utf-8") as f:
            f.write(launch_env_text(env))
        build_env = dict(os.environ, NPS5_LAUNCH_ENV_FILE=env_file)
        if kyty_lib:
            build_env["NPS5_BUILD_KYTY_LIB"] = kyty_lib  # the opt-in of `nps5 build`; NPS5_KYTY_GPU_LIB (nps5-env.sh) does not switch it
        subprocess.run([NPS5_BIN, "build", game, "-o", apps_dir, "-j", str(jobs)], check=True, env=build_env)

    app = _find_app(apps_dir, title_id)
    late = launch_env_text(env, late=True).splitlines()[1:]
    if late:
        with open(os.path.join(app, "Contents", "Resources", "launch.env"), "a", encoding="utf-8") as f:
            f.write("\n".join(late) + "\n")
    with open(os.path.join(app, "Contents", "Resources", "launch.env"), encoding="utf-8", errors="replace") as f:
        written = f.read()
    cap = LAUNCHER_LINES_DEFAULT
    launcher_c = os.path.join(environ.get("NPS5_RECOMP_DIR", ""), "pkg", "pack", "assets", "launcher.c")
    if os.path.isfile(launcher_c):
        with open(launcher_c, encoding="utf-8", errors="replace") as f:
            cap = launcher_line_cap(f.read())
    over = line_cap_problem(written, cap)
    if over:
        raise SystemExit(f"{app}: {over}")
    bad = bundle_problems(app, env, kyty_lib)
    if bad:
        raise SystemExit(f"{app}: the .app does not carry the composed environment:\n  " + "\n  ".join(bad))
    res = os.path.join(app, "Contents", "Resources")
    if OVERLAY_KEY in plan.env and OVERLAY_KEY not in env:
        print(f"WARNING: the level fixes ({plan.env[OVERLAY_KEY]}) are not generated yet: the app gets none. Run the game once (./play) first.",
              file=sys.stderr)
    for src, name in resources:
        if os.path.isdir(src):
            copy_overlay(src, os.path.join(res, name))
            continue
        shutil.copy2(src, os.path.join(res, name))
        if name in EXECUTABLE_RESOURCES:
            subprocess.run(["codesign", "--force", "--sign", "-", "--timestamp=none", os.path.join(res, name)], check=True)
    if viewer:
        shutil.copy2(viewer, os.path.join(res, TROPHY_VIEWER_NAME))
        subprocess.run(["codesign", "--force", "--sign", "-", "--timestamp=none", os.path.join(res, TROPHY_VIEWER_NAME)], check=True)
    for src, name in caches:
        if not os.path.exists(src):  # not produced yet (no prepared cache, or a journal only): the app creates it
            continue
        _clone(src, os.path.join(support, "kyty-cache", name))
    for sub in ("kk-archive", "kk-libcache", "metal-shaders"):
        os.makedirs(os.path.join(support, "kyty-cache", sub), exist_ok=True)

    # launch.env and Resources were changed after the build sealed them: seal again, then sign (the seal comes before the signature)
    subprocess.run(seal_command(app, game), check=True)

    # The last change to the bundle is made: sign it (frameworks and executables were signed by nps5 build).
    subprocess.run(["codesign", "--force", "--sign", "-", "--timestamp=none", app], check=True)
    subprocess.run(["codesign", "--verify", "--strict", app], check=True)
    print(f"Ready: {app}")
    return app


def main() -> int:
    p = argparse.ArgumentParser(description="nps5 build, with Kyty and the title's composed environment in the .app.")
    p.add_argument("game", help="the game: its .pkg or the extracted title folder (read-only; never copied into the .app)")
    p.add_argument("--title", default="", help="the title id (PPSA12345) when the package's file name does not carry it")
    p.add_argument("--runtime", choices=("keel", "kyty"), default="keel", help="keel (default, v2.0): keel_gpu.dylib on the Metal renderer; kyty: the Vulkan library")
    p.add_argument("--support", default="", help="the folder that gets the seeded caches (default: ~/Library/Application Support/nativeps5/<id>, where a double-clicked app looks)")
    p.add_argument("-j", "--jobs", type=int, default=4)
    ns = p.parse_args()
    pack(ns.game, ns.jobs, ns.title, ns.runtime, ns.support)
    return 0


if __name__ == "__main__":
    sys.exit(main())
