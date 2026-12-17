"""Generate checked operand and encoding families for a supplied leaf ABI."""

import argparse
import itertools
import re
import sys
from pathlib import Path

import z3

from function_costs import cost
from function_folds import encode, run
from llvm_covers import dag, defined
from llvm_strength import prove


def effect(lib, stmt, dst, src, size, left):
    paths = run(lib, stmt, size=size)
    if len(paths) != 1:
        raise ValueError(stmt)
    guard, st, pc, trap = paths[0]
    if (guard or trap or pc != size or st.mem != "init_mem" or st.undef_when
            or st.scalars or any(k != ("reg", dst) and (k[0] != "reg" or k[1] not in (left, src) or v != f"init_r{k[1]}")
                                 for k, v in st.regs.items())):
        raise ValueError(stmt)
    return dag.term(st.term(st.get("reg", dst)), (left, src) if left != src else (left,))


REACH = 16


def templates(rule, zeros):
    """Render the model's literal tokens. Assign register roles in capture order."""
    caps = [p[2] for p in rule.pat if p[0] == "cap"]
    n = caps.count("reg")
    if not 1 <= n <= 3 or caps.count(None) > 1 or set(caps) - {"reg", None}:
        return
    if n == 3 and None in caps:
        return
    for value in (["{k}", "0"] if None in caps else [None]):
        roles = iter(["{d}", "{a}", "{s}"] if n == 3 else ["{d}", "{s}"])
        tokens = []
        for item in rule.pat:
            if item[0] == "cap":
                tokens.append(next(roles) if item[2] else value)
            elif item[0] == "lit" and item[1][0] in ("w", "o"):
                tokens.append(item[1][1])
            else:
                return
        text = " ".join(tokens).replace(" ,", ",").replace("[ ", "[").replace(" ]", "]")
        yield text
        if n == 2 and value == "{k}" and "[" not in text:
            for zero in zeros:
                yield text.replace("{s}", zero)


def domain(rule, size, op=None):
    """Recognize a signed parameter passed unchanged to a final field.

    Accept only simple two-line wrappers with an unconditional helper call.
    """
    lines = [" ".join(s.split()) for s in Path(rule.file).read_text().splitlines()]
    start = int(rule.where.rsplit(":", 1)[1])
    caps = [p[1] for p in rule.pat if p[0] == "cap"]
    k = caps[-1]
    check, call, end = lines[start:start+3]
    if end != "end":
        raise ValueError(call)
    # Only accept an empty untyped class check.
    check_name, arg = check.split()
    if arg != k or not any(s.startswith("rule " + check_name + " ") and len(s.split()) == 3
                           and ":" not in s and lines[i+1] == "end" for i, s in enumerate(lines)):
        raise ValueError(check)
    name, args = call.split(" ", 1)
    args = args.split(", ")
    i, = [j for j, s in enumerate(lines) if s.startswith("rule " + name + " ")]
    params = lines[i].split(" ", 2)[2].split(", ")
    if (len(params) != len(args) or args[-1] != k or
            any(v not in caps[:-1] and not re.fullmatch(r"0x[0-9A-Fa-f]+|[0-9]+", v)
                for v in args[:-1])):
        raise ValueError(call)
    imm = params[-1]
    body = lines[i+1:lines.index("end", i+1)]
    guards = body[0].removeprefix("assert ").split(" & ")
    width, = [int(m[1]) for g in guards if (m := re.fullmatch(r"fits\((\d+), " + imm + r"\)", g))]
    if not 2 <= width <= min(32, size * 8):
        raise ValueError(call)
    # Other arguments are constant for each register tuple. Exclude
    # control flow and any other use of the immediate.
    raw = body[-1] == f"emit {width//8}, {imm}" and width % 8 == 0
    prefix = body[1:-1] if raw else body[1:-2]
    if (not body[0].startswith("assert ") or body[0].count(imm) != 1 or
            any(imm in s or not s.startswith(("emit ", "pack.start ", "pack.set ", "pack.emit"))
                for s in prefix)):
        raise ValueError(call)
    if not raw:
        field = prefix[0].removeprefix("pack.start ")
        bit = body[-2].split(",")[0].removeprefix("pack.set ")
        j, = [j for j, s in enumerate(lines) if s.startswith("bitfield " + field + " ")]
        bits = lines[j+1:lines.index("bitfield.end", j+1)]
        mask = f"0x{(1 << width) - 1:X}"
        if (bits[-1] != f"bits {bit} :: {width}" or
                sum(int(s.split()[-1]) for s in bits) != size*8 or
                body[-2:] != [f"pack.set {bit}, {imm} & {mask}", "pack.emit"]):
            raise ValueError(call)
    # The unbound meaning must be the same expression for every k.
    rhs = ("v", k)
    want = rule.meaning.body
    for value in (rhs, ("call", "sext", [("k", width), rhs])):
        expr = value if op is None else ("bin", op, ("v", caps[-2]), value)
        if want == [("set", caps[0], expr)]:
            return width
    raise ValueError(rule.where)


