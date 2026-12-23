"""LLVM bitcode. Record numbers come from the vendored LLVM catalog."""

from pathlib import Path
import re
import llvm_semantics

VERSION = "llvmorg-23.1.8"
BASE = f"https://raw.githubusercontent.com/llvm/llvm-project/{VERSION}/llvm"
FILES = {
    "LangRef.md": "docs/LangRef.md",
    "Instruction.def": "include/llvm/IR/Instruction.def",
    "LLVMBitCodes.h": "include/llvm/Bitcode/LLVMBitCodes.h",
    "InstrTypes.h": "include/llvm/IR/InstrTypes.h",
    "LICENSE.TXT": "LICENSE.TXT",
}
SPEC = Path(__file__).resolve().parents[1] / "third_party/isa-specs/llvm"
# LangRef expressions over the defined domain. Instruction.def gives
# names and classes, but no executable semantics or cost model.
EXPRESSIONS = {
    "add": "a + b",
    "sub": "a - b",
    "mul": "a * b",
    "and": "a & b",
    "or": "a | b",
    "xor": "a ^ b",
    "shl": "a << b",
    "ashr": "a >> b",
    "lshr": "lshr(a, b)",
    "udiv": "udiv(a, b)",
    "urem": "urem(a, b)",
    "sdiv": "a / b",
    "srem": "a % b",
}


def instructions(text):
    return [
        (group.lower(), "cmpxchg" if name == "AtomicCmpXchg" else name.lower())
        for group, name in re.findall(r"^HANDLE_(\w+)_INST\s*\(\s*\d+,\s*(\w+)", text, re.M)
        if group != "USER"
    ]


# Instruction.def uses C++ class names. LLVMBitCodes.h uses wire names.
RECORD = dict(
    condbr="br",
    uncondbr="br",
    getelementptr="gep",
    cmpxchg="cmpxchg",
    icmp="cmp2",
    fcmp="cmp2",
    select="vselect",
    extractelement="extractelt",
    insertelement="insertelt",
    shufflevector="shufflevec",
    extractvalue="extractval",
    insertvalue="insertval",
)
FAMILY = dict(binary="binop", cast="cast", unary="unop")
FP = dict(fadd="add", fsub="sub", fmul="mul", fdiv="sdiv", frem="srem")


def records(defs, codes):
    ids = {
        key.lower(): int(value)
        for key, value in re.findall(r"\bFUNC_CODE_INST_(\w+)\s*=\s*(\d+)", codes)
    }
    for group, name in instructions(defs):
        wire = FAMILY.get(group, RECORD.get(name, name))
        prefix = "FUNC_CODE_INST_" + wire.upper()
        # Back references, explicit result type on casts. Other records take a
        # count and a stream of operands (including type/attribute/flag fields).
        if group in FAMILY:
            symbol = wire.upper() + "_" + FP.get(name, name).upper()
            op = int(re.search(rf"\b{symbol}\s*=\s*(\d+)", codes)[1])
            args = {"binary": "lhs, rhs", "cast": "src, ty", "unary": "src"}[group]
            head = f"{name} {args}"
            body = f"air.bc.rec {ids[wire]}, {args}, {op}"
            prefix += " " + symbol
        elif name in ("condbr", "uncondbr"):
            args = "yes, no, cond" if name == "condbr" else "dest"
            head = f"{name} {args}"
            body = f"air.bc.rec {ids[wire]}, {args}"
        else:
            head = f"{name} n"
            body = f"llvm.record {ids[wire]}, n"
        yield name, head, body, prefix


def references(text):
    """Pin each serialized instruction to the upstream normative definition."""
    refs = {}
    for line, s in enumerate(text.splitlines(), 1):
        m = re.fullmatch(r"#### '`(\w+)(?: \.\. to)?`' Instruction", s)
        if m:
            refs[m[1].replace("va_arg", "vaarg")] = line
    return refs


