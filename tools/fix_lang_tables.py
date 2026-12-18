#!/usr/bin/env python3
"""Reconcile the launcher's language tables with the strings the code asks for.

Mirrors the i18n test's invariants (launcher/src/i18n/tests.rs): every `tr`/`trf`
literal and every literal already translated in any table must exist in every
language table; keys the code no longer has are removed. New entries get the
English text as their value (the fallback the launcher already applies).
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "launcher", "src")
LANG = os.path.join(ROOT, "launcher", "lang")


def parse_normal_string(text, start):
    """text[start] == '"' (not in a raw string): return (end, unescaped value)."""
    i = start + 1
    out = []
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            return i + 1, "".join(out)
        if c == "\\":
            e = text[i + 1] if i + 1 < n else ""
            simple = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", '"': '"', "\\": "\\", "/": "/"}
            if e in simple:
                out.append(simple[e])
                i += 2
                continue
            if e == "\n":  # line continuation: the newline and the next line's whitespace
                i += 2
                while i < n and text[i] in " \t\n":
                    i += 1
                continue
            if e == "x":
                m = re.match(r"x([0-9a-fA-F]{2})", text[i + 1 : i + 3])
                if m:
                    out.append(chr(int(m.group(1), 16)))
                    i += 4
                    continue
            if e == "u":
                m = re.match(r"u\{([0-9a-fA-F]+)\}", text[i + 1 :])
                if m:
                    out.append(chr(int(m.group(1), 16)))
                    i += 1 + len(m.group(0))
                    continue
            if e:
                out.append(e)
                i += 2
                continue
            out.append("\\")
            i += 1
            continue
        out.append(c)
        i += 1
    return i, "".join(out)


CHAR_LIT = re.compile(r"'(?:\\.|[^\\'\n])'")


def scan_literals(text):
    """Every string literal (char literals skipped), as (start_index, value)."""
    lits = []
    i = 0
    n = len(text)
    block = 0
    while i < n:
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j == -1 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            block += 1
            i = n if j == -1 else j + 2
            while i < n and block > 0:
                if text.startswith("/*", i):
                    block += 1
                    i += 2
                elif text.startswith("*/", i):
                    block -= 1
                    i += 2
                else:
                    i += 1
            continue
        c = text[i]
        if c == "r":
            m = re.match(r"r(#+)\"", text[i :])
            if m and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] in "_#")):
                hashes = m.group(1)
                close = '"' + hashes
                j = text.find(close, i + len(m.group(0)))
                if j != -1:
                    lits.append((i + len(m.group(0)), text[i + len(m.group(0)) : j]))
                    i = j + len(close)
                    continue
        if c == '"':
            end, value = parse_normal_string(text, i)
            lits.append((i, value))
            i = end
            continue
        if c == "'":  # a char literal, else a lifetime
            m = CHAR_LIT.match(text, i)
            if m and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
                i = m.end()
                continue
        i += 1
    return lits


TR_CALL = re.compile(r"(?:crate::i18n::)?(?:tr|trf)\s*\(\s*$")


def is_tr_argument(text, pos):
    """Whether the literal at `pos` is the first argument of a `tr(`/`trf(` call."""
    j = pos - 1
    while j >= 0 and text[j] in " \t\n\r":
        j -= 1
    if j < 0 or text[j] != "(":
        return False
    j -= 1
    while j >= 0 and text[j] in " \t\n\r":
        j -= 1
    m = re.search(r"(?:crate::i18n::)?(tr|trf)$", text[: j + 1])
    if not m:
        return False
    before = text[m.start() - 1] if m.start() > 0 else ""
    return before == ":" or not (before.isalnum() or before == "_")


def main():
    asked, all_lits = set(), set()
    for dirpath, _, files in os.walk(SRC):
        for name in files:
            if not name.endswith(".rs"):
                continue
            with open(os.path.join(dirpath, name), encoding="utf-8") as f:
                text = f.read().replace("\r\n", "\n")
            for pos, value in scan_literals(text):
                all_lits.add(value)
                if is_tr_argument(text, pos):
                    asked.add(value)

    tables = {}
    for name in sorted(os.listdir(LANG)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(LANG, name), encoding="utf-8") as f:
            raw = f.read()
        tables[name] = (json.loads(raw), raw.endswith("\n"))

    union = set()
    for data, _ in tables.values():
        union.update(data.keys())
    required = asked | (union & all_lits)
    dropped = union - required

    changed = 0
    for name, (data, trailing) in tables.items():
        new_data = {}
        for key in data:
            if key in required:
                new_data[key] = data[key]
        for key in sorted(required - set(data.keys())):
            new_data[key] = key
        if set(new_data.keys()) != set(data.keys()) or any(
            new_data[k] != data[k] for k in data
        ):
            changed += 1
        body = json.dumps(new_data, indent=2, ensure_ascii=False)
        if trailing:
            body += "\n"
        with open(os.path.join(LANG, name), "w", encoding="utf-8", newline="") as f:
            f.write(body)

    missing_nowhere = sorted(asked - union)
    print(f"asked: {len(asked)}, all literals: {len(all_lits)}, tables: {len(tables)}")
    print(f"changed {changed} table(s)")
    if missing_nowhere:
        print("strings asked for in no table (added to all):")
        for s in missing_nowhere:
            print(f"  + {s!r}")
    if dropped:
        print("keys the code no longer has (removed from all):")
        for k in sorted(dropped):
            print(f"  - {k!r}")


if __name__ == "__main__":
    sys.exit(main())
