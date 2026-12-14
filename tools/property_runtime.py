"""Concrete properties for instructions operating on packed data."""

import functools
import re
import property_vm
import property_fp
import property_arm
import property_rvv
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

PREDICATED = {'merge', 'svepred'}
VM = {'wasm-vm', 'ebpf-vm', 'vulkan'}
TARGETS = VM | PREDICATED | {'neon', 'sve', 'sse', 'avx', 'rvv', 'rvx', 'rvi', 'rvpack'}
MASK = (1 << 64) - 1


def signed(x, width):
    sign = 1 << (width - 1)
    return (x ^ sign) - sign


def scalar(op, x, y, w):
    """Mathematical lane results, truncated by the caller."""
    a, b = signed(x, w), signed(y, w)
    if op in ('sqdmulh','sqrdmulh'):
        rounding = (1 << (w-1)) if op == 'sqrdmulh' else 0
        return min((1 << (w-1))-1, (2*a*b+rounding) >> w)
    if op in ('sqadd', 'sqsub', 'uqadd', 'uqsub'):
        lo = -(1 << (w-1)) if op.startswith('s') else 0
        if lo:
            x, y = a, b
        value = x+y if op.endswith('add') else x-y
        return min(max(lo, value), lo+(1 << w)-1)
    if op in ('shadd', 'uhadd', 'srhadd', 'urhadd', 'shsub', 'uhsub', 'shsubr', 'uhsubr'):
        if op.startswith('s'):
            x, y = a, b
        if op.endswith('subr'):
            return (y-x)//2
        return (x-y)//2 if op.endswith('sub') else (x+y+int('rh' in op))//2
    if op in ('sdiv', 'srem'):
        if b == 0:
            return -1 if op == 'sdiv' else x
        q = abs(a)//abs(b) * (-1 if (a < 0) != (b < 0) else 1)
        return q if op == 'sdiv' else a-q*b
    if op in ('lsl', 'lsr', 'asr'):
        n = min(y, w)
        return {'lsl': x << n, 'lsr': x >> n, 'asr': a >> n}[op]
    if op in ('shl', 'shr', 'sar'):
        return scalar({'shl': 'lsl', 'shr': 'lsr', 'sar': 'asr'}[op], x, y % w, w)
    if op in ('zip1', 'zip2', 'trn1', 'trn2', 'uzp1', 'uzp2'):
        raise ValueError('permutation needs a complete vector')
    return {
        'add': x+y, 'sub': x-y, 'subr': y-x, 'mul': x*y,
        'and': x & y, 'orr': x | y, 'eor': x ^ y, 'bic': x & ~y,
        'orn': x | ~y, 'andn': ~x & y, 'sabd': abs(a-b), 'uabd': abs(x-y),
        'smin': min(a,b), 'smax': max(a,b), 'umin': min(x,y), 'umax': max(x,y),
        'smulh': (a*b) >> w, 'umulh': (x*y) >> w, 'sumulh': (a*y) >> w,
        'udiv': x//y if y else -1, 'urem': x%y if y else x,
        'cmeq': -int(x == y), 'cmne': -int(x != y), 'cmge': -int(a >= b),
        'cmgt': -int(a > b), 'cmhi': -int(x > y), 'cmhs': -int(x >= y),
        'cmtst': -int(bool(x & y)), 'sneg': -a, 'abs': abs(a), 'not': ~x,
        'cnt': x.bit_count(), 'clz': w-x.bit_length(), 'ctz': (x & -x).bit_length()-1 if x else w,
    }[op]


