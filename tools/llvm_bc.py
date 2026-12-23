"""Disassemble raw LLVM bitstreams into editable Fiat fields (no LLVM dependency)."""

import argparse
from collections import defaultdict
from pathlib import Path
import re
import sys

from llvm_spec import SPEC


def names():
    header = (SPEC / "LLVMBitCodes.h").read_text()
    # LLVMBitCodes.h starts application blocks at Bitstream's reserved ID 8.
    block_enum = header.split("enum BlockIDs {")[1].split("}")[0]
    blocks = dict(enumerate(re.findall(r"^  (\w+)", block_enum, re.M), 8))
    blocks[0] = "BLOCKINFO"
    codes = {}
    for block, enum in {
        "MODULE": "ModuleCodes",
        "FUNCTION": "FunctionCodes",
        "CONSTANTS": "ConstantsCodes",
        "TYPE": "TypeCodes",
        "IDENTIFICATION": "IdentificationCodes",
        "VALUE_SYMTAB": "ValueSymtabCodes",
        "PARAMATTR": "AttributeCodes",
        "PARAMATTR_GROUP": "AttributeCodes",
        "METADATA": "MetadataCodes",
        "METADATA_KIND": "MetadataCodes",
        "USELIST": "UseListCodes",
        "SYMTAB": "SymtabCodes",
        "STRTAB": "StrtabCodes",
        "MODULE_STRTAB": "ModulePathSymtabCodes",
        "GLOBALVAL_SUMMARY": "GlobalValueSummarySymtabCodes",
        "FULL_LTO_GLOBALVAL_SUMMARY": "GlobalValueSummarySymtabCodes",
        "OPERAND_BUNDLE_TAGS": "OperandBundleTagCode",
        "SYNC_SCOPE_NAMES": "SyncScopeNameCode",
    }.items():
        body = header.split("enum " + enum + " {")[1].split("}")[0]
        codes[block] = {int(v): k for k, v in re.findall(r"\b([A-Z_0-9]+)\s*=\s*(\d+)", body)}
    return blocks, codes


