#!/usr/bin/env python3
"""Formal Z3 SMT proofs, byte-identity, and provenance gate for lib/opt-{x64,a64,rv64}.fi.

Verifies:
1. Inline Fiat examples exercise the named rule in the final round, with matching
   results before and after optimization. Z3 checks both versions of the proof
   corpus against the expected register, memory, stack and branch effects.
2. Source-level `with "lib/opt-<arch>.fi"` and CLI `--with lib/opt-<arch>.fi` produce
   byte-identical output across fiat0 and build/fiat.
3. `--provenance`, `--why`, `--trace`, and `--coverage` account for every byte and
   attribute both single-statement rules and multi-statement shapes with `overlay: true`
   and `@says`/`@proven`/`@tested` annotations.
"""
from pathlib import Path
import importlib.util, json, os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIAT = os.path.join(ROOT, 'build', 'fiat')
FIAT0 = os.path.join(ROOT, 'build', 'fiat0')

spec = importlib.util.spec_from_file_location('fiat_prove', os.path.join(ROOT, 'tools', 'prove.py'))
prove = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prove)

bv64 = prove.bv64
load_le = prove.load_le
store_le = prove.store_le

def saved_slot(arch, regs, sp, name):
    """Plain push/pop leaves the saved value below the restored stack pointer."""
    addr = f'(bvsub init_r{sp} {bv64(prove.ARCH_INFO[arch][4])})'
    return store_le('init_mem', addr, f'init_r{regs[name]}', 8)


