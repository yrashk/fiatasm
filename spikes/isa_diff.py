#!/usr/bin/env python3
"""M4 differential oracle: assemble x86-64 and AArch64 instruction families with Fiat and
GNU as, compare objdump disassembly line-for-line, check negative cases fail cleanly,
and verify the disassembler (tools/fm/dis.c) round-trips every form."""
import os, re, subprocess, sys, tempfile
sys.path.insert(0, 'tools')
import means as dis

def disasm_raw(arch, data, vma=0x400000):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, 'raw.bin')
        open(p, 'wb').write(data)
        if arch == 'x64':
            cmd = ['objdump', '-w', '-D', '-b', 'binary', '-m', 'i386:x86-64', '-M', 'intel', f'--adjust-vma={vma}', p]
        else:
            cmd = ['aarch64-linux-gnu-objdump', '-D', '-b', 'binary', '-m', 'aarch64', f'--adjust-vma={vma}', p]
        out = subprocess.check_output(cmd, text=True)
    insns = []
    for line in out.splitlines():
        m = re.match(r'\s*([0-9a-f]+):\s+((?:[0-9a-f]{2}\s+)+|[0-9a-f]{8}\s+)\s*(.*)$', line)
        if m:
            raw = m.group(3)
            if arch == 'x64': raw = raw.split('#')[0]
            txt = re.sub(r'\s+', ' ', raw.split('//')[0].strip())
            insns.append(txt)
    return insns

def asm_gas(arch, gas_lines, vma=0x400000):
    with tempfile.TemporaryDirectory() as d:
        s_path = os.path.join(d, 't.s')
        o_path = os.path.join(d, 't.o')
        b_path = os.path.join(d, 't.bin')
        if arch == 'x64':
            hdr = '.intel_syntax noprefix\n.text\n'
            as_cmd = ['as', '--64', '-o', o_path, s_path]
            oc_cmd = ['objcopy', '-O', 'binary', '-j', '.text', o_path, b_path]
        else:
            hdr = '.arch armv8.1-a\n.text\n'
            as_cmd = ['aarch64-linux-gnu-as', '-o', o_path, s_path]
            oc_cmd = ['aarch64-linux-gnu-objcopy', '-O', 'binary', '-j', '.text', o_path, b_path]
        open(s_path, 'w').write(hdr + '\n'.join(gas_lines) + '\n')
        subprocess.run(as_cmd, check=True)
        subprocess.run(oc_cmd, check=True)
        return open(b_path, 'rb').read()

