#!/usr/bin/env python3
"""Check AIR encoding and cross-assembler identity, with LLVM and Metal oracles."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
FIAT0 = ROOT / "build/fiat0"
EXAMPLES = ROOT / "examples/air"
EXAMPLE = EXAMPLES / "vector_add.fi"
THRESHOLD = EXAMPLES / "threshold.fi"
THRESHOLD_BUFFERS = [
    ("pixels", 4, "air.read"), ("length", 4, "air.read"), ("output", 4, "air.read_write"),
]
TRIPLE = "air64_v25-apple-macosx13.0.0"
METAL = ["xcrun", "--sdk", "macosx", "metal"]
INT_OPS = "add sub mul udiv sdiv urem srem shl lshr ashr and or xor".split()
FLOAT_OPS = "fadd fsub fmul fdiv frem".split()
PREDICATES = "eq ne ugt uge ult ule sgt sge slt sle".split()


class Bitcode:
    """Read the LLVM bitstream records used by this target."""

    def __init__(self, air):
        magic, version, offset, size, cpu = struct.unpack_from("<5I", air)
        assert (magic, version, offset, cpu) == (0x0B17C0DE, 0, 20, 0xFFFFFFFF)
        assert len(air) % 16 == 0
        assert size % 4 == 0 and len(air) - 16 < offset + size <= len(air)
        assert not any(air[offset + size:])
        self.data = air[offset:offset + size]
        assert self.data[:4] == b"BC\xc0\xde"
        self.pos = 32

    def bits(self, width):
        start = self.pos
        self.pos += width
        assert self.pos <= 8 * len(self.data)
        chunk = int.from_bytes(self.data[start // 8:(self.pos + 7) // 8], "little")
        return (chunk >> (start % 8)) & ((1 << width) - 1)

    def vbr(self, width):
        value = shift = 0
        flag = 1 << (width - 1)
        while True:
            group = self.bits(width)
            value |= (group & (flag - 1)) << shift
            if group < flag:
                return value
            shift += width - 1

    def align(self):
        padding = self.bits(-self.pos % 32)
        assert padding == 0

    def abbreviation(self):
        descriptors = []
        for _ in range(self.vbr(5)):
            if self.bits(1):
                descriptors.append(("literal", self.vbr(8)))
            else:
                kind = self.bits(3)
                assert kind in (1, 3, 5)
                descriptors.append((kind, self.vbr(5) if kind == 1 else None))
        return descriptors

    def abbreviated(self, descriptors):
        values = []
        rest = iter(descriptors)
        for kind, argument in rest:
            if kind == "literal":
                values.append(argument)
            elif kind == 1:
                values.append(self.bits(argument))
            elif kind == 3:
                count = self.vbr(6)
                element, width = next(rest)
                assert (element, width) == (1, 8)
                values.extend(self.bits(width) for _ in range(count))
            else:
                count = self.vbr(6)
                self.align()
                values.append(bytes(self.bits(8) for _ in range(count)))
                self.align()
        return values

    def block(self, width, limit):
        records = []
        blocks = {}
        abbreviations = []
        while self.pos < limit:
            opcode = self.bits(width)
            if opcode == 0:
                self.align()
                assert self.pos == limit
                break
            if opcode == 1:
                block_id, block_width = self.vbr(8), self.vbr(4)
                self.align()
                words = self.bits(32)
                end = self.pos + words * 32
                assert end <= limit and block_id not in blocks
                blocks[block_id] = self.block(block_width, end)
            elif opcode == 2:
                abbreviations.append(self.abbreviation())
            elif opcode == 3:
                code, count = self.vbr(6), self.vbr(6)
                records.append([code, *(self.vbr(6) for _ in range(count))])
            else:
                records.append(self.abbreviated(abbreviations[opcode - 4]))
        return records, blocks


def check_module(binary, name, buffers, block_count=1, predicates=False, guard_exit=None):
    reader = Bitcode(binary)
    records, outer = reader.block(2, len(reader.data) * 8)
    assert records == [] and set(outer) == {8, 23}
    assert outer[23] == ([[1, name.encode()]], {})
    module, blocks = outer[8]
    assert [1, 2] in module and [2, *TRIPLE.encode()] in module
    assert set(blocks) == {11, 12, 15, 17}
    types, _ = blocks[17]
    assert types[:7] == [[1, 8 + predicates], [2], [7, 32], [7, 64], [3], [8, 1, 1], [8, 3, 1]]
    assert types[7] == [21, 0, 0, *(buffer[1] for buffer in buffers), 1]
    assert types[8:] == ([[8, 6, 0], [7, 1]] if predicates else [[8, 6, 0]])

    metadata, _ = blocks[15]
    entries = [entry for entry in metadata if entry[0] in (1, 2, 3)]
    named = {
        bytes(entry[1:]).decode(): metadata[i + 1][1:]
        for i, entry in enumerate(metadata) if entry[0] == 4
    }

    def match_entry(index):
        code, *data = entries[index - 1]
        if code == 1:
            return bytes(data).decode()
        if code == 2:
            type_id, value_id = data
            return value_id - 1 if type_id == 1 and value_id < 33 else (type_id, value_id)
        return [match_entry(i) for i in data]

    assert match_entry(named["air.version"][0] + 1) == [2, 5, 0]
    assert match_entry(named["air.language_version"][0] + 1) == ["Metal", 3, 0, 0]
    function, attributes, args = match_entry(named["air.kernel"][0] + 1)
    assert function == (7, 0) and attributes == []
    assert len(args) == len(buffers) + 1
    for index, (buffer, pointer, access) in enumerate(buffers):
        assert args[index] == [
            index, "air.buffer", "air.location_index", index, 1, access,
            "air.address_space", 1, "air.arg_type_size", 4, "air.arg_type_align_size", 4,
            "air.arg_type_name", "float" if pointer == 5 else "uint", "air.arg_name", buffer,
        ]
    assert args[-1] == [
        len(buffers), "air.thread_position_in_grid", "air.arg_type_name",
        "uint", "air.arg_name", "tid",
    ]
    instructions, function_blocks = blocks[12]
    has_guard_exit = (block_count > 1) if guard_exit is None else guard_exit
    returns = 2 if has_guard_exit else 1
    assert instructions[0] == [1, block_count] and instructions[-returns:] == [[10]] * returns
    return instructions[1:-returns], function_blocks[11][0]


def assemble(host, source, output):
    subprocess.run([FIAT0, source, output], check=True)
    native = output.with_suffix(".self.air")
    subprocess.run([host, source, native], check=True)
    result = output.read_bytes()
    assert result == native.read_bytes(), f"{source.name}: different AIR bytes"
    return result


def source_file(directory, name, body):
    path = directory / f"{name}.fi"
    path.write_text(f'include "{ROOT}/lib/air.fi"\n' + body)
    return path


def check_operations(host, directory):
    operations = [
        "air.load ia, ints, air.tid",
        "air.load fa, floats, air.tid",
        "air.store ints, zero, minimum",
        "air.store ints, two, unsigned_max",
        "air.store floats, zero, negative_zero",
    ]
    for op in INT_OPS:
        operations.extend([f"air.{op} v_{op}, ia, two", f"air.store ints, air.tid, v_{op}"])
    for op in FLOAT_OPS:
        operations.extend([f"air.{op} v_{op}, fa, half", f"air.store floats, air.tid, v_{op}"])
    for predicate in PREDICATES:
        operations.extend([
            f"air.icmp cmp_{predicate}, air.{predicate}, ia, two",
            f"air.select int_{predicate}, cmp_{predicate}, ia, zero",
            f"air.store ints, air.tid, int_{predicate}",
        ])
    operations.extend([
        "air.select float_sel, cmp_sle, fa, half",
        "air.store floats, air.tid, float_sel",
    ])
    source = source_file(directory, "operations", """