def samples(width):
    sign = 1 << (width - 1)
    return sorted({-sign, -sign+1, -1, 0, 1, sign-1, *(1 << i for i in range(width-1))})


def reg(n):
    return ("reg", n, 0, 64, "zext")


def memory(dst, src, load):
    addr = ("bin", "+", ("reg", *reg(src if load else dst)), ("k", 0))
    if load:
        return [("wreg", *reg(dst), ("call", "load", [("k", 8), addr]))]
    return [("store", ("k", 8), addr, ("reg", *reg(src)))]


def placements(tied, swap, immediate, price, move):
    """Enumerate legal homes for each input liveness mask.

    A fresh register can hold a pre-copy. A live input may never be
    overwritten, and a pre-copy cannot destroy the other source.
    """
    plans = []
    for live in range(4):
        candidates = []
        for flip in range(1 + int(swap and not immediate)):
            for dst in range(3):  # first input, second input, fresh
                if live & (1 << dst) or (immediate and dst == 1):
                    continue
                copy = tied and dst != flip
                if copy and dst != 2:
                    continue
                cost_pair = tuple(v + copy*m for v, m in zip(price, move))
                candidates.append((cost_pair, dst == 2, flip, dst, copy))
        _, _, flip, dst, copy = min(candidates)
        plans.append(str(dst | (flip << 2) | (copy << 3)))
    return "{" + ", ".join(plans) + "}"


def fields(rows):
    """Infer disjoint shifted fields, allowing a next-PC displacement.

    Each row contains (destination, left, right, parameter) and the
    little-endian word. Accept only a full product of the supplied axes.
    """
    axes = [sorted(set(column)) for column in zip(*(key for key, _ in rows))]
    if set(itertools.product(*axes)) != {key for key, _ in rows}:
        raise ValueError("incomplete operand grid")
    words = dict(rows)
    origin = tuple(axis[0] for axis in axes)
    fixed = words[origin]
    occupied = 0
    parts = []
    for j, axis in enumerate(axes):
        samples = [words[origin[:j] + (v,) + origin[j+1:]] for v in axis]
        mask = 0
        for w in samples:
            mask |= w ^ fixed
        if not mask:
            continue
        if mask & occupied:
            raise ValueError("overlapping operand fields")
        occupied |= mask
        # An operand may occupy discontiguous slices. Group bits that
        # agree on a shift, using a single bias across the whole field.
        for bias in (0, -1):
            pending = mask
            slices = []
            while pending:
                matches = []
                for shift in range(64):
                    same = pending
                    for v, w in zip(axis, samples):
                        same &= ~(((v + bias) << shift) ^ w)
                    matches.append(same)
                shift = max(range(64), key=lambda i: matches[i].bit_count())
                if not matches[shift]:
                    break
                slices.append((j, bias, shift, matches[shift]))
                pending &= ~matches[shift]
            if not pending:
                parts.extend(slices)
                break
        else:
            raise ValueError("unsupported operand field")
    fixed &= ~occupied
    for key, want in rows:
        got = fixed
        for j, bias, shift, mask in parts:
            got |= ((key[j] + bias) << shift) & mask
        if got != want:
            raise ValueError("nonseparable encoding")
    return fixed, parts


def reductions(x, bits):
    """Small target-independent grammar for peeling a signed low field."""
    digit = z3.SignExt(64-bits, z3.Extract(bits-1, 0, x))
    for op, rest in (("^", x ^ digit), ("-", x - digit), ("+", x + digit)):
        yield op, digit, rest >> bits


