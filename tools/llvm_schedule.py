"""Calibrate the local x86 scheduler on generated kernels, never on user IR."""

import argparse
from collections import defaultdict
from pathlib import Path
import random
import re
from statistics import geometric_mean, median
import subprocess as sp
import tempfile


def kernel(index, rng):
    # Interleave independent lanes, then reduce them into the next state.
    # The input array spans 256 words. Only positive counts are passed.
    lines = [f"define i64 @k{index}(ptr %p, i64 %n, i64 %a, i64 %b) {{",
             "entry: br label %body", "body:",
             "  %i = phi i64 [0, %entry], [%next, %body]",
             "  %x = phi i64 [%a, %entry], [%out, %body]"]
    lanes = ["%x"] * rng.randrange(2, 6)
    load = rng.randrange(2)
    mul = rng.randrange(2)
    count = rng.randrange(len(lanes), 17 - len(lanes) - 3 * load)
    pos = rng.randrange(count)
    for j in range(count):
        if load and j == pos:
            lines += ["  %idx = and i64 %i, 255",
                      "  %addr = getelementptr i64, ptr %p, i64 %idx",
                      "  %word = load i64, ptr %addr"]
        k = j if j < len(lanes) else rng.randrange(len(lanes))
        op = rng.choice(["add", "sub", "xor", "or"] + ["mul"] * (2 * mul))
        arg = "%word" if load and j == pos else rng.choice(["%i", "%a", "%b", "%x"])
        lines.append(f"  %v{j} = {op} i64 {lanes[k]}, {arg}")
        lanes[k] = f"%v{j}"
    while len(lanes) > 1:
        a, b = lanes.pop(), lanes.pop()
        dst = f"%r{len(lanes)}" if lanes else "%out"
        op = rng.choice(["add", "xor", "sub"])
        lines.append(f"  {dst} = {op} i64 {a}, {b}")
        lanes.append(dst)
    lines += ["  %next = add i64 %i, 1", "  %more = icmp ult i64 %next, %n",
              "  br i1 %more, label %body, label %exit", "exit: ret i64 %out", "}"]
    return "\n".join(lines)


def measurements(obj):
    # Count static stack references and register copies in the actual code.
    stats = {}
    for line in sp.check_output(["nm", "-S", obj], text=True).splitlines():
        match = re.fullmatch(r"\w+ (\w+) T k(\d+)", line)
        if match:
            stats[int(match[2])] = [int(match[1], 16), 0, 0]
    row = None
    for line in sp.check_output(["objdump", "-d", "--no-show-raw-insn", obj], text=True).splitlines():
        if match := re.match(r"^\w+ <k(\d+)>:", line):
            row = stats[int(match[1])]
        elif row is not None and ":" in line:
            asm = line.split(":", 1)[1].strip()
            row[1] += "(%rsp" in asm and not asm.startswith("lea")
            row[2] += bool(re.match(r"mov\w*\s+%\w+,%\w+$", asm))
    return stats


DRIVER = r"""
#include <stdint.h>
#include <stdio.h>
#include <time.h>
typedef uint64_t U;
typedef U Fn(U *, U, U, U);
static U data[256], result[2];
static U run(Fn *fn, int side, U n) {
  struct timespec a, b;
  clock_gettime(CLOCK_THREAD_CPUTIME_ID, &a);
  result[side] = fn(data, n, 0x123456789abcdefULL, 0xfedcba987654321ULL);
  clock_gettime(CLOCK_THREAD_CPUTIME_ID, &b);
  return (b.tv_sec-a.tv_sec)*1000000000LL + b.tv_nsec-a.tv_nsec;
}
static int test(int id, Fn *a, Fn *b) {
  for (int j=0;j<=10;j++) {
    U n = j ? 32768 : 257;
    U first = run(j%2 ? a : b, !(j%2), n);
    U last = run(j%2 ? b : a, j%2, n);
    if (result[0] != result[1]) return 1;
    if (j) printf("%d %lu %lu\n", id, j%2 ? first : last, j%2 ? last : first);
  }
  return 0;
}
int main(void) {
  for (U i=0;i<256;i++) data[i]=(i+1)*0x9e3779b97f4a7c15ULL;
"""


