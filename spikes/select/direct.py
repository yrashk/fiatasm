"""Optional baseline. Give one-instruction synthesis every observed literal."""
from pathlib import Path
import sys

from basis import generate
from blocks import blocks

pairs = set()
for f in sys.argv[2:]:
    for row in blocks(Path(f).read_text().splitlines()):
        for _, token in row:
            if token != "/":
                op, k = token.lstrip(",").split(":")
                pairs.add((op, int(k)))
generate(sys.argv[1], 2, pairs)
