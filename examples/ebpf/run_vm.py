#!/usr/bin/env python3
"""Minimal RFC 9669 eBPF VM runner for examples/ebpf/packet_filter_raw.fi."""
import struct, sys

def run_ebpf(code, r1_init):
    m64 = (1 << 64) - 1
    regs = [0] * 11
    regs[1] = r1_init & m64
    stack = bytearray(512)
    regs[10] = 512
    pc = 0
    for _ in range(1000):
        op, rb, off, imm = struct.unpack_from("<BBhi", code, pc)
        dst, src = rb & 0xF, (rb >> 4) & 0xF
        pc += 8
        if op == 0xB7:   regs[dst] = imm & m64
        elif op == 0x05: pc += off * 8
        elif op == 0x25:
            if regs[dst] > (imm & m64): pc += off * 8
        elif op == 0xA5:
            if regs[dst] < (imm & m64): pc += off * 8
        elif op == 0x7B:
            struct.pack_into("<Q", stack, (regs[dst] + off) & m64, regs[src])
        elif op == 0x79:
            regs[dst] = struct.unpack_from("<Q", stack, (regs[src] + off) & m64)[0]
        elif op == 0x95:
            return regs[0]
        else:
            raise RuntimeError(f"unhandled eBPF opcode {op:#x} at pc={pc - 8}")
    raise RuntimeError("eBPF program did not exit")

if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python3 examples/ebpf/run_vm.py <packet_filter.bin>")
    code = open(sys.argv[1], "rb").read()
    assert len(code) % 8 == 0
    cases = [(32, 1), (64, 2), (512, 2), (1500, 2), (1501, 1)]
    for pkt_len, want in cases:
        got = run_ebpf(code, pkt_len)
        assert got == want, f"len={pkt_len}: got {got}, want {want}"
    print(f"ebpf ok: {len(code) // 8} insns, {len(cases)}/5 packet lengths classified")