class Reader:
    def __init__(self, data):
        if data[:4] != b"BC\xc0\xde" or len(data) % 4 or len(data) == 4:
            raise ValueError("expected a raw word-aligned LLVM bitcode stream")
        self.data = data
        self.pos = 32
        self.limit = len(data) * 8
        self.shared = defaultdict(list)
        self.blocks, self.codes = names()
        self.lines = []
        self.depth = 0

    def line(self, s):
        self.lines.append("    " * self.depth + s)

    def bits(self, w):
        if not 1 <= w <= 64 or self.pos + w > self.limit:
            raise ValueError(f"bad field at bit {self.pos}")
        start, shift = divmod(self.pos, 8)
        self.pos += w
        x = int.from_bytes(self.data[start : (self.pos + 7) // 8], "little") >> shift & (
            (1 << w) - 1
        )
        self.line(f"llvm.bits {w}, {x if w<64 else hex(x)}")
        return x

    def vbr(self, w):
        if not 2 <= w <= 32:
            raise ValueError("bad VBR width")
        start = len(self.lines)
        flag = 1 << (w - 1)
        val = 0
        for shift in range(0, 64, w - 1):
            x = self.bits(w)
            val |= (x & (flag - 1)) << shift
            if x < flag:
                if val >= 1 << 64:
                    break
                # Preserve redundant groups, e.g. fixed-length offsets patched by LLVM.
                if w <= 8 and (not shift or x):
                    del self.lines[start:]
                    self.line(f"air.bc.vbr {w}, {hex(val) if val>>63 else val}")
                return val
        raise ValueError("overflowing VBR")

    def align(self):
        n = -self.pos % 32
        if n and not self.bits(n):
            self.lines[-1] = "    " * self.depth + "air.bc.align"

    def definition(self):
        fields = []
        for _ in range(self.vbr(5)):
            if self.bits(1):
                fields.append((0, self.vbr(8)))
            else:
                kind = self.bits(3)
                if kind not in range(1, 6):
                    raise ValueError("unknown abbreviation encoding")
                fields.append((kind, self.vbr(5) if kind in (1, 2) else 0))
        if not fields:
            raise ValueError("invalid abbreviation")
        return fields

    def scalar(self, field):
        kind, width = field
        if kind == 0:
            return width
        if kind == 4:
            return self.bits(6)
        if kind in (1, 2):
            return (self.bits(width) if kind == 1 else self.vbr(width)) if width else 0
        raise ValueError("expected scalar")

    def record(self, fields):
        vals = []
        for i, (kind, w) in enumerate(fields):
            if kind == 3:
                if (
                    i != len(fields) - 2
                    or fields[-1][0] not in (1, 2, 4)
                    or fields[-1] in ((1, 0), (2, 0))
                ):
                    raise ValueError("bad array encoding")
                for _ in range(self.vbr(6)):
                    self.scalar(fields[-1])
                break
            if kind == 5:
                if i != len(fields) - 1:
                    raise ValueError("non-final blob")
                n = self.vbr(6)
                self.align()
                start = self.pos // 8
                self.pos += 8 * n
                if self.pos > self.limit:
                    raise ValueError("truncated blob")
                for j in range(start, start + n, 16):
                    self.line(
                        "emit 1, " + ", ".join(map(str, self.data[j : min(start + n, j + 16)]))
                    )
                self.align()
                break
            vals.append(self.scalar((kind, w)))
        if not vals:
            raise ValueError("missing record ID")
        return vals

    def block(self, bid, width):
        if not 2 <= width <= 32 or self.depth > 64:
            raise ValueError("bad block width/depth")
        local = self.shared[bid].copy()
        target = None
        block = self.blocks.get(bid, str(bid)).split("_BLOCK_ID")[0]
        while self.pos < self.limit:
            mark = len(self.lines)
            code = self.bits(width)
            if code == 1:
                child = self.vbr(8)
                cw = self.vbr(4)
                self.align()
                words = self.bits(32)
                outer = self.limit
                self.limit = self.pos + words * 32
                if self.limit > outer:
                    raise ValueError("block exceeds parent")
                self.lines[mark] += f" ; ENTER {self.blocks.get(child,child)} ({words} words)"
                self.depth += 1
                self.block(child, cw)
                self.depth -= 1
                self.limit = outer
                continue
            if bid is None:
                raise ValueError("expected top-level block")
            if code == 0:
                self.lines[mark] += " ; END " + block
                self.align()
                if self.pos != self.limit:
                    raise ValueError("wrong block length")
                return
            if code == 2:
                self.lines[mark] += " ; DEFINE_ABBREV"
                if bid == 0 and target is None:
                    raise ValueError("missing SETBID")
                (self.shared[target] if bid == 0 else local).append(self.definition())
                continue
            if code == 3:
                vals = [self.vbr(6)]
                for _ in range(self.vbr(6)):
                    vals.append(self.vbr(6))
            elif code - 4 < len(local):
                vals = self.record(local[code - 4])
            else:
                raise ValueError("unknown abbreviation")
            if bid == 0 and vals[0] == 1:
                if len(vals) != 2:
                    raise ValueError("invalid SETBID")
                target = vals[1]
            name = self.codes.get(block, {}).get(vals[0], f"{block} record {vals[0]}")
            self.lines[mark] += f" ; {name} (encoding {code})"
        if bid is not None:
            raise ValueError("missing END_BLOCK")

    def disassemble(self, library):
        self.line(f'include "{library}"')
        self.line("llvm.module")
        self.block(None, 2)
        self.line("llvm.endmodule")
        return "\n".join(self.lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("-o", type=Path)
    parser.add_argument("--library", default=Path(__file__).resolve().parents[1] / "lib/llvm.fi")
    args = parser.parse_args()
    try:
        listing = Reader(args.input.read_bytes()).disassemble(args.library)
        if args.o:
            args.o.write_text(listing)
        else:
            sys.stdout.write(listing)
    except (ValueError, OSError) as e:
        parser.error(str(e))
