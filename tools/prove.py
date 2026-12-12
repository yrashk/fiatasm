#!/usr/bin/env python3
"""Formal SMT bit-vector equivalence prover for Fiat Lira lowering rules (Wave 7, #18).

Checks actual machine code emitted by Fiat for enumerated portable register
operands, shift counts, and sampled constants, offsets and branch targets.
Z3 checks equivalence with Lira over symbolic register values and memory for
each assembled case. The model assumes valid instruction and memory accesses.

Usage:
  python3 tools/prove.py [--arch x64|a64|rv64|all] [--with OVERLAY.fi] [--rule HEAD]
"""
import argparse
from collections import Counter, defaultdict
from itertools import islice, product
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from typing import NamedTuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_FIAT = os.path.join(ROOT, 'build', 'fiat')

# ---- Portable Lira register mappings ----

X64_LIRA = {
    'r0': 7, 'r1': 6, 'r2': 2, 'r3': 1, 'r4': 8, 'r5': 9, 'r6': 0,
    's0': 3, 's1': 5, 's2': 12, 's3': 13, 's4': 14, 'ctx': 15,
}
A64_LIRA = {
    'r0': 0, 'r1': 1, 'r2': 2, 'r3': 3, 'r4': 4, 'r5': 5, 'r6': 6,
    's0': 19, 's1': 20, 's2': 21, 's3': 22, 's4': 23, 'ctx': 28,
}
RV64_LIRA = {
    'r0': 10, 'r1': 11, 'r2': 12, 'r3': 13, 'r4': 14, 'r5': 15, 'r6': 16,
    's0': 18, 's1': 19, 's2': 20, 's3': 21, 's4': 22, 'ctx': 23,
}

# ---- SMT-LIB2 bit-vector helpers ----

def bv64(v):
    return f'#x{v & 0xFFFFFFFFFFFFFFFF:016x}'

def bv8(v):
    return f'#x{v & 0xFF:02x}'

def low_bits(value, bits):
    if bits == 64:
        return value
    return f'((_ zero_extend {64 - bits}) ((_ extract {bits - 1} 0) {value}))'


def sext(val, bits):
    if val & (1 << (bits - 1)):
        return val - (1 << bits)
    return val

def load_le(mem, addr, nbytes):
    parts = [f'(select {mem} (bvadd {addr} {bv64(i)}))' for i in range(nbytes - 1, -1, -1)]
    val = parts[0] if len(parts) == 1 else f'(concat {" ".join(parts)})'
    if nbytes < 8:
        return f'((_ zero_extend {(8 - nbytes) * 8}) {val})'
    return val

def store_le(mem, addr, val, nbytes):
    m = mem
    for i in range(nbytes):
        byte = f'((_ extract {i * 8 + 7} {i * 8}) {val})'
        m = f'(store {m} (bvadd {addr} {bv64(i)}) {byte})'
    return m

class SymState:
    def __init__(self, nregs, sp_reg, zero_reg=None):
        self.regs = {i: (bv64(0) if i == zero_reg else f'init_r{i}') for i in range(nregs)}
        self.sp_reg = sp_reg
        self.zero_reg = zero_reg
        self.mem = 'init_mem'
        self.pc = bv64(0)
        self.cond_pc = None   # if a branch was decoded, SMT expr for next PC
        self.flags = {'zf': 'false', 'sf': 'false', 'of': 'false', 'cf': 'false'}

    def r(self, i):
        return bv64(0) if i == self.zero_reg else self.regs[i]

    def set_r(self, i, expr):
        if i != self.zero_reg:
            self.regs[i] = expr

    def set_sub_flags(self, a, b, bits=64):
        res = low_bits(f'(bvsub {a} {b})', bits)
        self.set_result_flags(res, bits)
        self.flags['cf'] = f'(bvult {a} {b})'  # x86 borrow flag (AArch64 C = !cf)
        sign = bits - 1
        sa = f'((_ extract {sign} {sign}) {a})'
        sb = f'((_ extract {sign} {sign}) {b})'
        sr = f'((_ extract {sign} {sign}) {res})'
        self.flags['of'] = f'(and (not (= {sa} {sb})) (not (= {sa} {sr})))'
        return res

    def set_add_flags(self, a, b, bits=64):
        res = low_bits(f'(bvadd {a} {b})', bits)
        self.set_result_flags(res, bits)
        self.flags['cf'] = f'(bvult {res} {a})'
        sign = bits - 1
        sa = f'((_ extract {sign} {sign}) {a})'
        sb = f'((_ extract {sign} {sign}) {b})'
        sr = f'((_ extract {sign} {sign}) {res})'
        self.flags['of'] = f'(and (= {sa} {sb}) (not (= {sa} {sr})))'
        return res

    def set_result_flags(self, res, bits=64):
        self.flags['zf'] = f'(= {res} {bv64(0)})'
        sign = bits - 1
        self.flags['sf'] = f'(= ((_ extract {sign} {sign}) {res}) #b1)'

    def set_logic_flags(self, res, bits=64):
        self.set_result_flags(res, bits)
        self.flags['cf'] = 'false'
        self.flags['of'] = 'false'

# ---- Native decoders -> symbolic SMT-LIB2 transitions ----

