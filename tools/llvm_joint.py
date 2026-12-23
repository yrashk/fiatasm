"""Extract integer DAGs from Clang IR and compare four allocated x86 covers."""

import argparse
import hashlib
import math
from collections import Counter, defaultdict
from pathlib import Path
import re
from statistics import median
import subprocess as sp
import tempfile

from llvm_schedule import measurements


# Reconstruct only total integer expressions. Stop at block boundaries,
# loads, calls, flags on unsupported operations and variable shifts.
OP = re.compile(
    r"  (%\d+) = (add|sub|mul|xor|and|or|shl|lshr|ashr) "
    r"(?:(?:nuw|nsw|exact|disjoint) )*i(32|64) (%\d+|-?\d+), (%\d+|-?\d+)(?:, .*|)$"
)


def extract(path):
    if path.suffix == ".bc":
        ir = sp.check_output(["llvm-dis", "-o", "-", path], text=True)
    else:
        ir = path.read_text()
    defs = {}
    for line in ir.splitlines():
        if not line.startswith("  "):
            defs.clear()
        match = OP.fullmatch(line)
        if not match:
            continue
        dst, op, bits, a, b = match.groups()
        if op in ("shl", "lshr", "ashr") and (b.startswith("%") or not 0 <= int(b) < int(bits)):
            continue
        defs[dst] = (op, bits, a, b)
        # Preserve source order, sharing and operand orientation. Cut
        # earlier producers into independent live-ins at the node budget.
        chosen = {dst}
        for v in reversed(defs):
            if v in chosen:
                for src in defs[v][2:]:
                    if len(chosen) < 16 and src in defs:
                        chosen.add(src)
        if len(chosen) < 2:
            continue
        names, inputs, body = {}, {}, []
        for v in defs:
            if v not in chosen:
                continue
            opcode, _, lhs, rhs = defs[v]
            args = []
            for val in (lhs, rhs):
                if val in names:
                    val = names[val]
                elif val.startswith("%"):
                    val = inputs.setdefault(val, f"%a{len(inputs)}")
                args.append(val)
            names[v] = f"%v{len(body)}"
            body.append((opcode, *args))
        if 1 <= len(inputs) <= 5:
            yield bits, tuple(body)


def function(index, bits, body):
    args = ", ".join(f"i64 %{'a' if bits == '64' else 'p'}{j}" for j in range(5))
    lines = [f"define i64 @k{index}({args}) {{"]
    if bits == "32":
        lines.extend(f"  %a{j} = trunc i64 %p{j} to i32" for j in range(5))
    for j, (op, a, b) in enumerate(body):
        lines.append(f"  %v{j} = {op} i{bits} {a}, {b}")
    out = f"%v{len(body)-1}"
    if bits == "32":
        lines.append(f"  %out = zext i32 {out} to i64")
        out = "%out"
    return "\n".join(lines + [f"  ret i64 {out}", "}"])


def corpus(paths, exclude):
    seen = set(exclude)
    for path in sorted(paths):
        for bits, body in extract(path):
            digest = hashlib.sha256(repr((bits, body)).encode()).hexdigest()[:20]
            if digest not in seen:
                seen.add(digest)
                yield digest, bits, body