def build_opt_cases(plain=False):
    """Return list of (label, asm_str, spec_fn) exercising every rule arm & shape in lib/opt-*.fi."""
    def reg(m, name): return f'init_r{m[name]}'
    def sp(s): return f'init_r{s}'
    cases = []

    # 1. set: 0, u32 positive, high-bit u32, negative, >32-bit, across low (r0) and high (r4/r5) regs
    for rname in ('r0', 'r4'):
        for v in (0, 1, 42, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, -1, -5, 0x123456789ABCDEF0):
            cases.append((f'set {rname},{v}', f'set {rname}, {v}',
                          lambda a, m, s, e, rname=rname, v=v: ({m[rname]: bv64(v)}, 'init_mem', bv64(e), [])))

    # 2. mov self-elision and normal copy
    cases.append(('mov self', 'mov r0, r0', lambda a, m, s, e: ({}, 'init_mem', bv64(e), [])))
    cases.append(('mov r6,r6', 'mov r6, r6', lambda a, m, s, e: ({}, 'init_mem', bv64(e), [])))

    # 3. zero-offset ld/st on normal reg (r1), r12/s2 (SIB on x64), and rbp/s1 (mod!=00 on x64)
    for base in ('r1', 's1', 's2'):
        cases.append((f'ld [{base}+0]', f'ld r0, [{base} + 0]',
                      lambda a, m, s, e, base=base: ({m['r0']: load_le('init_mem', reg(m, base), 8)}, 'init_mem', bv64(e), [])))
        cases.append((f'st [{base}+0]', f'st [{base} + 0], r0',
                      lambda a, m, s, e, base=base: ({}, store_le('init_mem', reg(m, base), reg(m, 'r0'), 8), bv64(e), [])))

    # 4. ALU identity, inc/dec, bitmask immediates, AND reg-reg aliasing with r0 (a64 x0=0) and r6 (x64 rax=0)
    for v in (0, 1, -1, 7, 100000):
        cases.append((f'add r0,{v}', f'add r0, {v}',
                      lambda a, m, s, e, v=v: ({m['r0']: f'(bvadd {reg(m,"r0")} {bv64(v)})'}, 'init_mem', bv64(e), [])))
        cases.append((f'sub r0,{v}', f'sub r0, {v}',
                      lambda a, m, s, e, v=v: ({m['r0']: f'(bvsub {reg(m,"r0")} {bv64(v)})'}, 'init_mem', bv64(e), [])))
    for v in (0, -1, 1, 3, 7, 0xF, 0x1F, 0x3F, 0x7F, 0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF, 0xFFFF, 0xFFFFFF, 0xFFFFFFFF, -8, -16, -4096):
        cases.append((f'and r0,{hex(v)}', f'and r0, {v}',
                      lambda a, m, s, e, v=v: ({m['r0']: f'(bvand {reg(m,"r0")} {bv64(v)})'}, 'init_mem', bv64(e), [])))
    for v in (0, -1, 1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80, 0xFF, 0xFFF, 0xFFFF, 0xFFFFFFFF):
        cases.append((f'or r0,{hex(v)}', f'or r0, {v}',
                      lambda a, m, s, e, v=v: ({m['r0']: f'(bvor {reg(m,"r0")} {bv64(v)})'}, 'init_mem', bv64(e), [])))
    for v in (0, -1, 1, 2, 4, 8, 0xFF, 0xFFFF, 0xFFFFFFFF):
        cases.append((f'xor r0,{hex(v)}', f'xor r0, {v}',
                      lambda a, m, s, e, v=v: ({m['r0']: f'(bvxor {reg(m,"r0")} {bv64(v)})'}, 'init_mem', bv64(e), [])))
    for v in (0, 1, 2, 3, 4, 5, 8, 9, 16, 24, 32, 40, 48, 64, 96, 128, 256, 100000):
        cases.append((f'mul r0,{v}', f'mul r0, {v}',
                      lambda a, m, s, e, v=v: ({m['r0']: f'(bvmul {reg(m,"r0")} {bv64(v)})'}, 'init_mem', bv64(e), [])))

    # Reg-reg pass-through canary: r6 (rax=0 on x64) and r0 (x0=0 on a64) MUST NOT match v == 0!
    for op, bvop in [('add', 'bvadd'), ('sub', 'bvsub'), ('and', 'bvand'),
                     ('or', 'bvor'), ('xor', 'bvxor'), ('mul', 'bvmul')]:
        for dst, src in [('r1', 'r0'), ('r1', 'r6')]:
            cases.append((f'{op} {dst},{src}', f'{op} {dst}, {src}',
                          lambda a, m, s, e, bvop=bvop, dst=dst, src=src: (
                              {m[dst]: f'({bvop} {reg(m,dst)} {reg(m,src)})'}, 'init_mem', bv64(e), [])))

    # 5. All 8 compare-with-zero branches AND reg-reg canary with r0/r6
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
        cases.append((f'cset.{op[1:]}', f'cset.{op[1:]} r0, r1, r2',
                      lambda a, m, s, e, cmpfn=cmpfn: (
                          {m['r0']: f'(ite {cmpfn(reg(m,"r1"), reg(m,"r2"))} {bv64(1)} {bv64(0)})'},
                          'init_mem', bv64(e), [])))
        cases.append((f'{op} r0,0', f'{op} r0, 0, target',
                      lambda a, m, s, e, cmpfn=cmpfn: (
                          {}, 'init_mem', f'(ite {cmpfn(reg(m,"r0"), bv64(0))} {bv64(e + 4)} {bv64(e)})', [])))
        for rhs in ('r0', 'r6'):
            cases.append((f'{op} r1,{rhs}', f'{op} r1, {rhs}, target',
                          lambda a, m, s, e, cmpfn=cmpfn, rhs=rhs: (
                              {}, 'init_mem', f'(ite {cmpfn(reg(m,"r1"), reg(m,rhs))} {bv64(e + 4)} {bv64(e)})', [])))

    # 6. Multi-statement peephole shapes
    # set d, 0; add d, s (d != s and d == s!)
    cases.append(('shape set0+add', 'set r0, 0\nadd r0, r1',
                  lambda a, m, s, e: ({m['r0']: reg(m, 'r1')}, 'init_mem', bv64(e), [])))
    cases.append(('shape set0+add self', 'set r0, 0\nadd r0, r0',
                  lambda a, m, s, e: ({m['r0']: bv64(0)}, 'init_mem', bv64(e), [])))

    # mov d, s; add d, imm & mov d, s; add d, reg (both d != r and d == r and r == r6/r0!)
    cases.append(('shape mov+add imm', 'mov r0, r1\nadd r0, 40',
                  lambda a, m, s, e: ({m['r0']: f'(bvadd {reg(m,"r1")} {bv64(40)})'}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+add imm0', 'mov r0, r1\nadd r0, 0',
                  lambda a, m, s, e: ({m['r0']: reg(m, 'r1')}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+add reg', 'mov r0, r1\nadd r0, r2',
                  lambda a, m, s, e: ({m['r0']: f'(bvadd {reg(m,"r1")} {reg(m,"r2")})'}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+add d==r', 'mov r0, r1\nadd r0, r0',
                  lambda a, m, s, e: ({m['r0']: f'(bvadd {reg(m,"r1")} {reg(m,"r1")})'}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+add r6', 'mov r1, r2\nadd r1, r6',
                  lambda a, m, s, e: ({m['r1']: f'(bvadd {reg(m,"r2")} {reg(m,"r6")})'}, 'init_mem', bv64(e), [])))

    # mov d, s; sub d, imm & reg
    cases.append(('shape mov+sub imm', 'mov r0, r1\nsub r0, 16',
                  lambda a, m, s, e: ({m['r0']: f'(bvsub {reg(m,"r1")} {bv64(16)})'}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+sub reg', 'mov r0, r1\nsub r0, r2',
                  lambda a, m, s, e: ({m['r0']: f'(bvsub {reg(m,"r1")} {reg(m,"r2")})'}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+sub d==r', 'mov r0, r1\nsub r0, r0',
                  lambda a, m, s, e: ({m['r0']: bv64(0)}, 'init_mem', bv64(e), [])))

    # mov d, s; shl/shr/sar/and/or/xor/mul
    cases.append(('shape mov+shl', 'mov r0, r1\nshl r0, 3',
                  lambda a, m, s, e: ({m['r0']: f'(bvshl {reg(m,"r1")} {bv64(3)})'}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+shr', 'mov r0, r1\nshr r0, 4',
                  lambda a, m, s, e: ({m['r0']: f'(bvlshr {reg(m,"r1")} {bv64(4)})'}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+sar', 'mov r0, r1\nsar r0, 2',
                  lambda a, m, s, e: ({m['r0']: f'(bvashr {reg(m,"r1")} {bv64(2)})'}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+and reg', 'mov r0, r1\nand r0, r2',
                  lambda a, m, s, e: ({m['r0']: f'(bvand {reg(m,"r1")} {reg(m,"r2")})'}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+or reg', 'mov r0, r1\nor r0, r2',
                  lambda a, m, s, e: ({m['r0']: f'(bvor {reg(m,"r1")} {reg(m,"r2")})'}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+xor reg', 'mov r0, r1\nxor r0, r2',
                  lambda a, m, s, e: ({m['r0']: f'(bvxor {reg(m,"r1")} {reg(m,"r2")})'}, 'init_mem', bv64(e), [])))
    cases.append(('shape mov+mul reg', 'mov r0, r1\nmul r0, r2',
                  lambda a, m, s, e: ({m['r0']: f'(bvmul {reg(m,"r1")} {reg(m,"r2")})'}, 'init_mem', bv64(e), [])))

    # mov swap-back, dead set, push+pop, st+ld, ld+ld (LDP), st+st (STP), push+push, pop+pop
    cases.append(('shape mov+mov back', 'mov r0, r1\nmov r1, r0',
                  lambda a, m, s, e: ({m['r0']: reg(m, 'r1')}, 'init_mem', bv64(e), [])))
    cases.append(('shape dead set', 'set r0, 123\nset r0, 456',
                  lambda a, m, s, e: ({m['r0']: bv64(456)}, 'init_mem', bv64(e), [])))
    cases.append(('shape push+pop same', 'push r0\npop r0',
                  lambda a, m, s, e: ({}, saved_slot(a, m, s, 'r0') if plain else 'init_mem', bv64(e), [])))
    cases.append(('shape push+pop diff', 'push r1\npop r0',
                  lambda a, m, s, e: ({m['r0']: reg(m, 'r1')}, saved_slot(a, m, s, 'r1') if plain else 'init_mem', bv64(e), [])))
    cases.append(('shape st+ld diff', 'st [r2 + 16], r1\nld r0, [r2 + 16]',
                  lambda a, m, s, e: ({m['r0']: reg(m, 'r1')},
                                      store_le('init_mem', f'(bvadd {reg(m,"r2")} {bv64(16)})', reg(m, 'r1'), 8),
                                      bv64(e), [])))
    cases.append(('shape st+ld same', 'st [r2 + 16], r1\nld r1, [r2 + 16]',
                  lambda a, m, s, e: ({},
                                      store_le('init_mem', f'(bvadd {reg(m,"r2")} {bv64(16)})', reg(m, 'r1'), 8),
                                      bv64(e), [])))
    cases.append(('shape ld+ld pair', 'ld r0, [r2 + 16]\nld r1, [r2 + 24]',
                  lambda a, m, s, e: ({
                      m['r0']: load_le('init_mem', f'(bvadd {reg(m,"r2")} {bv64(16)})', 8),
                      m['r1']: load_le('init_mem', f'(bvadd {reg(m,"r2")} {bv64(24)})', 8),
                  }, 'init_mem', bv64(e), [])))
    cases.append(('shape st+st pair', 'st [r2 + 16], r0\nst [r2 + 24], r1',
                  lambda a, m, s, e: ({},
                                      store_le(
                                          store_le('init_mem', f'(bvadd {reg(m,"r2")} {bv64(16)})', reg(m, 'r0'), 8),
                                          f'(bvadd {reg(m,"r2")} {bv64(24)})', reg(m, 'r1'), 8),
                                      bv64(e), [])))
    cases.append(('shape push+push', 'push r0\npush r1',
                  lambda a, m, s, e: (
                      {s: f'(bvsub {sp(s)} {bv64(2 * prove.ARCH_INFO[a][4])})'},
                      store_le(
                          store_le('init_mem', f'(bvsub {sp(s)} {bv64(prove.ARCH_INFO[a][4])})', reg(m, 'r0'), 8),
                          f'(bvsub {sp(s)} {bv64(2 * prove.ARCH_INFO[a][4])})', reg(m, 'r1'), 8),
                      bv64(e), [])))
    cases.append(('shape pop+pop', 'pop r0\npop r1',
                  lambda a, m, s, e: (
                      {
                          m['r0']: load_le('init_mem', sp(s), 8),
                          m['r1']: load_le('init_mem', f'(bvadd {sp(s)} {bv64(prove.ARCH_INFO[a][4])})', 8),
                          s: f'(bvadd {sp(s)} {bv64(2 * prove.ARCH_INFO[a][4])})',
                      },
                      'init_mem', bv64(e), [])))

    # 7. Post-increment pointer loops (AArch64 ldr.post/str.post/ldrw.post/strw.post/ldrb.post/strb.post)
    for (op, sz, load_or_st, delta) in [
        ('ld',  8, 'ld',  8), ('ld',  8, 'ld', -8),
        ('st',  8, 'st',  8), ('st',  8, 'st', -8),
        ('ld4', 4, 'ld',  4), ('ld4', 4, 'ld', -4),
        ('st4', 4, 'st',  4), ('st4', 4, 'st', -4),
        ('ld1', 1, 'ld',  1), ('ld1', 1, 'ld', -1),
        ('st1', 1, 'st',  1), ('st1', 1, 'st', -1),
    ]:
        step = f'add r1, {delta}' if delta > 0 else f'sub r1, {-delta}'
        if load_or_st == 'ld':
            asm = f'{op} r0, [r1 + 0]\n{step}'
            cases.append((f'postinc {op} {delta:+d}', asm,
                          lambda a, m, s, e, sz=sz, delta=delta: (
                              {m['r0']: load_le('init_mem', reg(m, 'r1'), sz),
                               m['r1']: f'(bvadd {reg(m,"r1")} {bv64(delta)})'},
                              'init_mem', bv64(e), [])))
        else:
            asm = f'{op} [r1 + 0], r0\n{step}'
            cases.append((f'postinc {op} {delta:+d}', asm,
                          lambda a, m, s, e, sz=sz, delta=delta: (
                              {m['r1']: f'(bvadd {reg(m,"r1")} {bv64(delta)})'},
                              store_le('init_mem', reg(m, 'r1'), reg(m, 'r0'), sz),
                              bv64(e), [])))
    # Post-increment safety canaries: Rt == Rn (MUST NOT emit CONSTRAINED UNPREDICTABLE post-index) & :reg RHS
    cases.append(('postinc ld d==p', 'ld r1, [r1 + 0]\nadd r1, 8',
                  lambda a, m, s, e: ({m['r1']: f'(bvadd {load_le("init_mem", reg(m, "r1"), 8)} {bv64(8)})'},
                                      'init_mem', bv64(e), [])))
    cases.append(('postinc st s==p', 'st [r1 + 0], r1\nadd r1, 8',
                  lambda a, m, s, e: ({m['r1']: f'(bvadd {reg(m,"r1")} {bv64(8)})'},
                                      store_le('init_mem', reg(m, 'r1'), reg(m, 'r1'), 8),
                                      bv64(e), [])))
    cases.append(('postinc ld+add reg', 'ld r0, [r1 + 0]\nadd r1, r2',
                  lambda a, m, s, e: ({m['r0']: load_le('init_mem', reg(m, 'r1'), 8),
                                       m['r1']: f'(bvadd {reg(m,"r1")} {reg(m,"r2")})'},
                                      'init_mem', bv64(e), [])))
    cases.append(('postinc ld1+add r6', 'ld1 r0, [r1 + 0]\nadd r1, r6',
                  lambda a, m, s, e: ({m['r0']: load_le('init_mem', reg(m, 'r1'), 1),
                                       m['r1']: f'(bvadd {reg(m,"r1")} {reg(m,"r6")})'},
                                      'init_mem', bv64(e), [])))

    # 8. Ghost-register intra-block constant & copy propagation
    cases.append(('ghost redun set', 'set r0, 42\nadd r2, 1\nset r0, 42',
                  lambda a, m, s, e: ({m['r0']: bv64(42),
                                       m['r2']: f'(bvadd {reg(m,"r2")} {bv64(1)})'}, 'init_mem', bv64(e), [])))
    cases.append(('ghost redun mov', 'mov r1, r0\nadd r2, 1\nmov r1, r0',
                  lambda a, m, s, e: ({m['r1']: reg(m, 'r0'),
                                       m['r2']: f'(bvadd {reg(m,"r2")} {bv64(1)})'}, 'init_mem', bv64(e), [])))
    cases.append(('ghost sym mov', 'mov r1, r0\nadd r2, 1\nmov r0, r1',
                  lambda a, m, s, e: ({m['r1']: reg(m, 'r0'),
                                       m['r2']: f'(bvadd {reg(m,"r2")} {bv64(1)})'}, 'init_mem', bv64(e), [])))
    cases.append(('ghost kill src', 'mov r1, r0\nadd r0, 1\nmov r1, r0',
                  lambda a, m, s, e: ({m['r0']: f'(bvadd {reg(m,"r0")} {bv64(1)})',
                                       m['r1']: f'(bvadd {reg(m,"r0")} {bv64(1)})'}, 'init_mem', bv64(e), [])))
    cases.append(('ghost fold add', 'set r0, 10\nadd r0, 5',
                  lambda a, m, s, e: ({m['r0']: bv64(15)}, 'init_mem', bv64(e), [])))
    cases.append(('ghost fold sub', 'set r0, 10\nsub r0, 3',
                  lambda a, m, s, e: ({m['r0']: bv64(7)}, 'init_mem', bv64(e), [])))
    cases.append(('ghost fold mul', 'set r0, 7\nmul r0, 6',
                  lambda a, m, s, e: ({m['r0']: bv64(42)}, 'init_mem', bv64(e), [])))
    cases.append(('ghost fold shl', 'set r0, 3\nshl r0, 4',
                  lambda a, m, s, e: ({m['r0']: bv64(48)}, 'init_mem', bv64(e), [])))
    cases.append(('ghost prop mul', 'set r1, 8\nmul r0, r1',
                  lambda a, m, s, e: ({m['r1']: bv64(8),
                                       m['r0']: f'(bvmul {reg(m,"r0")} {bv64(8)})'}, 'init_mem', bv64(e), [])))
    cases.append(('ghost prop add1', 'set r1, 1\nadd r0, r1',
                  lambda a, m, s, e: ({m['r1']: bv64(1),
                                       m['r0']: f'(bvadd {reg(m,"r0")} {bv64(1)})'}, 'init_mem', bv64(e), [])))
    cases.append(('ghost prop jeq0', 'set r1, 0\njeq r0, r1, target',
                  lambda a, m, s, e: ({m['r1']: bv64(0)}, 'init_mem',
                                      f'(ite (= {reg(m,"r0")} {bv64(0)}) {bv64(e + 4)} {bv64(e)})', [])))
    cases.append(('ghost const jeq T', 'set r0, 5\njeq r0, 5, target',
                  lambda a, m, s, e: ({m['r0']: bv64(5)}, 'init_mem', bv64(e + 4), [])))
    cases.append(('ghost const jeq F', 'set r0, 5\njeq r0, 6, target',
                  lambda a, m, s, e: ({m['r0']: bv64(5)}, 'init_mem', bv64(e), [])))
    # Compare to value and register shifts write d (and x86-64's t0) through untracked native rules
    cases.append(('ghost kill cset', 'set r0, 5\ncset.eq r0, r1, r2\nadd r0, 1',
                  lambda a, m, s, e: ({m['r0']: f'(bvadd (ite (= {reg(m,"r1")} {reg(m,"r2")}) {bv64(1)} {bv64(0)})'
                                                f' {bv64(1)})'}, 'init_mem', bv64(e), [])))
    cases.append(('ghost kill shlv', 'set r1, 3\nshlv r1, r2\nadd r1, 1',
                  lambda a, m, s, e: ({m['r1']: f'(bvadd (bvshl {bv64(3)} (bvand {reg(m,"r2")} {bv64(63)}))'
                                                f' {bv64(1)})'}, 'init_mem', bv64(e), [])))
    cases.append(('ghost kill shlv r3', 'set r3, 2\nshrv r0, r1\nshlv r3, r3\nadd r3, 1',
                  lambda a, m, s, e: ({m['r0']: f'(bvlshr {reg(m,"r0")} (bvand {reg(m,"r1")} {bv64(63)}))',
                                       m['r3']: bv64(9)}, 'init_mem', bv64(e), [])))
    for op, expr in [('and', 'bvand'), ('or', 'bvor'), ('xor', 'bvxor')]:
        cases.append((f'mov+{op} immediate', f'mov r0, r1\n{op} r0, 7',
                      lambda a, m, s, e, expr=expr: (
                          {m['r0']: f'({expr} {reg(m,"r1")} {bv64(7)})'}, 'init_mem', bv64(e), [])))
    for op, expr in [('shr', 'bvlshr'), ('sar', 'bvashr')]:
        cases.append((op, f'{op} r0, 3', lambda a, m, s, e, expr=expr: (
            {m['r0']: f'({expr} {reg(m,"r0")} {bv64(3)})'}, 'init_mem', bv64(e), [])))
    for op, sz in [('ld', 8), ('ld4', 4), ('st', 8), ('st4', 4), ('st1', 1)]:
        for step in (['sub'] if op == 'ld' else ['add', 'sub'] if op == 'st' else ['add']):
            load = op.startswith('ld')
            args = 'r0, [r1 + 0]' if load else '[r1 + 0], r0'
            def pointer_step(a, m, s, e, step=step, sz=sz, load=load):
                ptr, val = reg(m, 'r1'), reg(m, 'r0')
                writes = {m['r1']: f'(bv{step} {ptr} {reg(m,"r2")})'}
                if load:
                    writes[m['r0']] = load_le('init_mem', ptr, sz)
                mem = 'init_mem' if load else store_le('init_mem', ptr, val, sz)
                return writes, mem, bv64(e), []
            cases.append((f'{op}+{step} reg', f'{op} {args}\n{step} r1, r2', pointer_step))
    return cases

def build_types_cases(plain=False):
    """Return (preamble, cases) proving direct lib/types.fi specializations in lib/opt-*.fi."""
    def reg(m, name): return f'init_r{m[name]}'
    types_inc = os.path.join(ROOT, 'lib', 'types.fi')
    preamble = (
        f'include "{types_inc}"\n'
        'struct Pair\n'
        '    field Pair.a :: t.u64\n'
        '    field Pair.b :: t.u64\n'
        'struct.end\n'
        'struct Tri\n'
        '    field Tri.a :: t.u64\n'
        '    field Tri.b :: t.u64\n'
        '    field Tri.c :: t.u64\n'
        'struct.end\n'
        'struct Big\n'
        '    field Big.a :: t.u64\n'
        '    field Big.b :: t.u64\n'
        '    field Big.c :: t.u64\n'
        '    field Big.d :: t.u64\n'
        '    field Big.e :: t.u64\n'
        'struct.end\n'
    )
    cases = []
    # lea.f: offset 0, nonzero offset, d == b
    cases.append(('types lea.f off0', 'as r1, *Pair\nlea.f r0, r1, Pair.a',
                  lambda a, m, s, e: ({m['r0']: reg(m, 'r1')}, 'init_mem', bv64(e), [])))
    cases.append(('types lea.f off8', 'as r1, *Pair\nlea.f r0, r1, Pair.b',
                  lambda a, m, s, e: ({m['r0']: f'(bvadd {reg(m,"r1")} {bv64(8)})'}, 'init_mem', bv64(e), [])))
    cases.append(('types lea.f same', 'as r1, *Pair\nlea.f r1, r1, Pair.b',
                  lambda a, m, s, e: ({m['r1']: f'(bvadd {reg(m,"r1")} {bv64(8)})'}, 'init_mem', bv64(e), [])))
    # idx.ptr across power-of-2 (1,2,4,8,16) and non-power-of-2 (24,40) element sizes
    for ty, elem_sz in [('t.u8', 1), ('t.u16', 2), ('t.u32', 4), ('t.u64', 8),
                        ('Pair', 16), ('Tri', 24), ('Big', 40)]:
        cases.append((f'types idx.ptr *{elem_sz}', f'as r1, *{ty}\nidx.ptr r1, r2',
                      lambda a, m, s, e, elem_sz=elem_sz: (
                          {m['r1']: f'(bvadd {reg(m,"r1")} (bvmul {reg(m,"r2")} {bv64(elem_sz)}))'},
                          saved_slot(a, m, s, 'r6') if plain and elem_sz > 1 else 'init_mem', bv64(e), [])))
    # Typed adjacent get;get (LDP on a64) and set;set (STP on a64) and set;get forwarding
    cases.append(('types get+get pair', 'as r2, *Pair\nget r0, r2, Pair.a\nget r1, r2, Pair.b',
                  lambda a, m, s, e: ({
                      m['r0']: load_le('init_mem', reg(m, 'r2'), 8),
                      m['r1']: load_le('init_mem', f'(bvadd {reg(m,"r2")} {bv64(8)})', 8),
                  }, 'init_mem', bv64(e), [])))
    cases.append(('types set+set pair', 'as r2, *Pair\nas r0, t.u64\nas r1, t.u64\nset r2, Pair.a, r0\nset r2, Pair.b, r1',
                  lambda a, m, s, e: ({},
                                      store_le(
                                          store_le('init_mem', reg(m, 'r2'), reg(m, 'r0'), 8),
                                          f'(bvadd {reg(m,"r2")} {bv64(8)})', reg(m, 'r1'), 8),
                                      bv64(e), [])))
    cases.append(('types set+get fwd', 'as r2, *Pair\nas r0, t.u64\nset r2, Pair.b, r0\nget r1, r2, Pair.b',
                  lambda a, m, s, e: ({m['r1']: reg(m, 'r0')},
                                      store_le('init_mem', f'(bvadd {reg(m,"r2")} {bv64(8)})', reg(m, 'r0'), 8),
                                      bv64(e), [])))
    return preamble, cases

def test_ghost_label_forget():
    """Verify ghost register facts are forgotten at labels (never elide across a branch target!)."""
    with tempfile.TemporaryDirectory() as td:
        for arch in ('x64', 'a64', 'rv64'):
            inc = os.path.join(ROOT, 'lib', f'lira-{arch}.fi')
            opt = os.path.join(ROOT, 'lib', f'opt-{arch}.fi')
            s1 = os.path.join(td, f'lbl1_{arch}.fi')
            s2 = os.path.join(td, f'lbl2_{arch}.fi')
            b1 = os.path.join(td, f'lbl1_{arch}.bin')
            b2 = os.path.join(td, f'lbl2_{arch}.bin')
            open(s1, 'w').write(f'include "{inc}"\nset r0, 5\nset r0, 5\n')
            open(s2, 'w').write(f'include "{inc}"\nset r0, 5\nmerge:\nset r0, 5\n')
            subprocess.run([FIAT, '--with', opt, s1, b1], check=True)
            subprocess.run([FIAT, '--with', opt, s2, b2], check=True)
            n1 = os.path.getsize(b1)
            n2 = os.path.getsize(b2)
            assert n2 == 2 * n1 and n1 > 0, f'{arch}: label did not forget ghost constant ({n1}B vs {n2}B)'
        print('ok  all: ghost constant/copy facts forgotten at every label (x64, a64, rv64)')

def test_constant_operands():
    """A fold or fusion must not turn a register into its encoding number."""
    cases = ['set r0, r1', 'set r0, r1\nset r0, 2',
             'ld r0, [r1 + r0]', 'st [r1 + r0], r2',
             'st [r1 + r2], r0\nld r3, [r1 + r2]',
             'ld r2, [r1 + r0]\nld r3, [r1 + 8]',
             'st [r1 + 0], r2\nst [r1 + x8], r3']
    for op in ('shl', 'shr', 'sar'):
        cases.extend(f'{prefix}\n{op} r0, r1' for prefix in ('set r0, 7', 'mov r0, r2'))
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, 'operand.fi')
        for arch in ('x64', 'a64', 'rv64'):
            for body in cases:
                if 'x8' in body and arch != 'a64':
                    continue
                with open(src, 'w') as f:
                    f.write(f'include "{ROOT}/lib/lira-{arch}.fi"\n{body}\n')
                for fiat in (FIAT0, FIAT):
                    result = subprocess.run([fiat, '--with', f'{ROOT}/lib/opt-{arch}.fi',
                                             src, os.path.join(td, 'out')], capture_output=True)
                    assert result.returncode > 0 and b'constant' in result.stderr, (
                        arch, fiat, body, result.stderr)


def exercise_hits(trace):
    """Only credit matches below opt.exercise in the final settling round."""
    last = None
    hits, exercise = set(), set()
    with trace.open() as events:
        for line in events:
            event = json.loads(line)
            if last != event['round']:
                last = event['round']
                hits.clear()
                exercise.clear()
            if event.get('rule', '').startswith('opt.exercise@') or event['parent'] in exercise:
                exercise.add(event['id'])
                if event.get('overlay'):
                    hits.add((Path(event['file']).name, event['line']))
    return hits


def qemu_for(arch):
    name = {'x64': 'qemu-x86_64', 'a64': 'qemu-aarch64', 'rv64': 'qemu-riscv64'}[arch]
    return shutil.which(name) or name + '-static'


def test_inline(arch, coverage):
    # The overlay defines dormant examples. Copy just the example into the plain
    # source so both builds expand the same Fiat shape without importing any rewrites.
    opt = Path(ROOT, 'lib', f'opt-{arch}.fi')
    examples = {}
    for path in (opt, Path(ROOT, 'lib', 'opt-ghost.fi')):
        text = path.read_text()
        for name, body in re.findall(r'^rule (opt\.test\.[\w.]+)[ \t]*\n(.*?)^end\s*$', text, re.M | re.S):
            assert name not in examples, f'duplicate example {name}'
            examples[name] = body

    with tempfile.TemporaryDirectory() as td:
        src, binary = Path(td, 'example.fi'), Path(td, 'example')
        for name, body in examples.items():
            outcome = body.strip().splitlines()[-1].split()[0]
            assert outcome in ('expect', 'observe', 'reject'), name
            expected = None
            for flags in ([], ['--with', opt]):
                fixture = '' if flags else f'rule {name}\n{body}end\n'
                src.write_text(f'''include "{ROOT}/lib/lira-{arch}.fi"
include "{ROOT}/lib/elf.fi"
include "{ROOT}/lib/linux.fi"
include "{ROOT}/spikes/opt-test.fi"
include "{ROOT}/lib/types.fi"
struct Pair
    field Pair.a :: t.u64
    field Pair.b :: t.u64
struct.end
scratch:
    emit 8, 0x1234567887654321, 0, 0, 0, 0
{fixture}
main:
    begin
    {name}
image_end:
org image_end + 8192
bss_end:
''')
                trace = Path(td, 'events')
                command = [FIAT, '--trace', trace, *flags] if flags else [FIAT]
                if outcome == 'reject':
                    result = subprocess.run([*command, src, binary], capture_output=True)
                    assert result.returncode > 0 and b'constant' in result.stderr, (arch, name, result.stderr)
                    if flags:
                        coverage.setdefault(name, []).append(result.stderr)
                    continue
                subprocess.run([*command, src, binary], check=True)
                bootstrap = Path(td, 'bootstrap')
                subprocess.run([FIAT0, *flags, src, bootstrap], check=True)
                assert bootstrap.read_bytes() == binary.read_bytes(), (arch, name, flags, 'bootstrap differs')
                binary.chmod(0o755)
                got = subprocess.check_output([qemu_for(arch), binary], timeout=10)
                assert len(got) == 8, (arch, name, got)
                if expected is None:
                    expected = binary.read_bytes()[-8:] if outcome == 'expect' else got
                if outcome == 'expect':
                    assert expected == binary.read_bytes()[-8:], (arch, name, 'expect changed')
                assert got == expected, (arch, name, flags, got.hex(), expected.hex())
                if flags:
                    hits = exercise_hits(trace)
                    for filename, number in hits:
                        coverage.setdefault((filename, number), set()).add(name)
    print(f'ok  {arch}: {len(examples)} inline examples plain and optimized')


def check_examples(path, coverage):
    """Each optimizer rule must name an example that actually chose it."""
    count = 0
    example = None
    for n, line in enumerate(path.read_text().splitlines(), 1):
        code = line.split(';', 1)[0].strip()
        if not code:
            continue
        if code.startswith('@'):
            match = re.fullmatch(r'@tested\s+"(opt\.test\.[\w.]+)"', code)
            if match:
                example = match[1]
            continue
        if code.split()[:1] == ['rule'] and not code.startswith('rule opt.test.'):
            count += 1
            where = f'{path.name}:{n} {code}'
            assert example, f'{where} needs an inline @tested example'
            # Refusals produce diagnostics instead of a successful assembly trace.
            refusal = re.search(r'=> assert 0, "([^"]+)"', code)
            if refusal:
                errors = coverage.get(example, [])
                assert errors and all(refusal[1].encode() in error for error in errors), where
            else:
                hits = coverage.get((path.name, n), set())
                assert example in hits, f'{where} missed by {example} in when (hit by {sorted(hits)})'
        example = None
    print(f'ok  {path.name}: {count} rule and shape examples checked')


def test_leaf_elision():
    """Verify stack elision on leaf functions and preservation on non-leaves."""
    with tempfile.TemporaryDirectory() as td:
        for arch in ('x64', 'a64', 'rv64'):
            qemu = qemu_for(arch)
            inc_lira = os.path.join(ROOT, 'lib', f'lira-{arch}.fi')
            inc_elf = os.path.join(ROOT, 'lib', 'elf.fi')
            inc_lin = os.path.join(ROOT, 'lib', 'linux.fi')
            opt = os.path.join(ROOT, 'lib', f'opt-{arch}.fi')
            src = os.path.join(td, f'leaf_{arch}.fi')
            b_plain = os.path.join(td, f'leaf_plain_{arch}')
            b_opt = os.path.join(td, f'leaf_opt_{arch}')
            prog = f'''include "{inc_lira}"
include "{inc_elf}"
include "{inc_lin}"
; Leaf function with loop + 2 return paths (must elide push/pop lr on a64/rv64)
leaf_sum:
    begin
    jeq r0, 0, .zero
    set r1, 0
.lp:
    add r1, r0
    sub r0, 1
    jne r0, 0, .lp
    mov r0, r1
    return
.zero:
    set r0, 0
    return
; Non-leaf function calling leaf_sum twice (must preserve push/pop lr)
outer:
    begin
    push s0
    mov s0, r0
    call leaf_sum
    mov r2, r0
    mov r0, s0
    add r0, 1
    push r2
    call leaf_sum
    pop r2
    add r0, r2
    pop s0
    return
main:
    begin
    set r0, 10
    call outer
    ; expected = sum(1..10) + sum(1..11) = 55 + 66 = 121 ('y')
    push r0
    getsp r1
    set r0, 1
    set r2, 1
    dev DEV_WRITE
    pop r0
    return
image_end:
org image_end + 8192
bss_end:
'''
            open(src, 'w').write(prog)
            subprocess.run([FIAT, src, b_plain], check=True)
            subprocess.run([FIAT, '--with', opt, src, b_opt], check=True)
            os.chmod(b_plain, 0o755)
            os.chmod(b_opt, 0o755)
            o_plain = subprocess.run([qemu, b_plain], capture_output=True, check=True).stdout
            o_opt = subprocess.run([qemu, b_opt], capture_output=True, check=True).stdout
            assert o_plain == b'y' and o_opt == b'y', f'{arch}: leaf test output {o_plain!r} vs {o_opt!r}'
            if arch in ('a64', 'rv64'):
                # Measure exact byte size of leaf_sum alone (plain vs opt)
                sf_leaf = os.path.join(td, f'only_leaf_{arch}.fi')
                bf_p = os.path.join(td, f'only_leaf_p_{arch}.bin')
                bf_o = os.path.join(td, f'only_leaf_o_{arch}.bin')
                open(sf_leaf, 'w').write(
                    f'include "{inc_lira}"\nleaf:\nbegin\njeq r0, 0, .z\nadd r0, 1\nreturn\n.z:\nreturn\n'
                )
                subprocess.run([FIAT, sf_leaf, bf_p], check=True)
                subprocess.run([FIAT, '--with', opt, sf_leaf, bf_o], check=True)
                saved = os.path.getsize(bf_p) - os.path.getsize(bf_o)
                min_exp = 12 if arch == 'a64' else 24  # 1 begin + 2 returns elided
                assert saved >= min_exp, f'{arch}: leaf elision saved only {saved}B (expected >= {min_exp}B)'
        print('ok  all: leaf-function begin/return elision + non-leaf preservation verified under QEMU (x64, a64, rv64)')

def test_provenance():
    """Verify --provenance, --why, --coverage, and source-level `with` for lib/opt-{x64,a64,rv64}.fi."""
    with tempfile.TemporaryDirectory() as td:
        for arch in ('x64', 'a64', 'rv64'):
            opt = os.path.join(ROOT, 'lib', f'opt-{arch}.fi')
            inc = os.path.join(ROOT, 'lib', f'lira-{arch}.fi')
            src_plain = os.path.join(td, f'p_{arch}.fi')
            src_with = os.path.join(td, f'w_{arch}.fi')
            body = (
                f'include "{inc}"\n'
                'main:\n'
                '    set r0, 0\n'
                '    mov r1, r2\n'
                '    add r1, 16\n'
                '    mul r3, 8\n'
                '    jeq r0, 0, done\n'
                '    st [r2 + 0], r1\n'
                '    ld r4, [r2 + 0]\n'
                'done:\n'
                '    mov r0, r0\n'
            )
            open(src_plain, 'w').write(body)
            open(src_with, 'w').write(f'with "{opt}"\n' + body)

            b_base = os.path.join(td, f'base_{arch}.bin')
            b_cli = os.path.join(td, f'cli_{arch}.bin')
            b_src = os.path.join(td, f'src_{arch}.bin')
            b_f0 = os.path.join(td, f'f0_{arch}.bin')
            prov = os.path.join(td, f'prov_{arch}.json')

            subprocess.run([FIAT, src_plain, b_base], check=True)
            r_cli = subprocess.run([FIAT, '--with', opt, '--coverage', '--provenance', prov, src_plain, b_cli],
                                   capture_output=True, text=True, check=True)
            subprocess.run([FIAT, src_with, b_src], check=True)
            subprocess.run([FIAT0, '--with', opt, src_plain, b_f0], check=True)

            d_base = open(b_base, 'rb').read()
            d_cli = open(b_cli, 'rb').read()
            d_src = open(b_src, 'rb').read()
            d_f0 = open(b_f0, 'rb').read()
            assert d_cli == d_src == d_f0, f'{arch}: --with / source with / fiat0 mismatch'
            assert len(d_cli) < len(d_base), f'{arch}: overlay did not shrink ({len(d_base)} -> {len(d_cli)})'

            rec = json.load(open(prov))
            assert any(f'opt-{arch}.fi' in o for o in rec['overlays']), f'{arch}: overlay missing from provenance'
            # Check complete non-overlapping byte accounting
            at = 0
            for row in sorted(rec['bytes'], key=lambda x: x['offset']):
                assert row['offset'] == at, f'{arch}: provenance gap/overlap at {at} vs {row["offset"]}'
                at += row['size']
            assert at == len(d_cli), f'{arch}: provenance size mismatch {at} != {len(d_cli)}'
            # Both single-statement overlay rules AND multi-statement overlay shapes must appear in provenance rules!
            ov_rules = [r for b in rec['bytes'] for r in b.get('rules', []) if r.get('overlay')]
            assert any(r.get('kind') == 'shape' for r in ov_rules), f'{arch}: no overlay shape in provenance!'
            assert any(not r.get('kind') == 'shape' for r in ov_rules), f'{arch}: no overlay rule in provenance!'
            assert any(r.get('proven') for r in ov_rules), f'{arch}: missing @proven in provenance rules!'
            assert 'shape: applied' in r_cli.stdout, f'{arch}: shape missing from --coverage:\n{r_cli.stdout}'

            # Verify --why on an optimized instruction address shows "(overlay)" and "@proven"
            first_ov_cell = next(b for b in rec['bytes'] if any(r.get('overlay') and r.get('proven') for r in b.get('rules', [])))
            r_why = subprocess.run([FIAT, '--with', opt, '--why', hex(first_ov_cell['at']), src_plain, b_cli],
                                   capture_output=True, text=True, check=True)
            assert '(overlay)' in r_why.stdout and f'opt-{arch}.fi' in r_why.stdout and '@proven ' in r_why.stdout, \
                f'{arch}: --why did not attribute overlay/@proven:\n{r_why.stdout}'
            print(f'ok  {arch}: provenance + --why + --coverage + byte-identity ({len(d_base)}B -> {len(d_cli)}B, {len(ov_rules)} overlay rule/shape hits)')

def main():
    coverage = {}
    for arch in ('x64', 'a64', 'rv64'):
        test_inline(arch, coverage)
        check_examples(Path(ROOT, 'lib', f'opt-{arch}.fi'), coverage)
    check_examples(Path(ROOT, 'lib', 'opt-ghost.fi'), coverage)
    if sys.argv[1:] == ['--inline']:
        return 0
    test_leaf_elision()
    failed = 0
    for arch in ('x64', 'a64', 'rv64'):
        opt = Path(ROOT, 'lib', f'opt-{arch}.fi')
        for mode, overlay in [('plain', None), ('optimized', opt)]:
            plain = overlay is None
            pre, typed = build_types_cases(plain)
            cases = build_opt_cases(plain)
            passed = 0
            for preamble, group in [('', cases), (pre, typed)]:
                for label, asm, spec_fn in group:
                    ok, msg = prove.prove_case(arch, asm, spec_fn, fiat=FIAT0, overlay=overlay,
                                               preamble=preamble)
                    if ok:
                        passed += 1
                    else:
                        failed += 1
                        print(f'FAIL {arch} {mode} {label}: {msg}', file=sys.stderr)
            print(f'{arch} {mode}: {passed}/{len(cases)+len(typed)} proofs passed')
    if failed:
        return 1
    test_ghost_label_forget()
    test_constant_operands()
    test_provenance()
    return 0

if __name__ == '__main__':
    sys.exit(main())