def asm_fiat(arch, fiat_lines, vma=0x400000):
    with tempfile.TemporaryDirectory() as d:
        i_path = os.path.join(d, 't.fi')
        o_path = os.path.join(d, 't.bin')
        lib_abs = os.path.abspath(f'lib/{arch}.fi')
        open(i_path, 'w').write(f'include "{lib_abs}"\norg {vma}\n' + '\n'.join(fiat_lines) + '\n')
        p = subprocess.run(['build/fiat0', i_path, o_path], capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(p.stderr)
        return open(o_path, 'rb').read()

def norm(arch, s):
    s = re.sub(r'\s+', ' ', s.strip())
    s = re.sub(r'\s*<[^>]*>', '', s)
    s = s.replace('rex.W ', '').replace('rex ', '')
    s = s.replace('+0x0]', ']')
    s = re.sub(r'\b0x0\b', '0', s)
    return s

# ---- x86-64 test pairs: (fiat_stmt, gas_intel_stmt) ----
X64_PAIRS = [
    # Byte memory destinations
    ('add [r13 + 0], dil', 'add BYTE PTR [r13 + 0], dil'),
    ('mov1 [r13 + 0], 255', 'mov BYTE PTR [r13 + 0], 255'),
    ('add1 [r13 + 0], 255', 'add BYTE PTR [r13 + 0], 255'),
    ('add [r12 + 1], al', 'add BYTE PTR [r12 + 1], al'),
    ('mov1 [r12 + 1], 0', 'mov BYTE PTR [r12 + 1], 0'),
    ('add1 [r12 + 1], 0', 'add BYTE PTR [r12 + 1], 0'),
    ('add [rsp + 127], sil', 'add BYTE PTR [rsp + 127], sil'),
    ('mov1 [rsp + 127], 128', 'mov BYTE PTR [rsp + 127], 128'),
    ('add1 [rsp + 127], 128', 'add BYTE PTR [rsp + 127], 128'),
    ('add [r9 + -128], r8b', 'add BYTE PTR [r9 + -128], r8b'),
    ('mov1 [r9 + -128], 1', 'mov BYTE PTR [r9 + -128], 1'),
    ('add1 [r9 + -128], 1', 'add BYTE PTR [r9 + -128], 1'),
    ('add [r10 + -129], r12b', 'add BYTE PTR [r10 + -129], r12b'),
    ('mov1 [r10 + -129], -1', 'mov BYTE PTR [r10 + -129], -1'),
    ('add1 [r10 + -129], -1', 'add BYTE PTR [r10 + -129], -1'),
    ('add [rbp + 128], r9b', 'add BYTE PTR [rbp + 128], r9b'),
    ('mov1 [rbp + 128], 127', 'mov BYTE PTR [rbp + 128], 127'),
    ('add1 [rbp + 128], 127', 'add BYTE PTR [rbp + 128], 127'),
    ('add [r15 + -2147483648], cl', 'add BYTE PTR [r15 + -2147483648], cl'),
    ('mov1 [r15 + -2147483648], -128', 'mov BYTE PTR [r15 + -2147483648], -128'),
    ('add1 [r15 + -2147483648], -128', 'add BYTE PTR [r15 + -2147483648], -128'),
    ('add [r14 + 2147483647], dl', 'add BYTE PTR [r14 + 2147483647], dl'),
    ('mov1 [r14 + 2147483647], 37', 'mov BYTE PTR [r14 + 2147483647], 37'),
    ('add1 [r14 + 2147483647], 37', 'add BYTE PTR [r14 + 2147483647], 37'),
    # 32 / 16 / 8-bit moves
    ('mov eax, r8d', 'mov eax, r8d'),
    ('mov r12d, 0x12345678', 'mov r12d, 0x12345678'),
    ('mov edi, [rsp + 16]', 'mov edi, DWORD PTR [rsp + 16]'),
    ('mov [r12 + 256], r15d', 'mov DWORD PTR [r12 + 256], r15d'),
    ('mov ax, r9w', 'mov ax, r9w'),
    ('mov r10w, 0x1234', 'mov r10w, 0x1234'),
    ('mov bx, [rbp + -8]', 'mov bx, WORD PTR [rbp - 8]'),
    ('mov [rsi + 4], dx', 'mov WORD PTR [rsi + 4], dx'),
    ('mov al, dil', 'mov al, dil'),
    ('mov spl, bpl', 'mov spl, bpl'),
    ('mov r13b, 0x7F', 'mov r13b, 0x7F'),
    ('mov sil, [rax + 1]', 'mov sil, BYTE PTR [rax + 1]'),
    ('mov [r8 + 0], r14b', 'mov BYTE PTR [r8 + 0], r14b'),
    # movzx / movsx / movsxd
    ('movzx2 r8d, [rbp + 0]', 'movzx r8d, WORD PTR [rbp + 0]'),
    ('movzx2 eax, [r13 + 0]', 'movzx eax, WORD PTR [r13 + 0]'),
    ('movzx2 r12d, [rsp + 1]', 'movzx r12d, WORD PTR [rsp + 1]'),
    ('movzx2 r15d, [r12 + -1]', 'movzx r15d, WORD PTR [r12 + -1]'),
    ('movzx2 r9d, [rbx + -128]', 'movzx r9d, WORD PTR [rbx + -128]'),
    ('movzx2 edx, [r15 + 127]', 'movzx edx, WORD PTR [r15 + 127]'),
    ('movzx2 r11d, [r10 + -129]', 'movzx r11d, WORD PTR [r10 + -129]'),
    ('movzx2 r14d, [r8 + 128]', 'movzx r14d, WORD PTR [r8 + 128]'),
    ('movzx2 r8d, [rax + -2147483648]', 'movzx r8d, WORD PTR [rax + -2147483648]'),
    ('movzx2 r13d, [r13 + 2147483647]', 'movzx r13d, WORD PTR [r13 + 2147483647]'),
    ('movzx rax, sil', 'movzx rax, sil'),
    ('movzx r12, r9w', 'movzx r12, r9w'),
    ('movsx rdx, dil', 'movsx rdx, dil'),
    ('movsx r15, ax', 'movsx r15, ax'),
    ('movsx rbx, r11d', 'movsxd rbx, r11d'),
    # SIB addressing
    ('mov rax, [rbx + rcx * 1 + 0]', 'mov rax, QWORD PTR [rbx + rcx*1 + 0]'),
    ('mov r8, [r12 + r13 * 2 + 16]', 'mov r8, QWORD PTR [r12 + r13*2 + 16]'),
    ('mov rdx, [rsp + rdi * 4 + -8]', 'mov rdx, QWORD PTR [rsp + rdi*4 - 8]'),
    ('mov [r15 + r9 * 8 + 512], r14', 'mov QWORD PTR [r15 + r9*8 + 512], r14'),
    ('lea r10, [rbp + rax * 8 + 32]', 'lea r10, [rbp + rax*8 + 32]'),
    # 32-bit ALU
    ('add eax, ebx', 'add eax, ebx'),
    ('sub r8d, r9d', 'sub r8d, r9d'),
    ('and ecx, edx', 'and ecx, edx'),
    ('or esi, edi', 'or esi, edi'),
    ('xor r12d, r13d', 'xor r12d, r13d'),
    ('cmp r14d, r15d', 'cmp r14d, r15d'),
    # Shifts, rotates, unary, test, bit ops
    ('neg rax', 'neg rax'),
    ('not r12', 'not r12'),
    ('test rdi, rsi', 'test rdi, rsi'),
    ('test r8, 0xFF', 'test r8, 0xFF'),
    ('rol rax, 5', 'rol rax, 5'),
    ('ror r15, 13', 'ror r15, 13'),
    ('shl rbx, cl', 'shl rbx, cl'),
    ('shr r9, cl', 'shr r9, cl'),
    ('sar r14, cl', 'sar r14, cl'),
    ('bt rax, rcx', 'bt rax, rcx'),
    ('bts r8, r9', 'bts r8, r9'),
    ('btr r10, r11', 'btr r10, r11'),
    ('btc r12, r13', 'btc r12, r13'),
    ('bsf rdi, rsi', 'bsf rdi, rsi'),
    ('bsr r14, r15', 'bsr r14, r15'),
    ('popcnt rax, r12', 'popcnt rax, r12'),
    ('nop', 'nop'),
    ('ud2', 'ud2'),
    ('cdq', 'cdq'),
    ('cqo', 'cqo'),
    # cmovcc & setcc
    ('cmovb rax, rbx', 'cmovb rax, rbx'),
    ('cmovae r8, r9', 'cmovae r8, r9'),
    ('cmove rcx, rdx', 'cmove rcx, rdx'),
    ('cmovne r10, r11', 'cmovne r10, r11'),
    ('cmovbe rsi, rdi', 'cmovbe rsi, rdi'),
    ('cmova r12, r13', 'cmova r12, r13'),
    ('cmovl rax, r14', 'cmovl rax, r14'),
    ('cmovge rbp, r15', 'cmovge rbp, r15'),
    ('cmovle rbx, r8', 'cmovle rbx, r8'),
    ('cmovg rdx, rcx', 'cmovg rdx, rcx'),
    ('setb al', 'setb al'),
    ('setae dil', 'setae dil'),
    ('sete cl', 'sete cl'),
    ('setne r8b', 'setne r8b'),
    ('setbe spl', 'setbe spl'),
    ('seta r12b', 'seta r12b'),
    ('setl bpl', 'setl bpl'),
    ('setge sil', 'setge sil'),
    ('setle r14b', 'setle r14b'),
    ('setg r15b', 'setg r15b'),
    # Atomics & fences
    ('xchg rax, rbx', 'xchg rax, rbx'),
    ('xchg rcx, rbx', 'xchg rcx, rbx'),
    ('xchg [rdi + 8], r8', 'xchg QWORD PTR [rdi + 8], r8'),
    ('lock.cmpxchg [r12 + 0], r13', 'lock cmpxchg QWORD PTR [r12 + 0], r13'),
    ('lock.xadd [rbp + -16], r10', 'lock xadd QWORD PTR [rbp - 16], r10'),
    ('mfence', 'mfence'),
    ('lfence', 'lfence'),
    ('sfence', 'sfence'),
    # SSE2
    ('movsd xmm0, xmm1', 'movsd xmm0, xmm1'),
    ('movsd xmm8, [rdi + 16]', 'movsd xmm8, QWORD PTR [rdi + 16]'),
    ('movsd [r12 + 0], xmm15', 'movsd QWORD PTR [r12 + 0], xmm15'),
    ('movss xmm2, xmm9', 'movss xmm2, xmm9'),
    ('movss xmm3, [rsi + 4]', 'movss xmm3, DWORD PTR [rsi + 4]'),
    ('movss [rsp + 8], xmm10', 'movss DWORD PTR [rsp + 8], xmm10'),
    ('movq xmm4, rax', 'movq xmm4, rax'),
    ('movq r11, xmm12', 'movq r11, xmm12'),
    ('addsd xmm0, xmm1', 'addsd xmm0, xmm1'),
    ('subsd xmm2, xmm3', 'subsd xmm2, xmm3'),
    ('mulsd xmm4, xmm5', 'mulsd xmm4, xmm5'),
    ('divsd xmm6, xmm7', 'divsd xmm6, xmm7'),
    ('sqrtsd xmm8, xmm9', 'sqrtsd xmm8, xmm9'),
    ('minsd xmm10, xmm11', 'minsd xmm10, xmm11'),
    ('maxsd xmm12, xmm13', 'maxsd xmm12, xmm13'),
    ('addss xmm0, xmm8', 'addss xmm0, xmm8'),
    ('subss xmm1, xmm9', 'subss xmm1, xmm9'),
    ('mulss xmm2, xmm10', 'mulss xmm2, xmm10'),
    ('divss xmm3, xmm11', 'divss xmm3, xmm11'),
    ('sqrtss xmm4, xmm12', 'sqrtss xmm4, xmm12'),
    ('addpd xmm0, xmm1', 'addpd xmm0, xmm1'),
    ('subpd xmm2, xmm3', 'subpd xmm2, xmm3'),
    ('mulpd xmm4, xmm5', 'mulpd xmm4, xmm5'),
    ('divpd xmm6, xmm7', 'divpd xmm6, xmm7'),
    ('andpd xmm8, xmm9', 'andpd xmm8, xmm9'),
    ('orpd xmm10, xmm11', 'orpd xmm10, xmm11'),
    ('xorpd xmm12, xmm13', 'xorpd xmm12, xmm13'),
    ('ucomisd xmm0, xmm14', 'ucomisd xmm0, xmm14'),
    ('ucomiss xmm1, xmm15', 'ucomiss xmm1, xmm15'),
    ('cvtsi2sd xmm5, r9', 'cvtsi2sd xmm5, r9'),
    ('cvttsd2si r13, xmm6', 'cvttsd2si r13, xmm6'),
]

# ---- AArch64 test pairs: (fiat_stmt, gas_stmt) ----
A64_PAIRS = [
    ('add x0, x1, 0, lsl 12', 'add x0, x1, #0, lsl #12'),
    ('sub x30, x2, 4095, lsl 12', 'sub x30, x2, #4095, lsl #12'),
    ('cmp xzr, 1, lsl 12', 'cmp sp, #1, lsl #12'),
    ('add x1, x2, x3, lsl 12', 'add x1, x2, x3, lsl #12'),
    ('add x0, x17, 4096', 'add x0, x17, #1, lsl #12'),
    ('sub x17, x17, 16773120', 'sub x17, x17, #4095, lsl #12'),
    ('cmp x17, 4096', 'cmp x17, #1, lsl #12'),
    # Loads / stores
    ('ldrh x0, [x1 + 4]', 'ldrh w0, [x1, #4]'),
    ('strh x2, [x3 + 6]', 'strh w2, [x3, #6]'),
    ('ldrsw x4, [x5 + 8]', 'ldrsw x4, [x5, #8]'),
    ('ldrsh x6, [x7 + 2]', 'ldrsh x6, [x7, #2]'),
    ('ldrsb x8, [x9 + 1]', 'ldrsb x8, [x9, #1]'),
    ('ldr x10, [x11 + x12]', 'ldr x10, [x11, x12]'),
    ('str x13, [x14 + x15]', 'str x13, [x14, x15]'),
    ('ldp x30, x0, [x2 + -16]', 'ldp x30, x0, [x2, #-16]'),
    ('ldr.post w0, [x30 + 4]', 'ldr w0, [x30], #4'),
    ('strb.post w30, [x0 + 1]', 'strb w30, [x0], #1'),
    ('ldp x0, x1, [x2 + 16]', 'ldp x0, x1, [x2, #16]'),
    ('stp x19, x20, [x29 + -16]', 'stp x19, x20, [x29, #-16]'),
    ('ldr.pre x0, [x1 + 16]', 'ldr x0, [x1, #16]!'),
    ('ldr.post x2, [x3 + -8]', 'ldr x2, [x3], #-8'),
    ('str.pre x4, [x5 + -16]', 'str x4, [x5, #-16]!'),
    ('str.post x6, [x7 + 8]', 'str x6, [x7], #8'),
    # Logical bitmask immediates (N=1, immr=0, imms=7 -> 0xFF; imms=15 -> 0xFFFF)
    ('and.imm x0, x1, 1, 0, 7', 'and x0, x1, #0xff'),
    ('orr.imm x2, x3, 1, 0, 15', 'orr x2, x3, #0xffff'),
    ('eor.imm x4, x5, 1, 0, 0', 'eor x4, x5, #1'),
    # ALU / shifts / bit ops
    ('neg x0, x1', 'neg x0, x1'),
    ('mvn x2, x3', 'mvn x2, x3'),
    ('tst x4, x5', 'tst x4, x5'),
    ('sdiv x6, x7, x8', 'sdiv x6, x7, x8'),
    ('madd x9, x10, x11, x12', 'madd x9, x10, x11, x12'),
    ('lslv x0, x1, x2', 'lsl x0, x1, x2'),
    ('lsrv x3, x4, x5', 'lsr x3, x4, x5'),
    ('asrv x6, x7, x8', 'asr x6, x7, x8'),
    ('rorv x9, x10, x11', 'ror x9, x10, x11'),
    ('clz x12, x13', 'clz x12, x13'),
    ('rbit x14, x15', 'rbit x14, x15'),
    ('rev x19, x20', 'rev x19, x20'),
    ('nop', 'nop'),
    # Bitfield
    ('ubfx x0, x1, 8, 16', 'ubfx x0, x1, #8, #16'),
    ('sbfx x2, x3, 4, 12', 'sbfx x2, x3, #4, #12'),
    ('bfi x4, x5, 16, 8', 'bfi x4, x5, #16, #8'),
    # Conditional select / set
    ('csel.eq x0, x1, x2', 'csel x0, x1, x2, eq'),
    ('csel.ne x3, x4, x5', 'csel x3, x4, x5, ne'),
    ('csel.hs x6, x7, x8', 'csel x6, x7, x8, hs'),
    ('csel.lo x9, x10, x11', 'csel x9, x10, x11, lo'),
    ('csel.ge x12, x13, x14', 'csel x12, x13, x14, ge'),
    ('csel.lt x15, x19, x20', 'csel x15, x19, x20, lt'),
    ('csel.gt x21, x22, x23', 'csel x21, x22, x23, gt'),
    ('csel.le x24, x25, x26', 'csel x24, x25, x26, le'),
    ('cset.eq x0', 'cset x0, eq'),
    ('cset.ne x1', 'cset x1, ne'),
    ('cset.hs x2', 'cset x2, hs'),
    ('cset.lo x3', 'cset x3, lo'),
    ('cset.ge x4', 'cset x4, ge'),
    ('cset.lt x5', 'cset x5, lt'),
    ('cset.gt x6', 'cset x6, gt'),
    ('cset.le x7', 'cset x7, le'),
    # LSE atomics & barrier
    ('ldaddal x0, x1, [x2]', 'ldaddal x0, x1, [x2]'),
    ('swpal x3, x4, [x5]', 'swpal x3, x4, [x5]'),
    ('casal x6, x7, [x8]', 'casal x6, x7, [x8]'),
    ('dmb.ish', 'dmb ish'),
    # Scalar FP
    ('fmov d0, d1', 'fmov d0, d1'),
    ('fmov d2, x3', 'fmov d2, x3'),
    ('fmov x4, d5', 'fmov x4, d5'),
    ('fldr d6, [x7 + 16]', 'ldr d6, [x7, #16]'),
    ('fstr d8, [x9 + 24]', 'str d8, [x9, #24]'),
    ('fadd d0, d1, d2', 'fadd d0, d1, d2'),
    ('fsub d3, d4, d5', 'fsub d3, d4, d5'),
    ('fmul d6, d7, d8', 'fmul d6, d7, d8'),
    ('fdiv d9, d10, d11', 'fdiv d9, d10, d11'),
    ('fsqrt d12, d13', 'fsqrt d12, d13'),
    ('fneg d14, d15', 'fneg d14, d15'),
    ('fabs d16, d17', 'fabs d16, d17'),
    ('fcmp d18, d19', 'fcmp d18, d19'),
    ('fadd f0, f1, f2', 'fadd s0, s1, s2'),
    ('fsub f3, f4, f5', 'fsub s3, s4, s5'),
    ('fmul f6, f7, f8', 'fmul s6, s7, s8'),
    ('fdiv f9, f10, f11', 'fdiv s9, s10, s11'),
    ('fsqrt f12, f13', 'fsqrt s12, s13'),
    ('fcmp f14, f15', 'fcmp s14, s15'),
    ('scvtf d20, x21', 'scvtf d20, x21'),
    ('fcvtzs x22, d23', 'fcvtzs x22, d23'),
]

# Check both ModRM fields, both REX extension bits and all aliases.
words = "eax ecx edx ebx esp ebp esi edi".split() + [f"r{i}d" for i in range(8, 16)]
for dst in words:
    for src in words:
        stmt = f"imul {dst}, {src}"
        X64_PAIRS.append((stmt, stmt))

X64_BAD = [
    "imul rax, ecx", "imul eax, rcx", "imul r9d, cx",
    'add [rdx + 1], ax',
    'add [eax + 1], dl',
    'add [rcx + rdx], dl',
    'add1 [rbp + 8], rdx',
    'add1 [rbp + 8], 256',
    'add1 [rbp + 8], -129',
    'mov1 [rbp + 8], edx',
    'mov1 [rbp + 8], 256',
    'mov1 [rbp + 8], -129',
    'movzx2 ax, [rbx + 1]',
    'movzx2 rax, [rbx + 1]',
    'movzx2 eax, [ebx + 1]',
    'movzx2 eax, [rbx + rax]',
    'movzx2 eax, [rbx + 2147483648]',
    'movzx2 eax, [rbx + -2147483649]',
    'mov rax, [rbx + rsp * 4 + 0]',
    'mov rax, [rbx + rcx * 3 + 0]',
    'mov eax, rax',
    'addsd rax, rbx',
    'sete rax',
    'movsd xmm0, eax',
    'add r11, 2147483648',
    'let alias : reg = r11\nsub alias, -2147483649',
    'cmp r11, 1 << 40',
]
A64_BAD = [
    'ldp x1, x1, [x2 + 8]', 'ldr.post x1, [x1 + 8]', 'strb.post w1, [x1 + 1]',
    *[f'add x0, x1, x2, {mode} 1' for mode in ('lsr', 'asr', 'typo')],
    'add x0, x1, 4096, lsl 12',
    'sub x0, x1, -1, lsl 12',
    'cmp x1, 4096, lsl 12',
    'add x0, x1, w2, lsl 12',
    'sub x0, x1, x2, lsl 12',
    'cmp x1, x2, lsl 12',
    *[f'{op} x0, [x16 + 32768]' for op in
      ('ldr', 'ldr4', 'ldrh', 'ldrb', 'ldrsw', 'ldrsh', 'ldrsb', 'str', 'str4', 'strh', 'strb')],
    *[f'{op} x16, [x1 + -257]' for op in ('str', 'str4', 'strh', 'strb')],
    'fldr d0, [x16 + 32768]',
    'fstr d16, [x16 + 32768]',
    'let alias : reg = x16\nstr alias, [x0 + 32768]',
    'add x0, x17, 4097',
    'sub x1, x17, 16777216',
    'let alias : reg = x17\ncmp alias, -1',
    'ldp x0, x1, [x2 + 4]',
    'ldp x0, x1, [x2 + 1024]',
    'ubfx x0, x1, 60, 8',
    'fadd x0, x1, x2',
    'fadd d0, f1, f2',
]

def check_x64_relative_offsets():
    # ORG sets the target address without padding the output.
    base = 0x100000000
    cases = (
        ('jmp.short target', 'eb', 1),
        ('jmp.near target', 'e9', 4),
        ('jmp target', 'e9', 4),
        ('jne target', '0f85', 4),
        ('call target', 'e8', 4),
        ('mov rax, [rip + target]', '488b05', 4),
        ('mov [rip + target], r12', '4c8925', 4),
        ('lea rax, target', '488d05', 4),
    )
    failures = 0
    for stmt, prefix, width in cases:
        opcode = bytes.fromhex(prefix)
        limit = 1 << (width * 8 - 1)
        for delta in (-limit - 1, -limit, limit - 1, limit):
            target = base + len(opcode) + width + delta
            in_range = -limit <= delta < limit
            expected = opcode + delta.to_bytes(width, 'little', signed=True) if in_range else None
            try:
                actual = asm_fiat('x64', [stmt, f'org {target}', 'target:'], base)
            except RuntimeError as exc:
                actual = None if 'assert failed' in str(exc) else str(exc).strip()
            if actual != expected:
                print(f'BAD x64 {stmt}, displacement {delta}: expected {expected!r}, got {actual!r}')
                failures += 1
    print(f'{"ok " if failures == 0 else "BAD"} x64 signed relative offsets ({failures} failures)')
    return failures

def check_a64_shifted_source():
    # Every imm12 field with and without LSL #12. Zero uses the short form.
    values = list(range(4096)) + [n << 12 for n in range(1, 4096)]
    for op in ('add x0, x17', 'sub x17, x17', 'cmp x17'):
        source = [f'{op}, {v}' for v in values]
        actual = asm_fiat('a64', source)
        expected = asm_gas('a64', source)
        if actual != expected:
            i = next((j for j in range(len(values)) if actual[4*j:4*j+4] != expected[4*j:4*j+4]), -1)
            raise AssertionError(f'{source[i]}: different shifted immediate bytes')
    print(f'a64: {3*len(values)} x17 immediates agree with GNU as')


def check_a64_memory_scratch():
    # A load may overwrite its temporary address. D16 is independent of X16.
    actual = asm_fiat('a64', ['ldr x16, [x0 + 32768]', 'fstr d16, [x0 + 32768]',
                              'str x16, [x16 + 32760]', 'str x16, [x16 + -256]'])
    expected = asm_gas('a64', ['mov x16, 32768', 'add x16, x16, x0', 'ldr x16, [x16]',
                               'mov x16, 32768', 'add x16, x16, x0', 'str d16, [x16]',
                               'str x16, [x16, 32760]', 'stur x16, [x16, -256]'])
    assert actual == expected, 'safe x16 memory aliases differ from GNU as'


check_a64_memory_scratch()
check_a64_shifted_source()
bad = check_x64_relative_offsets()
for arch, pairs, negs in (('x64', X64_PAIRS, X64_BAD), ('a64', A64_PAIRS, A64_BAD)):
    f_bytes = asm_fiat(arch, [a for a, _ in pairs])
    g_bytes = asm_gas(arch, [b for _, b in pairs])
    f_ins = disasm_raw(arch, f_bytes)
    g_ins = disasm_raw(arch, g_bytes)
    mismatches = 0
    if len(f_ins) != len(g_ins):
        print(f'BAD {arch}: instruction count mismatch fiat={len(f_ins)} gas={len(g_ins)}')
        mismatches += 1
    for i, ((fs, gs), fi, gi) in enumerate(zip(pairs, f_ins, g_ins)):
        if norm(arch, fi) != norm(arch, gi):
            mismatches += 1
            print(f'BAD {arch} #{i} {fs!r}: fiat={fi!r} vs gas={gi!r}')
    # Check RIP-relative (x64) and ADRP+ADD.LO12 (a64) against gas with a label
    if arch == 'x64':
        fb = asm_fiat('x64', ['mov rax, [rip + tgt]', 'mov [rip + tgt], r12', 'tgt:', 'emit 8, 0'])
        gb = asm_gas('x64', ['mov rax, QWORD PTR [rip + tgt]', 'mov QWORD PTR [rip + tgt], r12', 'tgt:', '.quad 0'])
        if fb != gb:
            mismatches += 1; print(f'BAD x64 rip-rel: fiat={fb.hex()} gas={gb.hex()}')
    else:
        fb = asm_fiat('a64', ['adrp x0, tgt', 'add.lo12 x0, x0, tgt', 'fill 4096', 'tgt:', 'emit 4, 0'])
        f_ins2 = disasm_raw('a64', fb[:8], 0x400000)
        if not (('401000' in f_ins2[0] and f_ins2[0].startswith('adrp x0, ')) and f_ins2[1].startswith('add x0, x0, #0x8')):
            mismatches += 1; print(f'BAD a64 adrp+lo12: {f_ins2}')
    # Negative tests: unsupported forms must fail
    neg_fail = 0
    for stmt in negs:
        try:
            asm_fiat(arch, [stmt])
            neg_fail += 1; print(f'BAD {arch} accepted invalid: {stmt}')
        except RuntimeError:
            pass
    # Disassembler round-trip on the M4 instruction stream
    D = dis.Dis(f'lib/{arch}.fi')
    rows = list(D.all(f_bytes, 0x400000))
    raw_bytes = sum(len(b) for _, b, _, s in rows if s is None)
    if arch == 'a64' and raw_bytes:
        raise AssertionError(f'A64 disassembly fell back to {raw_bytes} raw bytes')
    back = asm_fiat(arch, [x for _, _, x, _ in rows])
    rt_ok = (back == f_bytes)
    if not rt_ok:
        mismatches += 1; print(f'BAD {arch} disassembler round-trip failed')
    bad += mismatches + neg_fail
    print(f'{"ok " if mismatches + neg_fail == 0 else "BAD"} {arch}: {len(pairs)} forms vs gas ({mismatches} diff), {len(negs)} invalid rejected ({neg_fail} bad), disassembler round-trip={rt_ok} ({raw_bytes} raw bytes of {len(f_bytes)})')

sys.exit(bad > 0)
