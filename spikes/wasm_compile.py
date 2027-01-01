#!/usr/bin/env python3
"""End-to-end spike: binary .wasm -> rule-decoded Wasm assembly -> checked native ELF via lib/wasm-on-lira.fi.

Demonstrates the full pipeline:
  1. Author a WebAssembly 2.0 module using lib/wasm-mod.fi and assemble it to .wasm.
  2. Parse the .wasm binary sections and decode instruction bytes using opcode tables
     derived from lib/wasm.fi + lib/gen/wasm-ext.fi (verifying round-trip).
  3. Compile the decoded Wasm assembly to checked native x86-64 ELF via lib/wasm-on-lira.fi.
  4. Differential-test normal calls AND runtime traps (div0, signed overflow, OOB memory,
     unreachable) against Node.js WebAssembly execution.
  5. Verify compile-time ghost type checking rejects ill-typed Wasm at assembly time.
"""
import os
import re
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIAT0 = os.path.join(ROOT, 'build', 'fiat0')

VALTYPE_NAMES = {0x7F: 'i32', 0x7E: 'i64', 0x7D: 'f32', 0x7C: 'f64', 0x40: 'void'}


def _read_leb(buf, pos, bits, signed):
    """Core 2.0 §5.2.2 allows padding within the width limit."""
    val = 0
    for shift in range(0, bits, 7):
        if pos >= len(buf):
            raise ValueError('unexpected end of integer')
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not b & 0x80:
            # Sign-extend from the encoded width, even for 5/10-byte values.
            if signed and b & 0x40:
                val -= 1 << (shift + 7)
            limit = 1 << (bits - 1 if signed else bits)
            if not (-limit if signed else 0) <= val < limit:
                raise ValueError('integer too large')
            return val, pos
    raise ValueError('integer representation too long')


def read_uleb(buf, pos):
    return _read_leb(buf, pos, 32, False)


def read_sleb(buf, pos, bits=32):
    return _read_leb(buf, pos, bits, True)


def load_wasm_opcode_table():
    """Extract single-byte opcode -> (mnemonic, operand_kind) directly from lib/wasm.fi & lib/gen/wasm-ext.fi."""
    table = {}
    for rel in ('lib/wasm.fi', 'lib/gen/wasm-ext.fi'):
        with open(os.path.join(ROOT, rel)) as f:
            lines = f.readlines()
        i = 0
        while i < len(lines):
            ln = lines[i].strip()
            if ln.startswith('rule '):
                m_one = re.match(r'^rule\s+(\S+)\s*=>\s*emit\s+1,\s*(0x[0-9A-Fa-f]+)\s*$', ln)
                if m_one:
                    table[int(m_one.group(2), 16)] = (m_one.group(1), 'none')
                else:
                    m_bt = re.match(r'^rule\s+(\S+)\s+t\s*=>\s*emit\s+1,\s*(0x[0-9A-Fa-f]+),\s*t\s*$', ln)
                    if m_bt:
                        table[int(m_bt.group(2), 16)] = (m_bt.group(1), 'blocktype')
                    else:
                        m_mem0 = re.match(r'^rule\s+(\S+)\s*=>\s*emit\s+1,\s*(0x[0-9A-Fa-f]+),\s*0x00\s*$', ln)
                        if m_mem0:
                            table[int(m_mem0.group(2), 16)] = (m_mem0.group(1), 'zero_byte')
                        else:
                            m_hdr = re.match(r'^rule\s+(\S+)\s+(.+)$', ln)
                            if m_hdr and '=>' not in ln:
                                mnem, params = m_hdr.group(1), m_hdr.group(2).strip()
                                body = []
                                j = i + 1
                                while j < len(lines) and lines[j].strip() != 'end':
                                    body.append(lines[j].strip())
                                    j += 1
                                btxt = '\n'.join(body)
                                m_op = re.search(r'emit 1,\s*(0x[0-9A-Fa-f]+)', btxt)
                                m_wm = re.search(r'w\.mem\s+(0x[0-9A-Fa-f]+),\s*a,\s*o', btxt)
                                if m_wm:
                                    table[int(m_wm.group(1), 16)] = (mnem, 'memarg')
                                elif m_op:
                                    op = int(m_op.group(1), 16)
                                    if 'sleb64 ' in btxt:
                                        table[op] = (mnem, 'sleb64')
                                    elif 'sleb ' in btxt:
                                        table[op] = (mnem, 'sleb32')
                                    elif 'uleb a' in btxt and 'uleb o' in btxt:
                                        table[op] = (mnem, 'memarg')
                                    elif 'uleb ' in btxt and ',' not in params:
                                        table[op] = (mnem, 'uleb')
            i += 1
    return table


