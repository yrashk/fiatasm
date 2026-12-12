#!/usr/bin/env python3
"""Wave 6 verification (#17):
1. tools/fiat_lsp.py: initialize, didOpen on src/fiat-x64.fi, measure didChange
   edit-to-diagnostics latency (< 20 ms), live unknown-name diagnostic & clear,
   hover (@says/@from), and go-to-definition.
2. `build/fiatm lift` (tools/fm/lift.c): lift raw x86-64, AArch64 and RISC-V 64 machine code to portable Lira
   through meanings, prove every lifted statement with Z3 (tools/lift_check.py), re-emit the Lira for all three,
   and verify every CPU agrees with the native code across 100 random inputs on Unicorn.
3. Every SPEC 7 statement form, lowered by lib/lira-{arch}.fi and lifted back by `build/fiatm lift`, on x86-64,
   AArch64 and RISC-V 64: each lifts, and tools/lift_check.py proves each lifted statement (#148).
"""
import json, os, random, re, subprocess, sys, tempfile, time
from unicorn import *
from unicorn.x86_const import *
from unicorn.arm64_const import *
from unicorn.riscv_const import *

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIAT0 = os.path.join(ROOT, 'build', 'fiat0')
LSP = os.path.join(ROOT, 'tools', 'fiat_lsp.py')
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import lift_check

def send_lsp(p, obj):
    body = json.dumps(obj, separators=(',', ':')).encode('utf-8')
    p.stdin.write(f'Content-Length: {len(body)}\r\n\r\n'.encode('ascii') + body)
    p.stdin.flush()

def recv_lsp(p):
    hdrs = {}
    while True:
        ln = p.stdout.readline()
        assert ln, 'LSP closed stdout unexpectedly'
        if ln in (b'\r\n', b'\n'):
            break
        k, _, v = ln.decode('ascii', errors='ignore').partition(':')
        hdrs[k.strip().lower()] = v.strip()
    n = int(hdrs['content-length'])
    return json.loads(p.stdout.read(n).decode('utf-8'))