def collect(root, seed, count):
    rng = random.Random(seed)
    ir = ['target triple = "x86_64-unknown-linux-gnu"']
    ir.extend(kernel(i, rng) for i in range(count))
    bc = root / "loops.bc"
    sp.run(["llvm-as", "-o", bc], input="\n".join(ir), text=True, check=True)
    stats, keys = [], {}
    for label in ("source", "candidates"):
        obj = root / (label + ".o")
        log = sp.run(["build/llvm-object", "--schedule-" + label, "tools/llvm_covers.json",
                      bc, obj], capture_output=True, text=True, check=True).stderr
        stats.append(measurements(obj))
        sp.check_call(["llvm-objcopy", "--prefix-symbols=" + label, obj])
        for i, key in re.findall(r"^schedule (\d+) (\d+)$", log, re.M):
            index = int(i) - 1
            if index in keys or index < 0 or index >= count:
                raise ValueError("expected one window per selected function")
            keys[index] = int(key)
    if not keys:
        raise ValueError("no eligible kernels")
    code = [DRIVER]
    for i in keys:
        code.append(f"extern Fn sourcek{i}, candidatesk{i};")
        code.append(f"if(test({i},sourcek{i},candidatesk{i})) return 1;")
    src = root / "test.c"
    src.write_text("\n".join(code + ["return 0;}"]))
    exe = root / "test"
    sp.check_call(["clang", "-O2", "-no-pie", src, root / "source.o",
                   root / "candidates.o", "-o", exe])
    times = defaultdict(list)
    for line in sp.check_output([exe], text=True).splitlines():
        i, a, b = map(int, line.split())
        times[i].append((a, b))
    print("# id key source(bytes stack copies) candidate(bytes stack copies) median-ratio-ppm")
    for i, key in keys.items():
        if len(times[i]) != 10:
            raise ValueError("missing paired timings")
        ratio = median(b / a for a, b in times[i])
        print(i, key, *stats[0][i], *stats[1][i], round(1e6 * ratio))


def rows(path):
    seen = set()
    for line in path.read_text().splitlines():
        if line.startswith("#"):
            continue
        i, key, size, stack, copies, new_size, new_stack, new_copies, ppm = map(int, line.split())
        if (i in seen or not 0 <= key < 16 or min(size, new_size, ppm) <= 0
                or min(i, stack, copies, new_stack, new_copies) < 0):
            raise ValueError(line)
        seen.add(i)
        yield key, (size, stack, copies, new_size, new_stack, new_copies, ppm)


def learn(path):
    groups = defaultdict(list)
    for key, sample in rows(path):
        groups[key].append(sample)
    mask = 0
    for key, samples in groups.items():
        size, stack, copies, new_size, new_stack, new_copies, ppm = zip(*samples)
        # Require support and a margin over noise. Bound aggregate code
        # growth, stack references and copies in the allocated binaries.
        if (len(samples) >= 16 and median(ppm) <= 980000
                and sum(new_stack) <= sum(stack)
                and sum(new_copies) <= sum(copies) + len(samples)
                and 100 * sum(new_size) <= 105 * sum(size)):
            mask |= 1 << key
    if not groups:
        raise ValueError("empty training set")
    return mask


def evaluate(mask, path):
    all_ratios, selected = [], []
    count = 0
    for key, sample in rows(path):
        ratio = sample[-1] / 1e6
        use = bool(mask & (1 << key))
        all_ratios.append(ratio)
        selected.append(ratio if use else 1.0)
        count += use
    print(f"{count}/{len(selected)} accepted. Geometric mean relative to source "
          f"for all candidates {geometric_mean(all_ratios):.5f}, "
          f"for learned policy {geometric_mean(selected):.5f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=53)
    parser.add_argument("--count", type=int, default=2048)
    parser.add_argument("--training", type=Path,
                        default=Path("benchmarks/meaning/schedule-training.txt"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--collect", action="store_true")
    mode.add_argument("--evaluate", type=Path)
    args = parser.parse_args()
    if args.collect:
        with tempfile.TemporaryDirectory() as tmp:
            collect(Path(tmp), args.seed, args.count)
    else:
        mask = learn(args.training)
        if args.evaluate:
            evaluate(mask, args.evaluate)
        else:
            print("// Generated by tools/llvm_schedule.py from paired native measurements.")
            print(f"static constexpr unsigned scheduleMask = 0x{mask:04x};")
