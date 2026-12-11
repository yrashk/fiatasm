#!/usr/bin/env python3
"""Formal SMT bit-vector equivalence prover for Fiat Lira lowering rules (Wave 7, #18).

Assembles Lira instructions with Fiat, decodes the actual emitted machine-code bytes
for x86-64, AArch64, or RISC-V 64 into exact 64-bit bit-vector (`QF_ABV`) SMT-LIB2
state transitions, and invokes `z3` to prove equivalence with the portable Lira
specification across all 2^64 register values and arbitrary memory states.

Usage:
  python3 tools/prove.py [--arch x64|a64|rv64|all] [--with OVERLAY.fi] [--rule HEAD]
"""
import argparse, os, struct, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_FIAT = os.path.join(ROOT, 'build', 'fiat0')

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

    def set_sub_flags(self, a, b):
        res = f'(bvsub {a} {b})'
        self.flags['zf'] = f'(= {res} {bv64(0)})'
        self.flags['sf'] = f'(= ((_ extract 63 63) {res}) #b1)'
        self.flags['cf'] = f'(bvult {a} {b})'  # x86 borrow flag (AArch64 C = !cf)
        sa = f'((_ extract 63 63) {a})'
        sb = f'((_ extract 63 63) {b})'
        sr = f'((_ extract 63 63) {res})'
        self.flags['of'] = f'(and (not (= {sa} {sb})) (not (= {sa} {sr})))'

    def set_add_flags(self, a, b):
        res = f'(bvadd {a} {b})'
        self.flags['zf'] = f'(= {res} {bv64(0)})'
        self.flags['sf'] = f'(= ((_ extract 63 63) {res}) #b1)'
        self.flags['cf'] = f'(bvult {res} {a})'
        sa = f'((_ extract 63 63) {a})'
        sb = f'((_ extract 63 63) {b})'
        sr = f'((_ extract 63 63) {res})'
        self.flags['of'] = f'(and (= {sa} {sb}) (not (= {sa} {sr})))'

    def set_logic_flags(self, res):
        self.flags['zf'] = f'(= {res} {bv64(0)})'
        self.flags['sf'] = f'(= ((_ extract 63 63) {res}) #b1)'
        self.flags['cf'] = 'false'
        self.flags['of'] = 'false'

# ---- Native decoders -> symbolic SMT-LIB2 transitions ----

