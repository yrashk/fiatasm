"""Offline joint search on the closed block language emitted by blocks.cpp."""
from functools import cache

import z3

from function_costs import cost
from function_folds import run
from llvm_compact import matches
from llvm_memory import MEM, read_sizes
from llvm_predicates import X, Y, binary_domains, dag, prove

PATHS = ("lib/x64.fi", "tools/fm/x64_memory.fi", "tools/fm/x64_operands.fi")
REG = "rdi rsi rdx rcx rax r8 r9".split()
LOW = dict(zip(REG + ["r10", "r11"], "dil sil dl cl al r8b r9b r10b r11b".split()))
PRED = "eq ne ult ule ugt uge slt sle sgt sge".split()
BEAM = 32
LIMIT = 8


def reg(r, w):
    if w == 8:
        return LOW[r]
    if w == 32:
        return r + "d" if r[1].isdigit() else "e" + r[1:]
    return r


def parse(line):
    args, code = line.split("|")
    widths = {f"a{i}": int(w) for i, w in enumerate(args.split())}
    nodes = {}
    ptr = {a: (a, 0) for a in widths if not widths[a]}
    reads = []
    for i, item in enumerate(code.rstrip(";").split(";"), 1):
        op, width, *src = item.split()
        w, name = int(width), f"v{i}"
        if src[0] not in widths or (op in PRED and i != code.count(";")):
            raise ValueError("operand")
        if op == "gep":
            if src[0] not in ptr:
                raise ValueError("base")
            base, d = ptr[src[0]]
            ptr[name] = base, d + int(src[1])
        if op == "load":
            if src[0] not in ptr or reads or abs(ptr[src[0]][1]) > 1024:
                raise ValueError("memory")
            reads.append((*ptr[src[0]], w))
        if op in PRED and not widths[src[0]] and src[1] != "0":
            raise ValueError("pointer predicate")
        widths[name] = 0 if op == "gep" else 1 if op in PRED else w
        nodes[name] = (op, w, tuple(src))
    used = {name}
    for v in reversed(nodes):
        if v not in used:
            raise ValueError("dead")
        used.update(nodes[v][2])
    if not widths[name]:
        raise ValueError("pointer result")
    return widths, nodes, reads


def wrapper(line, label):
    widths, nodes, _ = parse(line)

    def typ(v):
        return "i" + str(widths[v]) if widths[v] else "ptr"

    def ref(v):
        return "%" + v if v in widths else v

    args = ", ".join(typ(v) + " %" + v for v in widths if v.startswith("a"))
    ir = [f"define i64 @{label}({args}) {{"]
    for v, (op, w, src) in nodes.items():
        a, *b = map(ref, src)
        t = typ(src[0])
        if op == "gep":
            expr = f"getelementptr i8, ptr {a}, i64 {b[0]}"
        elif op == "load":
            expr = f"load i{w}, ptr {a}, align 1"
        elif op in ("zext", "trunc"):
            expr = f"{op} {t} {a} to i{w}"
        elif op in PRED:
            expr = f"icmp {op} {t} {a}, " + (b[0] if t != "ptr" else "null")
        else:
            expr = f"{op} {t} {a}, {b[0]}"
        ir.append(f"%{v} = {expr}")
    result = "%" + v
    if widths[v] < 64:
        ir.append(f"%out = zext {typ(v)} {result} to i64")
        result = "%out"
    return "\n".join(ir + ["ret i64 " + result, "}"])


def discover():
    lib = dag.means.Lib(*PATHS)
    ops, preds = binary_domains(lib)
    decl = {f"init_r{i}": r for i, r in enumerate((X, Y))}
    binary, flags = {}, {}
    for head in sorted({m.head for m in lib.meanings()}):
        stmt = head + " rax, rcx"
        if lib.find(stmt) and head in ("add", "sub", "xor", "and", "or", "imul"):
            for op, (term, _) in ops.items():
                if matches(lib, stmt, z3.substitute(term, (X, z3.BitVec("init_r0", 64)),
                                                    (Y, z3.BitVec("init_r1", 64)))):
                    binary[op] = head, prove(term != dag.apply(term, Y, X))
        if head.startswith("set") and lib.find(head + " al"):
            state = run(lib, "cmp rax, rcx")[0][1]
            paths = run(lib, head + " al", state)
            if len(paths) != 2 or not paths[0][0]:
                continue
            test = z3.parse_smt2_string(f"(assert {paths[0][0]})", decls=decl)[0]
            for p in PRED:
                if prove(test != preds[p], limit=2000000):
                    flags[p] = head
    assert len(binary) == 6 and len(flags) == 10, (binary, flags)
    return lib, ops, preds, binary, flags