def properties(lines, forms, types, codes):
    """Compare fields with the independent VBR6 property oracle."""
    ids = {k: int(v) for k, v in re.findall(r"\b(\w+)\s*=\s*(\d+)", codes)}
    preds = dict(re.findall(r"\bICMP_(\w+)\s*=\s*(\d+)", types))
    wire = {name: (head, body) for name, head, body, _ in forms}
    output = []
    for line in lines:
        if line.startswith("rule llvm.") and output[-1] == "@cost 1":
            mnemonic = line.split()[1]
            name = mnemonic[5:]
            setup = ["ghost air_bc[0] = 0", "ghost air_bc[1] = 0", "ghost air_bc[3] = $"]
            given = []
            if name.startswith("inst."):
                head, body = wire[name[5:]]
                given = ["@given n:u8"]
                if body.startswith("llvm.record"):
                    opcode = body.split(",")[0].split()[1]
                    setup += ["ghost llvm_record[0] = 0", mnemonic + " 1", "llvm.operand n"]
                    fields = [opcode, "1", "old(n)"]
                else:
                    parts = body.split(" ", 1)[1].split(", ")
                    args = head.split(" ", 1)[1].split(", ")
                    setup += [mnemonic + " " + ", ".join(["n"] * len(args))]
                    fields = [parts[0], str(len(parts) - 1)] + [
                        "old(n)" if a in args else a for a in parts[1:]
                    ]
            else:
                setup += [
                    "ghost llvm.next = " + ("3" if name == "select" else "2"),
                    "ghost llvm_type[0] = " + ("32" if name in ("zext", "sext") else "64"),
                    "ghost llvm_type[1] = 64",
                    "ghost llvm_type[2] = 1",
                ]
                args = "v2, v0, v1"
                if name in EXPRESSIONS:
                    kind, values = "BINOP", [2, 1, ids["BINOP_" + name.upper()]]
                elif name.startswith("icmp."):
                    kind, values = "CMP2", [2, 1, preds[name[5:].upper()]]
                elif name == "select":
                    args, kind, values = "v3, v2, v0, v1", "VSELECT", [3, 2, 1]
                elif name == "ret":
                    args, kind, values = "v0", "RET", [2]
                elif name == "freeze":
                    args, kind, values = "v2, v0", "FREEZE", [2]
                else:
                    args, kind, values = (
                        "v2, v0",
                        "CAST",
                        [2, 3 if name == "trunc" else 0, ids["CAST_" + name.upper()]],
                    )
                fields = list(map(str, [ids["FUNC_CODE_INST_" + kind], len(values), *values]))
                setup += [mnemonic + " " + args]
            output += [f"@property {mnemonic.replace('.','_')} bytes", *given]
            output += ["@when " + s for s in setup + ["air.bc.align"]]
            output += [f"@ensure air_records({', '.join(fields)}) == 1"]
        output.append(line)
    return output