def decode_wasm_module(data, op_table):
    """Parse a binary .wasm module and decode every function body using the rule-derived opcode table."""
    assert data[:8] == b'\x00asm\x01\x00\x00\x00', 'bad wasm header'
    pos = 8
    types, funcs, memories, globals_, exports, codes, datas = [], [], [], [], {}, [], []

    while pos < len(data):
        sec_id = data[pos]
        pos += 1
        sec_len, pos = read_uleb(data, pos)
        end = pos + sec_len
        if sec_id == 1:  # Type
            n, pos = read_uleb(data, pos)
            for _ in range(n):
                assert data[pos] == 0x60
                pos += 1
                np, pos = read_uleb(data, pos)
                params = list(data[pos:pos + np])
                pos += np
                nr, pos = read_uleb(data, pos)
                results = list(data[pos:pos + nr])
                pos += nr
                types.append((params, results))
        elif sec_id == 3:  # Function
            n, pos = read_uleb(data, pos)
            for _ in range(n):
                tidx, pos = read_uleb(data, pos)
                funcs.append(tidx)
        elif sec_id == 5:  # Memory
            n, pos = read_uleb(data, pos)
            for _ in range(n):
                flags = data[pos]
                pos += 1
                min_p, pos = read_uleb(data, pos)
                max_p = None
                if flags & 1:
                    max_p, pos = read_uleb(data, pos)
                memories.append((min_p, max_p))
        elif sec_id == 6:  # Global
            n, pos = read_uleb(data, pos)
            for _ in range(n):
                vtype, mut = data[pos], data[pos + 1]
                pos += 2
                op = data[pos]
                pos += 1
                if op == 0x41:
                    init_v, pos = read_sleb(data, pos, 32)
                    init_v &= 0xFFFFFFFF
                elif op == 0x42:
                    init_v, pos = read_sleb(data, pos, 64)
                    init_v &= 0xFFFFFFFFFFFFFFFF
                else:
                    raise ValueError(f'unsupported global init op {op:#x}')
                assert data[pos] == 0x0B
                pos += 1
                globals_.append((vtype, mut, init_v))
        elif sec_id == 7:  # Export
            n, pos = read_uleb(data, pos)
            for _ in range(n):
                nl, pos = read_uleb(data, pos)
                nm = data[pos:pos + nl].decode('utf-8')
                pos += nl
                kind = data[pos]
                pos += 1
                idx, pos = read_uleb(data, pos)
                if kind == 0:
                    exports[nm] = idx
        elif sec_id == 10:  # Code
            n, pos = read_uleb(data, pos)
            for _ in range(n):
                blen, pos = read_uleb(data, pos)
                bend = pos + blen
                ng, pos = read_uleb(data, pos)
                extra_locals = []
                for _ in range(ng):
                    cnt, pos = read_uleb(data, pos)
                    vtype = data[pos]
                    pos += 1
                    extra_locals.extend([vtype] * cnt)
                insns = []
                while pos < bend - 1:  # final byte is function-closing 0x0B
                    op = data[pos]
                    pos += 1
                    if op not in op_table:
                        raise ValueError(f'unsupported opcode {op:#x}')
                    mnem, kind = op_table[op]
                    if kind == 'none':
                        insns.append(mnem)
                    elif kind == 'zero_byte':
                        assert data[pos] == 0
                        pos += 1
                        insns.append(mnem)
                    elif kind == 'blocktype':
                        bt = data[pos]
                        pos += 1
                        insns.append(f'{mnem} {VALTYPE_NAMES[bt]}')
                    elif kind == 'uleb':
                        v, pos = read_uleb(data, pos)
                        insns.append(f'{mnem} {v}')
                    elif kind == 'sleb32':
                        v, pos = read_sleb(data, pos, 32)
                        insns.append(f'{mnem} {v}')
                    elif kind == 'sleb64':
                        v, pos = read_sleb(data, pos, 64)
                        insns.append(f'{mnem} {v}')
                    elif kind == 'memarg':
                        a, pos = read_uleb(data, pos)
                        o, pos = read_uleb(data, pos)
                        insns.append(f'{mnem} {a}, {o}')
                assert data[pos] == 0x0B
                pos = bend
                codes.append((extra_locals, insns))
        elif sec_id == 11:  # Data
            n, pos = read_uleb(data, pos)
            for _ in range(n):
                mode = data[pos]
                pos += 1
                assert mode == 0 and data[pos] == 0x41
                pos += 1
                off, pos = read_sleb(data, pos, 32)
                assert data[pos] == 0x0B
                pos += 1
                dlen, pos = read_uleb(data, pos)
                payload = data[pos:pos + dlen]
                pos += dlen
                datas.append((off, payload))
        pos = end

    return {
        'types': types,
        'funcs': funcs,
        'memories': memories,
        'globals': globals_,
        'exports': exports,
        'codes': codes,
        'datas': datas,
    }


