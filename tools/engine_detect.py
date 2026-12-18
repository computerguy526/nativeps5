#!/usr/bin/env python3
"""engine_detect: which engines / middleware does a title carry? Read-only, cheap, stdlib only.

usage: engine_detect.py PATH [PATH...] [--json] [--min low|medium|high] [--no-binaries] [--max-files N]

PATH is any mix of
  a title dir (a dump's app0 / uroot: eboot.bin, sce_module/*.prx, loose *.prx, file layout, sce_sys/param.sfo),
  a bring-up dir (hle_report*.txt, hlescan_*.txt, analyze*.txt, runs/*/last.log are read as text),
  or one file: a binary (eboot, prx, elf) or a text (hle_report, hlescan, run log, notes).
Binaries are streamed in chunks and searched for public middleware names (nothing is extracted or decrypted; an eboot of a
dump that is encrypted simply shows no strings). The file LAYOUT (names and extensions only, never contents) is a second
witness: .bnk/.wem, .bik, .utoc, .fsb, global-metadata.dat, dag+toc ...

Output: one line per engine: name, confidence (high/medium/low), score, evidence. Plus `features`: SCE library facts
(sceAjm, sceAcm, NpCppWebApi, SaveData, ...) that rows of patterns/*.tsv may require (`feature:<name>`).

No game content is kept: signatures are public middleware names; the output holds names, counts and file extensions only.
"""
import argparse, json, os, re, struct, sys

CHUNK = 8 << 20
BIN_MAX = 1 << 31            # a binary larger than this is skipped (never read whole)
TEXT_MAX = 64 << 20

# --- signatures --------------------------------------------------------------------------------------------------
# (engine, token, min_count, weight, label): token is a bytes literal searched case-sensitively in binaries; a text file
# (report, log) is searched case-insensitively for the same token, so "Wwise" in a heap name or a path counts as well.
SIGS = [
    ("wwise", b"AK::SoundEngine", 1, 3, "AK::SoundEngine"),
    ("wwise", b"AK::", 2, 1, "AK:: symbols"),
    ("wwise", b"Wwise", 3, 2, "Wwise strings"),
    ("wwise", b"AkSoundEngine", 1, 2, "AkSoundEngine"),
    ("wwise", b"wwiselookup", 1, 2, "wwiselookup"),
    ("fmod", b"FMOD::", 1, 3, "FMOD:: symbols"),
    ("fmod", b"FMOD", 5, 2, "FMOD strings"),
    ("fmod", b"libfmod", 1, 3, "libfmod"),
    ("bink", b"Bink", 5, 2, "Bink strings"),
    ("bink", b"BinkOpen", 1, 3, "BinkOpen"),
    ("bink", b"binkw", 1, 2, "binkw"),
    ("havok", b"Havok", 5, 2, "Havok strings"),
    ("havok", b"hkArray", 1, 2, "hkArray"),
    ("havok", b"hknp", 3, 2, "hknp symbols"),
    ("havok", b"hkp", 20, 1, "hkp symbols"),
    ("unity", b"UnityPlayer", 1, 3, "UnityPlayer"),
    ("unity", b"il2cpp", 2, 3, "il2cpp"),
    ("unity", b"IL2CPP", 2, 3, "IL2CPP"),
    ("unity", b"global-metadata", 1, 3, "global-metadata"),
    ("unity", b"Unity Technologies", 1, 2, "Unity Technologies"),
    ("unity", b"Unity", 30, 1, "Unity strings"),
    ("unreal", b"UnrealEngine", 1, 2, "UnrealEngine"),
    ("unreal", b"FEngineLoop", 1, 3, "FEngineLoop"),
    ("unreal", b"+UE5", 1, 3, "UE5 build string"),
    ("unreal", b"+UE4", 1, 3, "UE4 build string"),
    ("unreal", b"UE5", 5, 1, "UE5 strings"),
    ("unreal", b"UE4", 5, 1, "UE4 strings"),
    ("unreal", b"Nanite", 5, 2, "Nanite strings"),
    ("unreal", b"r.Nanite.", 1, 2, "r.Nanite cvars"),
    ("unreal", b"FName", 20, 1, "FName strings"),
    ("cri", b"CRIWARE", 1, 3, "CRIWARE"),
    ("cri", b"CRI Middleware", 1, 3, "CRI Middleware"),
    ("cri", b"criAtom", 1, 3, "criAtom"),
    ("cri", b"criFs", 3, 2, "criFs"),
    ("scaleform", b"Scaleform", 5, 3, "Scaleform strings"),
    ("scaleform", b"GFx", 10, 1, "GFx strings"),
    ("coherent", b"cohtml", 1, 3, "cohtml"),
    ("coherent", b"Coherent", 3, 2, "Coherent strings"),
    ("coherent", b"libRenoirCore", 1, 3, "libRenoirCore"),
    ("insomniac", b"Insomniac", 3, 3, "Insomniac strings"),
    ("decima", b"DecimaEngine", 1, 3, "DecimaEngine"),
    ("decima", b"Decima Engine", 1, 3, "Decima Engine"),
    ("decima", b"Guerrilla", 1, 2, "Guerrilla"),
    ("oodle", b"OodleLZ", 1, 3, "OodleLZ"),
    ("oodle", b"Oodle", 10, 2, "Oodle strings"),
    ("mono", b"mono_", 20, 2, "mono_ symbols"),
    ("mono", b"mscorlib", 1, 3, "mscorlib"),
    ("godot", b"Godot Engine", 1, 3, "Godot Engine"),
    ("fmv-vp9", b"libvpx", 1, 2, "libvpx"),
]