@cache
def model():
    return discover()


@cache
def price(stmt):
    lib = model()[0]
    return cost(lib, stmt)


def covers(nodes):
    # Reserve one home for a repeated field or rematerialize per use.
    yield from fold(nodes)
    literals = {}
    for v, (op, w, src) in nodes.items():
        if op in model()[3] and src[1].lstrip("-").isdigit():
            literals.setdefault(src[1], []).append(v)
    for k, users in literals.items():
        if len(users) >= 2:
            copy = {"literal": ("literal", 64, (k,)), **nodes}
            for v in users:
                op, w, src = nodes[v]
                copy[v] = op, w, (src[0], "literal")
            yield from fold(copy)
            break


def fold(nodes):
    # Inline private address and load nodes, or keep separate homes.
    # Both indexed and explicit address plans reach the allocator.
    for v, (op, w, src) in nodes.items():
        if op != "gep":
            continue
        uses = [k for k in nodes if v in nodes[k][2]]
        if len(uses) == 1 and nodes[uses[0]][0] == "load":
            copy = dict(nodes)
            del copy[v]
            copy[uses[0]] = ("load", nodes[uses[0]][1], src)
            yield from fold(copy)
    yield nodes
    for v, (op, w, src) in nodes.items():
        if op != "add":
            continue
        for i, a in enumerate(src):
            if a not in nodes or src[1-i].lstrip("-").isdigit():
                continue
            f, _, child = nodes[a]
            if f == "shl" and 0 < int(child[1]) < 4 and sum(n[2].count(a) for n in nodes.values()) == 1:
                copy = dict(nodes)
                del copy[a]
                copy[v] = "scaled", w, (src[1-i], child[0], str(1 << int(child[1])))
                yield copy
    last = next(reversed(nodes))
    p, w, args = nodes[last]
    if p not in PRED:
        return
    for i, a in enumerate(args):
        if a not in nodes or nodes[a][0] != "load" or sum(n[2].count(a) for n in nodes.values()) != 1:
            continue
        b = args[1-i]
        if b.lstrip("-").isdigit() and (i or not -128 <= int(b) < 128):
            continue
        copy = dict(nodes)
        addr = copy.pop(a)[2]
        copy[last] = ("memory." + p, w, (b, addr[0], addr[1] if len(addr) > 1 else "0", str(i)))
        yield copy


def clean(d, a, w):
    if w == 8:
        return [f"movzx {d}, {LOW[a]}"]
    if d == a and w == 64:
        return []
    return [f"mov {reg(d,w)}, {reg(a,w)}"]