def generate(defs, codes, types, langref):
    def number(name):
        return int(re.search(rf"\b{name}\s*=\s*(\d+)", codes)[1])

    lines = [
        "; llvm-ext.fi – generated by tools/gen_isa_rules.py llvm.",
        "; Virtual i64 SSA slots v0..v31. Two inputs, one return, no memory.",
        "; Unit cost counts instruction records. Meanings require defined operands.",
        "",
    ]
    lines += [f"let v{i} : reg = {i}" for i in range(32)]
    lines += [
        "",
        '@from "LLVM Bitcode File Format, FUNCTION_BLOCK INST_BINOP"',
        "rule llvm.inputs d:reg, a:reg, b:reg",
        '    assert (d == llvm.next) & (d >= 2) & (a < d) & (b < d), "bad SSA reference"',
        '    assert (llvm_type[a] == 64) & (llvm_type[b] == 64), "expected i64 operands"',
        "end",
        '@from "LLVM Bitcode File Format, FUNCTION_BLOCK INST_BINOP"',
        "rule llvm.binary d:reg, a:reg, b:reg, opcode",
        "    llvm.inputs d, a, b",
        "    ghost llvm_type[d] = 64",
        f'    air.bc.rec {number("FUNC_CODE_INST_BINOP")}, d-a, d-b, opcode',
        "    ghost llvm.next = d+1",
        "end",
    ]
    tests = []
    for group, name in instructions(defs):
        if group != "binary" or name.startswith("f"):
            continue
        opcode = number("BINOP_" + name.upper())
        lines += [
            "",
            f'@from "LLVM Language Reference, {name} Instruction and LLVMBitCodes.h BINOP_{name.upper()}"',
            "@cost 1",
            f"rule llvm.{name} d:reg, a:reg, b:reg => llvm.binary d, a, b, {opcode}",
        ]
        guard = None
        if name in ("shl", "ashr", "lshr"):
            guard = "!ult(b, 64)"
        if name.endswith(("div", "rem")):
            guard = "b == 0"
            if name.startswith("s"):
                guard = "(b == 0) | ((a == 0x8000000000000000) & (b == -1))"
        if guard:
            lines += [
                "means",
                f"    if {guard}",
                "        d = undefined",
                "    else",
                f"        d = {EXPRESSIONS[name]}",
                "    end",
                "end",
            ]
        else:
            lines += ["means d = " + EXPRESSIONS[name]]
        tests.append(name)
    assert set(tests) == EXPRESSIONS.keys() and ("term", "ret") in instructions(defs)
    for name, src, dst, ty, expr in [
        ("trunc", 64, 32, 3, "zext(32, a)"),
        ("zext", 32, 64, 0, "zext(32, a)"),
        ("sext", 32, 64, 0, "sext(32, a)"),
        ("freeze", 64, 64, None, "a"),
    ]:
        record = "FUNC_CODE_INST_FREEZE" if ty is None else "FUNC_CODE_INST_CAST"
        args = "" if ty is None else f', {ty}, {number("CAST_"+name.upper())}'
        lines += [
            "",
            f'@from "LLVM Language Reference, {name} Instruction and LLVMBitCodes.h {record}"',
            "@cost 1",
            f"rule llvm.{name} d:reg, a:reg",
            f'    assert (d == llvm.next) & (d >= 2) & (a < d) & (llvm_type[a] == {src}), "bad {name} operand"',
            f"    air.bc.rec {number(record)}, d-a{args}",
            f"    ghost llvm_type[d] = {dst}",
            "    ghost llvm.next = d+1",
            "end",
            "means d = " + expr,
        ]
        tests.append(name)
    predicates = re.findall(r"\bICMP_(\w+)\s*=\s*(\d+)", types)
    cmp = dict(
        eq="a == b",
        ne="a != b",
        ult="ult(a, b)",
        ule="ule(a, b)",
        ugt="ult(b, a)",
        uge="ule(b, a)",
        slt="a < b",
        sle="a <= b",
        sgt="b < a",
        sge="b <= a",
    )
    assert set(cmp) == {k.lower() for k, v in predicates}
    for pred, value in predicates:
        name = "icmp." + pred.lower()
        lines += [
            "",
            f'@from "LLVM InstrTypes.h ICMP_{pred}, LLVMBitCodes.h FUNC_CODE_INST_CMP2"',
            "@cost 1",
            f"rule llvm.{name} d:reg, a:reg, b:reg",
            "    llvm.inputs d, a, b",
            f'    air.bc.rec {number("FUNC_CODE_INST_CMP2")}, d-a, d-b, {value}',
            "    ghost llvm_type[d] = 1",
            "    ghost llvm.next = d+1",
            "end",
            "means d = " + cmp[pred.lower()],
        ]
        tests.append(name)
    lines += [
        "",
        '@from "LLVM Language Reference, select Instruction and LLVMBitCodes.h FUNC_CODE_INST_VSELECT"',
        "@cost 1",
        "rule llvm.select d:reg, c:reg, a:reg, b:reg",
        "    llvm.inputs d, a, b",
        '    assert (c < d) & (llvm_type[c] == 1), "expected i1 condition"',
        f'    air.bc.rec {number("FUNC_CODE_INST_VSELECT")}, d-a, d-b, d-c',
        "    ghost llvm_type[d] = 64",
        "    ghost llvm.next = d+1",
        "end",
        "means",
        "    if c",
        "        d = a",
        "    else",
        "        d = b",
        "    end",
        "end",
    ]
    tests.append("select")
    lines += [
        "",
        '@from "LLVM Language Reference, ret Instruction and LLVMBitCodes.h FUNC_CODE_INST_RET"',
        "@cost 1",
        "rule llvm.ret a:reg",
        '    assert (a < llvm.next) & (llvm_type[a] == 64), "bad return"',
        f'    air.bc.rec {number("FUNC_CODE_INST_RET")}, llvm.next - a',
        "    ghost llvm.next = 0",
        "end",
        "means result = a",
        "",
    ]
    forms = list(records(defs, codes))
    refs = references(langref)
    for name, head, body, ref in forms:
        section = refs[RECORD.get(name, name) if name in ("condbr", "uncondbr") else name]
        lines.extend(
            [
                f'@from "LLVMBitCodes.h {ref}, LangRef.md#L{section}"',
                "@cost 1",
                f"rule llvm.inst.{head} => {body}",
                "",
            ]
        )
    lines = properties(lines, forms, types, codes)
    covered = {s.split(".")[0] for s in tests} | {"ret"}
    lines += llvm_semantics.standalone(types, codes, refs, {n for n, *_ in forms} - covered)
    return "\n".join(lines), len(forms), len(forms) + len(tests) + 1, tests + ["ret"]