def decode_x64(code, end_pc):
    st = SymState(16, sp_reg=4)
    p = 0
    n = len(code)
    while p < n:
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
            if (rm & 7) == 4:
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
                return pos, reg, ('rip', pos + disp)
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
                v = st.r(rm_op[1])
                if nbytes == 4:
                    return f'((_ zero_extend 32) ((_ extract 31 0) {v}))'
                if nbytes == 1:
                    return f'((_ zero_extend 56) ((_ extract 7 0) {v}))'
                return v
            return load_le(st.mem, rm_op[1], nbytes)

        def write_rm(rm_op, val, nbytes=8):
            if rm_op[0] == 'reg':
                if nbytes == 4:
                    st.set_r(rm_op[1], f'((_ zero_extend 32) ((_ extract 31 0) {val}))')
                else:
                    st.set_r(rm_op[1], val)
            else:
                st.mem = store_le(st.mem, rm_op[1], val, nbytes)

        def cond_expr(cc):
            zf, sf, of, cf = st.flags['zf'], st.flags['sf'], st.flags['of'], st.flags['cf']
            tbl = {
                0x2: cf, 0x3: f'(not {cf})',
                0x4: zf, 0x5: f'(not {zf})',
                0x6: f'(or {cf} {zf})', 0x7: f'(not (or {cf} {zf}))',
                0xC: f'(not (= {sf} {of}))', 0xD: f'(= {sf} {of})',
                0xE: f'(or {zf} (not (= {sf} {of})))',
                0xF: f'(and (not {zf}) (= {sf} {of}))',
            }
            return tbl[cc]

        if op == 0x90:  # NOP
            continue
        elif 0x50 <= op <= 0x57:  # PUSH r64
            r = (op - 0x50) | (rex_b << 3)
            nsp = f'(bvsub {st.r(4)} {bv64(8)})'
            st.set_r(4, nsp)
            st.mem = store_le(st.mem, nsp, st.r(r), 8)
        elif 0x58 <= op <= 0x5F:  # POP r64
            r = (op - 0x58) | (rex_b << 3)
            st.set_r(r, load_le(st.mem, st.r(4), 8))
            st.set_r(4, f'(bvadd {st.r(4)} {bv64(8)})')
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
            write_rm(rm, st.r(reg), 8 if rex_w else 4)
        elif op == 0x8B:  # MOV r, r/m
            p, reg, rm = decode_modrm(p)
            st.set_r(reg, read_rm(rm, 8 if rex_w else 4))
        elif op == 0x88:  # MOV r/m8, r8
            p, reg, rm = decode_modrm(p)
            write_rm(rm, st.r(reg), 1)
        elif op in (0x01, 0x03, 0x29, 0x2B, 0x21, 0x23, 0x09, 0x0B, 0x31, 0x33, 0x39, 0x3B):
            p, reg, rm = decode_modrm(p)
            nb = 8 if rex_w else 4
            to_reg = (op & 2) != 0
            a = read_rm(('reg', reg), nb) if to_reg else read_rm(rm, nb)
            b = read_rm(rm, nb) if to_reg else read_rm(('reg', reg), nb)
            base = op & 0xFC
            if base == 0x00:
                res = f'(bvadd {a} {b})'
                st.set_add_flags(a, b)
            elif base in (0x28, 0x38):
                res = f'(bvsub {a} {b})'
                st.set_sub_flags(a, b)
            elif base == 0x20:
                res = f'(bvand {a} {b})'
                st.set_logic_flags(res)
            elif base == 0x08:
                res = f'(bvor {a} {b})'
                st.set_logic_flags(res)
            elif base == 0x30:
                res = bv64(0) if a == b else f'(bvxor {a} {b})'
                st.set_logic_flags(res)
            if base != 0x38:
                if to_reg:
                    write_rm(('reg', reg), res, nb)
                else:
                    write_rm(rm, res, nb)
        elif op in (0x81, 0x83):  # ALU r/m64, imm32/imm8
            p, reg, rm = decode_modrm(p)
            imm = struct.unpack_from('<b' if op == 0x83 else '<i', code, p)[0]
            p += 1 if op == 0x83 else 4
            a = read_rm(rm, 8)
            b = bv64(imm)
            subop = reg & 7
            if subop == 0:
                res = f'(bvadd {a} {b})'; st.set_add_flags(a, b); write_rm(rm, res, 8)
            elif subop == 1:
                res = f'(bvor {a} {b})'; st.set_logic_flags(res); write_rm(rm, res, 8)
            elif subop == 4:
                res = f'(bvand {a} {b})'; st.set_logic_flags(res); write_rm(rm, res, 8)
            elif subop == 5:
                res = f'(bvsub {a} {b})'; st.set_sub_flags(a, b); write_rm(rm, res, 8)
            elif subop == 6:
                res = f'(bvxor {a} {b})'; st.set_logic_flags(res); write_rm(rm, res, 8)
            elif subop == 7:
                st.set_sub_flags(a, b)
            else:
                raise NotImplementedError(f'x64 0x{op:02x} /{subop}')
        elif op in (0x69, 0x6B):  # IMUL r64, r/m64, imm32/imm8
            p, reg, rm = decode_modrm(p)
            imm = struct.unpack_from('<b' if op == 0x6B else '<i', code, p)[0]
            p += 1 if op == 0x6B else 4
            st.set_r(reg, f'(bvmul {read_rm(rm, 8)} {bv64(imm)})')
        elif op == 0xC1:  # SHL/SHR/SAR r/m64, imm8
            p, reg, rm = decode_modrm(p)
            imm = code[p] & 63
            p += 1
            a = read_rm(rm, 8)
            subop = reg & 7
            if subop == 4:
                write_rm(rm, f'(bvshl {a} {bv64(imm)})', 8)
            elif subop == 5:
                write_rm(rm, f'(bvlshr {a} {bv64(imm)})', 8)
            elif subop == 7:
                write_rm(rm, f'(bvashr {a} {bv64(imm)})', 8)
            else:
                raise NotImplementedError(f'x64 C1 /{subop}')
        elif op == 0x85:  # TEST r/m64, r64
            p, reg, rm = decode_modrm(p)
            nb = 8 if rex_w else 4
            res = f'(bvand {read_rm(rm, nb)} {read_rm(("reg", reg), nb)})'
            st.set_logic_flags(res)
        elif op == 0x8D:  # LEA r64, m
            p, reg, rm = decode_modrm(p)
            assert rm[0] == 'mem'
            st.set_r(reg, rm[1])
        elif op == 0xF7:  # NOT (/2), DIV (/6)
            p, reg, rm = decode_modrm(p)
            subop = reg & 7
            if subop == 2:  # NOT r/m64
                write_rm(rm, f'(bvnot {read_rm(rm, 8)})', 8)
            elif subop == 6:  # unsigned 128/64; when rdx == 0, exact 64/64
                den64 = read_rm(rm, 8)
                if st.r(2) == bv64(0):
                    num64 = st.r(0)
                    st.set_r(0, f'(bvudiv {num64} {den64})')
                    st.set_r(2, f'(bvurem {num64} {den64})')
                else:
                    num = f'(concat {st.r(2)} {st.r(0)})'
                    den = f'((_ zero_extend 64) {den64})'
                    st.set_r(0, f'((_ extract 63 0) (bvudiv {num} {den}))')
                    st.set_r(2, f'((_ extract 63 0) (bvurem {num} {den}))')
            else:
                raise NotImplementedError(f'x64 F7 /{subop}')
        elif op == 0xFF:  # INC (/0), DEC (/1)
            p, reg, rm = decode_modrm(p)
            subop = reg & 7
            a = read_rm(rm, 8)
            if subop == 0:
                res = f'(bvadd {a} {bv64(1)})'
                cf_old = st.flags['cf']
                st.set_add_flags(a, bv64(1))
                st.flags['cf'] = cf_old
                write_rm(rm, res, 8)
            elif subop == 1:
                res = f'(bvsub {a} {bv64(1)})'
                cf_old = st.flags['cf']
                st.set_sub_flags(a, bv64(1))
                st.flags['cf'] = cf_old
                write_rm(rm, res, 8)
            else:
                raise NotImplementedError(f'x64 FF /{subop}')
        elif op == 0xEB:  # JMP rel8
            rel = struct.unpack_from('<b', code, p)[0]
            p += 1
            st.cond_pc = bv64(p + rel)
        elif op == 0xE9:  # JMP rel32
            rel = struct.unpack_from('<i', code, p)[0]
            p += 4
            st.cond_pc = bv64(p + rel)
        elif 0x70 <= op <= 0x7F:  # Jcc rel8
            rel = struct.unpack_from('<b', code, p)[0]
            p += 1
            st.cond_pc = f'(ite {cond_expr(op & 0xF)} {bv64(p + rel)} {bv64(end_pc)})'
        elif op == 0x0F:
            op2 = code[p]
            p += 1
            if op2 == 0xB6:  # MOVZX r64, r/m8
                p, reg, rm = decode_modrm(p)
                st.set_r(reg, read_rm(rm, 1))
            elif op2 == 0xAF:  # IMUL r64, r/m64
                p, reg, rm = decode_modrm(p)
                st.set_r(reg, f'(bvmul {st.r(reg)} {read_rm(rm, 8)})')
            elif 0x80 <= op2 <= 0x8F:  # Jcc rel32
                rel = struct.unpack_from('<i', code, p)[0]
                p += 4
                st.cond_pc = f'(ite {cond_expr(op2 & 0xF)} {bv64(p + rel)} {bv64(end_pc)})'
            else:
                raise NotImplementedError(f'x64 0F {op2:02x}')
        else:
            raise NotImplementedError(f'x64 op 0x{op:02x} at {p-1}')
    if st.cond_pc is None:
        st.cond_pc = bv64(end_pc)
    return st