air.kernel "operations"
    air.buffer ints, "ints", air.i32, air.read_write
    air.buffer floats, "floats", air.f32, air.read_write
air.constants
    air.const.i32 zero, 0
    air.const.i32 two, 2
    air.const.i32 minimum, -2147483648
    air.const.i32 unsigned_max, 0xffffffff
    air.const.f32 half, 0x3f000000
    air.const.f32 negative_zero, 0x80000000
air.body
    """ + "\n    ".join(operations) + """
    air.ret
air.finish
""")
    output = directory / "operations.air"
    instructions, constants = check_module(assemble(host, source, output), "operations", [
        ("ints", 4, "air.read_write"), ("floats", 5, "air.read_write"),
    ], predicates=True)
    assert constants == [
        [1, 1], [4, 0], [1, 1], [4, 4], [1, 1], [4, 0x100000001], [1, 1], [4, 3],
        [1, 3], [6, 0x3F000000], [1, 3], [6, 0x80000000],
    ]
    assert [entry[-1] for entry in instructions if entry[0] == 2] == [
        *range(13), 0, 1, 2, 4, 6,
    ]
    assert [entry[2] for entry in instructions if entry[0] == 20] == [1, 3]
    assert [entry[-1] for entry in instructions if entry[0] == 28] == list(range(32, 42))
    assert sum(entry[0] == 29 for entry in instructions) == 11
    return output


def check_threshold(host, directory):
    output = directory / "threshold.air"
    instructions, constants = check_module(
        assemble(host, THRESHOLD, output), "threshold", THRESHOLD_BUFFERS,
        block_count=3, predicates=True,
    )
    assert constants == [[1, 1], [4, 0], [1, 1], [4, 256], [1, 1], [4, 510]]
    assert [entry[0] for entry in instructions] == [
        3, 43, 20, 28, 11, 3, 43, 20, 28, 29, 3, 43, 44,
    ]
    assert instructions[3:5] == [[28, 7, 1, 36], [11, 1, 2, 1]]
    assert instructions[8:10] == [[28, 1, 9, 35], [29, 9, 11, 1]]

    body = THRESHOLD.read_text().split("\n\n", 1)[1]
    body = body.replace("    air.guard in_bounds", "    air.guard in_bounds\n    air.guard in_bounds")
    source = source_file(directory, "two_guards", body)
    instructions, _ = check_module(
        assemble(host, source, directory / "two_guards.air"), "threshold", THRESHOLD_BUFFERS,
        block_count=4, predicates=True,
    )
    assert [entry for entry in instructions if entry[0] == 11] == [[11, 1, 3, 1], [11, 2, 3, 1]]
    return output


def check_limits(host, directory):
    kernel = "kernel_with_a_name_longer_than_thirty_one_bytes"
    names = [f"buffer_{i}_" + "x" * i for i in range(31)]
    buffers = "".join(f'    air.buffer b{i}, "{name}", air.i32, air.read\n'
                      for i, name in enumerate(names))
    src = source_file(directory, "limit", f'air.kernel "{kernel}"\n{buffers}'
                      "air.constants\nair.body\n    air.ret\nair.finish\n")
    binary = assemble(host, src, directory / "limit.air")
    check_module(binary, kernel, [(name, 4, "air.read") for name in names])


def check_loop(host, directory):
    matmul = ROOT / "examples/tensor/matmul-air.fi"
    binary = directory / "matmul_dyn.air"
    raw = assemble(host, matmul, binary)
    check_module(
        raw,
        "matmul_dyn",
        [("a", 5, "air.read"), ("b", 5, "air.read"), ("c", 5, "air.read_write"), ("dims", 4, "air.read")],
        block_count=6,
        predicates=True,
        guard_exit=False,
    )
    return binary


def check_rejections(host, directory):
    source = EXAMPLE.read_text().split("\n\n", 1)[1]
    failures = (
        ("air.fadd sum, a, b", "air.add sum, a, b"),
        ("air.store output, air.tid, sum", "air.store left, air.tid, sum"),
        ("air.load a, left, air.tid", "air.load a, output, air.tid"),
        ("air.load a, left, air.tid", "air.load a, left, b"),
        ("air.store output, air.tid, sum", "air.store output, air.tid, air.tid"),
        ("air.ret", ""),
        ("air.ret", "air.ret\n    air.ret"),
        ("air.constants", "air.constants\n    air.const.i32 invalid, 0x100000000"),
        ("air.constants", "air.constants\n    air.const.i32 invalid, -2147483649"),
        ("air.constants", "air.constants\n    air.const.f32 invalid, -1"),
        ('"left", air.f32, air.read', '"left", air.f32, 3'),
        ('"left", air.f32, air.read', '"left", 2, air.read'),
        ("air.load a, left, air.tid", "air.load a, air.tid, air.tid"),
        ("air.load b, right, air.tid", "air.load b, right, a"),
    )
    threshold = THRESHOLD.read_text().split("\n\n", 1)[1]
    predicate_failures = (
        ("air.ult, air.tid, count", "31, air.tid, count"),
        ("air.ult, air.tid, count", "42, air.tid, count"),
        ("air.uge, pixel, cutoff", "air.uge, in_bounds, cutoff"),
        ("air.guard in_bounds", "air.guard count"),
        ("air.select binary, bright", "air.select binary, pixel"),
        ("bright, white, zero", "bright, in_bounds, zero"),
        ("bright, white, zero", "bright, white, in_bounds"),
        ("air.ret", "air.ret\n    air.guard bright"),
    )
    loop_template = """air.kernel "bad_cfg"
    air.buffer x, "x", air.i32, air.read
    air.buffer out, "out", air.i32, air.write