def decode_x64(code, end_pc, origin=0, *, state=None):
    st = state if state is not None else SymState(16, sp_reg=4)
    st.cond_pc = None
    p = 0
    n = len(code)
    while p < n:
        if st.cond_pc is not None:
            raise ValueError('instruction after control transfer')
        prefix16 = code[p] == 0x66
        if prefix16:
            p += 1
        rex = 0
        if 0x40 <= code[p] <= 0x4F:
            rex = code[p]
            p += 1
        rex_w = (rex >> 3) & 1
        rex_r = (rex >> 2) & 1
        rex_x = (rex >> 1) & 1
        rex_b = rex & 1

        op = code[p]
        p += 1
        if prefix16 and (op not in (0x89, 0x8B) or rex_w):
            raise NotImplementedError('x64 operand-size prefix for unsupported form')

        def decode_modrm(pos):
            m = code[pos]
            pos += 1
            mod = (m >> 6) & 3
            reg = ((m >> 3) & 7) | (rex_r << 3)
            rm = (m & 7) | (rex_b << 3)
            if mod == 3:
                return pos, reg, ('reg', rm)
            base = rm
            idx = None
            scale = 1
            sib_present = (rm & 7) == 4
            if sib_present:
                sib = code[pos]
                pos += 1
                scale = 1 << ((sib >> 6) & 3)
                idx_r = ((sib >> 3) & 7) | (rex_x << 3)
                base = (sib & 7) | (rex_b << 3)
                if idx_r != 4:
                    idx = idx_r
            disp = 0
            if mod == 0 and (base & 7) == 5:
                disp = struct.unpack_from('<i', code, pos)[0]
                pos += 4
                if not sib_present:
                    return pos, reg, ('mem', bv64(origin + pos + disp))
                addr = bv64(disp)
                if idx is not None:
                    addr = f'(bvadd {addr} (bvmul {st.r(idx)} {bv64(scale)}))'
                return pos, reg, ('mem', addr)
            elif mod == 1:
                disp = struct.unpack_from('<b', code, pos)[0]
                pos += 1
            elif mod == 2:
                disp = struct.unpack_from('<i', code, pos)[0]
                pos += 4
            addr = st.r(base)
            if idx is not None:
                term = st.r(idx) if scale == 1 else f'(bvmul {st.r(idx)} {bv64(scale)})'
                addr = f'(bvadd {addr} {term})'
            if disp != 0:
                addr = f'(bvadd {addr} {bv64(disp)})'
            return pos, reg, ('mem', addr)

        def read_rm(rm_op, nbytes=8):
            if rm_op[0] == 'reg':
                return low_bits(st.r(rm_op[1]), nbytes * 8)
            return load_le(st.mem, rm_op[1], nbytes)

        def write_rm(rm_op, val, nbytes=8):
            if rm_op[0] == 'reg':
                if nbytes == 4:
                    st.set_r(rm_op[1], f'((_ zero_extend 32) ((_ extract 31 0) {val}))')
                elif nbytes in (1, 2):
                    bits = nbytes * 8
                    st.set_r(rm_op[1], f'(concat ((_ extract 63 {bits}) {st.r(rm_op[1])}) ((_ extract {bits - 1} 0) {val}))')
                else:
                    st.set_r(rm_op[1], val)
            else:
                st.mem = store_le(st.mem, rm_op[1], val, nbytes)

        def cond_expr(cc):
            zf, sf, of, cf = st.flags['zf'], st.flags['sf'], st.flags['of'], st.flags['cf']
            if of is None and cc in (0xC, 0xD, 0xE, 0xF):
                raise NotImplementedError('x64 branch reads undefined shift overflow')
            tbl = {
                0x2: cf, 0x3: f'(not {cf})',
                0x4: zf, 0x5: f'(not {zf})',
                0x6: f'(or {cf} {zf})', 0x7: f'(not (or {cf} {zf}))',
                0xC: f'(not (= {sf} {of}))', 0xD: f'(= {sf} {of})',
                0xE: f'(or {zf} (not (= {sf} {of})))',
                0xF: f'(and (not {zf}) (= {sf} {of}))',
            }
            return tbl[cc]

        if op == 0x90 and not rex:  # NOP
            continue
        elif 0x50 <= op <= 0x57:  # PUSH r64
            r = (op - 0x50) | (rex_b << 3)
            value = st.r(r)
            nsp = f'(bvsub {st.r(4)} {bv64(8)})'
            st.set_r(4, nsp)
            st.mem = store_le(st.mem, nsp, value, 8)
        elif 0x58 <= op <= 0x5F:  # POP r64
            r = (op - 0x58) | (rex_b << 3)
            value = load_le(st.mem, st.r(4), 8)
            st.set_r(4, f'(bvadd {st.r(4)} {bv64(8)})')
            st.set_r(r, value)
        elif 0xB8 <= op <= 0xBF:  # MOV r, imm
            r = (op - 0xB8) | (rex_b << 3)
            if rex_w:
                imm = struct.unpack_from('<Q', code, p)[0]
                p += 8
                st.set_r(r, bv64(imm))
            else:
                imm = struct.unpack_from('<I', code, p)[0]
                p += 4
                st.set_r(r, bv64(imm))  # 32-bit write zero-extends to 64
        elif op == 0xC7:  # MOV r/m64, imm32 (sign-extended)
            p, reg, rm = decode_modrm(p)
            assert reg & 7 == 0
            imm = struct.unpack_from('<i', code, p)[0]
            p += 4
            write_rm(rm, bv64(imm), 8 if rex_w else 4)
        elif op == 0x89:  # MOV r/m, r
            p, reg, rm = decode_modrm(p)
            write_rm(rm, st.r(reg), 8 if rex_w else 2 if prefix16 else 4)
        elif op == 0x8B:  # MOV r, r/m
            p, reg, rm = decode_modrm(p)
            if prefix16:
                write_rm(('reg', reg), read_rm(rm, 2), 2)
            else:
                st.set_r(reg, read_rm(rm, 8 if rex_w else 4))
        elif op == 0x8A:  # MOV r8, r/m8
            p, reg, rm = decode_modrm(p)
            if not rex and (reg >= 4 or rm[0] == 'reg' and rm[1] >= 4):
                raise NotImplementedError('x64 legacy high byte register')
            write_rm(('reg', reg), read_rm(rm, 1), 1)
        elif op == 0x88:  # MOV r/m8, r8
            p, reg, rm = decode_modrm(p)
            if not rex and (reg >= 4 or rm[0] == 'reg' and rm[1] >= 4):
                raise NotImplementedError('x64 legacy high byte register')
            write_rm(rm, st.r(reg), 1)
        elif op == 0x8D:  # LEA
            p, reg, rm = decode_modrm(p)
            if not rex_w or rm[0] != 'mem':
                raise NotImplementedError('x64 LEA form')
            st.set_r(reg, rm[1])
        elif op == 0x85:  # TEST r/m, r
            p, reg, rm = decode_modrm(p)
            nb = 8 if rex_w else 4
            st.set_logic_flags(f'(bvand {read_rm(rm, nb)} {read_rm(("reg", reg), nb)})', nb * 8)
        elif op in (0x01, 0x03, 0x29, 0x2B, 0x21, 0x23, 0x09, 0x0B, 0x31, 0x33, 0x39, 0x3B):
            base = op & 0xFC
            p, reg, rm = decode_modrm(p)
            nb = 8 if rex_w else 4
            to_reg = (op & 2) != 0
            a = read_rm(('reg', reg), nb) if to_reg else read_rm(rm, nb)
            b = read_rm(rm, nb) if to_reg else read_rm(('reg', reg), nb)
            if base == 0x00:
                res = st.set_add_flags(a, b, nb * 8)
            elif base in (0x28, 0x38):
                res = st.set_sub_flags(a, b, nb * 8)
            elif base == 0x20:
                res = f'(bvand {a} {b})'
                st.set_logic_flags(res, nb * 8)
            elif base == 0x08:
                res = f'(bvor {a} {b})'
                st.set_logic_flags(res, nb * 8)
            elif base == 0x30:
                res = bv64(0) if a == b else f'(bvxor {a} {b})'
                st.set_logic_flags(res, nb * 8)
            if base != 0x38:
                if to_reg:
                    write_rm(('reg', reg), res, nb)
                else:
                    write_rm(rm, res, nb)
        elif op in (0x81, 0x83):  # ALU r/m64, imm32/imm8
            if not rex_w:
                raise NotImplementedError('x64 non-64-bit ALU flags')
            p, reg, rm = decode_modrm(p)
            imm = struct.unpack_from('<b' if op == 0x83 else '<i', code, p)[0]
            p += 1 if op == 0x83 else 4
            a = read_rm(rm)
            b = bv64(imm)
            subop = reg & 7
            if subop == 0:
                res = f'(bvadd {a} {b})'; st.set_add_flags(a, b); write_rm(rm, res)
            elif subop == 1:
                res = f'(bvor {a} {b})'; st.set_logic_flags(res); write_rm(rm, res)
            elif subop == 4:
                res = f'(bvand {a} {b})'; st.set_logic_flags(res); write_rm(rm, res)
            elif subop == 5:
                res = f'(bvsub {a} {b})'; st.set_sub_flags(a, b); write_rm(rm, res)
            elif subop == 6:
                res = f'(bvxor {a} {b})'; st.set_logic_flags(res); write_rm(rm, res)
            elif subop == 7:
                st.set_sub_flags(a, b)
            else:
                raise NotImplementedError(f'x64 0x{op:02x} /{subop}')
        elif op in (0x69, 0x6B):  # IMUL r64, r/m64, imm32/imm8
            if not rex_w:
                raise NotImplementedError('x64 non-64-bit IMUL')
            p, reg, rm = decode_modrm(p)
            imm = struct.unpack_from('<b' if op == 0x6B else '<i', code, p)[0]
            p += 1 if op == 0x6B else 4
            st.set_r(reg, f'(bvmul {read_rm(rm, 8)} {bv64(imm)})')
        elif op == 0xC1:  # SHL/SHR/SAR r/m64, imm8
            if not rex_w:
                raise NotImplementedError('x64 non-64-bit shifts')
            p, reg, rm = decode_modrm(p)
            imm = code[p] & 63
            p += 1
            subop = reg & 7
            shifts = {4: 'bvshl', 5: 'bvlshr', 7: 'bvashr'}
            if subop not in shifts:
                raise NotImplementedError(f'x64 C1 /{subop}')
            if imm:
                value = read_rm(rm, 8)
                result = f'({shifts[subop]} {value} {bv64(imm)})'
                write_rm(rm, result, 8)
                st.set_result_flags(result)
                carry_bit = 64 - imm if subop == 4 else imm - 1
                carry = f'(= ((_ extract {carry_bit} {carry_bit}) {value}) #b1)'
                st.flags['cf'] = carry
                overflow = {4: f'(distinct {st.flags["sf"]} {carry})',
                            5: f'(= ((_ extract 63 63) {value}) #b1)', 7: 'false'}
                st.flags['of'] = overflow[subop] if imm == 1 else None
        elif op == 0xF7:  # NOT (/2), NEG (/3), DIV (/6)
            p, reg, rm = decode_modrm(p)
            subop = reg & 7
            if rex_w and subop == 2:  # NOT r/m64
                write_rm(rm, f'(bvnot {read_rm(rm)})')
            elif rex_w and subop == 3:  # NEG r/m64 is 0 - operand.
                write_rm(rm, st.set_sub_flags(bv64(0), read_rm(rm)))
            elif rex_w and subop == 6 and st.r(2) == bv64(0):
                den64 = read_rm(rm, 8)
                num64 = st.r(0)
                st.set_r(0, f'(bvudiv {num64} {den64})')
                st.set_r(2, f'(bvurem {num64} {den64})')
            else:
                raise NotImplementedError(f'x64 F7 /{subop}')
        elif op == 0xEB:  # JMP rel8
            rel = struct.unpack_from('<b', code, p)[0]
            p += 1
            st.cond_pc = bv64(origin + p + rel)
        elif op in (0xE8, 0xE9):  # CALL/JMP rel32
            rel = struct.unpack_from('<i', code, p)[0]
            p += 4
            st.cond_pc = bv64(origin + p + rel)
            if op == 0xE8:
                st.set_r(4, f'(bvsub {st.r(4)} {bv64(8)})')
                st.mem = store_le(st.mem, st.r(4), bv64(origin + p), 8)
        elif op == 0xFF:  # INC (/0), DEC (/1), CALL (/2)
            p, reg, rm = decode_modrm(p)
            subop = reg & 7
            if subop == 2:
                st.cond_pc = read_rm(rm)
                st.set_r(4, f'(bvsub {st.r(4)} {bv64(8)})')
                st.mem = store_le(st.mem, st.r(4), bv64(origin + p), 8)
            elif rex_w and subop in (0, 1):
                a = read_rm(rm)
                cf_old = st.flags['cf']
                if subop == 0:
                    res = f'(bvadd {a} {bv64(1)})'
                    st.set_add_flags(a, bv64(1))
                else:
                    res = f'(bvsub {a} {bv64(1)})'
                    st.set_sub_flags(a, bv64(1))
                st.flags['cf'] = cf_old
                write_rm(rm, res)
            else:
                raise NotImplementedError(f'x64 FF /{subop}')
        elif op == 0xC3:  # RET
            st.cond_pc = load_le(st.mem, st.r(4), 8)
            st.set_r(4, f'(bvadd {st.r(4)} {bv64(8)})')
        elif 0x70 <= op <= 0x7F:  # Jcc rel8
            rel = struct.unpack_from('<b', code, p)[0]
            p += 1
            st.cond_pc = f'(ite {cond_expr(op & 0xF)} {bv64(origin + p + rel)} {bv64(end_pc)})'
        elif op == 0x0F:
            op2 = code[p]
            p += 1
            if op2 == 0xB6:  # MOVZX r64, r/m8
                p, reg, rm = decode_modrm(p)
                if not rex and rm[0] == 'reg' and rm[1] >= 4:
                    raise NotImplementedError('x64 legacy high byte register')
                st.set_r(reg, read_rm(rm, 1))
            elif op2 == 0xAF:  # IMUL r64, r/m64
                if not rex_w:
                    raise NotImplementedError('x64 non-64-bit IMUL')
                p, reg, rm = decode_modrm(p)
                st.set_r(reg, f'(bvmul {st.r(reg)} {read_rm(rm, 8)})')
            elif 0x80 <= op2 <= 0x8F:  # Jcc rel32
                rel = struct.unpack_from('<i', code, p)[0]
                p += 4
                st.cond_pc = f'(ite {cond_expr(op2 & 0xF)} {bv64(origin + p + rel)} {bv64(end_pc)})'
            else:
                raise NotImplementedError(f'x64 0F {op2:02x}')
        else:
            raise NotImplementedError(f'x64 op 0x{op:02x} at {p-1}')
    if st.cond_pc is None:
        st.cond_pc = bv64(end_pc)
    return st