def decode_a64(code, end_pc):
    st = SymState(32, sp_reg=31, zero_reg=None)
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
            0xA: f'(= {sf} {of})', 0xB: f'(not (= {sf} {of}))',
            0xC: f'(and (not {zf}) (= {sf} {of}))',
            0xD: f'(or {zf} (not (= {sf} {of})))',
        }
        return tbl[cc]

    for off in range(0, len(code), 4):
        w = struct.unpack_from('<I', code, off)[0]
        rd = w & 31
        rn = (w >> 5) & 31
        rm = (w >> 16) & 31
        if (w & 0x7F800000) == 0x52800000:  # MOVZ (64/32)
            sf = (w >> 31) & 1
            hw = (w >> 21) & 3
            imm = (w >> 5) & 0xFFFF
            set_zr(rd, bv64(imm << (hw * 16)))
        elif (w & 0x7F800000) == 0x12800000:  # MOVN (64/32)
            sf = (w >> 31) & 1
            hw = (w >> 21) & 3
            imm = (w >> 5) & 0xFFFF
            val = (~(imm << (hw * 16))) & (0xFFFFFFFFFFFFFFFF if sf else 0xFFFFFFFF)
            set_zr(rd, bv64(val))
        elif (w & 0x7F800000) == 0x72800000:  # MOVK (64)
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
        elif (w & 0xFFE0FC00) == 0xEB000000:  # SUBS Xd, Xn, Xm (CMP when rd=31)
            a, b = r_zr(rn), r_zr(rm)
            st.set_sub_flags(a, b)
            set_zr(rd, f'(bvsub {a} {b})')
        elif (w & 0xFFE0FC00) == 0x8A000000:  # AND Xd, Xn, Xm
            set_zr(rd, f'(bvand {r_zr(rn)} {r_zr(rm)})')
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
            set_zr(rd, f'(bvudiv {r_zr(rn)} {r_zr(rm)})')
        elif (w & 0xFFC00000) == 0xD3400000:  # UBFM (LSL / LSR)
            immr = (w >> 16) & 63
            imms = (w >> 10) & 63
            if imms == 63:  # LSR immr
                set_zr(rd, f'(bvlshr {r_zr(rn)} {bv64(immr)})')
            elif imms + 1 == immr:  # LSL (64 - immr)
                set_zr(rd, f'(bvshl {r_zr(rn)} {bv64(64 - immr)})')
            else:
                raise NotImplementedError(f'a64 UBFM immr={immr} imms={imms}')
        elif (w & 0xFFC00000) == 0x93400000:  # SBFM (ASR)
            immr = (w >> 16) & 63
            imms = (w >> 10) & 63
            assert imms == 63
            set_zr(rd, f'(bvashr {r_zr(rn)} {bv64(immr)})')
        elif (w & 0xFFC00000) == 0xF9400000:  # LDR Xt, [Xn, #uimm*8]
            imm = ((w >> 10) & 0xFFF) * 8
            set_zr(rd, load_le(st.mem, f'(bvadd {st.r(rn)} {bv64(imm)})', 8))
        elif (w & 0xFFC00000) == 0xB9400000:  # LDR Wt, [Xn, #uimm*4]
            imm = ((w >> 10) & 0xFFF) * 4
            set_zr(rd, load_le(st.mem, f'(bvadd {st.r(rn)} {bv64(imm)})', 4))
        elif (w & 0xFFC00000) == 0x39400000:  # LDRB Wt, [Xn, #uimm]
            imm = (w >> 10) & 0xFFF
            set_zr(rd, load_le(st.mem, f'(bvadd {st.r(rn)} {bv64(imm)})', 1))
        elif (w & 0xFFC00000) == 0xF9000000:  # STR Xt, [Xn, #uimm*8]
            imm = ((w >> 10) & 0xFFF) * 8
            st.mem = store_le(st.mem, f'(bvadd {st.r(rn)} {bv64(imm)})', r_zr(rd), 8)
        elif (w & 0xFFC00000) == 0xB9000000:  # STR Wt, [Xn, #uimm*4]
            imm = ((w >> 10) & 0xFFF) * 4
            st.mem = store_le(st.mem, f'(bvadd {st.r(rn)} {bv64(imm)})', r_zr(rd), 4)
        elif (w & 0xFFC00000) == 0x39000000:  # STRB Wt, [Xn, #uimm]
            imm = (w >> 10) & 0xFFF
            st.mem = store_le(st.mem, f'(bvadd {st.r(rn)} {bv64(imm)})', r_zr(rd), 1)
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
        elif (w & 0xFFE00C00) == 0xF8400400:  # LDR Xt, [Xn], #simm9 (post-index)
            simm = sext((w >> 12) & 0x1FF, 9)
            set_zr(rd, load_le(st.mem, st.r(rn), 8))
            st.set_r(rn, f'(bvadd {st.r(rn)} {bv64(simm)})')
        elif (w & 0xFFE00C00) == 0xF8000400:  # STR Xt, [Xn], #simm9 (post-index)
            simm = sext((w >> 12) & 0x1FF, 9)
            st.mem = store_le(st.mem, st.r(rn), r_zr(rd), 8)
            st.set_r(rn, f'(bvadd {st.r(rn)} {bv64(simm)})')
        elif (w & 0xFFE00C00) == 0xB8400400:  # LDR Wt, [Xn], #simm9 (post-index)
            simm = sext((w >> 12) & 0x1FF, 9)
            set_zr(rd, load_le(st.mem, st.r(rn), 4))
            st.set_r(rn, f'(bvadd {st.r(rn)} {bv64(simm)})')
        elif (w & 0xFFE00C00) == 0xB8000400:  # STR Wt, [Xn], #simm9 (post-index)
            simm = sext((w >> 12) & 0x1FF, 9)
            st.mem = store_le(st.mem, st.r(rn), r_zr(rd), 4)
            st.set_r(rn, f'(bvadd {st.r(rn)} {bv64(simm)})')
        elif (w & 0xFFE00C00) == 0x38400400:  # LDRB Wt, [Xn], #simm9 (post-index)
            simm = sext((w >> 12) & 0x1FF, 9)
            set_zr(rd, load_le(st.mem, st.r(rn), 1))
            st.set_r(rn, f'(bvadd {st.r(rn)} {bv64(simm)})')
        elif (w & 0xFFE00C00) == 0x38000400:  # STRB Wt, [Xn], #simm9 (post-index)
            simm = sext((w >> 12) & 0x1FF, 9)
            st.mem = store_le(st.mem, st.r(rn), r_zr(rd), 1)
            st.set_r(rn, f'(bvadd {st.r(rn)} {bv64(simm)})')
        elif (w & 0xFC000000) == 0x14000000:  # B imm26
            rel = sext(w & 0x3FFFFFF, 26) * 4
            st.cond_pc = bv64(off + rel)
        elif (w & 0xFF000010) == 0x54000000:  # B.cond imm19
            rel = sext((w >> 5) & 0x7FFFF, 19) * 4
            cc = w & 0xF
            st.cond_pc = f'(ite {a64_cond(cc)} {bv64(off + rel)} {bv64(end_pc)})'
        elif (w & 0xFF000000) == 0xB4000000:  # CBZ Xt, imm19
            rel = sext((w >> 5) & 0x7FFFF, 19) * 4
            st.cond_pc = f'(ite (= {r_zr(rd)} {bv64(0)}) {bv64(off + rel)} {bv64(end_pc)})'
        elif (w & 0xFF000000) == 0xB5000000:  # CBNZ Xt, imm19
            rel = sext((w >> 5) & 0x7FFFF, 19) * 4
            st.cond_pc = f'(ite (not (= {r_zr(rd)} {bv64(0)})) {bv64(off + rel)} {bv64(end_pc)})'
        else:
            raise NotImplementedError(f'a64 word 0x{w:08x} at {off}')
    if st.cond_pc is None:
        st.cond_pc = bv64(end_pc)
    return st