def recipe(lib, arch, pool, direct, targets, regs, numbers, size, width, seed):
    """Find a one-register expansion and prove the inverse for all i64s."""
    x, y = dag.X, dag.Y
    choices = []
    for pattern, _, rank, body in pool:
        if ("{k}" not in pattern or "[" in pattern or len(body) != 1 or
                body[0][0] != "wreg" or body[0][-1][0] != "bin"):
            continue
        # Enumerate fixed in-place operations. The meaning on one
        # identifies a possible bit position. Check the entire function.
        for k in range(1, width+1):
            line = pattern.format(d=regs[0], s=regs[0], k=k)
            try:
                unary = effect(lib, line, numbers[0], numbers[1], size, numbers[0])
            except (ValueError, KeyError):
                continue
            one = z3.simplify(z3.substitute(unary, (x, z3.BitVecVal(1, 64))))
            if not z3.is_bv_value(one):
                continue
            bits = one.as_long().bit_length()-1
            if not 1 <= bits <= width or one.as_long() != 1 << bits:
                continue
            if not prove(unary != x << bits):
                continue
            for index, name in enumerate(sorted(direct)):
                price = direct[name][0][0]
                combine = targets[name][1]
                if not prove(z3.substitute(combine, (y, z3.BitVecVal(0, 64))) != x):
                    continue
                for op, digit, rest in reductions(x, bits):
                    expanded = z3.substitute(unary, (x, rest))
                    if not prove(z3.substitute(combine, (x, expanded), (y, digit)) != x):
                        continue
                    count = (64-width+bits-1)//bits
                    score = tuple(a+count*(b+c) for a,b,c in zip(seed, rank[0], price))
                    choices.append((score, count, -bits, pattern, k, index, op))
    for score, count, neg, pattern, k, index, op in sorted(choices):
        bits = -neg
        # A valid inverse alone need not terminate within the buffer.
        rest = x
        for _ in range(count):
            rest = next(q for symbol, _, q in reductions(rest, bits) if symbol == op)
        if not prove(rest != z3.SignExt(64-width, z3.Extract(width-1, 0, rest))):
            continue
        lines = [pattern.format(d=r, s=r, k=k) for r in regs]
        raw = encode(arch, lines)
        if any(len(raw.get(line, b"")) != size for line in lines):
            continue
        words = []
        for n, line in zip(numbers, lines):
            other = next(i for i in numbers if i != n)
            if not prove(effect(lib, line, n, other, size, n) != x << bits):
                raise ValueError(line)
            words.append(int.from_bytes(raw[line], "little"))
        print(arch, "recipe", pattern, k, sorted(direct)[index], op, score, file=sys.stderr)
        return score, count, bits, index, op, words, pattern
    raise ValueError("no proved literal expansion")


def split_literal(lib, arch, pool, rules, regs, numbers, size, budget):
    """Recognize two raw slots ending in complementary half fields."""
    for pattern, _, rank, _ in sorted(pool, key=lambda row: row[2]):
        if rank[0] > budget or "{k}" not in pattern or "{s}" in pattern:
            continue
        rule = rules[pattern]
        caps = [p[1] for p in rule.pat if p[0] == "cap"]
        if len(caps) != 2:
            continue
        d, k = caps
        if rule.meaning.body != [("set", d, ("v", k))]:
            continue
        lines = Path(rule.file).read_text().splitlines()
        start = int(rule.where.rsplit(":", 1)[1])
        body = [line.strip() for line in lines[start:lines.index("end", start)]]
        if (len(body) < 4 or body[0].split()[1:] != [k] or
                not any(s.startswith("rule " + body[0].split()[0] + " ") and
                        len(s.split()) == 3 and ":" not in s and lines[i+1] == "end"
                        for i, s in enumerate(lines))):
            continue
        fields = [s for s in body[1:] if re.search(r"\b" + k + r"\b", s)]
        if fields != [f"emit 4, {k} & 0xFFFFFFFF", f"emit 4, ({k} >> 32) & 0xFFFFFFFF"]:
            continue
        if any(not s.startswith("emit ") for s in body[1:]):
            continue
        values = [0, -1, -(1 << 63), (1 << 63)-1] + [1 << i for i in range(63)]
        cases = {(d, v): pattern.format(d=d, k=v) for d in regs for v in values}
        raw = encode(arch, cases.values())
        base = []
        for d, n in zip(regs, numbers):
            prefix = raw[cases[d, 0]]
            if len(prefix) != 2*size:
                raise ValueError(pattern)
            base.append([int.from_bytes(prefix[i:i+size], "little") for i in (0, size)])
            for v in values:
                line = cases[d, v]
                if lib.bind(*lib.find(line)) != [("wreg", *reg(n), ("k", v % (1 << 64)))]:
                    raise ValueError(line)
                expect = bytearray(prefix)
                for j in (0, 1):
                    end = (j+1)*size
                    expect[end-4:end] = ((v >> (32*j)) & 0xffffffff).to_bytes(4, "little")
                if raw[line] != expect:
                    raise ValueError(line)
        print(arch, "split", pattern, rank[0], len(cases), "checks", file=sys.stderr)
        return base