def options(node, homes, widths, d):
    op, w, src = node
    lib, _, _, binary, flags = model()
    a = homes.get(src[0])
    if op == "literal":
        yield [f"mov {d}, {src[0]}"]
    elif op == "scaled":
        yield [f"lea {d}, [{a} + {homes[src[1]]} * {src[2]} + 0]"]
    elif op == "gep":
        yield [f"lea {d}, [{a} + {src[1]}]"]
    elif op == "load":
        off = src[1] if len(src) == 2 else "0"
        head = "movzx1" if w == 8 else "mov"
        yield [f"{head} {reg(d,32) if w == 32 else d}, [{a} + {off}]"]
    elif op in ("zext", "trunc"):
        yield clean(d, a, min(widths[src[0]], w))
    elif op.startswith("memory."):
        p = op.split(".")[1]
        addr = f"[{homes[src[1]]} + {src[2]}]"
        if a is None:
            stmt = f"cmp{w//8} {addr}, {src[0]}"
        else:
            stmt = f"cmp_read{w} {reg(a,w)}, {addr}"
            if src[3] == "0":
                p = dict(zip(PRED, "eq ne ugt uge ult ule sgt sge slt sle".split()))[p]
        yield [stmt, flags[p] + " al", "movzx rax, al"]
    elif op in PRED:
        b = homes.get(src[1])
        if not b and w == 64 and -(1 << 31) <= int(src[1]) < 1 << 31:
            yield [f"cmp {a}, {src[1]}", flags[op] + " al", "movzx rax, al"]
        code = [] if b else [f"mov r11, {src[1]}"]
        head = "cmp_low8" if w == 8 else "cmp"
        yield code + [f"{head} {reg(a,w)}, {reg(b or 'r11',w)}", flags[op]+" al", "movzx rax, al"]
    elif op in ("shl", "lshr"):
        prep = clean(d, a, w if op == "lshr" else 64)
        yield prep + [f"{'shl' if op == 'shl' else 'shr'} {d}, {src[1]}"]
    else:
        head, commutes = binary[op]
        b = homes.get(src[1])
        if op == "add" and b:
            yield [f"lea {d}, [{a} + {b} * 1 + 0]"]
        if not b and -(1 << 31) <= int(src[1]) < 1 << 31:
            if op == "add":
                yield [f"lea {d}, [{a} + {src[1]}]"]
            if op == "mul":
                yield [f"imul {d}, {a}, {src[1]}"]
            else:
                yield clean(d, a, 64) + [f"{head} {d}, {src[1]}"]
        # Rematerialize literals in a reserved scratch, or make them the
        # accumulator when the source meaning allows operand exchange.
        if not b and commutes and d != a:
            yield [f"mov {d}, {src[1]}", f"{head} {d}, {a}"]
        for l, r in [(a, b)] + ([(b, a)] if b and commutes else []):
            if r == d and l != d:
                continue
            prep = [] if r else [f"mov r11, {src[1]}"]
            yield prep + clean(d, l, 64) + [f"{head} {d}, {r or 'r11'}"]
            if w == 32 and lib.find(f"{head} eax, ecx"):
                yield prep + clean(d, l, 64) + [f"{head} {reg(d,32)}, {reg(r or 'r11',32)}"]


def search(line, greedy=False):
    widths, nodes, _ = parse(line)
    initial = {a: REG[int(a[1:])] for a in widths if a.startswith("a")}
    final = next(reversed(nodes))
    plans = {}
    expansions = pruned = 0
    beam = 1 if greedy else BEAM
    for graph in ([nodes] if greedy else covers(nodes)):
        # State records the current physical representation of each live
        # wire and earliest issue time. Every ready node is schedulable.
        states = [(0, 0, (), initial, {}, tuple(graph))]
        for step in graph:
            new = {}
            for critical, work, code, homes, ready, todo in states:
                for v in (todo[:1] if greedy else todo):
                    src = graph[v][2]
                    if any(not a.lstrip("-").isdigit() and a not in homes for a in src):
                        continue
                    rest = tuple(i for i in todo if i != v)
                    live = {a for i in rest for a in graph[i][2]}
                    keep = {a: r for a, r in homes.items() if a in live}
                    free = [d for d in REG if d not in keep.values()]
                    # One representative of otherwise interchangeable
                    # unused temporaries, plus RAX and dying operands.
                    dests = [d for d in free if d == "rax" or d in homes.values()]
                    other = [d for d in free if d not in dests]
                    for d in dests + other[:1]:
                        if v == final and graph[v][0].split(".")[-1] in PRED and d != "rax":
                            continue
                        for seq in options(graph[v], homes, widths, d):
                            if v == final and widths[v] != 1:
                                seq += clean("rax", d, widths[v])
                            expansions += 1
                            prices = [price(s) for s in seq]
                            end = max(ready.get(a, 0) for a in src) + sum(t for t, _ in prices)
                            delay = max(critical, end)
                            total = work + sum(u for _, u in prices)
                            text = code + tuple(seq)
                            score = (delay + total, total, len(text), text)
                            if not rest:
                                plans[text] = score
                                continue
                            alloc = dict(keep, **{v: d})
                            times = {a: ready[a] for a in keep if a in ready}
                            times[v] = end
                            key = rest, tuple(sorted(alloc.items())), tuple(sorted(times.items()))
                            if key not in new or score < new[key][0]:
                                new[key] = score, (delay, total, text, alloc, times, rest)
            pruned += max(0, len(new)-beam)
            states = [s for _, s in sorted(new.values(), key=lambda item: item[0])[:beam]]
    return sorted(plans.values()), expansions, pruned