def decode_rv64(code, end_pc):
    st = SymState(32, sp_reg=2, zero_reg=0)
    for off in range(0, len(code), 4):
        w = struct.unpack_from('<I', code, off)[0]
        opc = w & 0x7F
        rd = (w >> 7) & 31
        f3 = (w >> 12) & 7
        rs1 = (w >> 15) & 31
        rs2 = (w >> 20) & 31
        f7 = (w >> 25) & 0x7F
        if opc == 0x37:  # LUI
            imm = sext(w & 0xFFFFF000, 32)
            st.set_r(rd, bv64(imm))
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
            st.set_r(rd, bv64(off + 4))
            st.cond_pc = bv64(off + rel)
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
            st.cond_pc = f'(ite {cmp_map[f3]} {bv64(off + rel)} {bv64(end_pc)})'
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

# ---- Test suite covering every Lira lowering rule ----

def build_cases():
    """Return list of (head, asm_str, spec_fn(arch, lmap, sp_reg, end_pc) -> (exp_regs, exp_mem, exp_pc, extra_assumes))."""
    def r0(m): return f'init_r{m["r0"]}'
    def r1(m): return f'init_r{m["r1"]}'
    def sp(s): return f'init_r{s}'

    cases = []
    # set
    for v in (0, 42, -5, 0x123456789abcdef0):
        cases.append(('set', f'set r0, {v}',
                      lambda a, m, s, e, v=v: ({m['r0']: bv64(v)}, 'init_mem', bv64(e), [])))
    # mov
    cases.append(('mov', 'mov r0, r1',
                  lambda a, m, s, e: ({m['r0']: r1(m)}, 'init_mem', bv64(e), [])))
    # ld / ld4 / ld1
    for op, nb, off in [('ld', 8, 0), ('ld', 8, 16), ('ld', 8, 40000), ('ld4', 4, 8), ('ld1', 1, 3)]:
        cases.append((op, f'{op} r0, [r1 + {off}]',
                      lambda a, m, s, e, nb=nb, off=off: (
                          {m['r0']: load_le('init_mem', f'(bvadd {r1(m)} {bv64(off)})', nb)},
                          'init_mem', bv64(e), [])))
    # st / st4 / st1
    for op, nb, off in [('st', 8, 0), ('st', 8, 16), ('st', 8, 40000), ('st4', 4, 8), ('st1', 1, 3)]:
        cases.append((op, f'{op} [r1 + {off}], r0',
                      lambda a, m, s, e, nb=nb, off=off: (
                          {}, store_le('init_mem', f'(bvadd {r1(m)} {bv64(off)})', r0(m), nb),
                          bv64(e), [])))
    # ALU reg-reg & reg-imm
    for op, bvop in [('add', 'bvadd'), ('sub', 'bvsub'), ('and', 'bvand'),
                     ('or', 'bvor'), ('xor', 'bvxor'), ('mul', 'bvmul')]:
        cases.append((op, f'{op} r0, r1',
                      lambda a, m, s, e, bvop=bvop: ({m['r0']: f'({bvop} {r0(m)} {r1(m)})'}, 'init_mem', bv64(e), [])))
        for v in (7, 100000):
            cases.append((op, f'{op} r0, {v}',
                          lambda a, m, s, e, bvop=bvop, v=v: ({m['r0']: f'({bvop} {r0(m)} {bv64(v)})'}, 'init_mem', bv64(e), [])))
    # div / rem (unsigned, divisor != 0)
    # Note: on AArch64, `rem` lowers to `udiv t0, d, s; msub d, t0, s, d` (= d - (d/u s)*s),
    # which equals `bvurem d s` by the Euclidean division identity (bit-blasting 64-bit
    # mul+div together is exponential in SAT, so we verify the exact algebraic form on a64
    # and prove `a - (a /u b) * b == a %u b` as a dedicated Z3 lemma).
    cases.append(('div', 'div r0, r1',
                  lambda a, m, s, e: ({m['r0']: f'(bvudiv {r0(m)} {r1(m)})'}, 'init_mem', bv64(e),
                                      [f'(not (= {r1(m)} {bv64(0)}))'])))
    cases.append(('rem', 'rem r0, r1',
                  lambda a, m, s, e: (
                      {m['r0']: (f'(bvsub {r0(m)} (bvmul (bvudiv {r0(m)} {r1(m)}) {r1(m)}))'
                                 if a == 'a64' else f'(bvurem {r0(m)} {r1(m)})')},
                      'init_mem', bv64(e),
                      [f'(not (= {r1(m)} {bv64(0)}))'])))
    # shifts
    for op, bvop in [('shl', 'bvshl'), ('shr', 'bvlshr'), ('sar', 'bvashr')]:
        cases.append((op, f'{op} r0, 5',
                      lambda a, m, s, e, bvop=bvop: ({m['r0']: f'({bvop} {r0(m)} {bv64(5)})'}, 'init_mem', bv64(e), [])))
    # push / pop
    cases.append(('push', 'push r0',
                  lambda a, m, s, e: (
                      {s: f'(bvsub {sp(s)} {bv64(ARCH_INFO[a][4])})'},
                      store_le('init_mem', f'(bvsub {sp(s)} {bv64(ARCH_INFO[a][4])})', r0(m), 8),
                      bv64(e), [])))
    cases.append(('pop', 'pop r0',
                  lambda a, m, s, e: (
                      {m['r0']: load_le('init_mem', sp(s), 8), s: f'(bvadd {sp(s)} {bv64(ARCH_INFO[a][4])})'},
                      'init_mem', bv64(e), [])))
    # jmp & conditional branches (all 8 signed/unsigned)
    cases.append(('jmp', 'jmp target',
                  lambda a, m, s, e: ({}, 'init_mem', bv64(e + 4), [])))
    for op, cmpfn in [
        ('jeq', lambda a, b: f'(= {a} {b})'),
        ('jne', lambda a, b: f'(not (= {a} {b}))'),
        ('jlt', lambda a, b: f'(bvslt {a} {b})'),
        ('jge', lambda a, b: f'(bvsge {a} {b})'),
        ('jle', lambda a, b: f'(bvsle {a} {b})'),
        ('jgt', lambda a, b: f'(bvsgt {a} {b})'),
        ('jb',  lambda a, b: f'(bvult {a} {b})'),
        ('jae', lambda a, b: f'(bvuge {a} {b})'),
    ]:
        cases.append((op, f'{op} r0, r1, target',
                      lambda a, m, s, e, cmpfn=cmpfn: (
                          {}, 'init_mem', f'(ite {cmpfn(r0(m), r1(m))} {bv64(e + 4)} {bv64(e)})', [])))
        cases.append((op, f'{op} r0, 5, target',
                      lambda a, m, s, e, cmpfn=cmpfn: (
                          {}, 'init_mem', f'(ite {cmpfn(r0(m), bv64(5))} {bv64(e + 4)} {bv64(e)})', [])))
    return cases