def decode_a64(code, end_pc, origin=0, *, state=None):
    st = state if state is not None else SymState(32, sp_reg=31, zero_reg=None)
    st.cond_pc = None
    skip_final = None
    # In AArch64, reg 31 is SP in load/store/add-imm and XZR in data-processing.
    def r_zr(i):
        return bv64(0) if i == 31 else st.r(i)
    def set_zr(i, expr):
        if i != 31:
            st.set_r(i, expr)

    def a64_cond(cc):
        zf, sf, of, cf = st.flags['zf'], st.flags['sf'], st.flags['of'], st.flags['cf']
        # Note: AArch64 C = !borrow = !cf
        tbl = {
            0x0: zf, 0x1: f'(not {zf})',
            0x2: f'(not {cf})', 0x3: cf,
            0x8: f'(not (or {cf} {zf}))', 0x9: f'(or {cf} {zf})',
            0xA: f'(= {sf} {of})', 0xB: f'(not (= {sf} {of}))',
            0xC: f'(and (not {zf}) (= {sf} {of}))',
            0xD: f'(or {zf} (not (= {sf} {of})))',
        }
        return tbl[cc]

    for off in range(0, len(code), 4):
        w = struct.unpack_from('<I', code, off)[0]
        if st.cond_pc is not None or skip_final is not None and w & 0xFC000000 != 0x14000000:
            raise ValueError('unsupported AArch64 control flow')
        rd = w & 31
        rn = (w >> 5) & 31
        rm = (w >> 16) & 31
        if w == 0xD503201F:  # NOP
            continue
        elif (w & 0x9F000000) == 0x10000000:  # ADR
            imm = sext(((w >> 3) & 0x1FFFFC) | ((w >> 29) & 3), 21)
            set_zr(rd, bv64(origin + off + imm))
        elif (w & 0x7F800000) == 0x52800000:  # MOVZ (64/32)
            hw = (w >> 21) & 3
            if not w >> 31 and hw >= 2:
                raise ValueError('invalid 32-bit move-wide shift')
            imm = (w >> 5) & 0xFFFF
            set_zr(rd, bv64(imm << (hw * 16)))
        elif (w & 0x7F800000) == 0x12800000:  # MOVN (64/32)
            sf = (w >> 31) & 1
            hw = (w >> 21) & 3
            if not sf and hw >= 2:
                raise ValueError('invalid 32-bit move-wide shift')
            imm = (w >> 5) & 0xFFFF
            val = (~(imm << (hw * 16))) & (0xFFFFFFFFFFFFFFFF if sf else 0xFFFFFFFF)
            set_zr(rd, bv64(val))
        elif (w & 0xFF800000) == 0xF2800000:  # MOVK (64)
            hw = (w >> 21) & 3
            imm = (w >> 5) & 0xFFFF
            mask = ~(0xFFFF << (hw * 16)) & 0xFFFFFFFFFFFFFFFF
            set_zr(rd, f'(bvor (bvand {r_zr(rd)} {bv64(mask)}) {bv64(imm << (hw * 16))})')
        elif (w & 0xFF800000) == 0x91000000:  # ADD Xd, Xn, imm12 (SP-aware)
            sh = 12 if ((w >> 22) & 1) else 0
            imm = ((w >> 10) & 0xFFF) << sh
            st.set_r(rd, f'(bvadd {st.r(rn)} {bv64(imm)})')
        elif (w & 0xFF800000) == 0xD1000000:  # SUB Xd, Xn, imm12 (SP-aware)
            sh = 12 if ((w >> 22) & 1) else 0
            imm = ((w >> 10) & 0xFFF) << sh
            st.set_r(rd, f'(bvsub {st.r(rn)} {bv64(imm)})')
        elif (w & 0xFF800000) == 0xF1000000:  # SUBS Xd, Xn, imm12
            sh = 12 if ((w >> 22) & 1) else 0
            imm = ((w >> 10) & 0xFFF) << sh
            a, b = st.r(rn), bv64(imm)
            st.set_sub_flags(a, b)
            set_zr(rd, f'(bvsub {a} {b})')
        elif (w & 0xFF200000) == 0x8B000000:  # ADD Xd, Xn, Xm {, shift #imm6}
            sh_t = (w >> 22) & 3
            imm6 = (w >> 10) & 63
            rhs = r_zr(rm)
            if imm6 != 0:
                if sh_t == 0: rhs = f'(bvshl {rhs} {bv64(imm6)})'
                elif sh_t == 1: rhs = f'(bvlshr {rhs} {bv64(imm6)})'
                elif sh_t == 2: rhs = f'(bvashr {rhs} {bv64(imm6)})'
                else: raise NotImplementedError(f'a64 ADD shift {sh_t}')
            set_zr(rd, f'(bvadd {r_zr(rn)} {rhs})')
        elif (w & 0xFFE0FC00) == 0xCB000000:  # SUB Xd, Xn, Xm
            set_zr(rd, f'(bvsub {r_zr(rn)} {r_zr(rm)})')
        elif (w & 0xFFE0FC00) in (0x0B000000, 0x4B000000):  # ADD/SUB Wd, Wn, Wm
            op = 'bvsub' if w & 0x40000000 else 'bvadd'
            set_zr(rd, low_bits(f'({op} {r_zr(rn)} {r_zr(rm)})', 32))
        elif (w & 0xFFE0FC00) == 0xEB000000:  # SUBS Xd, Xn, Xm (CMP when rd=31)
            a, b = r_zr(rn), r_zr(rm)
            st.set_sub_flags(a, b)
            set_zr(rd, f'(bvsub {a} {b})')
        elif (w & 0xFFE0FC00) == 0x8A000000:  # AND Xd, Xn, Xm
            set_zr(rd, f'(bvand {r_zr(rn)} {r_zr(rm)})')
        elif (w & 0xFFE0FC00) == 0xEA000000:  # ANDS Xd, Xn, Xm (TST when rd=31)
            res = f'(bvand {r_zr(rn)} {r_zr(rm)})'
            st.set_logic_flags(res)
            st.flags['cf'] = 'true'  # NZCV.C is zero, the model stores its complement.
            set_zr(rd, res)
        elif (w & 0xFFE0FC00) == 0xAA000000:  # ORR Xd, Xn, Xm (MOV when rn=31)
            set_zr(rd, f'(bvor {r_zr(rn)} {r_zr(rm)})')
        elif (w & 0xFFE0FC00) == 0xAA200000:  # ORN Xd, Xn, Xm (MVN when rn=31)
            set_zr(rd, f'(bvor {r_zr(rn)} (bvnot {r_zr(rm)}))')
        elif (w & 0xFFE0FC00) == 0xCA000000:  # EOR Xd, Xn, Xm
            set_zr(rd, f'(bvxor {r_zr(rn)} {r_zr(rm)})')
        elif (w & 0xFF800000) in (0x92000000, 0xB2000000, 0xD2000000):  # AND/ORR/EOR imm (64-bit)
            N = (w >> 22) & 1
            immr = (w >> 16) & 63
            imms = (w >> 10) & 63
            assert N == 1, f'a64 logical imm N={N} unsupported'
            ones = (1 << (imms + 1)) - 1
            imm = ((ones >> immr) | ((ones << (64 - immr)) & 0xFFFFFFFFFFFFFFFF)) & 0xFFFFFFFFFFFFFFFF
            opc_hi = w & 0xFF800000
            if opc_hi == 0x92000000:
                st.set_r(rd, f'(bvand {r_zr(rn)} {bv64(imm)})')
            elif opc_hi == 0xB2000000:
                st.set_r(rd, f'(bvor {r_zr(rn)} {bv64(imm)})')
            else:
                st.set_r(rd, f'(bvxor {r_zr(rn)} {bv64(imm)})')
        elif (w & 0xFFE0FC00) == 0x9B007C00:  # MUL Xd, Xn, Xm
            set_zr(rd, f'(bvmul {r_zr(rn)} {r_zr(rm)})')
        elif (w & 0xFFE08000) == 0x9B000000:  # MADD Xd, Xn, Xm, Xa
            ra = (w >> 10) & 31
            set_zr(rd, f'(bvadd {r_zr(ra)} (bvmul {r_zr(rn)} {r_zr(rm)}))')
        elif (w & 0xFFE08000) == 0x9B008000:  # MSUB Xd, Xn, Xm, Xa
            ra = (w >> 10) & 31
            set_zr(rd, f'(bvsub {r_zr(ra)} (bvmul {r_zr(rn)} {r_zr(rm)}))')
        elif (w & 0xFFE0FC00) == 0x9AC00800:  # UDIV Xd, Xn, Xm
            divisor = r_zr(rm)
            set_zr(rd, f'(ite (= {divisor} {bv64(0)}) {bv64(0)} (bvudiv {r_zr(rn)} {divisor}))')
        elif (w & 0xFFC00000) == 0xD3400000:  # UBFM (LSL / LSR)
            immr = (w >> 16) & 63
            imms = (w >> 10) & 63
            if imms == 63:  # LSR immr
                set_zr(rd, f'(bvlshr {r_zr(rn)} {bv64(immr)})')
            elif imms + 1 == immr:  # LSL (64 - immr)
                set_zr(rd, f'(bvshl {r_zr(rn)} {bv64(64 - immr)})')
            elif immr == 0 and imms == 31:  # Extract the low 32 bits and zero-extend.
                set_zr(rd, f'((_ zero_extend 32) ((_ extract 31 0) {r_zr(rn)}))')
            else:
                raise NotImplementedError(f'a64 UBFM immr={immr} imms={imms}')
        elif (w & 0xFFFF0000) == 0xB3400000:  # BFM Xd, Xn, #0, #imms
            mask = (1 << (((w >> 10) & 63) + 1)) - 1
            set_zr(rd, f'(bvor (bvand {r_zr(rd)} {bv64(~mask)}) (bvand {r_zr(rn)} {bv64(mask)}))')
        elif (w & 0xFFC00000) == 0x93400000:  # SBFM (ASR)
            immr = (w >> 16) & 63
            imms = (w >> 10) & 63
            assert imms == 63
            set_zr(rd, f'(bvashr {r_zr(rn)} {bv64(immr)})')
        elif (w & 0x3F800000) == 0x39000000 or (w & 0x3FA00C00) == 0x38000000:
            # LDR/STR scaled unsigned offset or LDUR/STUR signed byte offset.
            nb = 1 << (w >> 30)
            imm = ((w >> 10) & 0xFFF) * nb if w & (1 << 24) else sext((w >> 12) & 0x1FF, 9)
            addr = f'(bvadd {st.r(rn)} {bv64(imm)})'
            if w & (1 << 22):
                set_zr(rd, load_le(st.mem, addr, nb))
            else:
                st.mem = store_le(st.mem, addr, r_zr(rd), nb)
        elif (w & 0xFFC00000) == 0xA9400000:  # LDP Xt1, Xt2, [Xn, #simm7*8]
            simm = sext((w >> 15) & 0x7F, 7) * 8
            rt2 = (w >> 10) & 31
            base = st.r(rn)
            set_zr(rd, load_le(st.mem, f'(bvadd {base} {bv64(simm)})', 8))
            set_zr(rt2, load_le(st.mem, f'(bvadd {base} {bv64(simm + 8)})', 8))
        elif (w & 0xFFC00000) == 0xA9000000:  # STP Xt1, Xt2, [Xn, #simm7*8]
            simm = sext((w >> 15) & 0x7F, 7) * 8
            rt2 = (w >> 10) & 31
            base = st.r(rn)
            st.mem = store_le(st.mem, f'(bvadd {base} {bv64(simm)})', r_zr(rd), 8)
            st.mem = store_le(st.mem, f'(bvadd {base} {bv64(simm + 8)})', r_zr(rt2), 8)
        elif (w & 0xFFE00C00) == 0xF8000C00:  # STR Xt, [Xn, #simm9]! (pre-index)
            simm = sext((w >> 12) & 0x1FF, 9)
            naddr = f'(bvadd {st.r(rn)} {bv64(simm)})'
            st.set_r(rn, naddr)
            st.mem = store_le(st.mem, naddr, r_zr(rd), 8)
        elif (w & 0x3FA00C00) == 0x38000400:  # LDR/STR post-index
            nb = 1 << (w >> 30)
            simm = sext((w >> 12) & 0x1FF, 9)
            addr = st.r(rn)
            if w & (1 << 22):
                set_zr(rd, load_le(st.mem, addr, nb))
            else:
                st.mem = store_le(st.mem, addr, r_zr(rd), nb)
            st.set_r(rn, f'(bvadd {addr} {bv64(simm)})')
        elif (w & 0x7C000000) == 0x14000000:  # B/BL imm26
            rel = sext(w & 0x3FFFFFF, 26) * 4
            target = bv64(origin + off + rel)
            if w >> 31:
                st.set_r(30, bv64(origin + off + 4))
            st.cond_pc = target if skip_final is None else f'(ite {skip_final} {bv64(end_pc)} {target})'
        elif (w & 0xFF000010) == 0x54000000:  # B.cond imm19
            rel = sext((w >> 5) & 0x7FFFF, 19) * 4
            cc = w & 0xF
            target = origin + off + rel
            if off + 8 == len(code) and target == end_pc:
                skip_final = a64_cond(cc)
            else:
                st.cond_pc = f'(ite {a64_cond(cc)} {bv64(target)} {bv64(end_pc)})'
        elif (w & 0xFE000000) == 0xB4000000:  # CBZ/CBNZ (64-bit)
            rel = sext((w >> 5) & 0x7FFFF, 19) * 4
            test = 'distinct' if w & (1 << 24) else '='
            branch = f'({test} {r_zr(rd)} {bv64(0)})'
            target = origin + off + rel
            if off + 8 == len(code) and target == end_pc:
                skip_final = branch
            else:
                st.cond_pc = f'(ite {branch} {bv64(target)} {bv64(end_pc)})'
        elif (w & 0xFFFFFC1F) in (0xD63F0000, 0xD65F0000):  # BLR/RET
            st.cond_pc = r_zr(rn)
            if w & 0x00200000:
                st.set_r(30, bv64(origin + off + 4))
        else:
            raise NotImplementedError(f'a64 word 0x{w:08x} at {off}')
    if st.cond_pc is None:
        st.cond_pc = bv64(end_pc)
    return st