# SCE library facts, searched as names (a prx name in DT_NEEDED / sce_module, an import library in a report). A feature is
# a capability the title uses, independent of the engine: rows of patterns/any.tsv require them.
FEATURES = {
    "ajm": [b"libSceAjm", b"sceAjm"],
    "acm": [b"libSceAcm", b"sceAcm"],
    "ngs2": [b"libSceNgs2"],
    "audioout2": [b"libSceAudioOut2", b"sceAudioOut2"],
    "audio3d": [b"libSceAudio3d"],
    "avplayer": [b"libSceAvPlayer", b"sceAvPlayer"],
    "np_cppwebapi": [b"libSceNpCppWebApi"],
    "np_webapi": [b"libSceNpWebApi"],
    "savedata": [b"libSceSaveData", b"sceSaveData"],
    "playgo": [b"libScePlayGo", b"scePlayGo"],
    "fios2": [b"libSceFios2"],
    "np_toolkit": [b"libSceNpToolkit"],
    "ime": [b"libSceImeDialog"],
    "usb_pad": [b"libScePad"],
    "sysmodule": [b"libSceSysmodule"],
    "playerdata": [b"libSceUserService"],
}
FEATURE_MAX_HITS = 1

# --- file layout (names only) ------------------------------------------------------------------------------------
# (engine, regex over the lower-case base name, weight, label)
LAYOUT = [
    ("wwise", r".*\.(bnk|wem)$", 3, ".bnk/.wem files"),
    ("wwise", r"^wwise.*", 2, "wwise* file"),
    ("wwise", r"^soundbanksinfo\.(json|xml)$", 3, "SoundbanksInfo"),
    ("bink", r".*\.(bik|bk2|bik2)$", 3, ".bik/.bk2 files"),
    ("unreal", r".*\.(utoc|ucas)$", 3, ".utoc/.ucas files"),
    ("unreal", r"^uecommandline\.txt$", 3, "uecommandline.txt"),
    ("unreal", r"^.*\.uasset$", 3, ".uasset files"),
    ("unreal", r"^.*\.pak$", 1, ".pak files"),
    ("fmod", r".*\.(fsb|bank)$", 3, ".fsb/.bank files"),
    ("fmod", r"^libfmod.*", 3, "libfmod"),
    ("unity", r"^global-metadata\.dat$", 3, "global-metadata.dat"),
    ("unity", r"^(unityplayer|libunity|libil2cpp).*", 3, "UnityPlayer/il2cpp lib"),
    ("unity", r"^(data\.unity3d|globalgamemanagers|level0)$", 3, "Unity data file"),
    ("unity", r"^.*\.assets$", 2, ".assets files"),
    ("cri", r".*\.(usm|acb|awb|cpk)$", 3, "CRI .usm/.acb/.awb/.cpk files"),
    ("coherent", r"^(libcohtml|libcoherent|cohtml).*", 3, "cohtml lib"),
    ("coherent", r"^librenoircore.*", 3, "libRenoirCore"),
    ("godot", r".*\.pck$", 1, ".pck files"),
]
# layout that needs two names together (engine, names, weight, label): Insomniac's `dag` + `toc` at the data root
LAYOUT_PAIRS = [("insomniac", ("dag", "toc"), 3, "dag + toc data files")]

CONF = {"low": 1, "medium": 2, "high": 3}


def confidence(score):
    return "high" if score >= 5 else "medium" if score >= 3 else "low" if score >= 1 else None