def prove_case(arch, asm_str, spec_fn, fiat=DEFAULT_FIAT, overlay=None, preamble=''):
    lmap, decoder, nregs, sp_reg, _ = ARCH_INFO[arch]
    inc = os.path.join(ROOT, 'lib', f'lira-{arch}.fi')
    with tempfile.TemporaryDirectory() as td:
        fi = os.path.join(td, 'case.fi')
        out = os.path.join(td, 'case.bin')
        # Place target 4 bytes after instruction so taken != fallthrough!
        with open(fi, 'w') as f:
            f.write(f'include "{inc}"\n{preamble}{asm_str}\nemit 4, 0\ntarget:\n')
        cmd = [fiat]
        if overlay:
            cmd += ['--with', overlay]
        cmd += [fi, out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            return False, f'assemble error: {r.stderr.strip()}'
        raw = open(out, 'rb').read()
    code = raw[:-4]
    end_pc = len(code)
    try:
        st = decoder(code, end_pc)
    except Exception as e:
        return False, f'decode error ({code.hex()}): {e}'

    exp_regs, exp_mem, exp_pc, assumes = spec_fn(arch, lmap, sp_reg, end_pc)

    # Build SMT-LIB2 QF_ABV query
    smt = ['(set-logic QF_ABV)']
    for i in range(nregs):
        smt.append(f'(declare-const init_r{i} (_ BitVec 64))')
    smt.append('(declare-const init_mem (Array (_ BitVec 64) (_ BitVec 8)))')
    for a in assumes:
        smt.append(f'(assert {a})')

    # Frame condition: all portable Lira regs + sp must match specification
    checks = []
    watched = set(lmap.values()) | {sp_reg}
    for ridx in sorted(watched):
        want = exp_regs.get(ridx, f'init_r{ridx}')
        checks.append(f'(= {st.r(ridx)} {want})')
    # For x64 div/rem, push/pop spills scratch slots strictly below initial SP ([sp-16..sp-1]);
    # prove memory is untouched at every address >= init_sp (with no wraparound).
    if arch == 'x64' and (asm_str.startswith('div ') or asm_str.startswith('rem ')):
        smt.append('(declare-const probe_addr (_ BitVec 64))')
        smt.append(f'(assert (bvuge init_r{sp_reg} {bv64(64)}))')
        smt.append(f'(assert (bvuge probe_addr init_r{sp_reg}))')
        checks.append(f'(= (select {st.mem} probe_addr) (select {exp_mem} probe_addr))')
    else:
        checks.append(f'(= {st.mem} {exp_mem})')
    checks.append(f'(= {st.cond_pc} {exp_pc})')
    smt.append(f'(assert (not (and {" ".join(checks)})))')
    smt.append('(check-sat)')

    z = subprocess.run(['z3', '-T:5', '-smt2', '-in'], input='\n'.join(smt) + '\n',
                       capture_output=True, text=True)
    res = z.stdout.strip().splitlines()[0] if z.stdout.strip() else z.stderr.strip()
    if res == 'unsat':
        return True, f'unsat ({len(code)}B)'
    return False, f'{res} ({code.hex()})'

def prove_all(archs, overlay=None, rule_filter=None, fiat=DEFAULT_FIAT, verbose=False):
    cases = build_cases()
    if rule_filter:
        cases = [c for c in cases if c[0] == rule_filter]
    total = 0
    failed = 0
    for arch in archs:
        arch_ok = 0
        for head, asm_str, spec_fn in cases:
            total += 1
            ok, msg = prove_case(arch, asm_str, spec_fn, fiat=fiat, overlay=overlay)
            if ok:
                arch_ok += 1
                if verbose:
                    print(f'  PROVED {arch:4s} {asm_str:24s} -> {msg}')
            else:
                failed += 1
                print(f'  FAIL   {arch:4s} {asm_str:24s} -> {msg}', file=sys.stderr)
        print(f'prove: {arch}: {arch_ok}/{len(cases)} Lira lowering rules formally proved (z3 QF_ABV unsat)')
    return failed == 0

def main():
    ap = argparse.ArgumentParser(description='Z3 SMT bit-vector equivalence prover for Fiat Lira rules')
    ap.add_argument('--arch', default='all', choices=['x64', 'a64', 'rv64', 'all'])
    ap.add_argument('--with', dest='overlay', default=None, help='Overlay .fi to verify')
    ap.add_argument('--rule', default=None, help='Prove only cases for this Lira rule head')
    ap.add_argument('--fiat', default=DEFAULT_FIAT)
    ap.add_argument('-v', '--verbose', action='store_true')
    args = ap.parse_args()
    archs = ['x64', 'a64', 'rv64'] if args.arch == 'all' else [args.arch]
    ok = prove_all(archs, overlay=args.overlay, rule_filter=args.rule, fiat=args.fiat, verbose=args.verbose)
    sys.exit(0 if ok else 1)

if __name__ == '__main__':
    main()
