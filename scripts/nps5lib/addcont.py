"""Add-ons (downloadable content) for `nps5 build`: the add-on packages a player keeps beside the game become the title's
entitlements.

Where: `<the folder that holds the game>/DLC/` by default (the folder of the .pkg file, or the game folder itself), or the folder
`nps5 build <game> --dlc <folder>` / the environment word NPS5_DLC_DIR names; `--no-dlc` (or NPS5_DLC_DIR=off) builds without
add-ons. No such folder = a build as before.

What is read: only the plain (unencrypted) package header of each file and its plain metadata entry: param.json for a PS5 package
(FIH container with its CNT header), param.sfo for a PS4 one (CNT). Nothing is decrypted, extracted or copied, and the packages are
only read. An add-on counts when its content id names the same title as the game (characters 7-15, PPSA12345 / CUSA12345); its
entitlement label is the last 16 characters of the content id.

What is written: the manifest `nps5addcont/1` (ids only: label, content id, package type, download status; no paths, no names, no
keys), handed to ps5recomp's `nps5 build` as NPS5_ADDCONT_FILE. It bundles it as Contents/Resources/addcont.tsv and the runtime answers
the title's entitlement queries from it (sceNpEntitlementAccessGetAddcontEntitlementInfo(List), sceAppContentGetAddcontInfo(List)):
each add-on is reported entitled as an additional license whose package is installed (package type PSAL 3, download status
INSTALLED 4).

Add-ons with their own data (content add-ons, e.g. an extra stage: the package's data image is larger than CONTENT_MIN) are entitled only
when that data can be reached, because a title that is told it owns a stage it cannot load hangs when it enters it:
- a folder dump of the add-on in the DLC folder (`DLC/<any name>/sce_sys/param.json` with the add-on's content id; PS4: param.sfo of
  category ac*) is mounted read-only at the /addcont<N> path sceAppContentAddcontMount hands out. Such an add-on is reported as PSAC 2 +
  INSTALLED 4, and the manifest becomes `nps5addcont/2` (a fifth column: the folder on this machine, or "-"). A build without content
  add-ons writes `nps5addcont/1` exactly as before.
- a decrypted add-on IMAGE in the DLC folder (a `.ffpkg`: a plain FreeBSD UFS2 filesystem image of the add-on, recognised by its magic
  bytes, any file name) or a plain (debug) content package is served in place, no extraction: nps5 asks the helper nps5-pkgfsd to list it,
  reads its sce_sys/param.json, and makes a folder of tiny stubs for its files under <scratch>/addcont/<label>/data (ps5recomp
  tools/pkgref_stubs.py --image; the stubs name the image, the runtime reads the bytes through the helper). That folder is the data folder
  of the row, mounted read-only at /addcont<N>. Needs NPS5_SCRATCH, the helper and the stub tool, else the add-on is left out with a note.
  A folder dump of the same add-on wins over an image, an image over an encrypted package of the same label.
- a content package whose data image is encrypted (a retail package; keys exist only in a console) is left out with a note that says what
  to provide.
No add-on folder, or no add-ons in it: the build is unchanged (no manifest, 0 add-ons, no warnings).
"""
import importlib.util, json, os, re, shutil, struct, subprocess, sys, tempfile

FORMAT = "nps5addcont/1"
FORMAT2 = "nps5addcont/2"            # + fifth column: the add-on's data folder on this machine ("-" = none)
FIH, CNT = b"\x7fFIH", b"\x7fCNT"
CONTENT_ID_RE = re.compile(r"^[A-Z]{2}[0-9]{4}-([A-Z]{4}[0-9]{5})_[0-9]{2}-([A-Z0-9_]{16})$")
PSAC, PSAL, INSTALLED = 2, 3, 4
CONTENT_MIN = 4 << 20                  # a PS5 add-on package whose PFS image is at least this big carries data (licence-only ones: < 1 MiB);
                                       # the same cut-off as dlclabels.KEY_ONLY_MAX (`nps5 dlc labels`), rc-review 12-15
