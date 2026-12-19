"""Compile the guarded literal subset of fiat-ruledb 2 for the R8 witnesses."""

from collections import defaultdict
from pathlib import Path
import re
import sys
from late import infer
from mine import REGS


def generate(arch, seed, database, header):
    text = Path(database).read_text()
    if not text.startswith("fiat-ruledb 2\n"):
        raise ValueError("expected ruledb 2")
    fields = {}
    for line in text.splitlines():
        if line.startswith("stmt bitfield "):
            offset = 0
        if line.startswith("stmt bits "):
            _, _, field, _, _, width = line.split()
            fields[field] = (offset, int(width))
            offset += int(width)
    rules = defaultdict(list)
    for body in re.findall(r"^rule [^\n]+\n(.*?)^end$", text, re.S | re.M):
        pat = re.search(r"^  pat (.*)$", body, re.M)[1]
        rules[pat.split()[0]].append((pat, body))
    root = infer(seed).split()[0]
    print('#include "stock.hpp"')
    regs = [
        int(re.search(r"^  reg (\S+) " + r + r"$", text, re.M)[1], 0)
        for r in REGS[arch].split()[:3]
    ]
    print("constexpr U regs[]={" + ",".join(map(str, regs)) + "};")
    print("inline U fits(U width,U value){U b=U(1)<<(width-1);return (value+b)<2*b;}")
    dependencies = set()

    def name(s):
        return "f_" + s.replace(".", "_")

    def compile_rule(op, top=False):
        if op in dependencies:
            return
        dependencies.add(op)
        # The only typed argument is the destination of the top-level witness.
        ((pat, body),) = [
            (p, b) for p, b in rules[op] if (p == op + " d:reg , v" if top else ":" not in p)
        ]
        args = pat.split()[1:]
        params = [s.split(":")[0] for s in args if s != ","]
        names = set(params)

        def expr(s):
            def token(x):
                if x in names:
                    return name(x)
                if x.isdecimal():
                    return x + "ULL"
                if x in "fits ( ) , | & == != - + >> << ~".split():
                    return x
                raise ValueError((op, x))

            result = " ".join(token(x) for x in s.split())
            result = re.sub(r"(~ )?(f_\w+) >> (\d+ULL)", r"ashr(\1\2,\3)", result)
            if ">>" in result:
                raise ValueError(s)
            return result

        code = [
            "inline void "
            + name(op)
            + "(Buf& out"
            + "".join(", U " + name(x) for x in params)
            + "){"
        ]
        first = True
        for line in body.splitlines():
            s = line.strip()
            if s.startswith(("note ", "means ")):
                break
            if s.startswith("pat "):
                continue
            if s.startswith("arm"):
                code.append(
                    ("" if first else "} else ")
                    + ("if (" + expr(s[4:]) + ")" if s != "arm" else "")
                    + "{"
                )
                first = False
            elif s.startswith("if "):
                code.append("if (" + expr(s[3:]) + "){")
            elif s == "end":
                code.append("}")
            elif s.startswith("stmt "):
                command, _, rest = s[5:].partition(" ")
                if command == "let":
                    lhs, rhs = rest.split(" = ")
                    code.append("U " + name(lhs) + "=" + expr(rhs) + ";")
                    names.add(lhs)
                elif command == "assert":
                    code.append("if(!(" + expr(rest) + ')) throw std::runtime_error("guard");')
                elif command == "emit":
                    width, *values = rest.split(" , ")
                    for v in values:
                        code.append("out.put(" + width + "," + expr(v) + ");")
                elif command == "pack.start":
                    code.append("U packed=0;")
                elif command == "pack.set":
                    field, v = rest.split(" , ")
                    shift, width = fields[field]
                    code.append(f"packed |= (({expr(v)}) & {(1<<width)-1}ULL)<<{shift};")
                elif command == "pack.emit":
                    code.append("out.put(4,packed);")
                else:
                    compile_rule(command)
                    code.append(name(command) + "(out," + expr(rest) + ");")
            else:
                raise ValueError(s)
        print("\n".join(code + ["}}"]))

    compile_rule(root, True)
    print("inline bool materialize(Buf& out,U dest,U v){")
    symbol = root + "_reg_n"
    if "bytes> " + symbol + "(" in Path(header).read_text():
        print(
            "if(auto bytes=fiat_encoder::"
            + symbol
            + "(static_cast<fiat_encoder::regs::reg>(dest),std::bit_cast<int64_t>(v))){out.copy(*bytes);return true;}"
        )
    print(name(root) + "(out,dest,v);return false;}")


if __name__ == "__main__":
    generate(*sys.argv[1:])