def decode_rv64(code, end_pc, origin=0):
    st = SymState(32, sp_reg=2, zero_reg=0)
    skip_final = None
    for off in range(0, len(code), 4):
        w = struct.unpack_from('<I', code, off)[0]
        opc = w & 0x7F
        rd = (w >> 7) & 31
        f3 = (w >> 12) & 7
        rs1 = (w >> 15) & 31
        rs2 = (w >> 20) & 31
        f7 = (w >> 25) & 0x7F
        if st.cond_pc is not None or skip_final is not None and (opc != 0x6F or rd != 0):
            raise ValueError('unsupported RISC-V control flow')
        if opc in (0x17, 0x37):  # AUIPC/LUI
            imm = sext(w & 0xFFFFF000, 32)
            st.set_r(rd, bv64(imm if opc == 0x37 else origin + off + imm))
        elif opc == 0x13:  # OP-IMM
            imm = sext((w >> 20) & 0xFFF, 12)
            if f3 == 0:
                st.set_r(rd, f'(bvadd {st.r(rs1)} {bv64(imm)})')
            elif f3 == 4:
                st.set_r(rd, f'(bvxor {st.r(rs1)} {bv64(imm)})')
            elif f3 == 6:
                st.set_r(rd, f'(bvor {st.r(rs1)} {bv64(imm)})')
            elif f3 == 7:
                st.set_r(rd, f'(bvand {st.r(rs1)} {bv64(imm)})')
            elif f3 == 1:
                sh = (w >> 20) & 63
                st.set_r(rd, f'(bvshl {st.r(rs1)} {bv64(sh)})')
            elif f3 == 5:
                sh = (w >> 20) & 63
                if (w >> 30) & 1:
                    st.set_r(rd, f'(bvashr {st.r(rs1)} {bv64(sh)})')
                else:
                    st.set_r(rd, f'(bvlshr {st.r(rs1)} {bv64(sh)})')
            else:
                raise NotImplementedError(f'rv64 OP-IMM f3={f3}')
        elif opc == 0x33:  # OP
            a, b = st.r(rs1), st.r(rs2)
            if f7 == 0x00 and f3 == 0: st.set_r(rd, f'(bvadd {a} {b})')
            elif f7 == 0x20 and f3 == 0: st.set_r(rd, f'(bvsub {a} {b})')
            elif f7 == 0x00 and f3 == 4: st.set_r(rd, f'(bvxor {a} {b})')
            elif f7 == 0x00 and f3 == 6: st.set_r(rd, f'(bvor {a} {b})')
            elif f7 == 0x00 and f3 == 7: st.set_r(rd, f'(bvand {a} {b})')
            elif f7 == 0x01 and f3 == 0: st.set_r(rd, f'(bvmul {a} {b})')
            elif f7 == 0x01 and f3 == 5: st.set_r(rd, f'(bvudiv {a} {b})')
            elif f7 == 0x01 and f3 == 7: st.set_r(rd, f'(bvurem {a} {b})')
            else:
                raise NotImplementedError(f'rv64 OP f7={f7:02x} f3={f3}')
        elif opc == 0x03:  # LOAD
            imm = sext((w >> 20) & 0xFFF, 12)
            addr = f'(bvadd {st.r(rs1)} {bv64(imm)})'
            nb = {3: 8, 6: 4, 4: 1}[f3]
            st.set_r(rd, load_le(st.mem, addr, nb))
        elif opc == 0x23:  # STORE
            imm = sext(((w >> 25) << 5) | ((w >> 7) & 0x1F), 12)
            addr = f'(bvadd {st.r(rs1)} {bv64(imm)})'
            nb = {3: 8, 2: 4, 0: 1}[f3]
            st.mem = store_le(st.mem, addr, st.r(rs2), nb)
        elif opc == 0x6F:  # JAL
            imm = (
                (((w >> 31) & 1) << 20)
                | (((w >> 12) & 0xFF) << 12)
                | (((w >> 20) & 1) << 11)
                | (((w >> 21) & 0x3FF) << 1)
            )
            rel = sext(imm, 21)
            st.set_r(rd, bv64(origin + off + 4))
            target = bv64(origin + off + rel)
            st.cond_pc = target if skip_final is None else f'(ite {skip_final} {bv64(end_pc)} {target})'
        elif opc == 0x67 and f3 == 0:  # JALR
            imm = sext(w >> 20, 12)
            st.cond_pc = f'(bvand (bvadd {st.r(rs1)} {bv64(imm)}) {bv64(-2)})'
            st.set_r(rd, bv64(origin + off + 4))
        elif opc == 0x63:  # BRANCH
            imm = (
                (((w >> 31) & 1) << 12)
                | (((w >> 7) & 1) << 11)
                | (((w >> 25) & 0x3F) << 5)
                | (((w >> 8) & 0xF) << 1)
            )
            rel = sext(imm, 13)
            a, b = st.r(rs1), st.r(rs2)
            cmp_map = {
                0: f'(= {a} {b})', 1: f'(not (= {a} {b}))',
                4: f'(bvslt {a} {b})', 5: f'(bvsge {a} {b})',
                6: f'(bvult {a} {b})', 7: f'(bvuge {a} {b})',
            }
            target = origin + off + rel
            if off + 8 == len(code) and target == end_pc:
                skip_final = cmp_map[f3]
            else:
                st.cond_pc = f'(ite {cmp_map[f3]} {bv64(target)} {bv64(end_pc)})'
        else:
            raise NotImplementedError(f'rv64 opc 0x{opc:02x} at {off}')
    if st.cond_pc is None:
        st.cond_pc = bv64(end_pc)
    return st