PLAIN_SEED = b"PPRPLAIN-NOAUTH!"       # the outer PFS seed of a debug (unencrypted) package
ENTRY_PARAM_SFO, ENTRY_PARAM_JSON = 0x1000, 0x2000
MAX_ENTRIES, MAX_META = 4096, 1 << 20
DEFAULT_SUBDIR = "DLC"
UFS2_MAGIC = b"\x19\x01\x54\x19"       # fs_magic 0x19540119 little endian, at 0x55c of the superblock (65536, or 262144 for a piggy-back one)
UFS2_SBLOCKS = (65536, 262144)
IMAGE_FORMAT = "nps5addcont-image/1"   # the stamp beside a stub folder


class NotAddon(ValueError):
    """A file in the add-on folder that is not an add-on package of ours to list (the reason is the message)."""


def _be32(b, o):
    return struct.unpack_from(">I", b, o)[0]


def _read(f, off, n):
    f.seek(off)
    b = f.read(n)
    if len(b) != n:
        raise NotAddon("cut short at %#x" % off)
    return b


def _sfo(b):
    """param.sfo bytes -> {key: str|int} (the PS4 system file object)."""
    if b[:4] != b"\0PSF":
        raise NotAddon("param.sfo has no PSF magic")
    _, _, kt, dt, n = struct.unpack_from("<IIIII", b, 0)
    out = {}
    for i in range(min(n, 256)):
        ko, fmt, ln, _, do = struct.unpack_from("<HHIII", b, 20 + 16 * i)
        k = b[kt + ko:b.index(b"\0", kt + ko)].decode("ascii", "replace")
        v = b[dt + do:dt + do + ln]
        out[k] = struct.unpack("<I", v[:4])[0] if fmt == 0x0404 else v.rstrip(b"\0").decode("utf-8", "replace")
    return out


def _cnt_meta(f, cnt_off, size):
    """The CNT header at cnt_off: (content id, {entry id: plain entry bytes}) for the param entries."""
    h = _read(f, cnt_off, 0x100)
    if h[:4] != CNT:
        raise NotAddon("no CNT header at %#x" % cnt_off)
    cid = h[0x40:0x64].split(b"\0")[0].decode("ascii", "replace")
    n, table = _be32(h, 0x10), _be32(h, 0x18)
    if n > MAX_ENTRIES or cnt_off + table + 32 * n > size:
        raise NotAddon("entry table out of range")
    t = _read(f, cnt_off + table, 32 * n)
    meta = {}
    for i in range(n):
        eid, _, flags1, _, eoff, esize = struct.unpack_from(">IIIIII", t, 32 * i)
        if eid not in (ENTRY_PARAM_SFO, ENTRY_PARAM_JSON):
            continue
        if flags1 & 0x80000000:
            continue                                 # encrypted entry: not read
        if esize > MAX_META or cnt_off + eoff + esize > size:
            raise NotAddon("param entry out of range")
        meta[eid] = _read(f, cnt_off + eoff, esize)
    return cid, meta


def _ps5_data(f, head, size):
    """(data kind, data image bytes) of a PS5 package from its FIH header: kind None (licence only: no data image of its own),
    "encrypted" or "plain" (outer PFS seed of a debug package). Only the plain superblock is read."""
    pfs_off, pfs_size, sb_off = struct.unpack_from("<QQQ", head, 0x10)
    if pfs_size < CONTENT_MIN:
        return None, pfs_size
    if pfs_off == 0 or pfs_off + pfs_size > size:
        # a data image the header names but the file does not hold (cut short): never entitle it as licence-only
        raise NotAddon("data image out of range (%#x + %#x bytes, file %#x): package cut short?" % (pfs_off, pfs_size, size))
    if not pfs_off <= sb_off <= pfs_off + pfs_size - 0x400:
        sb_off = pfs_off
    sb = _read(f, sb_off, 0x400)
    mode = struct.unpack_from("<H", sb, 0x1c)[0]
    return ("encrypted" if mode & 4 and sb[0x370:0x380] != PLAIN_SEED else "plain"), pfs_size


def is_ufs2(path):
    """True when <path> is a UFS2 filesystem image (a decrypted add-on .ffpkg): the magic is at a superblock offset, any file name."""
    try:
        with open(path, "rb") as f:
            for off in UFS2_SBLOCKS:
                f.seek(off + 0x55c)
                if f.read(4) == UFS2_MAGIC:
                    return True
    except OSError:
        pass
    return False


_PKGSOURCE = None


