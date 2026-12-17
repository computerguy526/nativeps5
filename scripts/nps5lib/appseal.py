"""The app seal: which files a translated title (.app) consists of and which game build it was made for, so a start can tell a
partly copied or corrupted app and a game of another build cheaply. Python 3, stdlib only.

A seal is the text file <X>.app/Contents/Resources/nps5-seal.txt, written when the app is built (ps5recomp pkg/pack seal.go) or
afterwards (`nps5 verify-app --seal`, e.g. after a build script rewrote launch.env), before the bundle's own signature:

    nps5-seal 1
    title PPSA34056
    eboot <sha256> <size>                        the eboot.bin the code was translated from (whole file)
    canon <hex>                                  optional: its canonical build ID (scripts/nps5lib/buildid.py)
    app <sha256> <size> <path below Contents>    every file of the bundle except _CodeSignature/, the seal and the
                                                 CFBundleExecutable (the bundle signature rewrites that one)
    game full <sha256> <size> <path below the game folder>     sce_sys/param.json|param.sfo and sce_module/* (small)
    game sample <sha256> <size> <path>           up to SAMPLE_FILES of the largest other data files, sampled (sample_sha)

Paths are the rest of the line (spaces allowed), sorted. Nothing of the game is stored: hashes, sizes and names only.

Checking (check_seal) costs a stat per file once the per-user verify cache knows the file: a hash is remembered under
(path, size, mtime, inode) and only recomputed when one of them changes (or in full mode). The same cache file is read and
appended by the runtime's start guard (ps5recomp pkg/runtime/core/nps5_buildguard.c), so both agree:

    full|sample <sha256> <size> <mtime_ns> <inode> <absolute path>
    accept <app built-for eboot sha256> <game eboot sha256> <why>     (another form of the same build, proven by verify-app)

Default place: $NPS5_VERIFY_CACHE, else ~/Library/Caches/nativeps5/verify-cache.txt."""
import hashlib, os, plistlib

FORMAT = "nps5-seal 1"
SEAL_REL = os.path.join("Resources", "nps5-seal.txt")
SAMPLE = 65536                 # bytes per sampled piece
SAMPLE_FILES = 4               # largest data files sampled per seal
SAMPLE_MIN = 1 << 20           # data files below this are not sampled
SAMPLE_TAG = b"nps5sample/1\n"
SKIP_DIRS = {"fakelib", "_CodeSignature"}
CACHE_MAX = 4 << 20            # the cache is compacted (last record per key) beyond this


class SealError(Exception):
    pass