PLANS = ["default", "forms", "ties", "both"]
TRAIN = Path("benchmarks/meaning/joint-training.txt")
DRIVER = """
#include <stdint.h>
#include <stdio.h>
#include <time.h>
typedef uint64_t U;
typedef U Fn(U, U, U, U, U);
static U data[256];
static volatile U sink;
static U time_one(Fn *f) {
  struct timespec a, b;
  U x = 17;
  clock_gettime(CLOCK_THREAD_CPUTIME_ID, &a);
  for (int j = 0; j < 8192; ++j)
    x = f(x ^ data[j & 255], j, data[(j+1)&255], x+j, ~x);
  clock_gettime(CLOCK_THREAD_CPUTIME_ID, &b);
  sink = x;
  return (b.tv_sec-a.tv_sec)*1000000000LL + b.tv_nsec-a.tv_nsec;
}
"""
MAIN = r"""
int main(void) {
  U seed = 54;
  for (int i = 0; i < 256; ++i)
    data[i] = seed = seed * 6364136223846793005ULL + 1;
  for (int i = 0; i < sizeof rows / sizeof rows[0]; ++i) {
    Fn **v = rows[i];
    for (int j = 0; j < 64; ++j) {
      U x = data[j], y = data[j+1];
      U expected = v[4](x, y, x+y, ~x, j);
      for (int k = 0; k < 4; ++k)
        if (v[k](x, y, x+y, ~x, j) != expected) {
          fprintf(stderr, "DAG %d variant %d disagrees with Clang\n", i, k);
          return 1;
        }
    }
    for (int j = 0; j < 8; ++j) {
      U ns[4], expected = 0;
      for (int k = 0; k < 4; ++k) {
        int m = ((j & 3) + (j < 4 ? k : 3-k)) & 3;
        ns[m] = time_one(v[m]);
        if (k && sink != expected) return 2;
        expected = sink;
      }
      printf("%lu %lu %lu %lu\n", ns[0], ns[1], ns[2], ns[3]);
    }
  }
}
"""


def self_index():
    header = Path("tools/llvm_strength.h").read_text()
    return {(op.lower(), n) for op, n in re.findall(
        r"opcode == Instruction::(\w+) && n == (\d+)\) return", header)}


def features(bits, body, forms):
    uses = Counter(v for _, a, b in body for v in (a, b))
    scaled = any((op, b) in forms for op, _, b in body)
    shared = any(uses[f"%v{i}"] > 1 for i in range(len(body)))
    return (bits == "64") + 2 * (len(body) >= 6) + 4 * scaled + 8 * shared


def assemble(root, items):
    if not items:
        raise ValueError("no eligible DAGs")
    ir = ['target triple = "x86_64-unknown-linux-gnu"']
    ir.extend(function(i, bits, body) for i, (_, bits, body) in enumerate(items))
    bc = root / "dags.bc"
    sp.run(["llvm-as", "-o", bc], input="\n".join(ir), text=True, check=True)
    return bc


def verify(root, items, table):
    # Isolated DAGs have no calls or data relocations. Function bytes
    # should match the selected training variant even after re-layout.
    bc = assemble(root, items)
    variants = []
    for label in PLANS + ["learned"]:
        obj = root / (label + ".o")
        args = [] if label == "default" else ["--joint=" + label]
        sp.check_call(["build/llvm-object", *args, "tools/llvm_covers.json", bc, obj])
        raw = root / "text"
        sp.check_call(["llvm-objcopy", "--dump-section", f".text={raw}", obj])
        text, bodies = raw.read_bytes(), {}
        for line in sp.check_output(["nm", "-S", obj], text=True).splitlines():
            if match := re.fullmatch(r"(\w+) (\w+) T k(\d+)", line):
                start, size = int(match[1], 16), int(match[2], 16)
                bodies[int(match[3])] = text[start:start + size]
        variants.append(bodies)
    forms = self_index()
    for i, (digest, bits, body) in enumerate(items):
        plan = (table >> (2 * features(bits, body, forms))) & 3
        if variants[-1][i] != variants[plan][i]:
            raise ValueError(f"online selection mismatch at {digest}")
    print(len(items), "allocated DAGs matched the selected variants")