ARCH_INFO = {
    'x64':  (X64_LIRA,  decode_x64,  16, 4,  8),
    'a64':  (A64_LIRA,  decode_a64,  32, 31, 16),
    'rv64': (RV64_LIRA, decode_rv64, 32, 2,  16),
}


def call_boundary(decode, code, start, stride=1):
    """Decode through an out-of-line transfer in a call with an inline continuation."""
    for size in range(stride, len(code) + 1, stride):
        try:
            state = decode(code[:size], start + size, start)
        except (ValueError, NotImplementedError, IndexError, KeyError, struct.error):
            continue
        if state.cond_pc != bv64(start + size):
            return size, state
    raise ValueError('call lowering has no out-of-line control transfer')


# ---- Independent Lira specification and proof inputs ----

ALU = dict(zip(('add', 'sub', 'and', 'or', 'xor', 'mul'),
               ('bvadd', 'bvsub', 'bvand', 'bvor', 'bvxor', 'bvmul')))
COMPARE = dict(zip(('jeq', 'jne', 'jlt', 'jge', 'jle', 'jgt', 'jb', 'jae'),
                   ('=', 'distinct', 'bvslt', 'bvsge', 'bvsle', 'bvsgt', 'bvult', 'bvuge')))
SHIFTS = dict(zip(('shl', 'shr', 'sar'), ('bvshl', 'bvlshr', 'bvashr')))
LOAD = {'ld': 8, 'ld4': 4, 'ld1': 1}
STORE = {'st': 8, 'st4': 4, 'st1': 1}
LINK = {'a64': 30, 'rv64': 1}
SAVED = {
    'x64': (3, 5, 12, 13, 14, 15),
    'a64': (30, 19, 20, 21, 22, 23, 28),
    'rv64': (1, 18, 19, 20, 21, 22, 23),
}
IMMEDIATES = (
    -(1 << 63), -(1 << 32), -(1 << 31) - 1, -(1 << 31), -65537, -65536,
    -4096, -2049, -2048, -129, -128, -1, 0, 1, 127, 128, 2047, 2048,
    4095, 4096, 65535, 65536, (1 << 31) - 2049, (1 << 31) - 2048,
    (1 << 31) - 1, 1 << 31, (1 << 32) - 1, 1 << 32, 0x123456789ABCDEF0,
    (1 << 63) - 1,
)
OFFSETS = (-40000, -2049, -2048, -257, -256, -129, -128, -1, 0, 1, 8,
           127, 128, 255, 256, 2047, 2048, 4095, 4096, 16380, 16384, 32760, 32768, 40000)
SHORT_TARGETS = (-128, 32, 128)
FAR_TARGET = {'x64': 512, 'a64': 1 << 21, 'rv64': 8192}

# Host services need a contract for code outside the assembled instruction.
SYSCALLS = ('sys.read', 'sys.write', 'sys.close', 'sys.exit', 'sys.open', 'sys.mmap')


def inputs(arch):
    regs = ARCH_INFO[arch][0]
    for op in (*ALU, 'div', 'rem', 'mov'):
        for dst, src in product(regs, repeat=2):
            yield op, (dst, src)
    for op in ('set', *ALU):
        for dst, imm in product(regs, IMMEDIATES):
            yield op, (dst, imm)
    for op in (*LOAD, *STORE):
        offsets = OFFSETS + (-(1 << 40), 1 << 40)
        pair_offsets = (0, -1, 40000)
        if arch == 'x64':
            offsets += (-(1 << 31) - 1, -(1 << 31), (1 << 31) - 1, 1 << 31)
            pair_offsets += (1 << 40,)
        # All register pairs in each addressing form, plus boundary offsets.
        for dst, base in product(regs, repeat=2):
            for off in pair_offsets:
                yield op, (dst, base, off)
        for off in offsets:
            if off not in pair_offsets:
                yield op, ('r0', 'r1', off)
    for op in SHIFTS:
        for dst, count in product(regs, range(1, 64)):
            yield op, (dst, count)
    for op in COMPARE:
        for lhs, rhs in product(regs, regs):
            for delta in (32, -FAR_TARGET[arch], FAR_TARGET[arch]):
                yield op, (lhs, rhs, delta)
        for rhs in IMMEDIATES:
            for lhs in regs:
                yield op, (lhs, rhs, 32)
            yield op, ('r0', rhs, FAR_TARGET[arch])
    for op in ('push', 'pop', 'getsp', 'callr'):
        for reg in regs:
            yield op, (reg,)
    for op in ('lea', 'jmp', 'call'):
        deltas = SHORT_TARGETS + (-FAR_TARGET[arch], FAR_TARGET[arch])
        if op == 'lea':
            if arch == 'a64':
                deltas = SHORT_TARGETS + (-(1 << 20), (1 << 20) - 1, -1, 1)
            elif arch == 'rv64':
                deltas += (-0x80000801, -0x80000800, -0x800007ff, 0x7ffff7ff, 0x7ffff800, 0x80000000,
                           -(1 << 40), 1 << 40)
            for reg, delta in product(regs, deltas):
                yield op, (reg, delta)
        else:
            for delta in deltas:
                yield op, (delta,)
    for op in ('begin', 'return', 'c.enter', 'c.leave', 'c.ret0'):
        yield op, ()


def statement(op, args, label):
    if op in LOAD:
        dst, base, off = args
        return f'{op} {dst}, [{base} + {off}]'
    if op in STORE:
        src, base, off = args
        return f'{op} [{base} + {off}], {src}'
    if op in COMPARE or op in ('lea', 'jmp', 'call'):
        args = (*args[:-1], f'{label} + {args[-1]}')
    return ' '.join((op, ', '.join(map(str, args)))).rstrip()


