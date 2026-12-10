#!/usr/bin/env python3
"""Lint native encoding libraries (PLAN M4 gate, AGENTS.md rules 12 & 16).
usage: tools/lint.py [FILE.fi ...]

Checks:
1. Every file opens with a header comment (`; ...`).
2. Every native encoding `rule` carries a non-empty `@from "..."` annotation.
"""
import re, sys

DEFAULT_FILES = ['lib/x64.fi', 'lib/a64.fi', 'lib/rv64.fi', 'lib/wasm.fi', 'lib/ebpf.fi', 'lib/air.fi', 'lib/spirv.fi']
GEN_FILES = ['lib/gen/x64-ext.fi', 'lib/gen/a64-ext.fi', 'lib/gen/rv64-ext.fi', 'lib/gen/wasm-ext.fi']
AT_FROM = re.compile(r'^\s*@from\s+"([^"]+)"\s*(?:;.*)?$')
AT_LINE = re.compile(r'^\s*@[A-Za-z_][A-Za-z0-9_.]*\b')
RULE_LINE = re.compile(r'^\s*rule\b(.*)$')

def check_file(path):
    bad = 0
    lines = open(path).read().splitlines()
    if not lines or not lines[0].lstrip().startswith(';'):
        print(f'LINT {path}:1: missing file header comment')
        bad += 1
    has_from = False
    for lineno, raw in enumerate(lines, 1):
        s = raw.strip()
        if not s or s.startswith(';'):
            continue
        if AT_LINE.match(s):
            m = AT_FROM.match(s)
            if m and m.group(1).strip():
                has_from = True
            continue
        rm = RULE_LINE.match(s)
        if rm:
            if not has_from:
                print(f'LINT {path}:{lineno}: rule missing @from annotation: {s}')
                bad += 1
            has_from = False
            continue
        has_from = False
    return bad

def main():
    files = sys.argv[1:] or (DEFAULT_FILES + GEN_FILES)
    total_bad = 0
    for f in files:
        total_bad += check_file(f)
    if total_bad == 0:
        print(f'lint: {len(files)} native libraries clean (all rules carry @from)')
    sys.exit(total_bad > 0)

if __name__ == '__main__':
    main()
