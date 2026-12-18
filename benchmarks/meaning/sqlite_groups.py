"""Partition SQLite's non-interpreter functions and time fixed-address substitutions."""

import argparse
from collections import Counter
from pathlib import Path
import random
import re
from statistics import median
import subprocess as sp
from time import perf_counter_ns

from sqlite_allocation import profile
from sqlite_oracle import CC, SYMBOL
from sqlite_swap import symbols


def graph(text, trace):
    # Use static direct calls to connect cold code too. Each executed
    # call has more weight than all static sites combined.
    bodies = re.findall(r"^define [^\n]*?@([\w.$]+)\((.*?)^}", text, re.S | re.M)
    if len(bodies) != len(re.findall("^define ", text, re.M)):
        raise ValueError("unrecognized definition")
    names = {name for name, _ in bodies}
    names.remove(SYMBOL)
    edges = Counter()

    def add(a, b, n):
        if a != b and a in names and b in names:
            edges[tuple(sorted((a, b)))] += n

    for name, body in bodies:
        for target in re.findall(r"\bcall\b[^\n@]*@([\w.$]+)\(", body):
            add(name, target, 1)
    scale = 1 + sum(edges.values())
    caller = callee = None
    for line in trace.read_text().splitlines():
        if line.startswith("fn="):
            caller = line[3:].split("'")[0]
        elif line.startswith("cfn="):
            callee = line[4:].split("'")[0]
        elif line.startswith("calls="):
            add(caller, callee, scale * int(line[6:].split()[0]))
    hits = profile(trace)
    return {name: sum(hits[name].values()) for name in sorted(names)}, edges


