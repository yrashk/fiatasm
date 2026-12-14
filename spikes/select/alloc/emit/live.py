"""A conservative copy estimate for unary tiles. No CFG analysis."""

import re
from bind import shape
from render import encode


def later_uses(lines):
    later = {}
    last = {}
    for i in reversed(range(len(lines))):
        line = lines[i]
        if line == "}":
            last = {}
        refs = re.findall(r"%\d+\b", line)
        if len(refs) == 2 and " = " in line and refs[1] in last:
            later[i] = True
        for ref in refs:
            last[ref] = i
    return later


def keyed(node, later):
    op, x, y, line, _ = node
    kind, k = encode(shape(op, x, y))
    return (kind + 30 if kind % 3 and line in later else kind), k