def emit_native_program(mod, call_export, args, arch='x64'):
    """Emit a self-contained native ELF program compiling the decoded Wasm module via lib/wasm-on-lira.fi."""
    lines = [
        f'include "{ROOT}/lib/std.fi"',
        f'include "{ROOT}/lib/lira-{arch}.fi"',
        f'include "{ROOT}/lib/elf.fi"',
        f'include "{ROOT}/lib/linux.fi"',
        f'include "{ROOT}/lib/wasm-on-lira.fi"',
        '',
        'wl.init',
    ]
    for i, (vtype, _mut, _init) in enumerate(mod['globals']):
        lines.append(f'wl.global {i}, {VALTYPE_NAMES[vtype]}')
    for fidx, tidx in enumerate(mod['funcs']):
        params, results = mod['types'][tidx]
        res_name = VALTYPE_NAMES[results[0]] if results else 'void'
        lines.append(f'wl.fn_sig {fidx}, {len(params)}, {res_name}')

    mem_pages = mod['memories'][0][0] if mod['memories'] else 1
    mem_bytes = mem_pages * 65536
    exp_idx = mod['exports'][call_export]
    exp_params, exp_results = mod['types'][mod['funcs'][exp_idx]]

    lines += [
        '',
        'main:',
        '    lea s0, wasm_stack',
        '    mov s1, s0',
        '    lea s2, wasm_globals',
        '    lea s3, wasm_memory',
        f'    set s4, {mem_bytes}',
    ]
    # Initialize active data segments into linear memory
    for off, payload in mod['datas']:
        for k, b in enumerate(payload):
            lines.append(f'    set r0, {b}')
            lines.append(f'    st1 [s3 + {off + k}], r0')
    # Push call arguments onto operand stack and call exported function
    for arg, pty in zip(args, exp_params):
        if pty == 0x7F:
            lines.append(f'    i32.const {arg}')
        else:
            lines.append(f'    i64.const {arg}')
    lines.append(f'    w.call {exp_idx}')
    # Write 8-byte result to stdout and exit 0
    lines += [
        '    ld r0, [s0 + -8]',
        '    lea r1, out_buf',
        '    st [r1 + 0], r0',
        '    set r0, 1',
        '    lea r1, out_buf',
        '    set r2, 8',
        '    sys.write',
        '    set r0, 0',
        '    sys.exit',
        '',
        'wasm.trap_unreachable:',
        '    set r0, 11',
        '    sys.exit',
        'wasm.trap_div0:',
        '    set r0, 12',
        '    sys.exit',
        'wasm.trap_overflow:',
        '    set r0, 13',
        '    sys.exit',
        'wasm.trap_oob:',
        '    set r0, 14',
        '    sys.exit',
        '',
    ]

    # Emit each decoded Wasm function body
    for fidx, tidx in enumerate(mod['funcs']):
        params, results = mod['types'][tidx]
        extra_locals, insns = mod['codes'][fidx]
        res_name = VALTYPE_NAMES[results[0]] if results else 'void'
        lines.append(f'wasm_fn_{fidx}:')
        lines.append(f'    wl.fn_begin {fidx}, {len(params)}, {len(extra_locals)}, {res_name}')
        for li, ty in enumerate(params + extra_locals):
            lines.append(f'    wl.local {li}, {VALTYPE_NAMES[ty]}')
        for insn in insns:
            lines.append(f'    {insn}')
        lines.append('    wl.fn_end')
        lines.append('')

    lines += [
        'align 8',
        'wasm_globals:',
    ]
    for _vtype, _mut, init_v in mod['globals']:
        lines.append(f'    emit 8, {init_v}')
    if not mod['globals']:
        lines.append('    emit 8, 0')
    lines += [
        'out_buf:',
        '    emit 8, 0',
        'image_end:',
        'wasm_stack:',
        '    fill 4096',
        'wasm_memory:',
        f'    fill {mem_bytes}',
        'bss_end:',
    ]
    return '\n'.join(lines) + '\n'