def partition(weights, edges, count):
    # Merge frequent caller/callee pairs, bounding dynamic work per
    # component. Pack disconnected components by decreasing work.
    if not 1 <= count <= len(weights):
        raise ValueError("invalid partition count")
    parts = {name: [name] for name in weights}
    owner = {name: name for name in weights}
    load = weights.copy()
    cap = max(max(load.values()), sum(load.values()) // count)
    for (a, b), _ in sorted(edges.items(), key=lambda kv: (-kv[1], kv[0])):
        x, y = owner[a], owner[b]
        if len(parts) <= count:
            break
        if x == y or load[x] + load[y] > cap:
            continue
        if len(parts[x]) < len(parts[y]):
            x, y = y, x
        for name in parts[y]:
            owner[name] = x
        parts[x].extend(parts.pop(y))
        load[x] += load.pop(y)
    groups = [[] for _ in range(count)]
    work = [0] * count
    for key in sorted(parts, key=lambda k: (-load[k], k)):
        i = min(range(count), key=lambda j: (work[j], len(groups[j]), j))
        groups[i].extend(parts[key])
        work[i] += load[key]
    return [sorted(group) for group in groups]


def plan(root, base, count):
    root.mkdir(exist_ok=True, parents=True)
    text = sp.check_output(["llvm-dis", base/"base.bc", "-o", "-"], text=True)
    weights, edges = graph(text, root/"default.call")
    groups = partition(weights, edges, count)
    with (root/"groups.tsv").open("w") as out:
        for i, group in enumerate(groups):
            for name in group:
                print(i, name, weights[name], sep="\t", file=out)
            print(i, len(group), sum(weights[n] for n in group),
                  sorted(group, key=lambda n: -weights[n])[:5], flush=True)
    return groups


def compile_parts(root, base, groups):
    for i, group in enumerate([*groups, None]):
        bc = root/("data.bc" if group is None else f"{i}.bc")
        flags = ["--rglob=.*"] if group is None else ["--func=" + n for n in group]
        sp.check_call(["llvm-extract", base/"base.bc", *flags, "-o", bc])
        for backend in ("f", "c") if group else ("f",):
            obj = root/(f"{backend}{i}.o" if group else "data.o")
            if backend == "f":
                sp.check_call(["build/llvm-object", "tools/llvm_covers.json", bc, obj])
            else:
                sp.check_call([*CC, "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", obj])
            if group:
                mapping = root/"symbols.txt"
                mapping.write_text("".join(f"{n} r122{backend}_{n}\n" for n in group))
                sp.check_call(["llvm-objcopy", "--redefine-syms=" + str(mapping), obj])


def labels(count):
    return ["f", "c", *(f"{b}{i}" for b in "fc" for i in range(count))]


def link(root, base, groups, layout, expected):
    objects = [root/f"{b}{i}.o" for i in range(len(groups)) for b in layout]
    fixed = None
    for label in labels(len(groups)):
        chosen = {}
        for i, group in enumerate(groups):
            backend = label[0] if label[1:] != str(i) else ("c" if label[0] == "f" else "f")
            for name in group:
                chosen[name] = f"r122{backend}_{name}"
        flags = root/"bind.rsp"
        flags.write_text("".join(f"--defsym={n}={v}\n" for n, v in chosen.items()))
        exe = root/f"{layout}-{label}"
        sp.check_call([*CC, "-fuse-ld=lld", base/"driver.o", root/"data.o", base/"default.o",
                       *objects, "-Wl,@" + str(flags), "-o", exe])
        table = symbols(exe)
        for name, target in chosen.items():
            if table.pop(name)[0] != table[target][0]:
                raise ValueError(f"{label}: wrong address for {name}")
        if fixed is None:
            fixed = table
        elif fixed != table:
            raise ValueError(f"{label}: code moved")
        if sp.check_output([exe, "1"]) != expected:
            raise ValueError(f"{label}: SQL mismatch")



def time_cases(root, cases, expected, rounds, repeat, seed):
    rng = random.Random(seed)
    # Two adjacent rounds have opposite execution order. Rotate both
    # layouts and the controls so the same build never leads every round.
    with (root/"times.tsv").open("w") as out:
        for j in range(2 * rounds):
            if j % 2 == 0:
                order = list(cases)
                rng.shuffle(order)
            else:
                order.reverse()
            for label in order:
                start = perf_counter_ns()
                result = sp.check_output([cases[label], str(repeat)], timeout=60)
                elapsed = perf_counter_ns() - start
                if result != expected:
                    raise ValueError(f"{label}: timed SQL mismatch")
                print(j, label, elapsed, sep="\t", file=out)
            out.flush()


def compare(root, groups, rounds=24, repeat=5, seed=122):
    cases = {f"{layout}-{label}": root/f"{layout}-{label}"
             for layout in ("fc", "cf")
             for label in labels(len(groups))}
    expected = sp.check_output([root/"fc-f", str(repeat)])
    time_cases(root, cases, expected, rounds, repeat, seed)


def diagnose(root, base, groups):
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from sqlite_allocation import classify, text_segment

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    totals = []

    def mix(segments, pcs):
        result = classify(md, segments, pcs, None)
        for pc, n in pcs.items():
            buf, offset = next((buf, pc - start) for start, buf in segments
                               if start <= pc < start + len(buf))
            _, _, op, _ = next(md.disasm_lite(buf[offset:offset + 15], pc, 1))
            if op in ("push", "pop"):
                result["pushPop"] += n
            elif op in ("call", "ret"):
                result["callRet"] += n
            elif op.startswith("j"):
                result["jumps"] += n
        return result

    for exe in ("default", "other-default"):
        sites = profile(root/f"{exe}.call")
        segments = list(text_segment(base/exe))
        totals.append({n: mix(segments, sites[n]) for g in groups for n in g})
    fiat, clang = totals
    with (root/"counts.tsv").open("w") as out:
        keys = ["instructions", "stack", "copies64", "copiesNarrow", "addresses",
                "pushPop", "callRet", "jumps"]
        print("group", "name", "fiat", "clang", *("delta_" + k for k in keys), sep="\t", file=out)
        for i, group in enumerate(groups):
            for n in group:
                print(i, n, fiat[n]["instructions"], clang[n]["instructions"],
                      *(fiat[n][k] - clang[n][k] for k in keys), sep="\t", file=out)
            print(i, *(sum(t[n]["instructions"] for n in group) for t in totals),
                  *(sum(fiat[n][k] - clang[n][k] for n in group) for k in keys))


def report(root, count):
    data = {}
    for line in (root/"times.tsv").read_text().splitlines():
        j, key, elapsed = line.split()
        row = data.setdefault(int(j), {})
        if key in row:
            raise ValueError("duplicate timing")
        row[key] = int(elapsed)
    required = {f"{layout}-{label}" for layout in ("fc", "cf") for label in labels(count)}
    if any(set(row) != required for row in data.values()) or sorted(data) != list(range(len(data))):
        raise ValueError("incomplete timing matrix")
    if len(data) < 2 or len(data) % 2:
        raise ValueError("need complete forward and reverse rounds")
    print("Fiat / Clang, median of paired ratios")
    for i in range(count + 1):
        ratios = []
        for layout in ("fc-", "cf-"):
            for a, b in ([("f", "c")] if i == count else [("f", f"f{i}"), (f"c{i}", "c")]):
                ratios.append([row[layout+a] / row[layout+b] for row in data.values()])
        pooled = sorted(v for column in ratios for v in column)
        q = len(pooled) // 4
        print(i if i < count else "all", *(round(median(col), 4) for col in ratios),
              "pooled", round(median(pooled), 4), round(pooled[q], 4), round(pooled[-1-q], 4))


def cohort(root):
    # Smallest prefix covering half the net excess register traffic.
    import csv
    with (root/"counts.tsv").open() as f:
        scores = {r["name"]: int(r["delta_pushPop"]) + int(r["delta_copies64"])
                  for r in csv.DictReader(f, delimiter="\t")}
    target = sum(scores.values())
    if target <= 0:
        raise ValueError("no net excess register traffic")
    names = sorted(scores, key=lambda n: (-scores[n], n))
    work = 0
    for k, name in enumerate(names, 1):
        work += scores[name]
        if work * 2 >= target:
            print("traffic", work, "of", target, names[:k], flush=True)
            return [sorted(names[:k]), sorted(names[k:])]


def experiment(root, base, groups, rounds, repeat, seed):
    root.mkdir(parents=True, exist_ok=True)
    compile_parts(root, base, groups)
    expected = sp.check_output([base/"default", "1"])
    for layout in ("fc", "cf"):
        link(root, base, groups, layout, expected)
    compare(root, groups, rounds, repeat, seed)
    report(root, len(groups))


def calibrate(root, base):
    root.mkdir(parents=True, exist_ok=True)
    expected = sp.check_output([base/"default", "1"])
    for label in ("default", "other-default"):
        sql = sp.check_output(["valgrind", "--tool=callgrind", "--dump-instr=yes",
                               "--compress-pos=no", "--compress-strings=no",
                               f"--callgrind-out-file={root}/{label}.call", base/label, "1"])
        if sql != expected:
            raise ValueError(f"{label}: calibration SQL mismatch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--base", type=Path, help="R121 directory after --cross")
    parser.add_argument("--seed", type=int, default=122)
    parser.add_argument("--count", type=int, default=8)
    parser.add_argument("--rounds", type=int, default=24, help="pairs of reversed orders")
    parser.add_argument("--repeat", type=int, default=5, help="databases per invocation")
    parser.add_argument("--traffic", action="store_true", help="also test the register traffic cohort")
    parser.add_argument("--report", action="store_true", help="read saved timings only")
    args = parser.parse_args()
    if args.report:
        report(args.root, args.count)
        if args.traffic:
            report(args.root/"cohort", 2)
    else:
        if not args.base or min(args.rounds, args.repeat, args.count) < 1:
            parser.error("need --base and positive count, rounds and repeat")
        calibrate(args.root, args.base)
        groups = plan(args.root, args.base, args.count)
        diagnose(args.root, args.base, groups)
        experiment(args.root, args.base, groups, args.rounds, args.repeat, args.seed)
        if args.traffic:
            experiment(args.root/"cohort", args.base, cohort(args.root), 32, args.repeat, args.seed + 1)
