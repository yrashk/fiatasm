"""Collect additional witnesses using the same register and frame contracts as R6."""

import sys
import mine


def probes():
    for op in mine.OPS:
        if op not in mine.OPS[6:]:
            yield (op, "r", "r")
        for n in ((1, 2, 5, 9, 31) if op in mine.OPS[6:] else (-9, -2, 1, 2, 5, 9, 31, 255)):
            yield op, "r", str(n)
    for n in (0, 1, 9, 257, 1234567890123456):
        yield "sub", str(n), "r"
        yield (str(n),)


if __name__ == "__main__":
    mine.learn(sys.argv[1], [], probes())