def check_lsp():
    p = subprocess.Popen([sys.executable, LSP, os.path.join(ROOT, 'build', 'fiat')], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        send_lsp(p, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'capabilities': {}}})
        r1 = recv_lsp(p)
        assert r1['id'] == 1 and r1['result']['capabilities']['hoverProvider']

        # Open src/main.fi and src/fiat-x64.fi; warm up resident memo
        fiat_path = os.path.join(ROOT, 'src', 'fiat-x64.fi')
        fiat_uri = 'file://' + fiat_path
        fiat_txt = open(fiat_path).read()
        send_lsp(p, {'jsonrpc': '2.0', 'method': 'textDocument/didOpen',
                     'params': {'textDocument': {'uri': fiat_uri, 'languageId': 'fiat', 'version': 1, 'text': fiat_txt}}})
        d0 = recv_lsp(p)
        assert d0['method'] == 'textDocument/publishDiagnostics' and d0['params']['diagnostics'] == []

        # Measure 1-line edit-to-diagnostics latency on src/fiat-x64.fi (gate: < 20 ms)
        edited = fiat_txt + '; lsp latency test\n'
        t0 = time.perf_counter()
        send_lsp(p, {'jsonrpc': '2.0', 'method': 'textDocument/didChange',
                     'params': {'textDocument': {'uri': fiat_uri, 'version': 2}, 'contentChanges': [{'text': edited}]}})
        d1 = recv_lsp(p)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert d1['method'] == 'textDocument/publishDiagnostics' and d1['params']['diagnostics'] == []
        assert dt_ms < 20.0, f'LSP edit-to-bytes latency {dt_ms:.2f}ms >= 20ms'

        # Test live unknown-name diagnostic, hover (@says/@from), and definition on a temp doc
        with tempfile.TemporaryDirectory() as tmp:
            doc_p = os.path.join(tmp, 'test.fi')
            doc_uri = 'file://' + doc_p
            good_txt = '@says "emit constant byte"\nrule put x => emit 1, x\nstart:\n    put 7\n'
            open(doc_p, 'w').write(good_txt)
            send_lsp(p, {'jsonrpc': '2.0', 'method': 'textDocument/didOpen',
                         'params': {'textDocument': {'uri': doc_uri, 'languageId': 'fiat', 'version': 1, 'text': good_txt}}})
            dg = recv_lsp(p)
            assert dg['params']['diagnostics'] == []

            # Hover on `put` -> returns @says doc
            send_lsp(p, {'jsonrpc': '2.0', 'id': 2, 'method': 'textDocument/hover',
                         'params': {'textDocument': {'uri': doc_uri}, 'position': {'line': 3, 'character': 5}}})
            rh = recv_lsp(p)
            assert 'emit constant byte' in rh['result']['contents']['value']

            # Definition of `put` -> line 1
            send_lsp(p, {'jsonrpc': '2.0', 'id': 3, 'method': 'textDocument/definition',
                         'params': {'textDocument': {'uri': doc_uri}, 'position': {'line': 3, 'character': 5}}})
            rd = recv_lsp(p)
            assert rd['result']['range']['start']['line'] == 1

            # Inject unknown symbol -> live diagnostic
            bad_txt = good_txt + '    emit 1, missing_sym\n'
            send_lsp(p, {'jsonrpc': '2.0', 'method': 'textDocument/didChange',
                         'params': {'textDocument': {'uri': doc_uri, 'version': 2}, 'contentChanges': [{'text': bad_txt}]}})
            db = recv_lsp(p)
            assert len(db['params']['diagnostics']) >= 1 and 'unknown' in db['params']['diagnostics'][0]['message']

            edits = [
                ('emit 1, "x;y"\n', False),
                ('emit 1, "x;y", missing\n', True),
                ("emit 1, ';'\n", False),
                ("emit 1, ';', missing\n", True),
            ]
            for version, (text, expect_error) in enumerate(edits, start=3):
                send_lsp(p, {'jsonrpc': '2.0', 'method': 'textDocument/didChange',
                             'params': {'textDocument': {'uri': doc_uri, 'version': version},
                                        'contentChanges': [{'text': text}]}})
                diagnostics = recv_lsp(p)['params']['diagnostics']
                if expect_error:
                    assert any('unknown' in d['message'] for d in diagnostics)
                else:
                    assert diagnostics == []

            # A comment edit cannot skip a build that reads a binary input.
            tile = os.path.join(tmp, 'tile.bin')
            with open(tile, 'wb') as f:
                f.write(b'A')
            source = f'emit 1, file("{tile}")\n'
            send_lsp(p, {'jsonrpc': '2.0', 'method': 'textDocument/didChange',
                         'params': {'textDocument': {'uri': doc_uri, 'version': 7},
                                    'contentChanges': [{'text': source}]}})
            assert recv_lsp(p)['params']['diagnostics'] == []
            os.unlink(tile)
            send_lsp(p, {'jsonrpc': '2.0', 'method': 'textDocument/didChange',
                         'params': {'textDocument': {'uri': doc_uri, 'version': 8},
                                    'contentChanges': [{'text': source + '; edit\n'}]}})
            assert any('cannot read' in d['message'] for d in recv_lsp(p)['params']['diagnostics'])

        send_lsp(p, {'jsonrpc': '2.0', 'id': 4, 'method': 'shutdown', 'params': None})
        recv_lsp(p)
        send_lsp(p, {'jsonrpc': '2.0', 'method': 'exit', 'params': None})
        p.wait(timeout=5)
        print(f'ok  wave6 LSP: edit-to-bytes={dt_ms:.2f}ms (< 20ms), live diagnostics, hover, definition verified')
    finally:
        if p.poll() is None:
            p.kill(); p.wait()