class Scan:
    """Accumulates evidence over any number of sources."""
    def __init__(self):
        self.counts = {}          # (engine, token) -> count
        self.feat = {}            # feature -> set of source labels
        self.layout = {}          # (engine, label) -> weight
        self.files = []           # (kind, name, size)
        self.info = {}            # param.sfo facts
        self.notes = []

    # binary / text counting ------------------------------------------------------------------------------------
    def add_bytes(self, data, label, text=False):
        for eng, tok, _mn, _w, _l in SIGS:
            n = data.lower().count(tok.lower()) if text else data.count(tok)
            if n:
                self.counts[(eng, tok)] = self.counts.get((eng, tok), 0) + n
        for feat, toks in FEATURES.items():
            if any((data.lower().count(t.lower()) if text else data.count(t)) for t in toks):
                self.feat.setdefault(feat, set()).add(label)

    def add_file(self, path, text=None):
        try:
            size = os.path.getsize(path)
        except OSError:
            return
        base = os.path.basename(path)
        if text is None:
            text = looks_text(path, size)
        if size > (TEXT_MAX if text else BIN_MAX):
            self.notes.append("skipped (large): %s" % base); return
        self.files.append(("text" if text else "binary", base, size))
        tail = b""
        keep = max(max(len(t[1]) for t in SIGS), 24) - 1
        try:
            with open(path, "rb") as f:
                while True:
                    buf = f.read(CHUNK)
                    if not buf:
                        break
                    data = tail + buf
                    # the overlap bytes were counted by the previous chunk only if a token lay inside it; count tokens that end
                    # in the new bytes by searching the whole window and subtracting what the tail alone holds
                    self._count_window(data, tail, base, text)
                    tail = buf[-keep:] if keep else b""
        except OSError as e:
            self.notes.append("unreadable: %s (%s)" % (base, e.strerror))

    def _count_window(self, data, tail, label, text):
        d = data.lower() if text else data
        t = tail.lower() if text else tail
        for eng, tok, _mn, _w, _l in SIGS:
            k = tok.lower() if text else tok
            n = d.count(k) - (t.count(k) if t else 0)
            if n > 0:
                self.counts[(eng, tok)] = self.counts.get((eng, tok), 0) + n
        for feat, toks in FEATURES.items():
            if feat in self.feat and label in self.feat[feat]:
                continue
            for tk in toks:
                k = tk.lower() if text else tk
                if (d.count(k) - (t.count(k) if t else 0)) > 0:
                    self.feat.setdefault(feat, set()).add(label); break

    # layout ----------------------------------------------------------------------------------------------------
    def add_names(self, names):
        low = [n.lower() for n in names]
        for eng, rx, w, label in LAYOUT:
            c = re.compile(rx)
            if any(c.match(n) for n in low):
                self.layout[(eng, label)] = w
        for eng, pair, w, label in LAYOUT_PAIRS:
            if all(p in low for p in pair):
                self.layout[(eng, label)] = w
        for n in low:    # a prx / lib name is a feature fact as well
            for feat, toks in FEATURES.items():
                if any(t.decode().lower() in n for t in toks):
                    self.feat.setdefault(feat, set()).add("name:" + n)

    # result ----------------------------------------------------------------------------------------------------
    def result(self):
        engines = {}
        for eng, tok, mn, w, label in SIGS:
            n = self.counts.get((eng, tok), 0)
            if n >= mn:
                e = engines.setdefault(eng, {"score": 0, "evidence": []})
                e["score"] += w; e["evidence"].append("%s x%d" % (label, n))
        for (eng, label), w in sorted(self.layout.items()):
            e = engines.setdefault(eng, {"score": 0, "evidence": []})
            e["score"] += w; e["evidence"].append("layout: " + label)
        out = []
        for eng, e in engines.items():
            c = confidence(e["score"])
            if c:
                out.append({"engine": eng, "confidence": c, "score": e["score"], "evidence": e["evidence"]})
        out.sort(key=lambda r: (-r["score"], r["engine"]))
        return {"engines": out, "features": sorted(self.feat), "info": self.info,
                "files": {"binary": sum(1 for f in self.files if f[0] == "binary"), "text": sum(1 for f in self.files if f[0] == "text")},
                "notes": self.notes}


def looks_text(path, size):
    if size == 0:
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return False
    if head[:4] in (b"\x7fELF",) or b"\x00" in head:
        return False
    return True