def upper_field(rule, bits, size):
    """Recognize an aligned, sign-extending literal and its packed field."""
    caps = [p[1] for p in rule.pat if p[0] == "cap"]
    if len(caps) != 2:
        return
    d, k = caps
    width = size * 8
    mask = (1 << width) - (1 << bits)
    expr = ("call", "sext", [("k", width), ("bin", "&", ("v", k), ("k", mask))])
    if rule.meaning.body != [("set", d, expr)]:
        return
    lines = [" ".join(s.split()) for s in Path(rule.file).read_text().splitlines()]
    i = int(rule.where.rsplit(":", 1)[1])
    check, guard, call, end = lines[i:i+4]
    helper, arg = check.split()
    if (end != "end" or arg != k or not any(
            s.startswith("rule " + helper + " ") and ":" not in s and
            len(s.split()) == 3 and lines[j+1] == "end" for j, s in enumerate(lines))):
        return
    if guard.split(', "')[0] != (f"assert (({k} & {(1<<bits)-1}) == 0) & "
                                f"(fits({width}, {k}) | (({k} >> {width}) == 0))"):
        return
    name, operands = call.split(" ", 1)
    opcode, dst, value = operands.split(", ")
    if (dst, value) != (d, k) or not re.fullmatch(r"0x[0-9a-fA-F]+|[0-9]+", opcode):
        return
    j, = [j for j, s in enumerate(lines) if s.startswith("rule " + name + " ")]
    op, rd, imm = lines[j].split(" ", 2)[2].split(", ")
    field = lines[j+1].removeprefix("pack.start ")
    p, = [p for p, s in enumerate(lines) if s == f"bitfield {field} :: t.u{width}"]
    parts = [s.split() for s in lines[p+1:lines.index("bitfield.end", p)]]
    if len(parts) != 3 or sum(int(s[-1]) for s in parts[:2]) != bits:
        return
    a, b, c = [s[1] for s in parts]
    if (int(parts[2][-1]) == width-bits and lines[j+1:j+7] == [
            f"pack.start {field}", f"pack.set {a}, {op}", f"pack.set {b}, {rd}",
            f"pack.set {c}, ({imm} >> {bits}) & 0x{mask>>bits:X}", "pack.emit", "end"]):
        return mask