def collect(root, items):
    bc = assemble(root, items)
    stats, files = [], []
    labels = PLANS + ["oracle"]
    for label in labels:
        obj = root / (label + ".o")
        if label == "oracle":
            sp.check_call(["clang", "-O2", "-c", bc, "-o", obj])
        else:
            args = [] if label == "default" else ["--joint=" + label]
            sp.check_call(["build/llvm-object", *args, "tools/llvm_covers.json", bc, obj])
            stats.append(measurements(obj))
        sp.check_call(["llvm-objcopy", "--prefix-symbols=" + label, obj])
        files.append(obj)
    code, rows = [DRIVER], []
    for i in range(len(items)):
        names = ", ".join(f"{label}k{i}" for label in labels)
        code.append(f"extern Fn {names};")
        rows.append("{" + names + "},")
    src = root / "test.c"
    src.write_text("\n".join(code + ["static Fn *rows[][5] = {"] + rows + ["};", MAIN]))
    exe = root / "test"
    sp.check_call(["clang", "-O2", "-no-pie", src, *files, "-o", exe])
    logs = sp.check_output([exe], text=True).splitlines()
    if len(logs) != len(items) * 8:
        raise ValueError("incomplete timing run")
    forms = self_index()
    print("# digest key then bytes stack copies median-ns for default forms ties both")
    for i, (digest, bits, body) in enumerate(items):
        times = [list(map(int, line.split())) for line in logs[8*i:8*i+8]]
        data = []
        for k, samples in enumerate(zip(*times, strict=True)):
            data.extend([*stats[k][i], round(median(samples))])
        print(digest, features(bits, body, forms), *data)


def read(path):
    rows = {}
    for line in path.read_text().splitlines():
        if line.startswith("#"):
            continue
        digest, tag, *data = line.split()
        values = list(map(int, data))
        if (digest in rows or not 0 <= int(tag) < 16 or len(values) != 16
                or min(values) < 0 or min(values[::4] + values[3::4]) == 0):
            raise ValueError(line)
        rows[digest] = int(tag), [values[i:i+4] for i in range(0, 16, 4)]
    if not rows:
        raise ValueError("empty measurements")
    return rows


def learn(rows):
    groups = defaultdict(list)
    for tag, data in rows.values():
        groups[tag].append(data)
    table = 0
    for tag, group in groups.items():
        if len(group) < 16:
            continue
        # Use integer arithmetic so the checked-in evidence regenerates
        # the same table on every host. Bound any one kernel's influence.
        costs = []
        for plan in range(4):
            totals = tuple(map(sum, zip(*(v[plan][:3] for v in group))))
            ratios = (v[plan][3] * 10000 // v[0][3] for v in group)
            mean = sum(min(12000, max(8000, r)) for r in ratios) // len(group)
            if plan == 0:
                baseline = totals
            elif any(a > b for a, b in zip(totals, baseline)) or mean > 9950:
                continue
            costs.append((mean, totals, plan))
        fastest = min(costs)[0]
        _, winner = min((size, p) for time, size, p in costs if time <= fastest + 50)
        table |= winner << (2 * tag)
    return table


def evaluate(table, rows):
    for plan, name in enumerate(PLANS + ["learned"]):
        totals = [0, 0, 0]
        ratios = []
        for tag, variants in rows.values():
            pick = (table >> (2 * tag)) & 3 if plan == 4 else plan
            result = variants[pick]
            ratios.append(result[3] / variants[0][3])
            totals = [a + b for a, b in zip(totals, result[:3])]
        print(name, len(rows), *totals, f"{math.exp(sum(map(math.log, ratios))/len(rows)):.5f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--training", type=Path, default=TRAIN)
    parser.add_argument("--exclude", type=Path, help="remove DAGs from this measurement file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--collect", nargs="+", type=Path, help="Clang .ll or .bc files")
    mode.add_argument("--verify", nargs="+", type=Path, help="compare learned function bytes")
    mode.add_argument("--evaluate", type=Path)
    args = parser.parse_args()
    if args.collect or args.verify:
        excluded = read(args.exclude) if args.exclude else {}
        with tempfile.TemporaryDirectory() as tmp:
            items = list(corpus(args.collect or args.verify, excluded))
            if args.collect:
                collect(Path(tmp), items)
            else:
                verify(Path(tmp), items, learn(read(args.training)))
    else:
        training = read(args.training)
        table = learn(training)
        if args.evaluate:
            test = read(args.evaluate)
            if training.keys() & test.keys():
                parser.error("training and validation DAGs overlap")
            evaluate(table, test)
        else:
            print("// Generated by tools/llvm_joint.py. Two bits per class.")
            print(f"static constexpr unsigned jointPlans = 0x{table:08x}u;")
