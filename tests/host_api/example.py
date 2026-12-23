"""Host API and generator example in Python (docs/HOST_API.md).

Demonstrates three ways to assemble the same program with registered blocks and
higher-level instructions:
  1. Normal engine API (`fiat.assemble`) with an in-memory `read` callback.
  2. Generated model (`--emit-code`) with `fiat.engine.append_source`.
  3. Generated encoder (`--emit-encoder`) with a typed fluent block/instruction builder.

Usage: PYTHONPATH=ports/python:<gen_dir> python3 tests/host_api/example.py
"""
from __future__ import annotations

from pathlib import Path

import fiat
from fiat.engine import append_source, link_program, read_file, run_program
import isa_enc
import isa_model


class SourceBuilder:
    """Builds Fiat source from registered blocks and higher-level instructions."""

    def __init__(self) -> None:
        self.blocks: dict[str, list[str]] = {}
        self.order: list[str] = []

    def block(self, name: str) -> list[str]:
        if name not in self.blocks:
            self.blocks[name] = []
            self.order.append(name)
        return self.blocks[name]

    def render(self, header: str = "") -> str:
        lines = [header] if header else []
        for name in self.order:
            lines.append(f"{name}:")
            lines.extend(f"    {stmt}" for stmt in self.blocks[name])
        return "\n".join(lines) + "\n"


def build_program_source() -> SourceBuilder:
    b = SourceBuilder()
    b.block("entry").extend(["prolog", "ldi r0, 10", "ldi r1, 0"])
    b.block("loop").extend([
        "bz r0, done",
        "add_imm r1, r2, 3",
        "add_imm r0, r2, -1",
        "jr loop",
    ])
    b.block("done").extend(["mov r0, r1", "epilog"])
    return b


def assemble_with_api(isa_path: str) -> bytes:
    src = build_program_source().render(f'include "{isa_path}"')
    return fiat.assemble("main.fi", read=lambda p: src if p == "main.fi" else read_file(p))


def assemble_with_generated_model() -> bytes:
    world, top, over = isa_model.program()
    append_source(world, top, "main.fi", build_program_source().render())
    return run_program(world, top, link_program(world, over))


class BlockBuilder:
    """Fluent instruction builder for one registered block."""

    def __init__(self, ops: list[tuple]) -> None:
        self.ops = ops

    def prolog(self) -> BlockBuilder:
        self.ops.append(("prolog",))
        return self

    def epilog(self) -> BlockBuilder:
        self.ops.append(("epilog",))
        return self

    def ldi(self, dst: str, imm: int) -> BlockBuilder:
        self.ops.append(("ldi", dst, imm))
        return self

    def mov(self, dst: str, src: str) -> BlockBuilder:
        self.ops.append(("mov", dst, src))
        return self

    def add_imm(self, dst: str, tmp: str, imm: int) -> BlockBuilder:
        self.ops.append(("add_imm", dst, tmp, imm))
        return self

    def bz(self, src: str, target: str) -> BlockBuilder:
        self.ops.append(("bz", src, target))
        return self

    def jr(self, target: str) -> BlockBuilder:
        self.ops.append(("jr", target))
        return self


class TypedBlockAssembler:
    """Zero-engine block and higher-level instruction builder over `isa_enc`."""

    def __init__(self) -> None:
        self.blocks: dict[str, list[tuple]] = {}
        self.order: list[str] = []

    def block(self, name: str) -> BlockBuilder:
        if name not in self.blocks:
            self.blocks[name] = []
            self.order.append(name)
        return BlockBuilder(self.blocks[name])

    @staticmethod
    def _encode(op: tuple, at: int, labels: dict[str, int]) -> bytes:
        kind = op[0]
        if kind == "prolog":
            res = isa_enc.prolog()
        elif kind == "epilog":
            res = isa_enc.epilog()
        elif kind == "ldi":
            res = isa_enc.ldi_gpr_n(op[1], op[2])
        elif kind == "mov":
            res = isa_enc.mov_gpr_gpr(op[1], op[2])
        elif kind == "add_imm":
            a = isa_enc.ldi_gpr_n(op[2], op[3])
            b = isa_enc.add_gpr_gpr(op[1], op[2])
            res = None if a is None or b is None else a + b
        elif kind == "bz":
            res = isa_enc.bz_gpr_n(at, op[1], labels[op[2]])
        elif kind == "jr":
            res = isa_enc.jr_n(at, labels[op[1]])
        else:
            raise ValueError(f"unknown op: {kind}")
        assert res is not None
        return res

    def assemble(self) -> bytes:
        labels: dict[str, int] = {name: 0 for name in self.order}
        for _ in range(16):
            next_labels: dict[str, int] = {}
            out = bytearray()
            for name in self.order:
                next_labels[name] = len(out)
                for op in self.blocks[name]:
                    out.extend(self._encode(op, len(out), labels))
            if next_labels == labels:
                return bytes(out)
            labels = next_labels
        raise RuntimeError("block layout did not settle")


def assemble_with_generated_encoder() -> bytes:
    a = TypedBlockAssembler()
    a.block("entry").prolog().ldi("r0", 10).ldi("r1", 0)
    a.block("loop").bz("r0", "done").add_imm("r1", "r2", 3).add_imm("r0", "r2", -1).jr("loop")
    a.block("done").mov("r0", "r1").epilog()
    return a.assemble()


def main() -> None:
    isa_path = str(Path(__file__).with_name("isa.fi"))
    print("api:" + assemble_with_api(isa_path).hex())
    print("model:" + assemble_with_generated_model().hex())
    print("encoder:" + assemble_with_generated_encoder().hex())
    push_id = next(rid for rid, fn in isa_enc.BY_ID.items() if fn is isa_enc.push_gpr)
    print("why:" + (isa_enc.why(push_id, "sp") or ""))


if __name__ == "__main__":
    main()
