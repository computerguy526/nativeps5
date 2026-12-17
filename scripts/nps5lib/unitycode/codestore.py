"""Writer of the per-player code store (KYCODE1, Kyty pipelineCodeStore.h) from a program walk.

File: 64-byte header (magic "KYCODE1\0", u32 version 1, u32 header bytes 64, char title[16],
char app_ver[16], u64 decoder fingerprint, u64 forms), then records
  { u32 'CODE', u32 code_bytes, u64 hash_low, u64 hash_high, u64 prefix_hash, code, zero pad to 8,
    u64 XXH3-64 of everything from the record magic to the padding }
with hash = XXH3-128 of the code and prefix_hash = XXH3-64 of its first 64 bytes. The file never
grows past 64 MB (the reader's cap), less a reserve for the search mark.

forms (the header's last word; Kyty does not compare it, it reads any value): which optional program forms the store was built
with, so that a title whose profile asks for more gets its store made again. Bit 0 (FORM_SECOND_PIXEL): the second colour-export
form of every pixel shader (kind 4). A game draws with it where a colour target has the other channel order (PPSA28997: one boot
program, compiled at every start while the store lacked it), so it is not "unused" for every title; it doubles the pixel codes,
which is why it is asked for per title (`cache ... code_forms=all`). Those codes come last: the cap cuts them first."""
import os
import struct

from . import xxh3
from .walk import Stats, walk_programs

MAGIC = b'KYCODE1\x00'
HEADER_BYTES = 64
RECORD_MAGIC = 0x45444F43
CAP_BYTES = 64 << 20
MARK_RESERVE = 64 << 10
MAX_CODE = 16 << 20
SECOND_PIXEL_FORM = 4        # kind 4: the second colour-export form (same pixel shader, the other channel order)
FORM_SECOND_PIXEL = 1        # header forms bit 0: kind 4 codes are in the store


def stamp(text):
    return text.encode('utf-8')[:16].ljust(16, b'\x00')


def header(title, app_ver, fp=0, forms=0):
    return MAGIC + struct.pack('<II', 1, HEADER_BYTES) + stamp(title) + stamp(app_ver) + struct.pack('<QQ', fp, forms)


def forms_of(text):
    """The `code_forms=` word of a cache row -> header forms bits ('' / unknown words: 0, the store as it always was)."""
    return FORM_SECOND_PIXEL if (text or '') == 'all' else 0


def stored_forms(path):
    """The forms word of a store's header (0: an older store, or none)."""
    try:
        with open(path, 'rb') as f:
            h = f.read(HEADER_BYTES)
    except OSError:
        return 0
    return struct.unpack_from('<Q', h, 56)[0] if len(h) == HEADER_BYTES and h[:8] == MAGIC else 0


def record(code):
    lo, hi = xxh3.xxh3_128(code)
    body = struct.pack('<IIQQQ', RECORD_MAGIC, len(code), lo, hi, xxh3.xxh3_64(code[:64])) + code
    body += b'\x00' * ((-len(body)) % 8)
    return body + struct.pack('<Q', xxh3.xxh3_64(body))


def write_store(path, title, app_ver, codes, fp=0, forms=0):
    """Write `codes` (iterable of bytes, duplicates ignored) to `path` atomically. -> (count, bytes)."""
    seen, out, size = set(), [header(title, app_ver, fp, forms)], HEADER_BYTES
    for code in codes:
        if not code or len(code) > MAX_CODE:
            continue
        key = xxh3.xxh3_128(code)
        if key in seen:
            continue
        rec = record(code)
        if size + len(rec) + MARK_RESERVE > CAP_BYTES:
            break
        seen.add(key)
        out.append(rec)
        size += len(rec)
    tmp = path + '.tmp'
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(tmp, 'wb') as f:
        f.write(b''.join(out))
    os.replace(tmp, path)
    return len(seen), size


def build(src, path, title, app_ver, skip_second_form=True):
    """Walk `src` and write the store. -> dict of counts."""
    stats = Stats()
    codes, second = [], []
    for _origin, _typ, kind, _hdr, code in walk_programs(src, stats):
        if kind == SECOND_PIXEL_FORM:
            if not skip_second_form:
                second.append(code)
            continue
        codes.append(code)
    codes += second                 # last: what the cap cuts first
    n, size = write_store(path, title, app_ver, codes, forms=0 if skip_second_form else FORM_SECOND_PIXEL)
    return dict(stats, programs=len(codes), codes=n, bytes=size, second_forms=len(second))


def read_codes(path):
    """-> {(hash_low, hash_high): code} of an intact store (stops at a damaged record). For tests and tools."""
    with open(path, 'rb') as f:
        d = f.read()
    if d[:8] != MAGIC:
        raise ValueError('not a KYCODE1 store')
    out, at = {}, HEADER_BYTES
    while at + 40 <= len(d):
        magic, n, lo, hi, _p = struct.unpack_from('<IIQQQ', d, at)
        if magic != RECORD_MAGIC:
            break
        body = 32 + ((n + 7) & ~7)
        if at + body + 8 > len(d) or xxh3.xxh3_64(d[at:at + body]) != struct.unpack_from('<Q', d, at + body)[0]:
            break
        out[(lo, hi)] = d[at + 32:at + 32 + n]
        at += body + 8
    return out