def expected(arch, op, args, origin, end):
    regs, _, _, sp_id, slot = ARCH_INFO[arch]
    init = 'init_mem'
    mem = init
    sp = f'init_r{sp_id}'
    next_pc = bv64(end)
    writes = {}
    assumes = []

    def value(arg):
        return f'init_r{regs[arg]}' if isinstance(arg, str) else bv64(arg)

    if op in ALU or op in SHIFTS:
        dst, rhs = args
        smt_op = (ALU | SHIFTS)[op]
        writes[regs[dst]] = f'({smt_op} {value(dst)} {value(rhs)})'
    elif op in ('set', 'mov'):
        dst, rhs = args
        writes[regs[dst]] = value(rhs)
    elif op in ('div', 'rem'):
        dst, src = args
        a, b = value(dst), value(src)
        quotient = f'(bvudiv {a} {b})'
        assumes.append(f'(distinct {b} {bv64(0)})')
        if arch == 'a64':
            # Lira leaves division by zero undefined. Use UDIV's totalization
            # there so the solver can cancel identical division terms.
            quotient = f'(ite (= {b} {bv64(0)}) {bv64(0)} {quotient})'
        # For b != 0, floor(a/b)*b <= a < 2^64, so neither the product
        # nor the subtraction wraps. Euclidean division gives the remainder.
        writes[regs[dst]] = (quotient if op == 'div'
                            else f'(bvsub {a} (bvmul {quotient} {b}))' if arch == 'a64'
                            else f'(bvurem {a} {b})')
    elif op in LOAD or op in STORE:
        reg, base, off = args
        addr = f'(bvadd {value(base)} {bv64(off)})'
        if op in LOAD:
            writes[regs[reg]] = load_le(init, addr, LOAD[op])
        else:
            mem = store_le(init, addr, value(reg), STORE[op])
    elif op in COMPARE:
        a, b, delta = args
        test = f'({COMPARE[op]} {value(a)} {value(b)})'
        next_pc = f'(ite {test} {bv64(origin + delta)} {bv64(end)})'
    elif op == 'lea':
        dst, delta = args
        writes[regs[dst]] = bv64(origin + delta)
    elif op == 'getsp':
        writes[regs[args[0]]] = sp
    elif op == 'jmp':
        next_pc = bv64(origin + args[0])
    elif op in ('call', 'callr'):
        next_pc = bv64(origin + args[0]) if op == 'call' else value(args[0])
        # JALR clears bit 0. Portable code pointers are instruction-aligned.
        if arch == 'rv64' and op == 'callr':
            assumes.append(f'(= (bvand {next_pc} {bv64(3)}) {bv64(0)})')
        if arch == 'x64':
            writes[sp_id] = f'(bvsub {sp} {bv64(slot)})'
            mem = store_le(mem, writes[sp_id], bv64(end), 8)
        else:
            writes[LINK[arch]] = bv64(end)
    elif op in ('push', 'begin', 'c.enter'):
        saved = (regs[args[0]],) if op == 'push' else SAVED[arch] if op == 'c.enter' else (
            () if arch == 'x64' else (LINK[arch],))
        for i, reg in enumerate(saved, 1):
            writes[sp_id] = f'(bvsub {sp} {bv64(i * slot)})'
            mem = store_le(mem, writes[sp_id], f'init_r{reg}', 8)
        if op == 'c.enter':
            writes[regs['ctx']] = value('r0')
    elif op in ('pop', 'return', 'c.leave', 'c.ret0'):
        saved = (regs[args[0]],) if op == 'pop' else tuple(reversed(SAVED[arch])) if op == 'c.leave' else (
            (LINK[arch],) if op == 'return' and arch != 'x64' else ())
        for i, reg in enumerate(saved):
            writes[reg] = load_le(init, f'(bvadd {sp} {bv64(i * slot)})', 8)
        count = len(saved)
        if op != 'pop':
            if arch == 'x64':
                next_pc = load_le(init, f'(bvadd {sp} {bv64(count * slot)})', 8)
                count += 1
                if op in ('c.leave', 'c.ret0'):
                    writes[0] = value('r0')
            else:
                next_pc = writes.get(LINK[arch], f'init_r{LINK[arch]}')
                if arch == 'rv64':
                    assumes.append(f'(= (bvand {next_pc} {bv64(3)}) {bv64(0)})')
        if count:
            writes[sp_id] = f'(bvadd {sp} {bv64(count * slot)})'
    else:
        raise ValueError(f'no Lira semantics for {op}')
    return writes, mem, next_pc, assumes


# ---- Assemble batches, pair actual bytes with SMT queries, and trace coverage ----

def assemble_programs(library, programs, fiat, overlay=None, trace=False):
    lines = [f'include "{library}"']
    source_lines = []
    for index, program in enumerate(programs):
        label = f'proof{index}'
        lines.append(f'{label}:')
        source_lines.append(len(lines) + 1)
        lines.extend(program.splitlines())
    lines.append('proof_end:')
    with tempfile.TemporaryDirectory() as td:
        source, binary, names, events = (Path(td, name) for name in ('proof.fi', 'out', 'names', 'trace'))
        source.write_text('\n'.join(lines) + '\n')
        cmd = [fiat, '--names', names]
        if trace:
            cmd += ['--trace', events]
        if overlay:
            cmd += ['--with', overlay]
        result = subprocess.run([*cmd, source, binary], capture_output=True, text=True)
        if result.returncode:
            raise ValueError(result.stderr.strip() or result.stdout.strip())
        offsets = {}
        with names.open() as file:
            for line in file:
                name, value, *_ = line.split()
                if name.startswith('proof'):
                    offsets[name] = int(value)
        raw = binary.read_bytes()
        # Count only the final settling round. Earlier rounds may speculate on arms.
        coverage = defaultdict(set)
        if trace:
            index_by_line = {line: i for i, line in enumerate(source_lines)}
            parents = {}
            round_number = 0
            with events.open() as file:
                for line in file:
                    ev = json.loads(line)
                    if ev['round'] != round_number:
                        round_number = ev['round']
                        parents.clear()
                        coverage.clear()
                    if ev['kind'] == 'cell':
                        if ev['file'] == str(source) and ev['line'] in index_by_line:
                            parents[ev['id']] = index_by_line[ev['line']]
                    elif ev['parent'] in parents:
                        index = parents[ev['parent']]
                        parents[ev['id']] = index
                        coverage[index].add((ev['file'], ev['line'], ev['arm']))
    starts = [offsets[f'proof{i}'] for i in range(len(programs))] + [offsets['proof_end']]
    return [(raw[start:end], start, coverage[i])
            for i, (start, end) in enumerate(zip(starts, starts[1:]))]


def assemble(arch, statements, fiat, overlay=None, trace=False):
    programs = [statement(op, args, f'proof{i}') for i, (op, args) in enumerate(statements)]
    return assemble_programs(Path(ROOT, 'lib', f'lira-{arch}.fi'), programs, fiat, overlay, trace)


def mismatch(arch, op, args, code, origin):
    _, decode, _, _, _ = ARCH_INFO[arch]
    end = origin + len(code)
    st = decode(code, end, origin)
    return state_mismatch(arch, st, expected(arch, op, args, origin, end),
                          watch_link=True, allow_spills=arch == 'x64' and op in ('div', 'rem'))


def state_mismatch(arch, st, want_state, watch_link=False, allow_spills=False):
    regs, _, _, sp, _ = ARCH_INFO[arch]
    writes, mem, next_pc, assumes = want_state
    watched = set(regs.values()) | {sp} | writes.keys()
    if watch_link and arch in LINK:
        watched.add(LINK[arch])
    checks = [(st.r(reg), writes.get(reg, f'init_r{reg}')) for reg in sorted(watched)]
    if allow_spills:
        # Allow exactly the two spill slots immediately below the incoming SP.
        assumes = [*assumes, f'(bvuge (bvsub probe_addr (bvsub init_r{sp} {bv64(16)})) {bv64(16)})']
        checks.append((f'(select {st.mem} probe_addr)', f'(select {mem} probe_addr)'))
    else:
        checks.append((st.mem, mem))
    checks.append((st.cond_pc, next_pc))
    diffs = [f'(distinct {actual} {want})' for actual, want in checks if actual != want]
    if not diffs:
        return 'false'
    return f'(and true {" ".join(assumes)} (or false {" ".join(diffs)}))'


def prove_case(arch, asm_str, spec_fn, fiat=DEFAULT_FIAT, overlay=None, preamble=''):
    """Check one optimizer case, including bootstrap assembly and a source preamble."""
    regs, decode, _, sp, _ = ARCH_INFO[arch]
    library = Path(ROOT, 'lib', f'lira-{arch}.fi')
    with tempfile.TemporaryDirectory() as td:
        source, binary = Path(td, 'case.fi'), Path(td, 'out')
        source.write_text(f'include "{library}"\n{preamble}{asm_str}\nemit 4, 0\ntarget:\n')
        cmd = [fiat, '--with', overlay] if overlay else [fiat]
        result = subprocess.run([*cmd, source, binary], capture_output=True, text=True)
        if result.returncode:
            return False, f'assemble error: {result.stderr.strip() or result.stdout.strip()}'
        code = binary.read_bytes()[:-4]
    try:
        st = decode(code, len(code))
        formula = state_mismatch(arch, st, spec_fn(arch, regs, sp, len(code)),
                                 allow_spills=arch == 'x64' and asm_str.startswith(('div ', 'rem ')))
        verdict, = solve(arch, [formula])
    except (ValueError, NotImplementedError, KeyError, IndexError, struct.error, subprocess.SubprocessError) as err:
        return False, f'proof error ({code.hex()}): {err}'
    return verdict == 'unsat', f'{verdict} ({code.hex()})'