air.constants
    air.const.i32 zero, 0
    air.const.i32 one, 1
    air.const.f32 fzero, 0
air.body
    air.br hdr
air.block hdr
    air.phi k, air.i32, zero, air.entry, k_next, hdr
    air.add k_next, k, one
    air.icmp lt, air.ult, k_next, one
    air.cbr lt, hdr, done
air.block done
    air.store out, air.tid, k_next
    air.ret
air.finish
"""
    cfg_failures = (
        ("air.br hdr", ""),  # air.block without preceding terminator
        ("air.br hdr", "air.phi bad, air.i32, zero, air.entry, one, hdr\n    air.br hdr"),  # phi in entry
        ("air.add k_next, k, one", "air.add k_next, k, one\n    air.phi late, air.i32, zero, air.entry, k_next, hdr"),  # phi after non-phi
        ("air.phi k, air.i32, zero, air.entry, k_next, hdr", "air.phi k, air.i32, fzero, air.entry, k_next, hdr"),  # phi type mismatch
        ("air.phi k, air.i32, zero, air.entry, k_next, hdr", "air.phi k, air.i32, zero, air.entry, k_next, air.entry"),  # duplicate phi block
        ("air.br hdr", "air.br 99"),  # out-of-range block ID
        ("air.cbr lt, hdr, done", "air.cbr k_next, hdr, done"),  # non-i1 condition
        ("air.br hdr", "air.br hdr\n    air.add dead, zero, one"),  # instruction after br
    )
    cases = [source.replace(valid, invalid, 1) for valid, invalid in failures]
    cases.extend(threshold.replace(valid, invalid, 1) for valid, invalid in predicate_failures)
    cases.extend(loop_template.replace(valid, invalid, 1) for valid, invalid in cfg_failures)
    for index, body in enumerate(cases):
        candidate = source_file(directory, f"reject{index}", body)
        for assembler in (FIAT0, host):
            run = subprocess.run([assembler, candidate, directory / "bad.air"], capture_output=True)
            assert run.returncode and b"assert" in run.stderr, (candidate, assembler, run.stderr)


def check_llvm_execution(host, llvm_bin, directory):
    """Run the emitted kernel body on a CPU with one output per operation."""
    import random
    rng = random.Random(223)
    rows = [0,1,2,3,0x7fffffff,0x80000000,0xfffffffe,0xffffffff]
    rows.extend(rng.getrandbits(32) for _ in range(24))
    def expected(x):
        a = x if x < 1<<31 else x-(1<<32)
        q = abs(a)//2 * (-1 if a<0 else 1)
        return dict(add=x+2, sub=x-2, mul=x*2, udiv=x//2, sdiv=q, urem=x%2,
                    srem=a-2*q, shl=x<<2, lshr=x>>2, ashr=a>>2,
                    **{'and':x&2, 'or':x|2, 'xor':x^2})
    lines = ['air.kernel "integer_checks"', 'air.buffer src, "input", air.i32, air.read']
    for op in INT_OPS:
        lines.append(f'air.buffer dst_{op}, "dst_{op}", air.i32, air.read_write')
    lines += ['air.constants', 'air.const.i32 two, 2', 'air.body', 'air.load a, src, air.tid']
    for op in INT_OPS:
        lines += [f'air.{op} v_{op}, a, two', f'air.store dst_{op}, air.tid, v_{op}']
    lines += ['air.ret','air.finish']
    source = source_file(directory, 'integer_checks', '\n'.join(lines)+'\n')
    binary = directory / 'integer_checks.air'
    assemble(host, source, binary)
    ir = subprocess.check_output([llvm_bin/'llvm-dis',binary,'-o','-'],text=True)
    # Keep the function and its address spaces intact. Let lli choose host layout.
    kernel = '\n'.join(l for l in ir.splitlines() if not l.startswith('target '))
    ty = f'[{len(rows)} x i32]'
    args = ['ptr addrspace(1) @src']
    harness = ['@src = addrspace(1) global '+ty+' ['+', '.join(f'i32 {x}' for x in rows)+']']
    for op in INT_OPS:
        harness.append(f'@dst_{op} = addrspace(1) global {ty} zeroinitializer')
        args.append(f'ptr addrspace(1) @dst_{op}')
    harness.append('define i32 @main() {')
    for i in range(len(rows)):
        harness.append(f'call void @integer_checks({", ".join(args)}, i32 {i})')
    error = 'false'
    for i,x in enumerate(rows):
        for op,v in expected(x).items():
            k = f'{op}_{i}'
            harness += [f'%p{k} = getelementptr {ty}, ptr addrspace(1) @dst_{op}, i32 0, i32 {i}',
                        f'%v{k} = load i32, ptr addrspace(1) %p{k}',
                        f'%e{k} = icmp ne i32 %v{k}, {v & 0xffffffff}',
                        f'%bad{k} = or i1 {error}, %e{k}']
            error = f'%bad{k}'
    harness += [f'%status = zext i1 {error} to i32', 'ret i32 %status','}']
    def run(body):
        return subprocess.run([llvm_bin/'lli','-'],input=body+'\n'+'\n'.join(harness)+'\n',
                              text=True,timeout=30).returncode
    assert run(kernel)==0, 'AIR integer result differs from reference'
    assert ' = add i32 ' in kernel
    assert run(kernel.replace(' = add i32 ',' = sub i32 ',1))==1, 'missed AIR addition fault'
    print(f'AIR host execution passed {len(rows)*len(INT_OPS)} integer checks and caught subtraction')


def check_llvm(llvm_bin, vector, axpy, threshold, operations, matmul_dyn, directory):
    def compare(binary, signature, instructions):
        reference = directory / f"{binary.stem}.reference.bc"
        body = "\n  ".join([*instructions, "ret void"])
        ir = f'target triple = "{TRIPLE}"\ndefine void {signature} {{\n  {body}\n}}\n'
        subprocess.run([llvm_bin / "llvm-as", "-o", reference], input=ir, text=True, check=True)
        exported = subprocess.check_output([llvm_bin / "llvm-dis", binary, "-o", "-"], text=True)
        assert f'target triple = "{TRIPLE}"' in exported
        assert all(f"!air.{name} = !{{" in exported for name in ("kernel", "version", "language_version"))
        subprocess.run([llvm_bin / "llvm-diff", reference, binary], check=True)

    def address(name, type_name, buffer_name, index="%tid"):
        return [
            f"%{name}.index = zext i32 {index} to i64",
            f"%{name}.ptr = getelementptr {type_name}, ptr addrspace(1) %{buffer_name}, i64 %{name}.index",
        ]

    def load(name, type_name, buffer_name, index="%tid"):
        return [
            *address(name, type_name, buffer_name, index),
            f"%{name} = load {type_name}, ptr addrspace(1) %{name}.ptr, align 4",
        ]

    def store(name, type_name, buffer_name, value, index="%tid"):
        return [
            *address(name, type_name, buffer_name, index),
            f"store {type_name} {value}, ptr addrspace(1) %{name}.ptr, align 4",
        ]

    compare(
        vector,
        "@vector_add(ptr addrspace(1) %left, ptr addrspace(1) %right, "
        "ptr addrspace(1) %output, i32 %tid)",
        [
            *load("a", "float", "left"),
            *load("b", "float", "right"),
            "%sum = fadd float %a, %b",
            *store("out", "float", "output", "%sum"),
        ],
    )
    compare(
        axpy,
        "@axpy(ptr addrspace(1) %x, ptr addrspace(1) %y, ptr addrspace(1) %alpha, "
        "ptr addrspace(1) %output, i32 %tid)",
        [
            *load("scale", "float", "alpha", "0"),
            *load("x_elem", "float", "x"),
            *load("y_elem", "float", "y"),
            "%scaled = fmul float %scale, %x_elem",
            "%result = fadd float %scaled, %y_elem",
            *store("out", "float", "output", "%result"),
        ],
    )
    compare(
        threshold,
        "@threshold(ptr addrspace(1) %pixels, ptr addrspace(1) %length, "
        "ptr addrspace(1) %output, i32 %tid)",
        [
            *load("count", "i32", "length", "0"),
            "%in_bounds = icmp ult i32 %tid, %count",
            "br i1 %in_bounds, label %active, label %exit",
            "active:",
            *load("pixel", "i32", "pixels"),
            "%bright = icmp uge i32 %pixel, 128",
            "%binary = select i1 %bright, i32 255, i32 0",
            *store("out", "i32", "output", "%binary"),
            "ret void",
            "exit:",
        ],
    )
    body = [
        *load("ia", "i32", "ints"),
        *load("fa", "float", "floats"),
        *store("low", "i32", "ints", "-2147483648", "0"),
        *store("high", "i32", "ints", "-1", "2"),
        *store("negzero", "float", "floats", "-0.000000e+00", "0"),
    ]
    for op in INT_OPS:
        body.extend([f"%{op} = {op} i32 %ia, 2", *store(op, "i32", "ints", f"%{op}")])
    for op in FLOAT_OPS:
        body.extend([f"%{op} = {op} float %fa, 0.5", *store(op, "float", "floats", f"%{op}")])
    for predicate in PREDICATES:
        body.extend([
            f"%cmp.{predicate} = icmp {predicate} i32 %ia, 2",
            f"%int.{predicate} = select i1 %cmp.{predicate}, i32 %ia, i32 0",
            *store(f"pick.{predicate}", "i32", "ints", f"%int.{predicate}"),
        ])
    body.extend([
        "%float.sel = select i1 %cmp.sle, float %fa, float 0.5",
        *store("pick.float", "float", "floats", "%float.sel"),
    ])
    compare(operations, "@operations(ptr addrspace(1) %ints, ptr addrspace(1) %floats, i32 %tid)", body)
    compare(
        matmul_dyn,
        "@matmul_dyn(ptr addrspace(1) %a, ptr addrspace(1) %b, ptr addrspace(1) %c, "
        "ptr addrspace(1) %dims, i32 %tid)",
        [
            *load("m", "i32", "dims", "0"),
            *load("kdim", "i32", "dims", "1"),
            *load("n", "i32", "dims", "2"),
            "%total = mul i32 %m, %n",
            "%in_bounds = icmp ult i32 %tid, %total",
            "br i1 %in_bounds, label %work, label %exit",
            "work:",
            "%row = udiv i32 %tid, %n",
            "%col = urem i32 %tid, %n",
            "%row_base = mul i32 %row, %kdim",
            "br label %hdr",
            "hdr:",
            "%k = phi i32 [ 0, %work ], [ %k_next, %body ]",
            "%acc = phi float [ 0.000000e+00, %work ], [ %acc_next, %body ]",
            "%k_lt = icmp ult i32 %k, %kdim",
            "br i1 %k_lt, label %body, label %done",
            "body:",
            "%a_idx = add i32 %row_base, %k",
            *load("av", "float", "a", "%a_idx"),
            "%b_row = mul i32 %k, %n",
            "%b_idx = add i32 %b_row, %col",
            *load("bv", "float", "b", "%b_idx"),
            "%prod = fmul float %av, %bv",
            "%acc_next = fadd float %acc, %prod",
            "%k_next = add i32 %k, 1",
            "br label %hdr",
            "done:",
            *store("out", "float", "c", "%acc"),
            "br label %exit",
            "exit:",
        ],
    )
    print("AIR: LLVM matched all examples, CFG loop with phis, scalar operations, predicates and selects with zero IR differences")


def metal_tool(name):
    return subprocess.check_output([*METAL, f"-print-prog-name={name}"], text=True).strip()


def check_metal(vector, axpy, threshold, operations, directory, run_gpu):
    def disassemble(binary):
        return subprocess.check_output(
            [*METAL, "-x", "ir", "-target", TRIPLE, "-S", "-emit-llvm", binary, "-o", "-"],
            text=True,
        )

    vector_ir = disassemble(vector)
    assert "define void @vector_add(float addrspace(1)*" in vector_ir
    assert "fadd float" in vector_ir
    ir = disassemble(operations)
    for op in [*INT_OPS, *FLOAT_OPS]:
        assert f" = {op} {'float' if op in FLOAT_OPS else 'i32'} " in ir, op
    for predicate in PREDICATES:
        assert f" = icmp {predicate} i32 " in ir, predicate
    assert any(" = select i1 " in line and ", float " in line for line in ir.splitlines())
    assert "br i1 " in disassemble(threshold)

    validator = metal_tool("metal-validate")
    libraries = {}
    for binary in (vector, axpy, threshold):
        library = binary.with_suffix(".metallib")
        subprocess.run([*METAL, "-target", "air64-apple-macosx13.0", binary, "-o", library], check=True)
        subprocess.run([validator, library], check=True)
        libraries[binary.stem] = library
    archive = directory / "vector_add.binary.metallib"
    config = directory / "vector_add.mtlp-json"
    config.write_text(json.dumps({"pipelines": {
        "compute_pipelines": [{"compute_function": "vector_add"}],
    }}))
    subprocess.run([
        metal_tool("metal-tt"), "-target", "air64-apple-macosx13.0", "-arch", "applegpu_g13g",
        "-o", archive, config, libraries["vector_add"],
    ], check=True)
    subprocess.run([validator, archive], check=True)
    architectures = subprocess.check_output([metal_tool("metal-lipo"), archive, "-archs"], text=True)
    assert architectures.split() == ["applegpu_g13g"]
    print("AIR: Apple toolchain verified scalar ops, predicates, guards, Metal libraries and G13 native archive")

    if run_gpu:
        runner = directory / "air_gpu"
        subprocess.run([
            "xcrun", "--sdk", "macosx", "clang", "-fobjc-arc", "-Wall", "-Wextra",
            "-framework", "Foundation", "-framework", "Metal", EXAMPLES / "run.m",
            "-o", runner,
        ], check=True)
        for name, library in libraries.items():
            subprocess.run([runner, name, library], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path, help="self-hosted Fiat for this machine")
    parser.add_argument("--llvm-bin", type=Path, help="LLVM 18 bin directory for the differential oracle")
    parser.add_argument("--metal", action="store_true", help="verify with the Apple Metal toolchain")
    parser.add_argument("--gpu", action="store_true", help="also dispatch on the local Metal device")
    options = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="fiat-air-") as tmp:
        directory = Path(tmp)
        vector = directory / "vector_add.air"
        host = options.host.resolve()
        instructions, constants = check_module(assemble(host, EXAMPLE, vector), "vector_add", [
            ("left", 5, "air.read"), ("right", 5, "air.read"), ("output", 5, "air.read_write"),
        ])
        assert not constants
        assert [entry[0] for entry in instructions] == [3, 43, 20, 3, 43, 20, 2, 3, 43, 44]
        axpy = directory / "axpy.air"
        instructions, constants = check_module(assemble(host, EXAMPLES / "axpy.fi", axpy), "axpy", [
            ("x", 5, "air.read"), ("y", 5, "air.read"), ("alpha", 5, "air.read"),
            ("output", 5, "air.read_write"),
        ])
        assert constants == [[1, 1], [4, 0]]
        assert [entry[0] for entry in instructions] == [3, 43, 20, 3, 43, 20, 3, 43, 20, 2, 2, 3, 43, 44]
        threshold = check_threshold(host, directory)
        operations = check_operations(host, directory)
        matmul_dyn = check_loop(host, directory)
        check_limits(host, directory)
        check_rejections(host, directory)
        print("AIR: checked bitcode, ABI, scalar operations, predicates, guards, CFG/phi loops, limits, rejection and byte identity")
        if options.llvm_bin:
            check_llvm_execution(host, options.llvm_bin, directory)
            check_llvm(options.llvm_bin, vector, axpy, threshold, operations, matmul_dyn, directory)
        if options.metal or options.gpu:
            check_metal(vector, axpy, threshold, operations, directory, options.gpu)


if __name__ == "__main__":
    main()