def unary(op, x, w):
    a = signed(x,w)
    top = (1 << (w-1))-1
    return {
        'abs': abs(a), 'neg': -a, 'sqabs': min(abs(a),top), 'sqneg': min(-a,top),
        'cnt': x.bit_count(), 'clz': w-x.bit_length(), 'cnot': int(not x), 'not': ~x,
        'cls': w-1-(~a if a < 0 else a).bit_length(), 'sxtb': signed(x & 255,8),
        'uxtb': x & 255, 'rbit': int(f'{x:0{w}b}'[::-1],2),
        'revb': int.from_bytes(x.to_bytes(w//8,'little'),'big'),
    }[op]


def neon_shift(op, value, count, w):
    """NEON reads only the signed low byte of a variable shift count."""
    n = signed(count & 255, 8)
    x = signed(value, w) if op.startswith('s') else value
    if n < 0:
        bias = 1 << (-n-1) if 'r' in op else 0
        return (x+bias) >> -n
    result = x << n
    if 'q' in op:
        lo = -(1 << (w-1)) if op.startswith('s') and op != 'sqshlu' else 0
        result = min(max(result, lo), lo + (1 << w) - 1)
    return result


def shift3(op, old, x, w):
    if op in ('sqshl','uqshl','sqshlu'):
        return neon_shift(op, x, 3, w)
    if op == 'shl':
        return x << 3
    if op == 'sli':
        return (old & 7) | (x << 3)
    if op == 'sri':
        return (old & (7 << (w-3))) | (x >> 3)
    value = signed(x,w) if op.startswith('s') else x
    rounding = 4 if op[1] == 'r' else 0
    return ((value+rounding) >> 3) + (old if op.endswith('a') else 0)


def unpack(words):
    return sum(v << (64*i) for i, v in enumerate(words))


def split_result(after,w):
    value = unpack([after[f'd{i}'] for i in range(len(after))])
    return [(value >> i) & ((1<<w)-1) for i in range(0,len(after)*64,w)]


def destination(p):
    if p.target != 'neon':
        return 1
    m = re.match(r'\w+ v([123])\.', p.when[0])
    if not m:
        raise ValueError('expected a NEON destination in V1, V2 or V3')
    return int(m[1])


def resized(op, w, a, b, old):
    """Return a complete NEON register, including the untouched part of *2 writes."""
    length, op = op.split('_',1)
    n = (64 if length == 'short' else 128)//w
    def fields(v, bits, sign=False):
        values = [(v >> i) & ((1 << bits)-1) for i in range(0,128,bits)]
        return [signed(x,bits) for x in values] if sign else values
    def join(values):
        return sum((v & ((1 << w)-1)) << (i*w) for i,v in enumerate(values))
    if op.startswith(('zip','uzp','trn')):
        x,y = fields(a,w)[:n],fields(b,w)[:n]
        h = int(op[-1])-1
        if op.startswith('uzp'):
            return join((x+y)[h::2])
        indices = range(h,n,2) if op.startswith('trn') else range(h*n//2,(h+1)*n//2)
        return join(v for i in indices for v in (x[i],y[i]))
    upper = op.endswith('2')
    name = op.removesuffix('2')
    if name.endswith(('xtn','xtun','hn')):
        if name.endswith('hn'):
            bias = (1 << (w-1)) if name.startswith('r') else 0
            sign = -1 if 'sub' in name else 1
            values = [(x+sign*y+bias)>>w for x,y in zip(fields(a,2*w),fields(b,2*w))]
        else:
            values = fields(b,2*w,name.startswith('s'))
            if name != 'xtn':
                lo = -(1 << (w-1)) if name=='sqxtn' else 0
                values = [min(lo+(1<<w)-1,max(lo,x)) for x in values]
        return (join(values)<<64 | (old & MASK)) if upper else join(values)
    def source(v):
        return fields(v,w//2,name.startswith('s'))
    acc = fields(old,w)
    if name.endswith('lp'):
        y = source(b)
        return join(y[2*i]+y[2*i+1]+(acc[i] if 'adalp' in name else 0) for i in range(n))
    start = n if upper else 0
    x = fields(a,w) if name.endswith('w') else source(a)[start:]
    y = source(b)[start:]
    def combine(i):
        l,r = x[i],y[i]
        if name[1:] in ('mull','mlal','mlsl'):
            return l*r if name.endswith('mull') else acc[i]+(-1 if 'mlsl' in name else 1)*l*r
        if name[1:] in ('abdl','abal'):
            return abs(l-r)+(acc[i] if name.endswith('abal') else 0)
        return l-r if 'sub' in name else l+r
    return join(combine(i) for i in range(n))


def lanes(target, op, w, before, after, dest=1):
    """Lane zero starts at the least significant byte of the first word."""
    if target == 'rvpack':
        return property_rvv.matches(property_rvv.MODELS[op], w, before, after)
    if op.startswith('low64_'):
        # Keep the upper inputs live in QEMU but exclude them from the oracle.
        return after['d1'] == 0 and lanes(target, op[6:], w, before, {'d0': after['d0']}, dest)
    bits = 64 * len(after)
    mask = (1 << w)-1
    def split(prefix):
        v = unpack([before[f'{prefix}{i}'] for i in range(len(after))])
        return [(v >> i) & mask for i in range(0, bits, w)]
    if op.startswith(('short_', 'full_')):
        a,b = (unpack([before[t+'0'],before[t+'1']]) for t in 'ab')
        old = {1:a, 2:b, 3:(1<<128)-1-a}[dest]
        return resized(op,w,a,b,old) == unpack([after['d0'],after['d1']])
    x, y = split('a'), split('b')
    if target == 'rvx':
        y = [y[0]] * len(x)
    if target == 'rvi':
        y = [7] * len(x)
    if target == 'svepred':
        a,b = ([before[t+str(i)] for i in range(len(after))] for t in 'ab')
        kind, name = op.split('_',1)
        oracle = {'pred':property_arm.predicate, 'bits':property_arm.predicate_bits}[kind]
        expected = oracle(name,w,a,b,before['pred'])
        return all(v == (255 if expected & (1<<i) else 0)
                   for i,v in enumerate(split_result(after,8)))
    if op.startswith('mask_'):
        name = op[5:].removesuffix('_zero')
        return all(v == (mask if property_arm.floating(name,w,a,0 if op.endswith('_zero') else b) else 0)
                   for a,b,v in zip(x,y,split_result(after,w)))
    if op.startswith('fp_'):
        model = op[3:]
        source_only = model.startswith('src_')
        model = model.removeprefix('src_')
        for i,(a,b,actual) in enumerate(zip(x,y,split_result(after,w))):
            if 'pred' in before and not before['pred'] & (1 << (i*w//8)) or i >= before.get('vl',len(x)):
                if actual != a:
                    return False
                continue
            expected = property_fp.packed(model,w,b if source_only else a,b)
            if not property_fp.matches(model,w,expected,actual):
                return False
        return True
    if op in ('unary_rev','unary_rev16','unary_rev32','unary_rev64'):
        group = len(y) if op == 'unary_rev' else int(op[9:])//w
        result = [v for i in range(0,len(y),group) for v in reversed(y[i:i+group])]
    elif op.startswith('unary_'):
        result = [unary(op[6:], v,w) for v in y]
    elif op.startswith('var_'):
        result = [neon_shift(op[4:], a, b, w) for a,b in zip(x,y)]
    elif op.startswith('zero_'):
        result = [-int(dict(cmeq=v==0, cmgt=v>0, cmge=v>=0, cmlt=v<0, cmle=v<=0)[op[5:]])
                  for v in (signed(b,w) for b in y)]
    elif op.startswith('imm_'):
        result = [shift3(op[4:], a, a if target in ('sse','avx') else b, w) for a,b in zip(x,y)]
    elif op.startswith(('zip', 'uzp', 'trn')):
        half = int(op[-1])-1
        count = len(x)
        interleave = lambda a, b: [v for pair in zip(a, b) for v in pair]
        result = {'zip': interleave(x,y)[half*count:(half+1)*count],
                  'uzp': (x+y)[half::2], 'trn': interleave(x[half::2], y[half::2])}[op[:3]]
    elif op in ('addp', 'sminp', 'smaxp', 'uminp', 'umaxp'):
        result = [scalar(op[:-1], a,b,w) for a,b in zip((x+y)[::2], (x+y)[1::2])]
    else:
        result = [scalar(op, a,b,w) for a,b in zip(x,y)]
    if target == 'merge':
        result = [v if before['pred'] & (1 << (i*w//8)) else x[i] for i,v in enumerate(result)]
    if target.startswith('rv'):
        active = min(len(x), before['vl'])
        result[active:] = x[active:]
    expected = sum((v & mask) << (w*i) for i,v in enumerate(result))
    return expected == unpack([after[f'd{i}'] for i in range(len(after))])


# The guest reads a table after its code and writes one full register per row.
# Only the fixture is assembled by clang. The instruction comes from Fiat.
BASE = 0x400000
TABLE = 0x410000


@functools.lru_cache(maxsize=128)
def fixture(target, size, w, count, instruction, dest=1, model=None):
    if target in ('sse', 'avx'):
        arch, machine, flags = 'x86_64', 62, []
        reg = 'xmm' if size == 16 else 'ymm'
        move = 'movdqu' if target == 'sse' else 'vmovdqu'
        init = ['.intel_syntax noprefix', 'sub rsp, 64', f'mov r8, {TABLE}']
        load = [f'{move} {reg}1, [r8]', f'{move} {reg}2, [r8+{size}]']
        store = [f'{move} [rsp], {reg}1', 'mov eax,1', 'mov edi,1', 'mov rsi,rsp',
                 f'mov edx,{size}', 'syscall', f'add r8,{2*size}']
        exit_code = ['mov eax,60', 'xor edi,edi', 'syscall']
    elif target in ('neon', 'sve', 'merge', 'svepred'):
        arch, machine, flags = 'aarch64', 183, ['-march=armv9-a+sve2']
        init = ['sub sp,sp,64', f'mov x9,{TABLE}']
        if target == 'neon':
            load, save = ['ldp q1,q2,[x9]', 'mvn v3.16b,v1.16b'], f'str q{dest},[sp]'
        else:
            load, save = ['ldr z1,[x9]', 'ldr z2,[x9,#1,mul vl]'], 'str z1,[sp]'
            if target in PREDICATED:
                load += [f'add x10,x9,{2*size}', 'ldr p0,[x10]']
            if target == 'svepred':
                load += ['ldr p1,[x10]', 'ldr p2,[x9]', f'add x11,x9,{size}',
                         'ldr p3,[x11]', 'ldr x12,[x11]', 'ldr x11,[x9]']
                save = 'mov z1.b,p1/z,#-1\nstr z1,[sp]'
        step = 2*size + (8 if target in PREDICATED else 0)
        store = [save, 'mov x0,1', 'mov x1,sp', f'mov x2,{size}', 'mov x8,64', 'svc 0',
                 f'add x9,x9,{step}']
        exit_code = ['mov x0,0', 'mov x8,93', 'svc 0']
    else:
        arch, machine, flags = 'riscv64', 243, ['-march=rv64gv']
        init = ['addi sp,sp,-512', f'li t0,{TABLE}']
        load = [f'ld t3,{2*size}(t0)', f'vsetvli t2,t3,e{w},m1,tu,mu', 'vl1re8.v v1,(t0)', f'addi t1,t0,{size}', 'vl1re8.v v2,(t1)', 'ld a3,0(t1)']
        store = ['vs1r.v v1,(sp)', 'li a0,1', 'mv a1,sp', f'li a2,{size}', 'li a7,64',
                 'ecall', f'addi t0,t0,{2*size+8}']
        exit_code = ['li a0,0', 'li a7,93', 'ecall']
        if target == 'rvpack':
            load, save = property_rvv.guest(model,size,w)
            store = save + ['li a0,1', 'mv a1,sp', f'li a2,{model.output_size(size)}', 'li a7,64',
                            'ecall', f'addi t0,t0,{3*size+16}']
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"spikes"))
    try:
        from gen_isa_diff import clang_assemble
    finally:
        sys.path.pop(0)
    op = '.byte ' + ','.join(map(str, instruction))
    code, err = clang_assemble([f'--target={arch}-linux-gnu', *flags],
                               init + (load + [op] + store)*count + exit_code)
    if err:
        raise ValueError(err[:500])
    # A single read-only executable segment. Reserve one page for ELF headers.
    ident = b'\x7fELF\x02\x01\x01' + bytes(9)
    header = struct.pack('<16sHHIQQQIHHHHHH', ident, 2, machine, 1, BASE+4096, 64, 0,
                         0, 64, 56, 1, 0, 0, 0)
    length = TABLE-BASE + count*(2*size + (8 if target in PREDICATED or target.startswith('rv') else 0))
    if target == 'rvpack':
        length = TABLE-BASE + count*(3*size+16)
    segment = struct.pack('<IIQQQQQQ', 1, 5, 0, BASE, BASE, length, length, 4096)
    binary = (header+segment).ljust(4096,b'\0') + code
    if len(binary) > TABLE-BASE:
        raise ValueError('fixture overlaps data')
    cpu = 'max'
    if target in ('merge', 'sve', 'svepred'):
        cpu += f',sve-max-vq={size//16}'
    if arch == 'riscv64':
        cpu = f'rv64,v=true,vlen={size*8},vext_spec=v1.0'
    return arch, cpu, binary.ljust(TABLE-BASE,b'\0')


def execute(p, code, rows):
    target = p.target
    w = p.ensure[0].args[1].value
    if target == 'vulkan':
        import property_spirv
        return property_spirv.execute(code,rows)
    if target == 'wasm-vm':
        return property_vm.wasm(code, p.ensure[0].args[0].value, w, rows)
    if target == 'ebpf-vm':
        return [(code,property_vm.bpf_step(code,*row)) for row in rows]
    size = 4*(len(rows[0])-int(target in PREDICATED or target.startswith('rv')))
    model = None
    if target == 'rvpack':
        model = property_rvv.MODELS[p.ensure[0].args[0].value]
        size = (len(rows[0])-2)//3*8
    if target.startswith('rv'):
        # Beyond VLMAX the ISA permits more than one VL. Clamp before VSETVLI.
        vlmax = size*8//w//(2 if model and model.fractional else 1)
        rows = [(*r[:-1], min(r[-1],vlmax)) for r in rows]
    data = b''.join(struct.pack('<'+'Q'*len(row), *row) for row in rows)
    arch, cpu, binary = fixture(target, size, w, len(rows), code, destination(p), model)
    with tempfile.TemporaryDirectory() as td:
        guest = Path(td)/'guest'
        guest.write_bytes(binary+data)
        guest.chmod(0o755)
        qemu = 'qemu-'+arch
        run = subprocess.run([shutil.which(qemu) or qemu+'-static', '-cpu', cpu, guest],
                             cwd=td, capture_output=True, timeout=10)
    if model:
        size = model.output_size(size)
    if run.returncode or len(run.stdout) != size*len(rows):
        raise ValueError(f'{arch} guest exit {run.returncode}: {run.stderr[:200]}')
    return [(code, {f'd{i}': word for i,word in enumerate(result)})
            for result in struct.iter_unpack('<'+'Q'*(size//8), run.stdout)]


def validate(p):
    import ast
    if len(p.ensure) != 1 or len(p.when) != 1:
        raise ValueError('one instruction and one lane assertion required')
    e = p.ensure[0]
    if not (isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id == ('result' if p.target in VM else 'lanes')
            and len(e.args) == 2 and isinstance(e.args[0], ast.Constant)
            and isinstance(e.args[1], ast.Constant) and e.args[1].value in (8,16,32,64)):
        raise ValueError('expected lanes("operation", width)')
    if p.target == 'rvpack':
        model = property_rvv.MODELS.get(e.args[0].value)
        if not model or not any(p.inputs == property_rvv.inputs(size) and e.args[1].value == width
                                for size, width in zip((16,32),model.widths)):
            raise ValueError('invalid RVV model, width or inputs')
        return
    if p.target == 'svepred':
        kind, _, name = e.args[0].value.partition('_')
        if name not in {'pred':property_arm.PRED, 'bits':property_arm.BITS}.get(kind, {}):
            raise ValueError('unknown SVE predicate model')
    words = len(p.inputs)//2
    names = [f'{prefix}{i}' for prefix in 'ab' for i in range(words)]
    if p.target in PREDICATED:
        names.append('pred')
    if p.target.startswith('rv'):
        names.append('vl')
    if p.target in VM:
        if p.target == 'vulkan':
            if e.args[1].value != 32:
                raise ValueError('Vulkan fixture requires 32-bit words')
            expected = ['a0','b0']
        elif p.target == 'wasm-vm':
            expected = ['a0','a1','b0','b1'] if e.args[0].value.startswith('simd_') else ['a0','b0']
        else:
            expected = ['a0','b0','mem']
        if p.inputs != expected:
            raise ValueError('unexpected VM operands')
        return
    if p.inputs != names or words not in (2,4) or (words == 4 and p.target in ('sse','neon')):
        raise ValueError('invalid vector register layout')


def boundaries(p):
    """Force an inter-word carry, unequal halves and mixed active lanes."""
    if p.target == 'rvpack':
        key,w = (a.value for a in p.ensure[0].args)
        yield from property_rvv.boundaries((len(p.inputs)-2)//3*8, property_rvv.MODELS[key], w)
        return
    if p.target == 'vulkan':
        yield (0x80000000, 1)
        yield (0, 31)
        yield (0xffffffff, 3)
        return
    if p.target == 'ebpf-vm':
        yield (7,7,7)
        yield (0, MASK, 0)
        yield (0x80000000,0xffffffff,0x8000800080008000)
        return
    if p.target == 'wasm-vm' and len(p.inputs)==2:
        yield (1 << 31,MASK)
        yield (1 << 63,MASK)
        yield (1,0)
        return
    if p.target == 'neon' and 'var_' in p.ensure[0].args[0].value:
        w = p.ensure[0].args[1].value
        for count in (-w-1, -w, -1, 0, 1, w-1, w, w+1):
            # High count bits must be ignored, even when the lane is 64 bits.
            yield (1 << (w-1), MASK, (MASK ^ 255) | (count & 255), 1)
    n = len(p.inputs)//2
    a = [MASK, 0x807fff01807fff01] * (n//2)
    b = [1, 0xff01807fff01807f] * (n//2)
    if p.target in ('neon','merge','sve','svepred') and p.ensure[0].args[1].value == 16:
        # Binary16 signed zeros, subnormals, infinities, signaling and quiet NaNs.
        if any(tag in p.ensure[0].args[0].value for tag in ('fp_', 'mask_', 'pred_f')):
            x = [0x800000013c007c00, 0x7c017e00fc007bff]*(n//2)
            y = [0x000003ffbc003800, 0x40003c00fc00fbff]*(n//2)
            pred = [MASK] if p.target in PREDICATED else []
            yield (*x,*y,*pred)
            yield (*y,*x,*pred)
    if p.target == 'svepred':
        yield (*([0,255]*(n//2)), *([0,MASK]*(n//2)), 256)
        yield (*([MASK]*n), *([MASK]*n), MASK)
        yield (*([1]*n), *([3]*n), MASK)
        yield (*([3]*n), *([1]*n), MASK)
        yield (*([0x12345678]*n), *([0xabcd4567]*n), 0x5a5a5a5a)
    if p.target in PREDICATED:
        for pred in (0, MASK, 0x55555555, 0xff00ff):
            yield (*a, *b, pred)
    elif p.target.startswith('rv'):
        vlmax = n*64//p.ensure[0].args[1].value
        for vl in (vlmax, 0, 1, vlmax-1):
            yield (*a, *b, vl)
    else:
        yield (*a, *b)