# ------------------------------------------------------------------ hashing
def file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def sample_offsets(size):
    """[(offset, length)] of a sampled hash: the whole file up to 3 pieces, else the first, the middle (4 KiB aligned) and the
    last SAMPLE bytes."""
    if size <= 3 * SAMPLE:
        return [(0, size)]
    return [(0, SAMPLE), (((size - SAMPLE) // 2) & ~4095, SAMPLE), (size - SAMPLE, SAMPLE)]


def sample_sha(path):
    size = os.path.getsize(path)
    h = hashlib.sha256(SAMPLE_TAG)
    with open(path, "rb") as f:
        for off, n in sample_offsets(size):
            f.seek(off)
            b = f.read(n)
            if len(b) != n:
                raise OSError("%s: short read at %d" % (path, off))
            h.update(b)
    return h.hexdigest()


# ------------------------------------------------------------------ the verify cache
def default_cache_path(environ=None):
    environ = os.environ if environ is None else environ
    if environ.get("NPS5_VERIFY_CACHE"):
        return environ["NPS5_VERIFY_CACHE"]
    return os.path.join(environ.get("HOME") or os.path.expanduser("~"), "Library", "Caches", "nativeps5", "verify-cache.txt")


class Cache:
    """Hashes remembered by (kind, path, size, mtime, inode); `full` mode never trusts them. path=None: memory only."""

    def __init__(self, path=None, full=False):
        self.path, self.full = path, full
        self.rec, self.accepts, self.hashed = {}, set(), []
        if path and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        self._take(line.rstrip("\n"))
            except OSError:
                pass

    def _take(self, line):
        w = line.split(" ", 5)
        if len(w) == 6 and w[0] in ("full", "sample"):
            try:
                self.rec[(w[0], w[5])] = (w[1], int(w[2]), int(w[3]), int(w[4]))
            except ValueError:
                pass
        elif len(w) >= 3 and w[0] == "accept":
            self.accepts.add((w[1], w[2]))

    def _append(self, line):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            if os.path.isfile(self.path) and os.path.getsize(self.path) > CACHE_MAX:
                self.compact()
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass                                   # a cache that cannot be written only costs time

    def compact(self):
        lines = ["%s %s %d %d %d %s" % (k[0], v[0], v[1], v[2], v[3], k[1]) for k, v in sorted(self.rec.items())]
        lines += ["accept %s %s cached" % a for a in sorted(self.accepts)]
        tmp = self.path + ".tmp.%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))
        os.replace(tmp, self.path)

    def digest(self, path, kind="full"):
        """sha256 (kind full) or sampled sha (kind sample) of a file; raises OSError."""
        ap = os.path.abspath(path)
        st = os.stat(ap)
        key = (kind, ap)
        hit = self.rec.get(key)
        if not self.full and hit and hit[1:] == (st.st_size, st.st_mtime_ns, st.st_ino):
            return hit[0]
        sha = file_sha(ap) if kind == "full" else sample_sha(ap)
        self.hashed.append(ap)
        self.rec[key] = (sha, st.st_size, st.st_mtime_ns, st.st_ino)
        self._append("%s %s %d %d %d %s" % (kind, sha, st.st_size, st.st_mtime_ns, st.st_ino, ap))
        return sha

    def accepted(self, built, have):
        return (built, have) in self.accepts

    def accept(self, built, have, why):
        if (built, have) not in self.accepts:
            self.accepts.add((built, have))
            self._append("accept %s %s %s" % (built, have, why.replace("\n", " ")))


# ------------------------------------------------------------------ writing
def bundle_executable(contents):
    try:
        with open(os.path.join(contents, "Info.plist"), "rb") as f:
            return plistlib.load(f).get("CFBundleExecutable")
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None


def app_files(contents):
    """Paths (below Contents) the seal covers, sorted."""
    exe = bundle_executable(contents)
    skip = {SEAL_REL, os.path.join("MacOS", exe) if exe else None}
    out = []
    for root, dirs, files in os.walk(contents):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not os.path.islink(os.path.join(root, d)))
        for fn in files:
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, contents)
            if rel in skip or fn.startswith("._") or os.path.islink(p) or not os.path.isfile(p):
                continue
            out.append(rel)
    return sorted(out)


def game_files(app0):
    """[(kind, path below app0)] the seal records of a game folder: param + modules in full, the largest data files sampled."""
    full, data = [], []
    for root, dirs, files in os.walk(app0):
        rel_root = os.path.relpath(root, app0)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.endswith(".nps5seg"))
        for fn in files:
            rel = os.path.normpath(os.path.join(rel_root, fn))
            p = os.path.join(root, fn)
            if fn.startswith("._") or not os.path.isfile(p) or rel == "eboot.bin":
                continue
            top = rel.split(os.sep)[0]
            if rel in (os.path.join("sce_sys", "param.json"), os.path.join("sce_sys", "param.sfo")) or top == "sce_module":
                full.append(rel)
            elif top != "sce_sys":
                try:
                    sz = os.path.getsize(p)
                except OSError:
                    continue
                if sz >= SAMPLE_MIN:
                    data.append((-sz, rel))
    data.sort()
    return [("full", r) for r in sorted(full)] + sorted(("sample", r) for _s, r in data[:SAMPLE_FILES])


def make_seal(contents, title, eboot_sha, eboot_size, app0=None, canon=None, cache=None):
    cache = cache or Cache()
    lines = [FORMAT, "title %s" % title, "eboot %s %d" % (eboot_sha, int(eboot_size))]
    if canon:
        lines.append("canon %s" % canon)
    for rel in app_files(contents):
        p = os.path.join(contents, rel)
        lines.append("app %s %d %s" % (cache.digest(p, "full"), os.path.getsize(p), rel))
    if app0:
        for kind, rel in game_files(app0):
            p = os.path.join(app0, rel)
            lines.append("game %s %s %d %s" % (kind, cache.digest(p, kind), os.path.getsize(p), rel))
    return "\n".join(lines) + "\n"