def run_node_wasm(wasm_path, export_name, args):
    js = """
const fs = require("fs");
const bytes = fs.readFileSync(process.argv[1]);
const fn = process.argv[2];
const args = JSON.parse(process.argv[3]).map(x => typeof x === "string" ? BigInt(x) : x);
const inst = new WebAssembly.Instance(new WebAssembly.Module(bytes));
try {
    const r = inst.exports[fn](...args);
    console.log("OK:" + (typeof r === "bigint" ? BigInt.asUintN(64, r).toString() : (r >>> 0).toString()));
} catch (e) {
    console.log("TRAP:" + e.message);
}
"""
    out = subprocess.check_output(['node', '-e', js, wasm_path, export_name, str(args).replace("'", '"')], text=True)
    return out.strip()


def main():
    op_table = load_wasm_opcode_table()
    print(f'Loaded {len(op_table)} single-byte Wasm opcodes from lib/wasm.fi + lib/gen/wasm-ext.fi')

    # 1. Build a rich .wasm module using lib/wasm-mod.fi
    wasm_src = f"""include "{ROOT}/lib/wasm-mod.fi"
wasm.module
    wasm.types
        wasm.sig11 i32, i32
        wasm.sig21 i32, i32, i32
        wasm.sig21 i64, i64, i64
    wasm.types_end
    wasm.funcs
        wasm.func 0
        wasm.func 1
        wasm.func 1
        wasm.func 0
        wasm.func 2
        wasm.func 0
    wasm.funcs_end
    wasm.memories
        wasm.memory 1
    wasm.memories_end
    wasm.globals
        wasm.global_i32 1, 7
    wasm.globals_end
    wasm.exports
        wasm.export_func "sum", 0
        wasm.export_func "div_s", 1
        wasm.export_func "rem_s", 2
        wasm.export_func "load_add", 3
        wasm.export_func "mul_add64", 4
        wasm.export_func "trap_unreach", 5
    wasm.exports_end
    wasm.codes
        ; 0: sum(n) = 1 + 2 + ... + n (loop + if/else + br/br_if)
        wasm.body
            wasm.locals
                wasm.local 1, i32
            wasm.locals_end
            block void
            loop void
                local.get 0
                i32.eqz
                br_if 1
                local.get 1
                local.get 0
                i32.add
                local.set 1
                local.get 0
                i32.const 1
                i32.sub
                local.set 0
                br 0
            finish
            finish
            local.get 1
        wasm.body_end

        ; 1: div_s(a, b)
        wasm.body0
            local.get 0
            local.get 1
            i32.div_s
        wasm.body_end

        ; 2: rem_s(a, b)
        wasm.body0
            local.get 0
            local.get 1
            i32.rem_s
        wasm.body_end

        ; 3: load_add(addr) = mem[addr] + global[0] + sum(3)
        wasm.body0
            local.get 0
            i32.load 2, 0
            global.get 0
            i32.add
            i32.const 3
            w.call 0
            i32.add
        wasm.body_end

        ; 4: mul_add64(a, b) = a * b + 1
        wasm.body0
            local.get 0
            local.get 1
            i64.mul
            i64.const 1
            i64.add
        wasm.body_end

        ; 5: trap_unreach(x) = if x != 0 then unreachable else 99
        wasm.body0
            local.get 0
            w.if i32
                unreachable
            w.else
                i32.const 99
            finish
        wasm.body_end
    wasm.codes_end
    wasm.datas
        wasm.data_i32 16
            emit 4, 42
        wasm.data_end
    wasm.datas_end
wasm.endmodule
"""

    with tempfile.TemporaryDirectory() as d:
        wasm_fi = os.path.join(d, 'demo.fi')
        wasm_bin = os.path.join(d, 'demo.wasm')
        with open(wasm_fi, 'w') as f:
            f.write(wasm_src)
        subprocess.run([FIAT0, wasm_fi, wasm_bin], check=True)
        with open(wasm_bin, 'rb') as f:
            raw = f.read()

        # 2. Decode binary .wasm back to Fiat Wasm assembly
        mod = decode_wasm_module(raw, op_table)
        print(f'Decoded {len(mod["codes"])} functions from {len(raw)}-byte .wasm binary')

        # 3. Compile & differential-test against Node.js
        cases = [
            ('sum', [0]),
            ('sum', [10]),
            ('sum', [100]),
            ('div_s', [100, 7]),
            ('div_s', [-100, 7]),
            ('div_s', [100, 0]),                # trap: div0
            ('div_s', [-2147483648, -1]),       # trap: overflow
            ('rem_s', [-100, 7]),
            ('rem_s', [-2147483648, -1]),       # Wasm spec: 0 (no trap!)
            ('rem_s', [10, 0]),                 # trap: div0
            ('load_add', [16]),                 # mem[16]=42 + glob[0]=7 + sum(3)=6 = 55
            ('load_add', [65536]),              # trap: OOB
            ('load_add', [65533]),              # trap: OOB (4-byte load past 65536)
            ('mul_add64', ['1000000000', '3000000000']),
            ('trap_unreach', [0]),
            ('trap_unreach', [1]),              # trap: unreachable
        ]

        for fn, args in cases:
            node_res = run_node_wasm(wasm_bin, fn, args)
            int_args = [int(a) for a in args]
            nat_src = emit_native_program(mod, fn, int_args, arch='x64')
            nat_fi = os.path.join(d, f'{fn}.fi')
            nat_elf = os.path.join(d, f'{fn}.elf')
            with open(nat_fi, 'w') as f:
                f.write(nat_src)
            subprocess.run([FIAT0, nat_fi, nat_elf], check=True)
            os.chmod(nat_elf, 0o755)
            r = subprocess.run([nat_elf], capture_output=True)
            if node_res.startswith('TRAP:'):
                assert r.returncode in (11, 12, 13, 14), f'{fn}{args}: expected trap, got rc={r.returncode}'
                print(f'  PASS {fn}({", ".join(map(str, args))}) -> TRAP (native rc={r.returncode}, node={node_res})')
            else:
                expected = int(node_res.split(':', 1)[1])
                assert r.returncode == 0, f'{fn}{args}: unexpected native rc={r.returncode}'
                got = struct.unpack('<Q', r.stdout)[0]
                assert got == expected, f'{fn}{args}: native={got} != node={expected}'
                print(f'  PASS {fn}({", ".join(map(str, args))}) -> {got}')

        # 4. Verify compile-time ghost type checking rejects ill-typed Wasm
        bad_src = f"""include "{ROOT}/lib/std.fi"
include "{ROOT}/lib/lira-x64.fi"
include "{ROOT}/lib/elf.fi"
include "{ROOT}/lib/linux.fi"
include "{ROOT}/lib/wasm-on-lira.fi"
wl.init
main:
    wl.fn_begin 0, 0, 0, i32
    i64.const 1
    i32.const 2
    i32.add
    wl.fn_end
wasm.trap_unreachable:
wasm.trap_div0:
wasm.trap_overflow:
wasm.trap_oob:
image_end:
bss_end:
"""
        bad_fi = os.path.join(d, 'bad_type.fi')
        bad_out = os.path.join(d, 'bad_type.elf')
        with open(bad_fi, 'w') as f:
            f.write(bad_src)
        br = subprocess.run([FIAT0, bad_fi, bad_out], capture_output=True, text=True)
        assert br.returncode != 0, 'ill-typed Wasm should have been rejected at assembly time!'
        print('  PASS compile-time type check rejected i64+i32:', br.stderr.strip().splitlines()[-1])

    print('ALL WASM-TO-NATIVE CHECKS PASSED')


if __name__ == '__main__':
    main()
