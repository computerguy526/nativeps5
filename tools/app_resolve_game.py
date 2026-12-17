#!/usr/bin/python3
"""Launch hook of a packed standalone game .app: finds the player's game when it is not where the app was packed.

Shipped as Contents/Resources/nps5-resolve-game (with pkgsource.py and pkgref_stubs.py beside it) and run by the app's
launcher (ps5recomp pkg/pack/assets/launcher.c, NPS5_LAUNCH_HOOK) only when NPS5_HOOK_NEED names a missing path (the stored
package, or the game folder under the support folder). Standard library only; prints KEY=VALUE lines on stdout (the launcher
puts NPS5_* and PS4_APP_DIR words into the game's environment), a short note per step on stderr (the app's last.log).

The game is known by what it is (size + sample hash, as nps5 identifies packages: pkgsource._sample_sha), never by its place.
Order: (a) the stored path (NPS5_PKG), (b) the path in ~/Library/Application Support/nativeps5/<id>/game.json, (c) the
standard places: the games/ folders recorded at pack time, /Volumes/*/ps5/<id>/, ~/Downloads, matched by content,
(d) a macOS dialog "Where is <Game>'s .pkg?" with a file chooser. The answer is remembered in game.json. A package game's
stub folder (Application Support/.../game/<name>/app0) is regenerated from the package when it is missing. The game is never
copied into the .app and never modified.

Exit: 0 resolved; 78 the player cancelled or nothing matched without a dialog (NPS5_RESOLVE_NO_DIALOG=1); 79 the stub
folder could not be made.
Test hooks: NPS5_RESOLVE_PICK=<path> answers the chooser; NPS5_RESOLVE_NO_DIALOG=1 never shows a dialog.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

IDENTITY_FILE = "game-identity.json"
MARK = "game.json"
MARK_FORMAT = "nps5appgame/1"
SEARCH_DEPTH = 3


def log(msg: str) -> None:
    print("nps5-resolve-game: " + msg, file=sys.stderr, flush=True)


def _sample_sha(path: str, size: int) -> str:
    import pkgsource

    return pkgsource._sample_sha(path, size)


def pkg_matches(path: str, ident: dict) -> bool:
    """A file with the identity's size and sample hash."""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) != ident["size"]:
            return False
        return _sample_sha(path, ident["size"]) == ident["sha"]
    except (OSError, KeyError):
        return False


def folder_matches(path: str, ident: dict) -> bool:
    """An extracted dump folder of the same title (sce_sys/param.json titleId)."""
    try:
        with open(os.path.join(path, "sce_sys", "param.json"), encoding="utf-8") as f:
            return json.load(f).get("titleId") == ident["title"]
    except (OSError, ValueError, AttributeError):
        return False


def matches(path: str, ident: dict) -> bool:
    return folder_matches(path, ident) if ident.get("kind") == "folder" else pkg_matches(path, ident)


def search_dirs(ident: dict, home: str, volumes: str = "/Volumes") -> list[str]:
    """The standard places, in order: the games/ folders of the bundle that packed the app (recorded in the identity), the T5-style
    volumes' ps5/<id>/ folders, ~/Downloads."""
    out = [d for d in ident.get("search", []) if isinstance(d, str)]
    try:
        for v in sorted(os.listdir(volumes)):
            out.append(os.path.join(volumes, v, "ps5", ident["title"]))
    except OSError:
        pass
    out.append(os.path.join(home, "Downloads"))
    seen, uniq = set(), []
    for d in out:
        if d not in seen:
            seen.add(d)
            uniq.append(d)
    return uniq


def candidates(ident: dict, dirs: list[str], depth: int = SEARCH_DEPTH):
    """Candidate paths under dirs: .pkg files (package games) or folders holding sce_sys (dump games), the ones whose name
    carries the title id first. Only names and sizes are looked at here; matches() decides by content."""
    want_dir = ident.get("kind") == "folder"
    found: list[str] = []
    for top in dirs:
        if not os.path.isdir(top):
            continue
        base = top.rstrip("/").count("/")
        for root, subs, files in os.walk(top):
            if root.count("/") - base >= depth:
                subs[:] = []
            subs[:] = sorted(s for s in subs if not s.startswith("."))
            if want_dir:
                if os.path.isdir(os.path.join(root, "sce_sys")):
                    found.append(root)
                    subs[:] = []
            else:
                for f in sorted(files):
                    if f.lower().endswith(".pkg") and not f.startswith("."):
                        found.append(os.path.join(root, f))
    found.sort(key=lambda p: ident["title"] not in os.path.basename(p) and ident["title"] not in p)
    if not want_dir:   # cheap filter first: the size must be the same (a 40 GB package differs from every other file by size)
        found = [p for p in found if _size(p) == ident["size"]]
    return found


def _size(p: str) -> int:
    try:
        return os.path.getsize(p)
    except OSError:
        return -1


