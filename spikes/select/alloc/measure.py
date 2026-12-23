"""Measure allocated code in .text and count register-to-register moves."""
from pathlib import Path
import re
import subprocess
import sys

def tool(*args):
    return subprocess.check_output(args, text=True)

def measure(path):
    sections = tool("llvm-size", "-A", path)
    size = int(re.search(r"^\.text\s+(\d+)", sections, re.M)[1])
    attrs = ["--mattr=+zba,+zbb,+zbs,+c"] if path.parents[1].name == "rv64" else []
    lines = tool("llvm-objdump", *attrs, "-d", "--section=.text", "--no-show-raw-insn", path)
    insns = re.findall(r"^\s*[0-9a-f]+:\s*([^\n]+)", lines, re.M)
    if any("<unknown>" in s for s in insns):
        raise ValueError(path)
    moves = sum(bool(re.fullmatch(r"(?:mv|mov[qwlb]?)\s+%?\w+,\s*%?\w+", s.strip()))
                for s in insns)
    return size, len(insns), moves

if __name__ == "__main__":
    print("arch,module,mode,bytes,insns,moves")
    for path in sorted(Path(sys.argv[1]).glob("*/*/*.ll.o")):
        print(path.parents[1].name, path.name.split(".")[0], path.parent.name, *measure(path), sep=",")