# --- param.sfo (names only: TITLE_ID, CONTENT_ID, CATEGORY, SYSTEM_VER, APP_VER) ----------------------------------
def read_sfo(path):
    try:
        with open(path, "rb") as f:
            d = f.read(1 << 20)
        if d[:4] != b"\x00PSF":
            return {}
        _, ver, kt, dt, n = struct.unpack_from("<4sIIII", d, 0)
        out = {}
        for i in range(min(n, 256)):
            ko, fmt, ln, mx, do = struct.unpack_from("<HHIII", d, 20 + 16 * i)
            k = d[kt + ko: d.index(b"\x00", kt + ko)].decode("ascii", "replace")
            if k in ("TITLE_ID", "CONTENT_ID", "CATEGORY", "APP_VER", "VERSION", "SYSTEM_VER"):
                raw = d[dt + do: dt + do + ln]
                out[k] = ("0x%08x" % struct.unpack("<I", raw[:4])[0]) if fmt == 0x0404 and len(raw) >= 4 else raw.split(b"\x00")[0].decode("ascii", "replace")
        return out
    except (OSError, struct.error, ValueError):
        return {}


BIN_EXT = (".prx", ".elf", ".self", ".sprx")
TEXT_NAMES = re.compile(r"(hle_report|hlescan|analyze|last\.log|loaderinfo|run\.err|crash\.txt)", re.I)


def scan_dir(sc, d, opt):
    n_names = 0
    names = []
    binaries = []
    texts = []
    for root, dirs, files in os.walk(d):
        depth = os.path.relpath(root, d).count(os.sep) + (0 if root == d else 1)
        if depth > 4:
            dirs[:] = []; continue
        rel = os.path.relpath(root, d)
        # run dirs of a bring-up tree hold logs (last.log): read them as text; never descend into huge cache trees
        dirs[:] = [x for x in dirs if x not in (".git", "node_modules", "__pycache__")]
        for fn in files:
            n_names += 1
            if n_names > opt.max_files:
                break
            names.append(fn)
            p = os.path.join(root, fn)
            low = fn.lower()
            if fn == "param.sfo" or low == "param.sfx.nps5seg":
                if fn == "param.sfo":
                    sc.info.update(read_sfo(p))
            if low == "eboot.bin" or low.endswith(BIN_EXT):
                binaries.append(p)
            elif TEXT_NAMES.search(fn) and (low.endswith((".txt", ".log", ".md")) or "." not in low):
                texts.append(p)
        if n_names > opt.max_files:
            sc.notes.append("file walk stopped at %d names" % opt.max_files)
            break
    sc.add_names(names)
    if not opt.no_binaries:
        for p in binaries:
            sc.add_file(p, text=False)
    for p in texts[:200]:
        sc.add_file(p, text=True)


def title_id_of(paths, info):
    if info.get("TITLE_ID"):
        return info["TITLE_ID"]
    for p in paths:
        m = re.search(r"(PPSA|CUSA)\d{5}", p)
        if m:
            return m.group(0)
    return None


def detect(paths, no_binaries=False, max_files=200000):
    class O: pass
    opt = O(); opt.no_binaries = no_binaries; opt.max_files = max_files
    sc = Scan()
    for p in paths:
        if os.path.isdir(p):
            scan_dir(sc, p, opt)
        elif os.path.isfile(p):
            sc.add_names([os.path.basename(p)])
            if looks_text(p, os.path.getsize(p)):
                sc.add_file(p, text=True)
            elif not no_binaries:
                sc.add_file(p, text=False)
        else:
            sc.notes.append("not found: %s" % os.path.basename(p))
    res = sc.result()
    res["title_id"] = title_id_of(paths, res["info"])
    return res


def render(label, res, minconf="low"):
    out = ["engine-detect %s%s" % (label, "  title=%s" % res["title_id"] if res.get("title_id") else "")]
    rows = [r for r in res["engines"] if CONF[r["confidence"]] >= CONF[minconf]]
    if not rows:
        out.append("  (no engine or middleware recognised)")
    for r in rows:
        out.append("  %-10s %-6s score=%-2d %s" % (r["engine"], r["confidence"], r["score"], "; ".join(r["evidence"])))
    out.append("  features: %s" % (", ".join(res["features"]) or "-"))
    for n in res["notes"]:
        out.append("  note: " + n)
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min", default="low", choices=sorted(CONF))
    ap.add_argument("--no-binaries", action="store_true")
    ap.add_argument("--max-files", type=int, default=200000)
    a = ap.parse_args(argv)
    res = detect(a.paths, a.no_binaries, a.max_files)
    if a.json:
        res["engines"] = [r for r in res["engines"] if CONF[r["confidence"]] >= CONF[a.min]]
        print(json.dumps(res, indent=1))
    else:
        print(render(" ".join(os.path.basename(p.rstrip("/")) or p for p in a.paths), res, a.min))
    return 0


if __name__ == "__main__":
    sys.exit(main())