def adaptive(lib, arch, rules, direct, targets, regs, numbers, size, width,
             seed, pattern, bits, index, op):
    """Extend a proved digit recipe with a larger seed and longer shifts."""
    if not bits < size*8 < 64 or bits != width:
        return False
    x, y = dag.X, dag.Y
    combine = targets[sorted(direct)[index]][1]
    digit = z3.SignExt(64-bits, z3.Extract(bits-1, 0, x))
    residual = {"^": x ^ digit, "-": x - digit, "+": x + digit}[op]
    if not prove(z3.substitute(combine, (x, residual), (y, digit)) != x):
        return False
    # A longer arithmetic shift preserves any signed fit established
    # by the minimum shift. Prove progress for every buffer position.
    top = size*8
    count = (64-top+bits-1)//bits
    def fits(v, n):
        return v == z3.SignExt(64-n, z3.Extract(n-1, 0, v))
    # Outside the seed domain countr_zero must yield a legal shift.
    bad = z3.Or(residual == 0, residual & ((1 << bits)-1) != 0)
    if not prove(z3.And(z3.Not(fits(x, top)), bad)):
        return False
    for i in range(count):
        n = 64-i*bits
        if not prove(z3.And(fits(x, n), z3.Not(fits(residual >> bits, n-bits)))):
            return False
    candidates = []
    for text, rule in rules.items():
        if "{k}" not in text or "{s}" in text:
            continue
        mask = upper_field(rule, bits, size)
        if mask:
            price = cost(lib, text.format(d=regs[0], k=0))
            if price <= seed:
                candidates.append((price, text, mask))
    if not candidates:
        return False
    _, text, mask = min(candidates)
    # For a signed top-bit-width x the residual is exactly the aligned
    # value supplied by the source meaning, including a negative digit.
    high = z3.SignExt(64-top, z3.Extract(top-1, 0, residual & mask))
    if not prove(z3.And(fits(x, top), high != residual)):
        return False
    probes = [0, mask] + [1 << i for i in range(bits, top)]
    seeds = {(r, k): text.format(d=r, k=k) for r in regs for k in probes}
    shifts = {(r, k): pattern.format(d=r, s=r, k=k) for r in regs for k in range(bits, 64)}
    raw = encode(arch, [*seeds.values(), *shifts.values()])
    if any(len(raw.get(line, b"")) != size for line in [*seeds.values(), *shifts.values()]):
        return False
    def word(line):
        return int.from_bytes(raw[line], "little")
    bases, rows = [], []
    for r, n in zip(regs, numbers):
        base = word(seeds[r, 0])
        bases.append(base)
        for k in probes:
            line = seeds[r, k]
            value = (k - (1 << top) if k >> (top-1) else k) % (1 << 64)
            if (base & mask or word(line) != base | k or
                    lib.bind(*lib.find(line)) != [("wreg", *reg(n), ("k", value))]):
                raise ValueError(line)
        other = next(j for j in numbers if j != n)
        for k in range(bits, 64):
            line = shifts[r, k]
            if not prove(effect(lib, line, n, other, size, n) != x << k):
                raise ValueError(line)
            rows.append(((n, 0, 0, k), word(line)))
    fixed, parts = fields(rows)
    print(arch, text, len(seeds), "seed probes,", len(shifts), "shifts", file=sys.stderr)
    print(f"""  constexpr uint64_t base[] = {{{', '.join(hex(b) for b in bases)}}};
  uint64_t digits[{count}];
  unsigned shifts[{count}], n = 0;
  while (int64_t(x) < low || int64_t(x) > high) {{
    uint64_t digit = int64_t(x << {64-bits}) >> {64-bits};
    uint64_t rest = x {op} digit;
    if (int64_t(x << {64-top}) >> {64-top} == int64_t(x)) {{
      out.push_back(word(base[d] | (rest & {mask:#x}ULL)));
      if (digit) out.push_back(direct[{index}].code(d, d, 0, digit));
      break;
    }}
    unsigned shift = std::countr_zero(rest);
    digits[n] = digit;
    shifts[n++] = shift;
    x = int64_t(rest) >> shift;
  }}
  if (int64_t(x) >= low && int64_t(x) <= high)
    out.push_back(literal(d, 0, 0, x));
  while (n) {{
    uint64_t k = shifts[--n], w = {fixed:#x}ULL;""")
    for axis, bias, shift, field in parts:
        value = ("phys[d]", "0", "0", "k")[axis]
        if bias:
            value = f"({value} - 1)"
        print(f"    w |= ({value} << {shift}) & {field:#x}ULL;")
    print(f"""    out.push_back(word(w));
    if (digits[n]) out.push_back(direct[{index}].code(d, d, 0, digits[n]));
  }}""")
    return True


def materializer(lib, arch, pool, rules, direct, targets, regs, numbers, size, width, seed):
    score, count, bits, index, op, words, pattern = recipe(
        lib, arch, pool, direct, targets, regs, numbers, size, width, seed)
    split = split_literal(lib, arch, pool, rules, regs, numbers, size, score)
    print("static void wide(std::vector<Word>& out, unsigned d, uint64_t x) {")
    if split:
        for j in (0, 1):
            values = ", ".join(hex(row[j]) + "ULL" for row in split)
            print(f"  constexpr uint64_t base{j}[] = {{{values}}};")
            print(f"  out.push_back(word(base{j}[d] | ((x >> {32*j}) << {size*8-32})));")
    elif not adaptive(lib, arch, rules, direct, targets, regs, numbers, size, width,
                      seed, pattern, bits, index, op):
        values = ", ".join(hex(w) + "ULL" for w in words)
        print(f"""  constexpr uint64_t step[] = {{{values}}};
  uint64_t digits[{count}];
  unsigned n = 0;
  do {{
    uint64_t digit = int64_t(x << {64-bits}) >> {64-bits};
    digits[n++] = digit;
    x = int64_t(x {op} digit) >> {bits};
  }} while (int64_t(x) < low || int64_t(x) > high);
  out.push_back(literal(d, 0, 0, x));
  while (n) {{
    out.push_back(word(step[d]));
    if (auto digit = digits[--n])
      out.push_back(direct[{index}].code(d, d, 0, digit));
  }}""")
    print("}")


