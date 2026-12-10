#!/usr/bin/env python3
"""Wave 6 verification (#17):
1. tools/fiat_lsp.py: initialize, didOpen on src/fiat-x64.fi, measure didChange
   edit-to-diagnostics latency (< 20 ms), live unknown-name diagnostic & clear,
   hover (@says/@from), and go-to-definition.
2. tools/lift.py: lift raw x86-64 machine code -> portable Lira -> re-emit for
   AArch64 and RISC-V 64, and verify all 3 CPUs agree across 100 random inputs on Unicorn.
"""
import json, os, random, subprocess, sys, tempfile, time
from unicorn import *
from unicorn.x86_const import *
from unicorn.arm64_const import *
from unicorn.riscv_const import *

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIAT0 = os.path.join(ROOT, 'build', 'fiat0')
LSP = os.path.join(ROOT, 'tools', 'fiat_lsp.py')
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import lift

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

def check_lift():
    # Native x86-64 function (using Lira-mapped regs rdi=r0, rsi=r1, rdx=r2, rax=r6)
    x64_src = '''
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
'''
    x64_bin = asm_raw(os.path.join(ROOT, 'lib', 'x64.fi'), x64_src)
    lifted_lira = lift.lift_bytes('x64', x64_bin, 0x400000)

    # Re-emit the lifted portable Lira for AArch64 AND RISC-V 64!
    a64_bin = asm_raw(os.path.join(ROOT, 'lib', 'lira-a64.fi'), lifted_lira)
    rv64_bin = asm_raw(os.path.join(ROOT, 'lib', 'lira-rv64.fi'), lifted_lira)

    ux = Uc(UC_ARCH_X86, UC_MODE_64); ux.mem_map(0x400000, 0x10000); ux.mem_write(0x400000, x64_bin)
    ua = Uc(UC_ARCH_ARM64, UC_MODE_ARM); ua.mem_map(0x400000, 0x10000); ua.mem_write(0x400000, a64_bin)
    ur = Uc(UC_ARCH_RISCV, UC_MODE_RISCV64); ur.mem_map(0x400000, 0x10000); ur.mem_write(0x400000, rv64_bin)

    rng = random.Random(42)
    for i in range(100):
        a, b, c = rng.getrandbits(64), rng.getrandbits(64), rng.getrandbits(64)
        ux.reg_write(UC_X86_REG_RDI, a); ux.reg_write(UC_X86_REG_RSI, b); ux.reg_write(UC_X86_REG_RDX, c)
        ux.emu_start(0x400000, 0x400000 + len(x64_bin), count=200)
        rx = ux.reg_read(UC_X86_REG_RAX)

        ua.reg_write(UC_ARM64_REG_X0, a); ua.reg_write(UC_ARM64_REG_X1, b); ua.reg_write(UC_ARM64_REG_X2, c)
        ua.emu_start(0x400000, 0x400000 + len(a64_bin), count=200)
        ra = ua.reg_read(UC_ARM64_REG_X6)

        ur.reg_write(UC_RISCV_REG_X10, a); ur.reg_write(UC_RISCV_REG_X11, b); ur.reg_write(UC_RISCV_REG_X12, c)
        ur.emu_start(0x400000, 0x400000 + len(rv64_bin), count=200)
        rr = ur.reg_read(UC_RISCV_REG_X16)

        assert rx == ra == rr, f'lift mismatch #{i}: x64={rx:#x} a64={ra:#x} rv64={rr:#x}'
    print(f'ok  wave6 lift: x64 ({len(x64_bin)}B) -> Lira -> a64 ({len(a64_bin)}B) & rv64 ({len(rv64_bin)}B), 100/100 inputs agree')

check_lsp()
check_lift()