def manifest():
    groups = {}
    for group, name in instructions((SPEC / "Instruction.def").read_text()):
        groups.setdefault(group, []).append(name)
    return dict(
        schema_version=2,
        isa="llvm",
        name="LLVM bitcode (23.1.8)",
        status="implemented",
        kind="target",
        library="lib/llvm.fi",
        extension_libraries=["lib/gen/llvm-ext.fi"],
        lira_library=None,
        internal_prefixes=[],
        internal_rules=["llvm.inputs", "llvm.binary", "llvm.bits", "llvm.record", "llvm.operand"],
        pseudo_rules=["llvm.function", "llvm.module"],
        mnemonic_aliases={
            **{
                "llvm.icmp." + p.lower(): ["icmp"]
                for p in re.findall(r"\bICMP_(\w+)\s*=\s*\d+", (SPEC / "InstrTypes.h").read_text())
            },
            **{"llvm.inst." + k: [k] for names in groups.values() for k in names},
            **{
                "llvm." + k: [k]
                for k in [*EXPRESSIONS, "ret", "select", "freeze", "trunc", "zext", "sext"]
            },
        },
        spec_source=dict(
            extractor="tools/extract_isa_spec.py llvm",
            revision=VERSION,
            upstream="https://github.com/llvm/llvm-project/tree/llvmorg-23.1.8/llvm/include/llvm/IR",
            notes="Instruction.def catalog. All serialized instructions have wire forms. Each ID has an executable profile on resolved operands. See docs/LLVM.md for restrictions.",
        ),
        oracle=dict(
            tool="llvm-dis and opt",
            spike="spikes/llvm_check.py",
            dis_roundtrip=True,
            semantics_spike="spikes/llvm_check.py",
            smt_prover=None,
        ),
        manuals=[
            dict(
                id="llvm-langref",
                title="LLVM Language Reference Manual",
                revision="23.1.8",
                url=f"https://github.com/llvm/llvm-project/blob/{VERSION}/llvm/docs/LangRef.md",
            )
        ],
        register_classes=dict(implemented={"reg": "SSA slots v0..v31"}, missing=[]),
        families=[
            dict(
                id=g,
                name=g.title() + " instructions",
                extension="LLVM IR",
                manual_ref="llvm-langref: Instruction Reference",
                instructions=sorted(names),
            )
            for g, names in groups.items()
        ],
    )
