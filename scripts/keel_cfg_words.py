#!/usr/bin/env python3
"""Keel configuration registry: keep src/keel/diag/words.inc of the Kyty fork's keel branch in step with the profiles.

Usage:
  scripts/keel_cfg_words.py --words <kyty tree>/src/keel/diag/words.inc [--write | --check] [--report]
                            [kyty=<dir>] [recomp=<dir>] [anyps5=<dir>]

Every environment word of games/*/game.tsv (env and env_forbidden rows) and titles/kyty-preset.env must be registered in words.inc,
live, retired or unowned (design section 2.8). The generated part of the file (between the two marker lines) lists those words with the
state found by scanning the given source trees (and this repository's scripts, as "launcher"):
  live     a scanned tree names the word; owner = kyty, psm (a file under graphics/psm), recomp, anyps5 or launcher
  unowned  no scanned tree names it (the owner is unknown: a system or library word, or a word of an unscanned component)
Words in the hand-written part (above the markers: Keel's own words, retired words, words that need a human type or meaning) are never
generated twice and keep their state.

  --write   rewrite the generated part
  --check   exit 1 when the generated part would change or a profile word is not registered (the unit test and the gate)
  --registered  with --check: only completeness (every profile word is registered); no source trees needed, states are not compared
  --report  print the words by state

Only names are read: no title data.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import gen_env_switches as G  # noqa: E402

ROOT = os.path.dirname(HERE)
BEGIN = "// keel-cfg-generated-begin: scripts/keel_cfg_words.py, do not edit by hand"
END = "// keel-cfg-generated-end"
ENTRY = re.compile(r'^\s*KEEL_WORD(?:_RETIRED|_UNOWNED)?\(\s*([A-Za-z0-9_]+)\s*,')


def profile_words(root):
    """name -> (set of values seen, set of sources)"""
    words = {}
    games = os.path.join(root, "games")
    for tid in sorted(os.listdir(games)):
        path = os.path.join(games, tid, "game.tsv")
        if not os.path.isfile(path):
            continue
        for line in open(path, encoding="utf-8"):
            p = line.rstrip("\n").split("\t")
            if p[0] in ("env", "env_forbidden") and len(p) > 1:
                m = re.match(r"([A-Za-z0-9_]+)(?:=(.*))?$", p[1])
                if m:
                    v = words.setdefault(m.group(1), (set(), set()))
                    if m.group(2) is not None:
                        v[0].add(m.group(2))
                    v[1].add("games")
    preset = os.path.join(root, "titles", "kyty-preset.env")
    if os.path.isfile(preset):
        for line in open(preset, encoding="utf-8"):
            if line.startswith("#"):
                continue
            for m in re.finditer(r"(?:^|\s)([A-Za-z0-9_]+)=(\S*)", line):
                v = words.setdefault(m.group(1), (set(), set()))
                v[0].add(m.group(2))
                v[1].add("preset")
    return words


def guess_type(values):
    vals = {v for v in values if v != ""}
    if not vals:
        return "Str"
    if vals <= {"0", "1"}:
        return "Bool"
    if all(re.fullmatch(r"-?\d+", v) for v in vals):
        return "Int"
    if all(re.fullmatch(r"-?\d+(\.\d+)?", v) for v in vals):
        return "Float"
    return "Str"


def owners(trees, names):
    """name -> (owner, file) from the scanned trees; names without the Keel prefixes by plain text search."""
    found = {}
    order = [("kyty", None), ("recomp", None), ("anyps5", None), ("launcher", None)]
    plain = [n for n in names if not re.fullmatch(G.NAME, n)]
    for comp, _ in order:
        root = trees.get(comp)
        if root is None:
            continue
        scanned = G.scan(root, comp == "launcher")
        for n, rel in scanned.items():
            if n in names and n not in found:
                owner = "psm" if comp == "kyty" and "graphics/psm" in rel.replace(os.sep, "/") else comp
                found[n] = (owner, rel)
        if plain:
            for base, dirs, files in os.walk(root):
                dirs[:] = sorted(d for d in dirs if d not in G.SKIP_DIRS and not d.startswith("build") and d != ".git")
                for f in files:
                    if not f.endswith(G.CODE_EXT + G.SHELL_EXT):
                        continue
                    try:
                        text = open(os.path.join(base, f), encoding="utf-8", errors="replace").read()
                    except OSError:
                        continue
                    for n in plain:
                        if n not in found and n in text:
                            found[n] = (comp, os.path.relpath(os.path.join(base, f), root))
    return found


def split_words_file(text):
    lines = text.splitlines()
    if BEGIN in lines and END in lines:
        b, e = lines.index(BEGIN), lines.index(END)
        return lines[:b], lines[e + 1:]
    return lines, []


def hand_names(lines):
    out = {}
    for l in lines:
        m = ENTRY.match(l)
        if m:
            kind = "retired" if "KEEL_WORD_RETIRED" in l else "unowned" if "KEEL_WORD_UNOWNED" in l else "live"
            out[m.group(1)] = kind
    return out


def q(s):
    return '"' + s.replace("\\", "\\\\").replace('"', "'") + '"'


def generate(root, trees, hand):
    words = profile_words(root)
    names = sorted(n for n in words if n not in hand)
    own = owners(trees, set(names))
    meaning = {}
    table = os.path.join(root, "docs", "env_switches.tsv")
    if os.path.isfile(table):
        for line in open(table, encoding="utf-8"):
            p = line.rstrip("\n").split("\t")
            if len(p) >= 3 and p[2] and p[0] not in meaning:
                meaning[p[0]] = p[2]
    out = []
    for n in names:
        t = guess_type(words[n][0])
        seen = "+".join(sorted(words[n][1]))
        if n in own:
            o, rel = own[n]
            out.append("KEEL_WORD(%s, %s, \"\", %s, %s)" % (n, t, q(o), q(meaning.get(n, "set by " + seen + "; read in " + rel))))
        else:
            out.append("KEEL_WORD_UNOWNED(%s, %s, %s)" % (n, t, q("set by " + seen + "; no scanned source reads it")))
    return out, words


def main(argv):
    args = [a for a in argv if not a.startswith("--") and "=" not in a]
    trees = {"launcher": ROOT}
    wpath = None
    write = check = report = registered_only = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--words":
            wpath = argv[i + 1]
            i += 1
        elif a == "--write":
            write = True
        elif a == "--check":
            check = True
        elif a == "--registered":
            registered_only = True
        elif a == "--report":
            report = True
        elif "=" in a and not a.startswith("--"):
            k, v = a.split("=", 1)
            trees[k] = v
        else:
            print("unknown argument " + a, file=sys.stderr)
            return 2
        i += 1
    if wpath is None:
        print("--words <path to words.inc> is required", file=sys.stderr)
        return 2
    text = open(wpath, encoding="utf-8").read() if os.path.isfile(wpath) else ""
    head, tail = split_words_file(text)
    hand = hand_names(head + tail)
    if registered_only:
        words = profile_words(ROOT)
        registered = {m.group(1) for l in text.splitlines() for m in [ENTRY.match(l)] if m}
        missing = sorted(n for n in words if n not in registered)
        if missing:
            print("keel_cfg_words: not registered: " + " ".join(missing) + " (run scripts/keel_cfg_words.py --write with the source trees)", file=sys.stderr)
        return 1 if missing else 0
    gen, words = generate(ROOT, trees, hand)
    new = "\n".join(head + [BEGIN] + gen + [END] + tail) + "\n"
    registered = {m.group(1) for l in text.splitlines() for m in [ENTRY.match(l)] if m}   # what the file holds now
    missing = sorted(n for n in words if n not in registered)
    changed = new != text
    if report:
        for kind in ("live", "retired", "unowned"):
            ns = [n for n in sorted(words) if (hand.get(n) or ("unowned" if any(g.startswith("KEEL_WORD_UNOWNED(%s," % n) for g in gen) else "live")) == kind]
            print("%s %d: %s" % (kind, len(ns), " ".join(ns)))
    if write and changed:
        with open(wpath, "w", encoding="utf-8") as fh:
            fh.write(new)
        print("wrote %s (%d generated rows)" % (wpath, len(gen)))
        changed = False
    if check:
        if changed:
            print("keel_cfg_words: %s is stale (run with --write)" % wpath, file=sys.stderr)
        if missing:
            print("keel_cfg_words: not registered: " + " ".join(missing), file=sys.stderr)
        retired_in_use = sorted(n for n in words if hand.get(n) == "retired")
        if retired_in_use:
            print("keel_cfg_words: note: retired but still set by a profile: " + " ".join(retired_in_use))
        return 1 if changed or missing else 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
