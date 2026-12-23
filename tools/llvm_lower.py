"""Import one pure i64(i64,i64) LLVM function into fiatm's portable DAG backend."""

import argparse
import json
from pathlib import Path
import re
import subprocess as sp
import tempfile

ROOT = Path(__file__).resolve().parents[1]
COVERS = json.loads(Path(__file__).with_name("llvm_covers.json").read_text())
REF = r"%[a-zA-Z0-9_.$-]+"
ARG = rf"i64 (?:noundef )?({REF})"
HEADER = rf"define (?:dso_local )?(?:noundef )?i64 @(\w+)\({ARG}, {ARG}\)(?: local_unnamed_addr)?(?: #\d+)? \{{"
VALUE = rf"(?:{REF}|-?\d+)"
BIN = rf"({REF}) = (\w+) i64 ({VALUE}), ({VALUE})"


def lower(text):
    defs = re.findall(r"^define .*?$", text, re.M)
    if len(defs) != 1 or not (head := re.fullmatch(HEADER, defs[0])):
        raise ValueError("expected one C ABI i64(i64, i64) definition")
    name, x, y = head.groups()
    ids = {x: 0, y: 1}
    nodes = []

    def operand(ref):
        if ref not in ids:
            if ref.startswith("%"):
                raise ValueError("unknown SSA reference")
            ids[ref] = len(nodes) + 3
            nodes.append(f"const {int(ref) % (1<<64)}")
        return ids[ref]

    body = text.split(defs[0] + "\n", 1)[1].split("\n}", 1)[0].splitlines()
    for index, line in enumerate(body):
        line = line.strip()
        if match := re.fullmatch(BIN, line):
            dst, op, left, right = match.groups()
            if op not in COVERS or dst in ids:
                raise ValueError(f"no portable cover for {line}")
            a, b = operand(left), operand(right)
            ids[dst] = len(nodes) + 3
            nodes.append(f"{COVERS[op]} {a} {b}")
        elif ret := re.fullmatch(rf"ret i64 ({VALUE})", line):
            if index != len(body) - 1 or operand(ret[1]) != len(nodes) + 2 or not nodes:
                raise ValueError("return must be the final node")
            return name, "\n".join(nodes) + "\n"
        else:
            raise ValueError(f"unsupported LLVM statement: {line}")
    raise ValueError("missing return")


def compile_bc(path, target):
    sp.run(["opt", "-passes=verify", "-disable-output", path], check=True)
    name, dag = lower(sp.check_output(["llvm-dis", path, "-o", "-"], text=True))
    if target == "dag":
        return dag.encode()
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "input.dag"
        src.write_text(dag)
        return bytes.fromhex(
            sp.check_output([ROOT / "build/fiatm", "synth", "--dag", target, src], text=True)
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("target", choices=("dag", "x64", "a64", "rv64im"))
    p.add_argument("-o", type=Path, required=True)
    a = p.parse_args()
    try:
        a.o.write_bytes(compile_bc(a.input, a.target))
    except (ValueError, sp.CalledProcessError, OSError) as e:
        p.error(str(e))