def read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def find_game(ident: dict, stored: str, support: str, home: str, volumes: str = "/Volumes") -> tuple[str, str]:
    """-> (path, how) or ("", "")."""
    if stored and matches(stored, ident):
        return stored, "stored path"
    remembered = read_json(os.path.join(support, MARK)).get("path", "")
    if remembered and remembered != stored and matches(remembered, ident):
        return remembered, "remembered path (game.json)"
    for p in candidates(ident, search_dirs(ident, home, volumes)):
        if matches(p, ident):
            return p, "found by content in " + os.path.dirname(p)
    return "", ""


def osa_quote(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def dialog_error(text: str) -> None:
    if os.environ.get("NPS5_RESOLVE_NO_DIALOG") == "1":
        return
    subprocess.run(["osascript", "-e", f'display dialog "{osa_quote(text)}" buttons {{"OK"}} default button "OK" with icon stop'],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def choose(ident: dict, name: str) -> str:
    """The chooser: "" when cancelled (or no dialog allowed)."""
    pick = os.environ.get("NPS5_RESOLVE_PICK")
    if pick is not None:
        return pick
    if os.environ.get("NPS5_RESOLVE_NO_DIALOG") == "1":
        return ""
    kind = "folder" if ident.get("kind") == "folder" else "file"
    what = "game folder" if kind == "folder" else ".pkg"
    prompt = f"Where is {name}'s {what}?"
    script = (f'POSIX path of (choose {kind} with prompt "{osa_quote(prompt)}"'
              + ('' if kind == "folder" else ' of type {"pkg", "public.data"}') + ")")
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def remember(support: str, ident: dict, path: str) -> None:
    os.makedirs(support, exist_ok=True)
    doc = {"format": MARK_FORMAT, "title": ident["title"], "kind": ident.get("kind", "package"), "path": path,
           "size": ident.get("size"), "sha": ident.get("sha")}
    tmp = os.path.join(support, MARK + ".part")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
    os.replace(tmp, os.path.join(support, MARK))


def resolve(ident: dict, env: dict[str, str], home: str, volumes: str = "/Volumes") -> tuple[int, dict[str, str]]:
    """-> (exit code, words to export). Pure apart from the dialogs, game.json and the stub-folder make (injected through env paths)."""
    support = env.get("NPS5_SUPPORT_DIR") or os.path.join(home, "Library", "Application Support", "nativeps5", ident["title"])
    name = ident.get("name") or ident["title"]
    stored = env.get("NPS5_PKG", "") if ident.get("kind") != "folder" else env.get("NPS5_APP0_DIR", "")
    path, how = find_game(ident, stored, support, home, volumes)
    tries = 0
    while not path:
        answer = choose(ident, name)
        if not answer:
            log(f"{name}: the game was not found and no place was given")
            return 78, {}
        answer = answer.rstrip("/") if ident.get("kind") == "folder" else answer
        if matches(answer, ident):
            path, how = answer, "chosen by the player"
            break
        tries += 1
        log(f"{answer} is not {name} (different size or content)")
        dialog_error(f"That is not {name}. Choose the game's own file (same size and content as the one the app was made from).")
        if tries >= 3 or os.environ.get("NPS5_RESOLVE_PICK") is not None:
            return 78, {}
    log(f"{name}: {how}: {path}")
    if path != stored or not os.path.isfile(os.path.join(support, MARK)):
        remember(support, ident, path)
    out: dict[str, str] = {}
    if ident.get("kind") == "folder":
        out["NPS5_APP0_DIR"] = out["PS4_APP_DIR"] = path
        return 0, out
    import pkgsource

    app0 = env.get("NPS5_APP0_DIR", "")
    out["NPS5_PKG"] = path
    if app0:
        out["NPS5_APP0_DIR"] = out["PS4_APP_DIR"] = app0
        if not pkgsource.folder_ready(path, app0):
            log(f"making the game folder {app0} from the package (once)")
            if os.environ.get("NPS5_RESOLVE_NO_DIALOG") != "1":
                subprocess.run(["osascript", "-e", f'display notification "Preparing {osa_quote(name)} (first start after a move)" with title "nativeps5"'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                pkgsource.make_game_folder(path, env.get("NPS5_PKGFSD", ""), app0, env.get("NPS5_PKG_CACHE_DIR") or None,
                                           os.path.join(HERE, "pkgref_stubs.py"), log=log)
            except Exception as e:   # noqa: BLE001 - every failure ends in the same message
                log(f"could not make the game folder: {e}")
                dialog_error(f"{name} could not be prepared from {path}: {e}")
                return 79, {}
    return 0, out


def main() -> int:
    ident = read_json(os.path.join(os.path.dirname(HERE), "Resources", IDENTITY_FILE)) or read_json(os.path.join(HERE, IDENTITY_FILE))
    if not ident.get("title"):
        log(f"{IDENTITY_FILE} missing next to the hook")
        return 79
    code, words = resolve(ident, dict(os.environ), os.path.expanduser("~"))
    for k, v in words.items():
        print(f"{k}={v}")
    return code


if __name__ == "__main__":
    sys.exit(main())