def _pkgsource():
    """nps5lib/pkgsource.py (the helper client, helper and stub tool lookup), loaded from beside this file (this file also loads alone)."""
    global _PKGSOURCE
    if _PKGSOURCE is None:
        spec = importlib.util.spec_from_file_location("nps5_pkgsource_ac", os.path.join(os.path.dirname(os.path.abspath(__file__)), "pkgsource.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); _PKGSOURCE = m
    return _PKGSOURCE


def image_info(path, helper, client=None):
    """A served add-on image (UFS2 .ffpkg or plain package) -> dict(content_id, title_id, label, data_bytes) from its sce_sys/param.json,
    read through the helper. Raises NotAddon (reason) otherwise; OSError when the helper cannot serve it."""
    if not helper:
        raise NotAddon("a decrypted add-on image needs the helper nps5-pkgfsd (set NPS5_PKGFSD or build it beside the toolkit)")
    c = client or _pkgsource().PkgClient(helper, path)
    try:
        files = c.list()
        total = sum(sz for _, sz, _ in files)
        pj = [(fid, sz) for fid, sz, name in files if name == "sce_sys/param.json"]
        if not pj or pj[0][1] > MAX_META:
            raise NotAddon("no sce_sys/param.json in the image")
        try:
            d = json.loads(c.read(pj[0][0], 0, pj[0][1]).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise NotAddon("param.json does not parse")
    finally:
        if client is None:
            c.close()
    if not isinstance(d, dict) or "applicationCategoryType" in d:
        raise NotAddon("an application, not an add-on")
    cid = d.get("contentId")
    m = CONTENT_ID_RE.match(cid if isinstance(cid, str) else "")
    if not m:
        raise NotAddon("content id %r is not of the form XX0000-ABCD12345_00-LABEL16CHARACTERS" % cid)
    return dict(content_id=cid, title_id=m.group(1), label=m.group(2), data_bytes=total)


def _image_stamp(image):
    st = os.stat(image)
    return dict(format=IMAGE_FORMAT, image=os.path.abspath(image), size=st.st_size, mtime_ns=st.st_mtime_ns)


def image_folder(image, helper, scratch, label, stubs_tool, log=print, run=subprocess.run):
    """The data folder of a served image: <scratch>/addcont/<label>/data holds a stub per file of the image (tools/pkgref_stubs.py --image:
    each stub names the image, the runtime reads the bytes through the helper; nothing is extracted). Made once; again when the image
    changed (path, size, mtime). -> the folder. Raises OSError when it cannot be made."""
    if not (stubs_tool and os.path.isfile(stubs_tool)):
        raise OSError("ps5recomp tools/pkgref_stubs.py not found (%s): set NPS5_RECOMP_DIR" % stubs_tool)
    base = os.path.join(scratch, "addcont", label)
    data, mark = os.path.join(base, "data"), os.path.join(base, "image.json")
    stamp = _image_stamp(image)
    try:
        with open(mark) as f:
            if json.load(f) == stamp and os.path.isdir(data):
                return data
    except (OSError, ValueError):
        pass
    if os.path.islink(base) or os.path.islink(data):
        raise OSError("%s is a symlink: nps5 only makes a real folder there" % base)
    shutil.rmtree(data, ignore_errors=True)
    if os.path.exists(mark):
        os.remove(mark)
    os.makedirs(data, exist_ok=True)
    r = run([sys.executable or "python3", "-I", stubs_tool, helper, os.path.abspath(image), data, "--image"], stdout=subprocess.DEVNULL, timeout=1800)
    if getattr(r, "returncode", 1) != 0:
        shutil.rmtree(data, ignore_errors=True)
        raise OSError("pkgref_stubs.py failed (exit %s)" % getattr(r, "returncode", "?"))
    with open(mark + ".tmp", "w") as f:
        json.dump(stamp, f, sort_keys=True)
    os.replace(mark + ".tmp", mark)
    log("nps5 build: add-ons: %s served from %s (stubs in %s)" % (label, os.path.basename(image), data))
    return data


def package_info(path):
    """One add-on package -> dict(content_id, title_id, label, data, data_bytes): data None = a licence-only add-on, "encrypted" /
    "plain" = a content add-on (its data image is data_bytes long). Raises NotAddon (with the reason) for anything else."""
    size = os.path.getsize(path)
    data, data_bytes = None, 0
    with open(path, "rb") as f:
        head = _read(f, 0, 0x100)
        if head[:4] == FIH:                          # PS5: the CNT header sits at the offset the FIH header names
            cnt_off = struct.unpack_from("<Q", head, 0x58)[0]
            if not 0 < cnt_off < size:
                raise NotAddon("no CNT header offset")
            data, data_bytes = _ps5_data(f, head, size)
        elif head[:4] == CNT:                        # PS4
            cnt_off = 0
        else:
            raise NotAddon("not a package")
        cid, meta = _cnt_meta(f, cnt_off, size)
    if ENTRY_PARAM_JSON in meta:
        try:
            pj = json.loads(meta[ENTRY_PARAM_JSON].decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise NotAddon("param.json does not parse")
        if not isinstance(pj, dict) or "applicationCategoryType" in pj:
            raise NotAddon("an application, not an add-on")
        cid = pj.get("contentId") or cid
    elif ENTRY_PARAM_SFO in meta:
        sfo = _sfo(meta[ENTRY_PARAM_SFO])
        if not str(sfo.get("CATEGORY", "")).lower().startswith("ac"):
            raise NotAddon("category %r is not additional content" % sfo.get("CATEGORY"))
        cid = sfo.get("CONTENT_ID") or cid
    else:
        raise NotAddon("no plain param.json / param.sfo")
    m = CONTENT_ID_RE.match(cid or "")
    if not m:
        raise NotAddon("content id %r is not of the form XX0000-ABCD12345_00-LABEL16CHARACTERS" % cid)
    return dict(content_id=cid, title_id=m.group(1), label=m.group(2), data=data, data_bytes=data_bytes)


def folder_info(path):
    """A folder dump of an add-on (<path>/sce_sys/param.json, PS5; param.sfo of category ac*, PS4) -> dict(content_id, title_id,
    label). Raises NotAddon for anything else (a game folder, a folder without metadata)."""
    pj, ps = os.path.join(path, "sce_sys", "param.json"), os.path.join(path, "sce_sys", "param.sfo")
    try:
        if os.path.isfile(pj):
            with open(pj, "rb") as f:
                d = json.loads(f.read(MAX_META).decode("utf-8"))
            if not isinstance(d, dict) or "applicationCategoryType" in d:
                raise NotAddon("an application, not an add-on")
            cid = d.get("contentId")
        elif os.path.isfile(ps):
            with open(ps, "rb") as f:
                d = _sfo(f.read(MAX_META))
            if not str(d.get("CATEGORY", "")).lower().startswith("ac"):
                raise NotAddon("category %r is not additional content" % d.get("CATEGORY"))
            cid = d.get("CONTENT_ID")
        else:
            raise NotAddon("no sce_sys/param.json or param.sfo")
    except (OSError, UnicodeDecodeError, ValueError, struct.error) as e:
        if isinstance(e, NotAddon):
            raise
        raise NotAddon("unreadable metadata: %s" % e)
    m = CONTENT_ID_RE.match(cid if isinstance(cid, str) else "")
    if not m:
        raise NotAddon("content id %r is not of the form XX0000-ABCD12345_00-LABEL16CHARACTERS" % cid)
    if any(c in path for c in "\t\n\r"):
        raise NotAddon("the folder path has a tab or line break")
    return dict(content_id=cid, title_id=m.group(1), label=m.group(2))


def game_title_id(src):
    """The game's title id: from a package's content id, or a game folder's sce_sys/param.json (PS5) / param.sfo (PS4). None if unknown."""
    try:
        if os.path.isfile(src):
            with open(src, "rb") as f:
                head = f.read(0x100)
                size = os.path.getsize(src)
                off = struct.unpack_from("<Q", head, 0x58)[0] if head[:4] == FIH else 0
                if head[:4] not in (FIH, CNT) or not 0 <= off < size:
                    return None
                cid = _read(f, off, 0x100)[0x40:0x64].split(b"\0")[0].decode("ascii", "replace")
            m = CONTENT_ID_RE.match(cid)
            return m.group(1) if m else None
        pj = os.path.join(src, "sce_sys", "param.json")
        if os.path.isfile(pj):
            with open(pj, "rb") as f:
                tid = json.loads(f.read(MAX_META).decode("utf-8")).get("titleId")
            return tid if isinstance(tid, str) and re.fullmatch(r"[A-Z]{4}[0-9]{5}", tid) else None
        ps = os.path.join(src, "sce_sys", "param.sfo")
        if os.path.isfile(ps):
            with open(ps, "rb") as f:
                tid = _sfo(f.read(MAX_META)).get("TITLE_ID")
            return tid if isinstance(tid, str) and re.fullmatch(r"[A-Z]{4}[0-9]{5}", tid) else None
    except (OSError, ValueError, struct.error, NotAddon):
        return None
    return None


def default_dir(src):
    """<the folder that holds the game>/DLC: beside a package file, inside a game folder."""
    base = os.path.dirname(os.path.abspath(src)) if os.path.isfile(src) else os.path.abspath(src)
    return os.path.join(base, DEFAULT_SUBDIR)


def discover(dlc_dir, title_id=None, helper=None, scratch=None, stubs_tool=None, log=print, run=subprocess.run, client_for=None):
    """The add-ons in dlc_dir -> (entries sorted by label, notes). Packages in dlc_dir itself, and folder dumps one level down
    (<dlc_dir>/<name>/sce_sys/...). An entry: dict(label, content_id, package_type, download_status, file, data): data = the folder
    whose files the title gets at /addcont<N> (a content add-on), or None (licence only). Notes name what was left out and why.
    helper / scratch / stubs_tool: what serving a decrypted image (.ffpkg, plain package) in place needs (see the module text);
    client_for(path) is a test hook (a fake helper client)."""
    entries, notes, seen = [], [], {}
    try:
        names = sorted(os.listdir(dlc_dir))
    except OSError as e:
        return [], ["cannot list %s: %s" % (dlc_dir, e.strerror or e)]
    folders = {}                                     # label -> (folder, name): add-on folder dumps
    for name in names:
        p = os.path.join(dlc_dir, name)
        if name.startswith(".") or not os.path.isdir(p) or not os.path.isdir(os.path.join(p, "sce_sys")):
            continue
        try:
            info = folder_info(os.path.abspath(p))
        except NotAddon as e:
            notes.append("%s/: left out (%s)" % (name, e)); continue
        if title_id and info["title_id"] != title_id:
            notes.append("%s/: left out (an add-on of %s, the game is %s)" % (name, info["title_id"], title_id)); continue
        if info["label"] in folders:
            notes.append("%s/: left out (the add-on %s is already listed from %s/)" % (name, info["label"], folders[info["label"]][1])); continue
        folders[info["label"]] = (os.path.abspath(p), name, info["content_id"])
    images = {}                                      # label -> dict(image path, name, content_id): add-ons served from a decrypted image
    for name in names:
        p = os.path.join(dlc_dir, name)
        if name.startswith(".") or not os.path.isfile(p) or not is_ufs2(p):
            continue
        try:
            info = image_info(p, helper, client_for(p) if client_for else None)
        except NotAddon as e:
            notes.append("%s: left out (%s)" % (name, e)); continue
        except Exception as e:
            notes.append("%s: left out (the helper cannot read it: %s)" % (name, e)); continue
        if title_id and info["title_id"] != title_id:
            notes.append("%s: left out (an add-on of %s, the game is %s)" % (name, info["title_id"], title_id)); continue
        if info["label"] in folders or info["label"] in images:
            notes.append("%s: left out (the add-on %s is already listed from %s)" % (name, info["label"], "a folder dump" if info["label"] in folders else images[info["label"]]["name"])); continue
        images[info["label"]] = dict(image=p, name=name, content_id=info["content_id"], data_bytes=info["data_bytes"])
    for name in names:
        p = os.path.join(dlc_dir, name)
        if name.startswith(".") or not os.path.isfile(p):
            continue                                 # dot files (macOS ._ AppleDouble twins), folders
        try:
            with open(p, "rb") as f:
                if f.read(4) not in (FIH, CNT):
                    continue                         # not a package: nothing to say
            info = package_info(p)
        except NotAddon as e:
            notes.append("%s: left out (%s)" % (name, e)); continue
        except (OSError, struct.error, ValueError) as e:   # ValueError: a damaged param.sfo (unterminated key) must not abort the build
            notes.append("%s: left out (unreadable: %s)" % (name, e)); continue
        if title_id and info["title_id"] != title_id:
            notes.append("%s: left out (an add-on of %s, the game is %s)" % (name, info["title_id"], title_id)); continue
        if info["label"] in seen:
            notes.append("%s: left out (the add-on %s is already listed from %s)" % (name, info["label"], seen[info["label"]])); continue
        if info["label"] in folders or info["label"] in images:   # its data comes from the folder dump / the decrypted image
            seen[info["label"]] = name; continue
        if info.get("data") == "plain" and helper:   # a debug package: its files are served in place like an image
            try:
                pi = image_info(p, helper, client_for(p) if client_for else None)
            except (NotAddon, OSError, ValueError, struct.error) as e:
                notes.append("%s: left out (the helper cannot read it: %s)" % (name, e)); continue
            images[info["label"]] = dict(image=p, name=name, content_id=info["content_id"], data_bytes=pi["data_bytes"])
            seen[info["label"]] = name; continue
        if info.get("data"):                         # a content add-on without reachable data: entitling it would hang the title in it
            why = ("its %d MiB data image is encrypted (a retail package; the keys exist only in a console)" if info["data"] == "encrypted"
                   else "its %d MiB data image is in a debug package (serving it needs the helper nps5-pkgfsd)") % (info["data_bytes"] >> 20)
            notes.append("%s: left out: content add-on %s, %s; put a decrypted folder dump (or .ffpkg image) of it in %s with sce_sys/param.json"
                         % (name, info["label"], why, dlc_dir))
            continue
        seen[info["label"]] = name
        entries.append(dict(label=info["label"], content_id=info["content_id"], package_type=PSAL, download_status=INSTALLED, file=name, data=None))
    for label, (folder, name, cid) in folders.items():
        entries.append(dict(label=label, content_id=cid, package_type=PSAC, download_status=INSTALLED, file=name + "/", data=folder))
    for label, im in images.items():                 # served in place: a folder of stubs under the scratch
        if not scratch:
            notes.append("%s: left out (serving an add-on image needs NPS5_SCRATCH, the folder for its stubs)" % im["name"]); continue
        try:
            folder = image_folder(im["image"], helper, scratch, label, stubs_tool, log=log, run=run)
        except (OSError, subprocess.SubprocessError) as e:
            notes.append("%s: left out (%s)" % (im["name"], e)); continue
        entries.append(dict(label=label, content_id=im["content_id"], package_type=PSAC, download_status=INSTALLED, file=im["name"], data=folder))
    entries.sort(key=lambda e: e["label"])
    return entries, notes


def manifest_text(entries):
    """The manifest of the entries: nps5addcont/1 (ids only) when no entry has a data folder, else nps5addcont/2 (+ the data folder on
    this machine, or "-"; the app that bundles it is the player's own and never shared)."""
    if not any(e.get("data") for e in entries):
        lines = ["# " + FORMAT, "# label\tcontent_id\tpackage_type\tdownload_status"]
        lines += ["%s\t%s\t%d\t%d" % (e["label"], e["content_id"] or "-", e["package_type"], e["download_status"]) for e in entries]
        return "\n".join(lines) + "\n"
    lines = ["# " + FORMAT2, "# label\tcontent_id\tpackage_type\tdownload_status\tdata"]
    lines += ["%s\t%s\t%d\t%d\t%s" % (e["label"], e["content_id"] or "-", e["package_type"], e["download_status"], e.get("data") or "-")
              for e in entries]
    return "\n".join(lines) + "\n"


def split_args(argv):
    """`nps5 build` arguments -> (argv without the add-on options, dlc option): None (default folder), "off" (--no-dlc) or a folder.
    Raises ValueError for --dlc without a folder."""
    out, opt, i = [], None, 0
    while i < len(argv):
        a = argv[i]
        if a in ("--no-dlc", "-no-dlc"):
            opt = "off"
        elif a in ("--dlc", "-dlc"):
            if i + 1 >= len(argv) or not argv[i + 1]:
                raise ValueError("--dlc needs the folder of the add-on packages")
            opt = argv[i + 1]; i += 1
        elif a.startswith(("--dlc=", "-dlc=")):
            opt = a.split("=", 1)[1]
            if not opt:
                raise ValueError("--dlc needs the folder of the add-on packages")
        else:
            out.append(a)
        i += 1
    return out, opt


def build_step(src, opt, environ, log=print):
    """For `nps5 build <src>`: finds the add-ons, writes the manifest to a temporary file and returns its path (the caller sets
    NPS5_ADDCONT_FILE and removes the file after the build), or None (no add-ons). An explicit folder that does not exist raises
    ValueError; the default folder may be missing."""
    if opt is None:
        opt = environ.get("NPS5_DLC_DIR") or None
    if opt in ("off", "0", "none"):
        log("nps5 build: add-ons off (--no-dlc / NPS5_DLC_DIR=off)")
        return None
    explicit = opt is not None
    d = os.path.abspath(os.path.expanduser(opt)) if explicit else default_dir(src)
    if not os.path.isdir(d):
        if explicit:
            raise ValueError("the add-on folder %s does not exist" % d)
        return None
    tid = game_title_id(src)
    helper = stubs = None
    try:
        ps = _pkgsource()
        helper, stubs = ps.find_helper(environ), ps.stubs_tool(environ)
    except (OSError, ImportError, SyntaxError):
        pass
    entries, notes = discover(d, tid, helper=helper, scratch=environ.get("NPS5_SCRATCH") or None, stubs_tool=stubs, log=log)
    for n in notes:
        log("nps5 build: add-ons: " + n)
    if not entries:
        log("nps5 build: add-ons: none usable in %s" % d)
        return None
    log("nps5 build: add-ons: %d entitled from %s%s: %s" % (len(entries), d, "" if tid else " (game title id unknown: not checked)",
                                                         " ".join("%s (%s%s)" % (e["label"], e["content_id"], ", data " + e["file"] if e.get("data") else "")
                                                                  for e in entries)))
    fd, path = tempfile.mkstemp(prefix="nps5-addcont-", suffix=".tsv")
    with os.fdopen(fd, "w") as f:
        f.write(manifest_text(entries))
    return path


# ---- the manifest beside the build, for runs that do not start the .app's own binary --------------------------------------------
# The runtime finds the manifest at <executable>/../Resources/addcont.tsv, or at NPS5_ADDCONT_MANIFEST (a file, or "off"). `nps5 run <id>`
# without --bin starts the build directory's native binary, which is not inside the .app: so `nps5 build` keeps a copy of the manifest
# at <scratch>/build/<id>/addcont.tsv and `nps5 run` passes it as NPS5_ADDCONT_MANIFEST (never over a value the caller set).
MANIFEST_NAME = "addcont.tsv"


def build_copy_path(scratch, title_id, root=None):
    return os.path.join(root or os.path.join(scratch, "build", title_id), MANIFEST_NAME)


def keep_build_copy(manifest, src, environ, log=print):
    """After a successful `nps5 build <src>`: copy the manifest (a temp file path, or None = no add-ons this build) to the title's
    build directory; with None a copy of an earlier build is removed (the build without add-ons must not keep entitling them)."""
    scratch, tid = environ.get("NPS5_SCRATCH"), game_title_id(src)
    if not scratch or not tid:
        if manifest:       # the .app has them; `nps5 run` of another binary would start without them
            log("nps5 build: add-on manifest copy for `nps5 run` not kept: %s" % ("NPS5_SCRATCH is not set" if tid else "the game's title id could not be read"))
        return None
    dest = build_copy_path(scratch, tid)
    try:
        if manifest:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(manifest, dest + ".tmp"); os.replace(dest + ".tmp", dest)
            return dest
        if os.path.isfile(dest):
            os.remove(dest)
    except OSError as e:
        log("nps5 build: add-on manifest copy for `nps5 run` not kept: %s" % (e.strerror or e))
    return None


def run_manifest(title_id, scratch, bin_path, env_value, no_dlc=False, root=None):
    """For `nps5 run`: -> (value or None, note or None). value is what NPS5_ADDCONT_MANIFEST should be set to, None = leave the
    environment alone. env_value = the variable as the caller/titles/profile already set it (any value wins; --no-dlc turns it off)."""
    if no_dlc:
        return "off", "add-ons off (--no-dlc)"
    if env_value:
        return None, None
    if bin_path:       # the .app's own binary finds its manifest itself
        res = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(bin_path))), "Resources", MANIFEST_NAME)
        if os.path.basename(os.path.dirname(os.path.abspath(bin_path))) == "MacOS" and os.path.isfile(res):
            return None, None
    # root (titles BIN_DIR) first, then the place `nps5 build` keeps its copy: a BIN_DIR elsewhere must not hide the add-ons
    for cand in ([build_copy_path("", title_id, root)] if root else []) + ([build_copy_path(scratch, title_id)] if scratch else []):
        if os.path.isfile(cand):
            return cand, "add-ons: manifest of the build %s" % cand
    return None, None
