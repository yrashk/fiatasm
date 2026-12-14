"""Measure warm selection and emit both sharing variants into LLVM IR."""

from collections import Counter
from pathlib import Path
import argparse
import subprocess
from apply import asm_call, load
from bind import shape
from check import evaluate, MASK
from mine import OPS, forests
from verify import execute
from late import infer, validate


def encode(k):
    if len(k) == 1:
        return -1, int(k[0])
    op, x, y = k
    return 3 * OPS.index(op) + (1 if x != "r" else 2 if y != "r" else 0), int(
        next((t for t in (x, y) if t != "r"), 0)
    )


def transitions(rules):
    # Execute each unary witness on each known constant. Index cheaper ways
    # to reach another constant independently of block order.
    costs = {int(k[0]): 1 + asm.count(r"\0A") for k, _, asm in rules if len(k) == 1}
    edges = {}
    for i, (k, _, _) in enumerate(rules):
        if k.count("r") != 1:
            continue
        for a in costs:
            b = evaluate(k, [a & MASK])
            if b >= 1 << 63:
                b -= 1 << 64
            if a != b and costs.get(b, 0) > 1:
                edges.setdefault((a, b), i)
    return edges


def render(
    arch,
    db,
    seed,
    bound,
    directory,
    files,
    late=False,
    binder=validate,
    alternate=None,
    live_info=None,
):
    rules = list(load(arch, bound, True))

    def call(i, dst, args):
        k, tie, asm = rules[i]
        if len(args) != k.count("r"):
            raise ValueError((k, args))
        return asm_call(arch, dst, args, tie, asm, False)

    base = {tuple(line.split()[1].split(",")) for line in Path(db).read_text().splitlines()}
    seeds = base | {
        tuple(line.split()[1].split(",")) for line in Path(seed).read_text().splitlines()
    }
    lines = {Path(f): Path(f).read_text().splitlines() for f in files}
    blocks = [(p, b) for p, text in lines.items() for b in forests(text) if b]
    edges = transitions(rules)
    wildcard = len(rules)
    data = [str(len(rules) + int(late))]
    if late:
        form = infer(seed)
        data.append(f"-2 0 {wildcard}")
    for i, (k, _, _) in enumerate(rules):
        data.append("%d %d %d" % (*encode(k), i))
    data.append(str(len(edges)))
    data.extend("%d %d %d" % (a, b, i) for (a, b), i in edges.items())
    for _, b in blocks:
        data.append(str(len(b)))
        data.extend("%d %d" % encode(shape(*node[:3])) for node in b.values())
    run = subprocess.run(
        ["build/dag"], input="\n".join(data) + "\n", text=True, capture_output=True, check=True
    )
    print(arch, run.stderr.strip())
    steps = [tuple(map(int, row.split())) for row in run.stdout.splitlines()]
    if late:
        literals = [encode(shape(*node[:3]))[1] for _, b in blocks for node in b.values()]
        pending = {
            k for k, (_, make, _) in zip(literals * 2, steps, strict=True) if make == wildcard
        }
        extra = binder(arch, form, pending)
        mapping = {int(k[0]): wildcard + i for i, (k, _, _) in enumerate(extra)}
        rules.extend(extra)
        steps = [
            (op, mapping[k] if make == wildcard else make, src)
            for k, (op, make, src) in zip(literals * 2, steps, strict=True)
        ]
    if alternate:
        offset = len(rules)
        variants = list(load(arch, alternate, True))
        if [v[0] for v in variants] != [v[0] for v in rules[:wildcard]]:
            raise ValueError("live table keys differ")
        rules.extend(variants)
        later = {p: live_info(text) for p, text in lines.items()}
    execute(
        arch,
        [
            (k, call(i, "%result", ["%a", "%b"][: k.count("r")]))
            for i, (k, _, _) in enumerate(rules)
        ],
    )
    plan = iter(steps)
    for mode in ("neutral", "priced"):
        out = {p: text.copy() for p, text in lines.items()}
        c = Counter()
        for p, b in blocks:
            names = []
            uses = Counter(t for _, x, y, *_ in b.values() for t in (x, y) if t in b)
            c["fanout"] += sum(v > 1 for v in uses.values())
            for dst, (op, x, y, line, _) in b.items():
                rule, make, source = next(plan)
                names.append("%dag." + str(line))
                k = shape(op, x, y)
                c["eligible"] += 1
                if rule < 0:
                    c["miss"] += 1
                    continue
                args = [s for s in (x, y) if s.startswith("%")]
                if alternate and len(args) == 1 and make < 0 and source < 0 and line in later[p]:
                    rule += offset
                body = []
                if make >= 0 or source >= 0:
                    name = names[-1]
                    if make >= 0:
                        body.append(call(make, name, [names[source]] if source >= 0 else []))
                        c["derive" if source >= 0 else "load"] += 1
                        c["extra_insns"] += 1 + rules[make][2].count(r"\0A")
                    else:
                        name = names[source]
                        c["reuse"] += 1
                    args = [s if s.startswith("%") else name for s in (x, y)]
                else:
                    c["base" if k in base else "seed" if k in seeds else "new"] += 1
                body.append(call(rule, dst, args))
                out[p][line] = "\n".join(body)
        for p, text in out.items():
            dest = Path(directory) / mode / p.name
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_text("\n".join(text) + "\n")
        print(arch, mode, dict(c))
    if next(plan, None) is not None:
        raise ValueError("extra steps")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--late", action="store_true", help="allow post-selection binding")
    for arg in ("arch", "db", "seed", "bound", "directory"):
        parser.add_argument(arg)
    parser.add_argument("files", nargs="+")
    render(**vars(parser.parse_args()))