def low(value, w):
    return value if w == 64 else z3.ZeroExt(64-w, z3.Extract(w-1, 0, value))


def goal(line):
    widths, nodes, reads = parse(line)
    lib, ops, preds, _, _ = model()
    values = {a: z3.BitVec("init_r" + str(lib.regs[REG[int(a[1:])]][1]), 64)
              for a in widths if a.startswith("a")}
    for v, (op, w, args) in nodes.items():
        a = values[args[0]]
        if op == "load":
            data = [MEM[a+i] for i in reversed(range(w//8))]
            value = z3.ZeroExt(64-w, z3.Concat(*data) if w > 8 else data[0])
        elif op in ("zext", "trunc"):
            value = low(a, min(w, widths[args[0]]))
        else:
            b = values[args[1]] if args[1] in values else dag.val(int(args[1]))
            if op in PRED:
                def extend(x):
                    return z3.SignExt(64-w, z3.Extract(w-1, 0, x))
                value = z3.If(dag.apply(preds[op], extend(a), extend(b)), dag.val(1), dag.val(0))
            elif op in ("shl", "lshr"):
                value = low(a << b if op == "shl" else z3.LShR(low(a, w), b), w)
            else:
                value = low(dag.apply(ops["add" if op == "gep" else op][0], a, b), w)
        values[v] = value
    return values[v], [(values[base]+off, w//8) for base, off, w in reads]


def verify(line, code):
    lib = model()[0]
    want, reads = goal(line)
    paths = [(None, dag.means.Smt(lib))]
    decls = {"init_mem": MEM, **{f"init_r{i}": z3.BitVec(f"init_r{i}", 64) for i in range(16)}}
    bad = []

    def expr(text):
        return z3.parse_smt2_string(f"(assert (= {text} init_r0))", decls=decls)[0].arg(0)

    for stmt in code:
        body = lib.bind(*lib.find(stmt))
        sizes = list(read_sizes(body))
        if sizes:
            # Only direct register-plus-disp reads are in this grammar.
            if len(paths) != 1 or not reads or sizes != [reads[0][1]]:
                return False
            load = next(item[-1] for item in body if list(read_sizes(item)))
            if load[:2] != ("call", "load"):
                return False
            st = paths[0][1]
            actual = st.eval(load[2][1], 0, {})
            bad.append(expr(st.term(actual)) != reads.pop()[0])
        following = []
        for guard, state in paths:
            for g, st, pc, trap in state.run(body, 0, 4):
                if trap or pc != 4 or st.mem != "init_mem" or st.undef_when or (guard and g):
                    return False
                following.append((guard or g, st))
        paths = following
    if reads or not paths:
        return False
    guards = []
    for guard, state in paths:
        cond = z3.parse_smt2_string(f"(assert {guard or 'true'})", decls=decls)[0]
        guards.append(cond)
        bad.append(z3.And(cond, expr(state.term(state.get("reg", 0))) != want))
        for i in (3, 4, 5, 12, 13, 14, 15):
            if state.get("reg", i) != f"init_r{i}":
                return False
    bad.append(z3.Not(z3.Or(guards)))
    return prove(z3.Or(bad), "QF_ABV", 3000000)


def solve(line, greedy=False):
    plans, effort, pruned = search(line, greedy)
    for attempt, (score, work, _, code) in enumerate(plans[:LIMIT], 1):
        if verify(line, code):
            return code, (score, work, effort, pruned, attempt)
    raise ValueError("no proof")