def generate(arch, regs, ret, arg):
    lib = dag.means.Lib(f"lib/{arch}.fi")
    source = dag.means.Lib("lib/llvm.fi")
    targets = {"copy": (z3.BoolVal(True), dag.Y)}
    predicates = {}
    for rule in source.rules:
        if (rule.meaning and rule.head.startswith("llvm.") and
                [p[2] for p in rule.pat if p[0] == "cap"] == ["reg"] * 3):
            name = rule.head[5:]
            if name.isalpha():
                targets[name] = defined(source, name)
            elif name.startswith("icmp."):
                valid, val = defined(source, name)
                if prove(z3.Not(valid)):
                    predicates[name[5:]] = val != 0
    numbers = [lib.regs[r][1] for r in regs]
    assert len(set(numbers)) == len(regs) and 3 <= len(regs) <= 16
    pairs = list(itertools.product(regs, repeat=2))
    end = encode(arch, [ret])[ret]
    size = len(end)
    selected = {}
    independent = set()

    def offer(name, rank, pattern, swap=False):
        if name not in selected or rank < selected[name][0]:
            selected[name] = rank, pattern, swap

    def bound(stmt):
        return lib.bind(*lib.find(stmt))

    indices = re.findall(r"^state reg\[\d+\] zero (\d+)$",
                         Path(f"lib/{arch}.fi").read_text(), re.M)
    zeros = [r for r, (cls, i) in lib.regs.items() if cls == "reg" and str(i) in indices]
    if set(zeros).intersection(regs):
        raise ValueError("zero register in writable ABI")
    rules = {}

    def candidates():
        for rule in lib.rules:
            if not rule.meaning:
                continue
            for pattern in templates(rule, zeros):
                if "[" in pattern and "{k}" in pattern:
                    continue
                rules[pattern] = rule
                stmt = pattern.format(d=regs[0], s=regs[1], a=regs[2], k=size*2)
                match = lib.find(stmt)
                if not match or match[0] != rule.meaning:
                    continue
                try:
                    rank = cost(lib, stmt), pattern
                except ValueError:
                    continue
                yield pattern, stmt, rank, lib.bind(*match)

    pool = list(candidates())
    for pattern, stmt, rank, body in pool:
        if len(body) != 1:
            continue
        op = body[0]
        if "[" in pattern:
            for key in ("load", "store"):
                if body == memory(*numbers[:2], key == "load"):
                    offer(key, rank, pattern)
        elif "{k}" in pattern:
            if "{s}" not in pattern:
                if body == [("wreg", *reg(numbers[0]), ("k", size*2))]:
                    offer("literal", rank, pattern)
            elif (op[0] == "if" and op[2:] == ([("wpc", ("k", size*2))], [])):
                paths = run(lib, stmt, size=size)
                if len(paths) != 2 or [p[2] for p in paths] != [size*2, size]:
                    continue
                decls = dict(zip((f"init_r{i}" for i in numbers), (dag.X, dag.Y)))
                cond = z3.parse_smt2_string(f"(assert {paths[0][0]})", decls=decls)[0]
                for pred, want in predicates.items():
                    for flip in (False, True):
                        term = z3.substitute(cond, (dag.X, dag.Y), (dag.Y, dag.X)) if flip else cond
                        if prove(term != want):
                            offer("icmp." + pred, (rank, flip), pattern, flip)
        elif op[:6] == ("wreg", *reg(numbers[0])):
            # Attempt to explain the result using an independent left
            # input. A read of the old destination is then an undeclared
            # dependency. Retry with the left input tied to that register.
            for left in (numbers[2], numbers[0]):
                try:
                    term = effect(lib, stmt, *numbers[:2], size, left)
                except (ValueError, KeyError):
                    continue
                for name, (valid, want) in targets.items():
                    if prove(z3.And(valid, term != want)):
                        swap = z3.substitute(want, (dag.X, dag.Y), (dag.Y, dag.X))
                        offer(name, rank, pattern, prove(z3.And(valid, swap != want)))
                        if left != numbers[0] and name != "copy":
                            independent.add(pattern)
                break

    def emit(lines, keys, width=None):
        nonlocal checked
        raw = encode(arch, lines)
        rows = []
        for key, line in zip(keys, lines, strict=True):
            if line not in raw or len(raw[line]) != size:
                raise ValueError(line)
            rows.append((key, int.from_bytes(raw[line], "little")))
        fixed, parts = fields(rows)
        if width:
            # The derived field must copy exactly the signed low bits.
            mask = ((1 << width) - 1) << (8*size - width)
            if [p for p in parts if p[0] == 3] != [(3, 0, 8*size-width, mask)]:
                raise ValueError("parameter differs from declared final field")
        checked += len(rows)
        print("    [](unsigned d, unsigned a, unsigned b, uint64_t k) -> Word {")
        print(f"      uint64_t w = {fixed:#x}ULL;")
        for j, bias, shift, mask in parts:
            value = ("phys[d]", "phys[a]", "phys[b]", "k")[j]
            if bias:
                value = f"({value} - 1)"
            print(f"      w |= ({value} << {shift}) & {mask:#x}ULL;")
        print("      return word(w);")
        print("    }", end="")

    checked = 0
    print("// Generated by tools/llvm_leaf.py from", arch)
    print(f"constexpr unsigned homes = {len(regs)}, argBase = {arg};")
    print(f"using Word = std::array<uint8_t, {size}>;")
    print("constexpr Word finish = {" + ",".join(map(str, end)) + "};")
    literal_rule = rules[selected["literal"][1]]
    expr = literal_rule.meaning.body[0][-1]
    op = None
    if expr[0] == "bin":
        # The second register was specialized to the declared zero.
        # Prove this specialization is the identity for arbitrary k.
        op = expr[1]
        d, src = numbers[:2]
        lifted = [("wreg", *reg(d), ("bin", op, ("k", 0), ("reg", *reg(src))))]
        (path,) = dag.means.Smt(lib).run(lifted, 0, size)
        guard, st, pc, trap = path
        if (guard or trap or st.undef_when or pc != size or
                not prove(dag.term(st.term(st.get("reg", d)), (src,)) != dag.X)):
            raise ValueError("invalid zero specialization")
    width = domain(literal_rule, size, op)
    limit = 1 << (width-1)
    print(f"constexpr int64_t low = {-limit}, high = {limit-1};")
    print(f"constexpr int reach = {REACH};")
    print("constexpr uint64_t phys[] = {" + ",".join(map(str, numbers)) + "};")
    print("using Encode = Word (*)(unsigned, unsigned, unsigned, uint64_t);")
    print("constexpr Word word(uint64_t w) { Word bytes{}; for (auto &b : bytes) { b = w; w >>= 8; } return bytes; }")
    print("constexpr Encode literal =")
    lines, keys = [], []
    for k in samples(width):
        for d in regs:
            line = selected["literal"][1].format(d=d, k=k)
            if bound(line) != [("wreg", *reg(lib.regs[d][1]), ("k", k % (1 << 64)))]:
                raise ValueError(line)
            lines.append(line)
            keys.append((lib.regs[d][1], 0, 0, k))
    emit(lines, keys, width)
    print(";")
    print("constexpr struct Form { const char *name; bool swap; uint8_t plan[4]; Encode code; } forms[] = {")
    if not {"copy", "load", "store"} <= selected.keys():
        raise ValueError("incomplete memory or transfer support")
    move = selected["copy"][0][0]
    for name, (_, pattern, swap) in sorted(selected.items()):
        if name == "literal" or name.startswith("icmp."):
            continue
        # An independent input must explain the entire result without
        # reading the old destination. Check aliases against that same law.
        free = pattern in independent
        tied = not free and name not in ("copy", "load", "store")
        lines, keys = [], []
        for d, s in pairs:
            for a in regs if free else [d]:
                line = pattern.format(d=d, s=s, a=a)
                dst, left, src = (lib.regs[v][1] for v in (d, a, s))
                if name in ("load", "store"):
                    if bound(line) != memory(dst, src, name == "load"):
                        raise ValueError(line)
                else:
                    valid, want = targets[name]
                    actual = effect(lib, line, dst, src, size, left)
                    bad = z3.And(valid, actual != want)
                    if left == src:
                        bad = z3.substitute(bad, (dag.Y, dag.X))
                    if not prove(bad):
                        raise ValueError(line)
                lines.append(line)
                keys.append((dst, left if free else 0, src, 0))
        plan = placements(tied, swap, False, selected[name][0][0], move)
        print(f'  {{"{name}", {str(swap).lower()}, {plan}, // {pattern}')
        emit(lines, keys)
        print("},")
    print("};")
    # Lift the literal leaf to a fresh register, prove the whole binary
    # expression, then check every concrete substitution against that tree.
    print("constexpr struct Direct { const char *name; uint8_t plan[4]; Encode code; } direct[] = {")
    direct = {}
    for pattern, _, rank, _ in pool:
        if "{k}" not in pattern or "[" in pattern:
            continue
        d, s = numbers[:2]
        tree = bound(pattern.format(d=regs[0], s=regs[2], k=size*2))
        if len(tree) != 1 or tree[0][:6] != ("wreg", *reg(d)):
            continue
        expr = tree[0][-1]
        if expr[0] != "bin" or expr[3] != ("k", size*2):
            continue
        left = next((n for n in (numbers[2], d) if expr[2] == ("reg", *reg(n))), None)
        if left is None:
            continue
        lifted = [("wreg", *reg(d), (*expr[:3], ("reg", *reg(s))))]
        paths = dag.means.Smt(lib).run(lifted, 0, size)
        if len(paths) != 1:
            continue
        guard, st, pc, trap = paths[0]
        if guard or trap or st.undef_when or pc != size:
            continue
        term = dag.term(st.term(st.get("reg", d)), (left, s))
        for name, (valid, want) in targets.items():
            if name not in selected or not prove(z3.Not(valid)) or not prove(term != want):
                continue
            base = selected[name][0][0]
            literal = selected["literal"][0][0]
            if rank[0] >= tuple(x+y for x, y in zip(base, literal)):
                continue
            if name not in direct or rank < direct[name][0]:
                direct[name] = rank, pattern, expr[1], left == d
    for name, (_, pattern, op, tied) in sorted(direct.items()):
        if domain(rules[pattern], size, op) != width:
            raise ValueError(pattern)
        plan = placements(tied, False, True, direct[name][0][0], move)
        print(f'  {{"{name}", {plan}, // {pattern}')
        lines, keys = [], []
        for k in samples(width):
            for d in regs:
                for a in [d] if tied else regs:
                    line = pattern.format(d=d, s=a, k=k)
                    dst, left = lib.regs[d][1], lib.regs[a][1]
                    expr = ("bin", op, ("reg", *reg(left)), ("k", k % (1 << 64)))
                    if bound(line) != [("wreg", *reg(dst), expr)]:
                        raise ValueError(line)
                    lines.append(line)
                    keys.append((dst, 0 if tied else left, 0, k))
        emit(lines, keys, width)
        print("},")
    print("};")
    materializer(lib, arch, pool, rules, direct, targets, regs, numbers, size, width, selected["literal"][0][0])
    print("constexpr struct Jump { const char *name; Encode code; } jumps[] = {")
    for name, (_, pattern, flip) in sorted(selected.items()):
        if not name.startswith("icmp."):
            continue
        print(f'  {{"{name[5:]}", // {pattern}')
        lines, keys = [], []
        for d, s in pairs:
            left, right = (s, d) if flip else (d, s)
            for distance in range(2, REACH+1):
                k = distance * size
                line = pattern.format(d=left, s=right, k=k)
                body = bound(line)
                if distance == 2:
                    predicate = body[0][1]
                    guard = run(lib, line, size=size)[0][0]
                    x, y = lib.regs[d][1], lib.regs[s][1]
                    decl = {f"init_r{x}": dag.X, f"init_r{y}": dag.Y if x != y else dag.X}
                    got = z3.parse_smt2_string(f"(assert {guard})", decls=decl)[0]
                    want = predicates[name[5:]]
                    if x == y:
                        want = z3.substitute(want, (dag.Y, dag.X))
                    if not prove(got != want):
                        raise ValueError(line)
                if body != [("if", predicate, [("wpc", ("k", k))], [])]:
                    raise ValueError(line)
                lines.append(line)
                keys.append((x, 0, y, distance))
        emit(lines, keys)
        print("},")
    print("};")
    print(arch, checked, "bindings verified", file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arch")
    parser.add_argument("ret")
    parser.add_argument("registers", nargs="+", help="volatile registers, result first")
    parser.add_argument("--arg", type=int, choices=(0, 1), default=1)
    args = parser.parse_args()
    generate(args.arch, args.registers, args.ret, args.arg)