def write_seal(contents, text):
    p = os.path.join(contents, SEAL_REL)
    tmp = p + ".tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, p)
    return p


# ------------------------------------------------------------------ reading + checking
def parse_seal(text):
    lines = [l for l in text.split("\n") if l.strip() and not l.startswith("#")]
    if not lines or lines[0].strip() != FORMAT:
        raise SealError("not an nps5 seal (first line %r, want %r)" % (lines[0][:40] if lines else "", FORMAT))
    s = dict(title=None, eboot=None, canon=None, app=[], game=[])
    for n, l in enumerate(lines[1:], 2):
        w = l.split(" ")
        try:
            if w[0] == "title":
                s["title"] = w[1]
            elif w[0] == "eboot":
                s["eboot"] = (w[1], int(w[2]))
            elif w[0] == "canon":
                s["canon"] = w[1]
            elif w[0] == "app":
                a = l.split(" ", 3)
                s["app"].append((a[1], int(a[2]), a[3]))
            elif w[0] == "game":
                a = l.split(" ", 4)
                if a[1] not in ("full", "sample"):
                    raise SealError("line %d: game kind %r" % (n, a[1]))
                s["game"].append((a[1], a[2], int(a[3]), a[4]))
        except (IndexError, ValueError):
            raise SealError("line %d is malformed: %r" % (n, l[:80]))
    if not s["eboot"]:
        raise SealError("the seal names no eboot")
    return s


def read_seal(contents):
    """-> parsed seal or None when the app has none. Raises SealError for an unreadable one."""
    p = os.path.join(contents, SEAL_REL)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return parse_seal(f.read())
    except OSError as e:
        raise SealError("%s: %s" % (p, e))


def check_app(seal, contents, cache):
    """-> [(state, text)] for the app's own files: FAIL for a missing, truncated or changed file."""
    out, bad = [], 0
    for sha, size, rel in seal["app"]:
        p = os.path.join(contents, rel)
        try:
            st = os.stat(p)
        except OSError:
            out.append(("FAIL", "app file %s is missing (partial copy?)" % rel)); bad += 1; continue
        if st.st_size != size:
            out.append(("FAIL", "app file %s is %d bytes, the build wrote %d (%s)" % (rel, st.st_size, size,
                                                                                    "truncated" if st.st_size < size else "grown")))
            bad += 1; continue
        try:
            have = cache.digest(p, "full")
        except OSError as e:
            out.append(("FAIL", "app file %s cannot be read: %s" % (rel, e))); bad += 1; continue
        if have != sha:
            out.append(("FAIL", "app file %s is corrupted: sha256 %s, the build wrote %s" % (rel, have[:16], sha[:16]))); bad += 1
    if not bad:
        out.append(("PASS", "%d app files match the seal" % len(seal["app"])))
    return out


def check_game(seal, app0, cache):
    """-> [(state, text)] for the game files the seal recorded. A recorded data sample that is not a real file in this dump
    (a package's game folder keeps data in the package) is a note; a different size or hash is a FAIL."""
    out, bad, seen, notes = [], 0, 0, []
    for kind, sha, size, rel in seal["game"]:
        p = os.path.join(app0, rel)
        if not os.path.isfile(p):
            if kind == "sample":
                notes.append(rel)
                continue
            out.append(("FAIL", "game file %s is missing" % rel)); bad += 1; continue
        seen += 1
        try:
            st = os.stat(p)
            if st.st_size != size:
                out.append(("FAIL", "game file %s is %d bytes, the app was built against %d" % (rel, st.st_size, size))); bad += 1; continue
            have = cache.digest(p, kind)
        except OSError as e:
            out.append(("FAIL", "game file %s cannot be read: %s" % (rel, e))); bad += 1; continue
        if have != sha:
            out.append(("FAIL", "game file %s differs from the one the app was built against (%s hash %s, want %s)"
                        % (rel, kind, have[:16], sha[:16]))); bad += 1
    if notes:
        out.append(("NOTE", "%d sampled data file(s) are not plain files in this dump (package?): %s" % (len(notes), ", ".join(notes[:4]))))
    if not bad:
        out.append(("PASS", "%d game file(s) match the seal" % seen))
    return out