def asm_raw(lib_path, body):
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, 'p.fi')
        out = os.path.join(tmp, 'p.bin')
        open(src, 'w').write(f'include "{lib_path}"\norg 0x400000\n{body}\n')
        p = subprocess.run([FIAT0, src, out], capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(p.stderr)
        return open(out, 'rb').read()

# One program per source ISA, in the registers Lira names r0, r1, r2 (inputs) and r6 (result):
# a compare-and-branch, arithmetic on both arms and a constant shift.
LIFT_SOURCES = {
    'x64': ('''
    mov rax, rdi
    add rax, rsi
    cmp rdi, rsi
    jl less_br
    sub rax, rdx
    jmp done
less_br:
    xor rax, rdx
done:
    shl rax, 2
''', 'x64.fi'),
    'a64': ('''
    mov x6, x0
    add x6, x6, x1
    cmp x0, x1
    b.lt less_br
    sub x6, x6, x2
    b done
less_br:
    eor x6, x6, x2
done:
    lsl x6, x6, 2
''', 'a64.fi'),
    'rv64': ('''
    addi x16, x10, 0
    add x16, x16, x11
    blt x10, x11, less_br
    sub x16, x16, x12
    jal x0, done
less_br:
    xor x16, x16, x12
done:
    slli x16, x16, 2
''', 'rv64.fi'),
}
CPUS = {
    'x64': (UC_ARCH_X86, UC_MODE_64, (UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX), UC_X86_REG_RAX),
    'a64': (UC_ARCH_ARM64, UC_MODE_ARM, (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2), UC_ARM64_REG_X6),
    'rv64': (UC_ARCH_RISCV, UC_MODE_RISCV64, (UC_RISCV_REG_X10, UC_RISCV_REG_X11, UC_RISCV_REG_X12),
             UC_RISCV_REG_X16),
}

def run_cpu(arch, code, args):
    uarch, mode, inputs, result = CPUS[arch]
    u = Uc(uarch, mode); u.mem_map(0x400000, 0x10000); u.mem_write(0x400000, code)
    for reg, value in zip(inputs, args):
        u.reg_write(reg, value)
    u.emu_start(0x400000, 0x400000 + len(code), count=200)
    return u.reg_read(result)

def check_lift():
    """Lift native code of each ISA to portable Lira, prove each statement, re-emit it for all three, run 100 inputs."""
    for src, (body, lib) in LIFT_SOURCES.items():
        native = asm_raw(os.path.join(ROOT, 'lib', lib), body)
        lira = lift_check.lift(src, native, 0x400000)
        unproved = lift_check.check(src, native, 0x400000, lira)
        assert not unproved, f'{src} lift not proved: {unproved}\n{lira}'
        planted = lira.replace('jlt r0, r1,', 'jle r0, r1,')         # off by one at r0 == r1: Z3 must object
        assert planted != lira and lift_check.check(src, native, 0x400000, planted), f'{src}: a planted lift proved'
        out = {arch: asm_raw(os.path.join(ROOT, 'lib', f'lira-{arch}.fi'), lira) for arch in CPUS}
        rng = random.Random(42)
        for i in range(100):
            args = [rng.getrandbits(64) for _ in range(3)]
            want = run_cpu(src, native, args)
            got = {arch: run_cpu(arch, code, args) for arch, code in out.items()}
            assert all(v == want for v in got.values()), \
                f'lift mismatch {src} #{i}: native={want:#x} ' + ' '.join(f'{a}={v:#x}' for a, v in got.items()) + '\n' + lira
        sizes = ', '.join(f'{arch} {len(code)}B' for arch, code in out.items())
        print(f'ok  wave6 lift: {src} ({len(native)}B) -> Lira (every statement proved) -> {sizes}, 100/100 inputs agree')

# Each SPEC 7 form, alone before two statements a branch can skip (a branch to the next statement would read as
# `jmp`). Registers and constants pick each lowering's own path: x64 `shlv` by r1 parks rcx, by r3 does not.
LIFT_FORMS = (
    'set r6, 5', 'set r6, 0x123456789', 'set r6, -3', 'lea r6, L', 'mov r6, r1',
    'ld r6, [r1 + 8]', 'ld4 r6, [r1 + 8]', 'ld1 r6, [r1 + 8]', 'st [r1 + 8], r2', 'st4 [r1 + 8], r2', 'st1 [r1 + 8], r2',
    'add r6, r1', 'sub r6, r1', 'and r6, r1', 'or r6, r1', 'xor r6, r1', 'mul r6, r1',
    'add r6, 7', 'sub r6, 7', 'and r6, 7', 'or r6, 7', 'xor r6, 100', 'mul r6, 7',
    'div r6, r1', 'rem r6, r1', 'shl r6, 3', 'shr r6, 3', 'sar r6, 3', 'shlv r6, r1', 'shrv r6, r1', 'sarv r6, r1',
    'shlv r6, r3',
    'jeq r6, r1, L', 'jne r6, r1, L', 'jlt r6, r1, L', 'jle r6, r1, L', 'jgt r6, r1, L', 'jge r6, r1, L',
    'jb r6, r1, L', 'jae r6, r1, L', 'jeq r6, 7, L', 'jne r6, 7, L', 'jlt r6, 7, L', 'jb r6, 7, L',
    'cset.eq r6, r0, r1', 'cset.ne r6, r0, r1', 'cset.lt r6, r0, r1', 'cset.b r6, r0, r1', 'cset.ge r6, r0, 7',
    'cset.ae r6, r0, 7', 'jmp L', 'call L', 'callr r1', 'push r1', 'pop r1', 'begin', 'return', 'dev 1',
    'c.enter', 'c.leave',
)

def check_lift_forms():
    """Lira -> native -> `fiatm lift` -> proved, for every form on every target."""
    for arch in CPUS:
        lib = os.path.join(ROOT, 'lib', f'lira-{arch}.fi')
        for form in LIFT_FORMS:
            native = asm_raw(lib, f'{form}\nset r5, 1\nL:\nset r5, 2')
            try:
                lira = lift_check.lift(arch, native, 0x400000)
            except ValueError as e:
                raise AssertionError(f'{arch} {form!r}: {e}')
            unproved = lift_check.check(arch, native, 0x400000, lira)
            assert not unproved, f'{arch} {form!r} lift not proved: {unproved}\n{lira}'
        print(f'ok  wave6 lift: {len(LIFT_FORMS)} Lira forms on {arch} lift back, every statement proved')
    # The pick the lifter once made by sampling: a64 `jne r6, r1` as the always-taken `jeq r1, r1`. Z3 objects.
    native = asm_raw(os.path.join(ROOT, 'lib', 'lira-a64.fi'), 'jne r6, r1, L\nset r5, 1\nL:\nset r5, 2')
    lira = lift_check.lift('a64', native, 0x400000)
    planted = re.sub(r'jne r6, r1,', 'jeq r1, r1,', lira)
    assert planted != lira and lift_check.check('a64', native, 0x400000, planted), 'a64: a planted jne lift proved'
    print('ok  wave6 lift: a planted always-taken branch for a64 `jne` is refused by the proof')
    # All forms in one program: the lifter merges across forms where fewer Lira statements do (a dead `set r5, 1`, a
    # run of arithmetic that is one `set`), and each merge must still be proved: a long window that is almost
    # always 0 once agreed with `set r6, 0` on every sampled state.
    for arch in CPUS:
        body, n = [], 0
        for form in LIFT_FORMS:
            if form.endswith(' L'):
                n += 1
                body += [form[:-1] + f'L{n}', 'set r5, 1', f'L{n}:']
            else:
                body.append(form)
        native = asm_raw(os.path.join(ROOT, 'lib', f'lira-{arch}.fi'), '\n'.join(body + ['set r5, 2']))
        lira = lift_check.lift(arch, native, 0x400000)
        unproved = lift_check.check(arch, native, 0x400000, lira)
        assert not unproved, f'{arch} all forms in one program: lift not proved: {unproved}'
        stmts = sum(1 for l in lira.splitlines() if l.strip() and not l.endswith(':'))
        print(f'ok  wave6 lift: all {len(LIFT_FORMS)} forms in one {arch} program lift to {stmts} statements, every one proved')
    # x64 `div` saves rax and rdx below the stack pointer. The x86-64 red zone keeps such bytes, so a `div` lift is
    # refused when a later load may read them through a register that got the stack pointer (`getsp`), and kept
    # when no register can hold a stack address, or with --red-zone 0. lift_check assumes those bytes dead.
    lib = os.path.join(ROOT, 'lib', 'lira-x64.fi')
    for src, lifts in (('getsp s1', False), ('mov s1, r0', True)):
        native = asm_raw(lib, f'{src}\nsub s1, 8\ndiv r6, r1\nld r2, [s1 + 0]')
        try:
            lira = lift_check.lift('x64', native, 0x400000)
            assert lifts, f'x64 {src!r}: div lifted although a load may read its stack bytes:\n{lira}'
            assert not lift_check.check('x64', native, 0x400000, lira)
        except ValueError as e:
            assert not lifts and 'below the stack pointer' in str(e), f'x64 {src!r}: {e}'
    print('ok  wave6 lift: x64 `div` stack bytes a later load may read (red zone) keep it from lifting')

# One native instruction or window that no single Lira statement equals lifts to several (#161): each statement of
# the run is in the proof, and a no-op lifts to none. The text is pinned so a regression to a refusal shows.
LIFT_SEQS = (
    ('a64', 'a64.fi', 'msub x6, x1, x2, x0', 'mov r6, r1|mul r6, r2|mul r6, -1|add r6, r0'),
    ('a64', 'a64.fi', 'add x6, x0, x1, lsl 3', 'mov r6, r1|shl r6, 3|add r6, r0'),
    ('a64', 'a64.fi', 'L:\nldrb.pre w2, [x0 + 1]\ncbnz w2, L', 'ld1 r2, [r0 + 1]|add r0, 1|jne r2, 0, L_400000'),
    ('a64', 'a64.fi', 'nop\nadd x6, x0, x1', 'mov r6, r1|add r6, r0'),
    ('x64', 'x64.fi', 'neg rdi', 'mul r0, -1'),
)

def check_lift_seq():
    for arch, lib, body, want in LIFT_SEQS:
        native = asm_raw(os.path.join(ROOT, 'lib', lib), body)
        try:
            lira = lift_check.lift(arch, native, 0x400000)
        except ValueError as e:
            raise AssertionError(f'{arch} {body!r}: {e}')
        got = '|'.join(l.strip() for l in lira.splitlines() if l.strip() and not l.endswith(':'))
        assert got == want, f'{arch} {body!r} lifted to {got!r}, want {want!r}'
        unproved = lift_check.check(arch, native, 0x400000, lira)
        assert not unproved, f'{arch} {body!r} lift not proved: {unproved}\n{lira}'
    print(f'ok  wave6 lift: {len(LIFT_SEQS)} windows lift to several Lira statements or none, every one proved')

check_lsp()
check_lift()
check_lift_forms()
check_lift_seq()