def solve(arch, formulas):
    _, _, nregs, _, _ = ARCH_INFO[arch]
    smt = ['(set-logic QF_ABV)']
    smt.extend(f'(declare-const init_r{i} (_ BitVec 64))' for i in range(nregs))
    smt.extend(['(declare-const init_mem (Array (_ BitVec 64) (_ BitVec 8)))',
                '(declare-const probe_addr (_ BitVec 64))'])
    for formula in formulas:
        smt.extend(['(push)', f'(assert {formula})', '(check-sat)', '(pop)'])
    result = subprocess.run(['z3', '-t:5000', '-smt2', '-in'], input='\n'.join(smt) + '\n',
                            capture_output=True, text=True, check=True)
    answers = result.stdout.splitlines()
    if len(answers) != len(formulas) or any(a not in ('sat', 'unsat', 'unknown') for a in answers):
        raise ValueError(f'unexpected Z3 output: {result.stdout}{result.stderr}')
    return answers


class RequiredArm(NamedTuple):
    pattern: str
    operands: frozenset[tuple[str, tuple]] = frozenset()


def inherited_native_operands(arch):
    """The portable operand domains, independent of the generated test cases."""
    regs = ARCH_INFO[arch][0]
    alu = ('add', 'sub', 'and', 'or', 'xor', 'mul')
    x64_binary = ('mov', 'add', 'sub', 'and', 'or', 'xor')
    shifts = ('shl', 'shr', 'sar')
    register_pairs = tuple(product(regs, repeat=2))
    shift_operands = tuple(product(regs, range(1, 64)))
    single_registers = tuple((reg,) for reg in regs)
    operands = {
        **dict.fromkeys(('mov', *alu, 'div', 'rem'), register_pairs),
        **dict.fromkeys(shifts, shift_operands),
        **dict.fromkeys(('push', 'pop', 'getsp', 'callr'), single_registers),
    }
    # Empty entries require trace evidence. The direct call encoders have
    # separate symbolic displacement proofs in spikes/prove_branches.py.
    uses = {
        'x64': {
            **{f'rule {op} d:reg, s:reg': (op,) for op in x64_binary},
            'rule imul d:reg, s:reg': ('mul',),
            **{f'rule {op} d:reg, n': (op,) for op in shifts},
            'rule push r:reg': ('push',),
            'rule pop r:reg': ('pop',),
            'rule call t': (),
            'rule x.rr op, r, b': x64_binary,
        },
        'a64': {
            'rule mov d:reg, s:reg': ('mov',),
            **{f'rule {native} d:reg, n:reg, m:reg': (op,)
               for op, native in zip(alu, ('add', 'sub', 'and', 'orr', 'eor', 'mul'), strict=True)},
            'rule udiv d:reg, n:reg, m:reg': ('div', 'rem'),
            'rule msub d:reg, n:reg, m:reg, a:reg': ('rem',),
            'rule a.rrr op, d, n, m': ('mov', *alu, 'div', 'rem'),
            'rule lsl d:reg, s:reg, n': ('shl',),
            'rule lsr d:reg, s:reg, n': ('shr',),
            'rule asr d:reg, s:reg, n': ('sar',),
            'rule push r:reg': ('push',),
            'rule pop r:reg': ('pop',),
            'rule blr n:reg': ('callr',),
            'rule bl t': (),
        },
        'rv64': {
            **{f'rule {op} d:reg, a:reg, b:reg': (op,) for op in alu},
            'rule divu d:reg, a:reg, b:reg': ('div',),
            'rule remu d:reg, a:reg, b:reg': ('rem',),
            'rule rv.r f7, f3, op, d, s1, s2': (*alu, 'div', 'rem'),
            'rule addi d:reg, s:reg, v': ('mov', 'push', 'pop', 'getsp'),
            'rule rv.i f3, op, d, s1, imm': ('mov', 'push', 'pop', 'getsp', 'callr'),
            'rule slli d:reg, s:reg, n': ('shl',),
            'rule srli d:reg, s:reg, n': ('shr',),
            'rule srai d:reg, s:reg, n': ('sar',),
            'rule rv.s f3, rs2, rs1, imm': ('push',),
            'rule sd [b:reg + o], s:reg': ('push',),
            'rule ld d:reg, [b:reg + o]': ('pop',),
            'rule jalr d:reg, s:reg, o': ('callr',),
            'rule rv.jal d, off': (),
            'rule jal d:reg, t': (),
        },
    }[arch]
    return {signature: frozenset((op, args) for op in operations for args in operands[op])
            for signature, operations in uses.items()}


def native_memory_operands(arch):
    """Require register pairs at offsets that exercise the native address paths."""
    loads = ('ld', 'ld4', 'ld1')
    stores = ('st', 'st4', 'st1')
    memory = (*loads, *stores)
    regs = ARCH_INFO[arch][0]
    offsets = (0, -1, 40000, 1 << 40) if arch == 'x64' else (0, -1, 40000)
    mnemonics = {
        'x64': ('mov', 'mov4', 'movzx1', 'mov', 'mov4', 'mov1'),
        'a64': ('ldr', 'ldr4', 'ldrb', 'str', 'str4', 'strb'),
        'rv64': ('ld', 'lwu', 'lbu', 'sd', 'sw', 'sb'),
    }[arch]

    def cases(operations, displacements=offsets):
        return frozenset((op, args) for op in operations for args in product(regs, regs, displacements))

    required = {}
    for op, mnemonic in zip(memory, mnemonics, strict=True):
        if op in loads:
            operands = 'd:reg, [b:reg + o]'
        elif arch == 'a64':
            operands = 's:reg, [b:reg + o]'
        else:
            operands = '[b:reg + o], s:reg'
        required[f'rule {mnemonic} {operands}', 0] = cases((op,))

    if arch == 'x64':
        wide = cases(memory, (1 << 40,))
        required.update({
            ('rule x.rm w, op, r, b, o', 0): cases(('ld', 'ld4', *stores)),
            ('rule x.sib b', 0): cases(memory),
            ('rule x.sib_rm w, op, r, b, i, s, o', 0): wide,
            ('rule lea d:reg, [b:reg + i:reg * s + o]', 0): wide,
        })
    elif arch == 'a64':
        # Scaled unsigned offset, unscaled signed offset, then materialized address.
        for arm, offset in enumerate((0, -1, 40000)):
            required['rule a.mem op, uop, sh, r, b, o', arm] = cases(memory, (offset,))
        required['rule a.rrr op, d, n, m', 0] = cases(memory, (40000,))
    else:
        wide = cases(memory, (40000,))
        required.update({
            ('rule rv.i f3, op, d, s1, imm', 0): cases(loads),
            ('rule rv.s f3, rs2, rs1, imm', 0): cases(stores),
            ('rule rv.r f7, f3, op, d, s1, s2', 0): wide,
            ('rule rv.u op, d, imm', 0): wide,
        })
    return required


def native_compare_operands(arch):
    """Require each comparison relation through its short and far native branch paths."""
    relations = ('jeq', 'jne', 'jlt', 'jge', 'jle', 'jgt', 'jb', 'jae')
    regs = ARCH_INFO[arch][0]
    far = FAR_TARGET[arch]
    literals = (-129, 0, 4095, 4096, 0x123456789ABCDEF0)
    register_cases = {op: frozenset((op, args) for args in product(regs, regs, (32, -far, far)))
                      for op in relations}
    immediate_args = (*product(regs, literals, (32,)), *product(('r0',), literals, (far,)))
    immediate_cases = {op: frozenset((op, args) for args in immediate_args) for op in relations}
    by_relation = {op: register_cases[op] | immediate_cases[op] for op in relations}
    register = frozenset().union(*register_cases.values())
    immediate = frozenset().union(*immediate_cases.values())
    cases = register | immediate
    short = frozenset(case for case in cases if case[1][2] == 32)
    long = cases - short

    if arch == 'x64':
        mnemonics = ('je', 'jne', 'jl', 'jge', 'jle', 'jg', 'jb', 'jae')
        return {
            **{(f'rule {mnemonic} t', 0): by_relation[op]
               for op, mnemonic in zip(relations, mnemonics, strict=True)},
            ('rule cmp d:reg, s:reg', 0): register,
            ('rule cmp d:reg, v', 0): immediate,
            ('rule x.rr op, r, b', 0): register,
            ('rule x.jcc cc, t', 0): short,
            ('rule x.jcc cc, t', 1): long,
        }
    if arch == 'a64':
        conditions = ('eq', 'ne', 'lt', 'ge', 'le', 'gt', 'lo', 'hs')
        return {
            **{(f'rule b.{condition} t', 0): by_relation[op]
               for op, condition in zip(relations, conditions, strict=True)},
            ('rule cmp n:reg, m:reg', 0): register,
            ('rule cmp n:reg, v', 0): immediate,
            ('rule a.rrr op, d, n, m', 0): register,
            ('rule a.bcc cc, t', 0): short,
            ('rule a.bcc cc, t', 1): long,
            ('rule b t', 0): long,
        }
    return {
        ('rule beq a:reg, b:reg, t', 0): by_relation['jeq'],
        ('rule bne a:reg, b:reg, t', 0): by_relation['jne'],
        ('rule blt a:reg, b:reg, t', 0): by_relation['jlt'] | by_relation['jgt'],
        ('rule bge a:reg, b:reg, t', 0): by_relation['jge'] | by_relation['jle'],
        ('rule bltu a:reg, b:reg, t', 0): by_relation['jb'],
        ('rule bgeu a:reg, b:reg, t', 0): by_relation['jae'],
        ('rule rv.bcc f3, s1, s2, t', 0): short,
        ('rule rv.bcc f3, s1, s2, t', 1): long,
        ('rule rv.b f3, s1, s2, off', 0): cases,
        ('rule rv.jal d, off', 0): long,
    }


def native_address_alu_control_operands(arch):
    """Require native address, immediate arithmetic, division and control-flow forms."""
    regs = ARCH_INFO[arch][0]
    literals = (-129, 0, 127, 128, 4096, 0x123456789ABCDEF0)
    returns = frozenset((op, ()) for op in ('return', 'c.leave', 'c.ret0'))

    def register_literals(op, values):
        return frozenset((op, args) for args in product(regs, values))

    if arch == 'x64':
        # Target offsets are relative to the first byte. The short JMP
        # displacement is relative to the end of the two-byte instruction.
        return {
            ('rule lea d:reg, t', 0): register_literals('lea', (-128, 32, 128, -512, 512)),
            **{(f'rule {op} d:reg, v', 0): register_literals(op, literals)
               for op in ('add', 'sub', 'and', 'or', 'xor')},
            ('rule div s:reg', 0): frozenset((op, args) for op in ('div', 'rem') for args in product(regs, regs)),
            ('rule jmp.short t', 0): frozenset(('jmp', (delta,)) for delta in (32, 128)),
            ('rule jmp.near t', 0): frozenset(('jmp', (delta,)) for delta in (-128, -512, 512)),
            ('rule ret', 0): returns,
        }
    if arch == 'a64':
        return {
            ('rule adr d:reg, t', 0): register_literals('lea', (32, -(1 << 20), (1 << 20) - 1)),
            **{(f'rule {op} d:reg, n:reg, v', 0): register_literals(op, literals) for op in ('add', 'sub')},
            ('rule ret', 0): returns,
        }
    return {
        ('rule auipc d:reg, imm', 0): register_literals('lea', (32, -0x80000801, 0x7ffff800, 1 << 40)),
        **{(f'rule {op}i d:reg, s:reg, v', 0): register_literals(op, (-2048, -129, 0, 127, 2047))
           for op in ('and', 'or', 'xor')},
    }


def source_arms(arch):
    """Trace keys for each direct lowering arm and selected native encoder arms."""
    paths = [Path(ROOT, 'lib', f'lira-{arch}.fi'), Path(ROOT, 'lib', f'{arch}.fi')]
    native = {'x64': {'mov', 'x.mem', 'x.imm', 'jmp', 'x.jcc'},
              'a64': {'mov', 'a.imm', 'a.mem', 'a.bcc'},
              'rv64': {'li', 'rv.li32', 'rv.bcc'}}[arch]
    native_operands = {(signature, 0): operands for signature, operands in inherited_native_operands(arch).items()}
    for requirements in (native_memory_operands(arch), native_compare_operands(arch),
                         native_address_alu_control_operands(arch)):
        for arm, operands in requirements.items():
            native_operands[arm] = native_operands.get(arm, frozenset()) | operands
    entries = {}
    for path in paths:
        rule = None
        depth = 0
        for number, line in enumerate(path.read_text().splitlines(), 1):
            line = ' '.join(line.split(';', 1)[0].split())
            if line == 'rule' or line.startswith('rule '):
                signature = line.split('=>')[0].strip()
                rule = (number, signature)
                entries[str(path), number, 0] = (signature, signature)
                arm = 0
                depth = int('=>' not in line)
            elif rule is not None and depth == 1 and line.startswith('|'):
                signature = rule[1]
                entries[str(path), rule[0], arm] = (signature, signature + ' ' + line.split('=>')[0].strip())
                arm += 1
            elif rule is not None and line.startswith('if '):
                depth += 1
            elif rule is not None and line == 'end':
                depth -= 1
                if depth == 0:
                    rule = None

    required = {}
    unmatched = set(native_operands)
    for key, (signature, pattern) in entries.items():
        path = Path(key[0])
        head = pattern.split()[1] if pattern != 'rule' else '<shape>'
        if path == paths[1]:
            arm = (signature, key[2])
            if arm in native_operands:
                if arm not in unmatched:
                    raise ValueError(f'{path.name}: duplicate required native arm {pattern} (arm {key[2] + 1})')
                unmatched.remove(arm)
                required[key] = RequiredArm(pattern, native_operands[arm])
                continue
            # Native libraries also contain forms outside the portable lowering.
            if head not in native or ' |' not in pattern:
                continue
        if head in (*SYSCALLS, 'l.sys', 'dev', 'l.dev.call'):
            # The syscall and device lowerings have separate ABI proofs.
            continue
        if arch == 'rv64' and pattern == 'rule jeq a:reg, v':
            # An assert-only rejection, checked by spikes/prove_sequences.py.
            continue
        required[key] = RequiredArm(pattern)
    if unmatched:
        missing = ', '.join(f'{signature} (arm {arm + 1})' for signature, arm in sorted(unmatched))
        raise ValueError(f'{paths[1].name}: missing required native arms: {missing}')
    return required


def prove_all(archs, overlay=None, rule_filter=None, fiat=DEFAULT_FIAT, verbose=False):
    success = True
    for arch in archs:
        cases = (case for case in inputs(arch) if rule_filter in (None, case[0]))
        proved = Counter()
        failures = 0
        total = 0
        required = source_arms(arch) if not overlay and not rule_filter else {}
        domain_arms = {key for key, arm in required.items() if arm.operands}
        checked = Counter()
        checked_operands = defaultdict(set)
        while batch := list(islice(cases, 128)):
            total += len(batch)
            emitted = assemble(arch, batch, fiat, overlay, trace=not overlay and not rule_filter)
            formulas = []
            for (op, args), (code, origin, arms) in zip(batch, emitted):
                try:
                    formulas.append(mismatch(arch, op, args, code, origin))
                except (ValueError, NotImplementedError, KeyError, IndexError, struct.error) as err:
                    print(f'  FAIL {arch} {statement(op, args, str(origin))}: {code.hex()} ({err})', file=sys.stderr)
                    formulas.append('true')
            for ((op, args), (code, origin, arms), result) in zip(batch, emitted, solve(arch, formulas)):
                if result == 'unsat':
                    proved[op] += 1
                    checked.update(arms)
                    for key in arms & domain_arms:
                        checked_operands[key].add((op, args))
                else:
                    failures += 1
                    print(f'  FAIL {arch} {statement(op, args, str(origin))}: {result} ({code.hex()})', file=sys.stderr)
                    if overlay:
                        break
            if failures and overlay:
                break

        if not overlay and not rule_filter:
            covered = 0
            for key, (pattern, operands) in required.items():
                path, line, arm = key
                count = checked[key]
                location = f'{Path(path).name}:{line} arm {arm + 1}'
                if not count:
                    failures += 1
                    print(f'  FAIL {location}: no proved case for {pattern}', file=sys.stderr)
                    continue
                missing = operands - checked_operands.get(key, set())
                if missing:
                    failures += 1
                    op, args = min(missing)
                    first = statement(op, args, 'origin')
                    suffix = '' if len(missing) == 1 else 's'
                    print(f'  FAIL {location}: {pattern} missing {len(missing)} required operand case{suffix}'
                          f' (first: {first})', file=sys.stderr)
                    continue
                covered += 1
                if verbose:
                    evidence = (f'all {len(operands)} required portable operand cases proved' if operands
                                else f'{count} proved cases')
                    print(f'  {location}: {pattern} ({evidence})')
            print(f'  {covered}/{len(required)} required traced arms covered')
        if verbose:
            for op, count in sorted(proved.items()):
                print(f'  {op}: {count} proved cases')
        if arch == 'a64' and rule_filter in (None, 'rem'):
            print('  AArch64 rem: SMT checks a - (a /u b) * b; Euclidean division gives the remainder for b != 0.')
        if arch == 'x64' and rule_filter in (None, 'div', 'rem'):
            print('  x86-64 div/rem: memory equality excludes the 16-byte spill area below incoming SP.')
        print(f'prove: {arch}: {sum(proved.values())}/{total} operand cases proved (Z3 QF_ABV unsat)')
        success = success and total > 0 and failures == 0
    return success


def main():
    ap = argparse.ArgumentParser(description='Check emitted Lira operand cases with Z3')
    ap.add_argument('--arch', default='all', choices=['x64', 'a64', 'rv64', 'all'])
    ap.add_argument('--with', dest='overlay', help='Overlay .fi to check')
    ap.add_argument('--rule', dest='rule_filter', help='Check only this Lira instruction')
    ap.add_argument('--fiat', default=DEFAULT_FIAT, help='Path to the Fiat CLI with --names and --trace')
    ap.add_argument('-v', '--verbose', action='store_true', help='Show counts per instruction and arm')
    args = ap.parse_args()
    archs = ARCH_INFO if args.arch == 'all' else [args.arch]
    try:
        ok = prove_all(archs, overlay=args.overlay, rule_filter=args.rule_filter, fiat=args.fiat, verbose=args.verbose)
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        print(f'prove: {err}', file=sys.stderr)
        ok = False
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
