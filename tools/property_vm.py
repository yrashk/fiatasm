"""Execution and result contracts for WebAssembly and eBPF."""
import struct
import property_fp
import subprocess
from pathlib import Path

MASK = (1 << 64)-1


def wasm_signature(op, width):
    # Result type followed by input types.
    fp = op.removeprefix('simd_')
    if fp.startswith('fp_'):
        name = fp[3:]
        bits = 128 if op.startswith('simd_') else f'f{width}'
        out = 32 if bits!=128 and name in ('eq','ne','lt','le','gt','ge') else bits
        return [out,bits] if name in ('abs','neg','sqrt') or name.startswith('round') else [out,bits,bits]
    if op.startswith('simd_'):
        name = op[5:]
        if name in ('shl','shr_s','shr_u'):
            return [128,128,32]
        if name in ('all_true','any_true','bitmask'):
            return [32,128]
        if name in ('neg','abs','not','popcnt') or name.startswith(('extend_','extadd_')):
            return [128,128]
        return [128,128,128]
    if op in ('wrap_i64','extend_i32_s','extend_i32_u'):
        return [width,96-width]
    if op in ('clz','ctz','popcnt') or op.startswith('extend'):
        return [width,width]
    if op == 'eqz':
        return [32,width]
    if op[:2] in ('eq','ne','gt','lt','ge','le'):
        return [32,width,width]
    return [width,width,width]


def wasm(code, op, width, rows):
    sig = ','.join(map(str, wasm_signature(op,width)))
    data = b''.join(struct.pack('<4Q', *r) if len(r)==4 else struct.pack('<Q8xQ8x', *r)
                    for r in rows)
    script = Path(__file__).with_name('property_wasm.js')
    result = subprocess.run(['node',script,code.hex(),sig],input=data,capture_output=True,timeout=10)
    if result.returncode or len(result.stdout) != 17*len(rows):
        raise ValueError(f'Wasm execution failed: {result.stderr[:400]}')
    return [(code, dict(d0=lo,d1=hi,trap=t)) for lo,hi,t in struct.iter_unpack('<QQB',result.stdout)]


def signed(v, w):
    return v-(1 << w) if v >= 1 << (w-1) else v


def math_op(op,x,y,w):
    a,b = signed(x,w), signed(y,w)
    if op in ('div_s','rem_s'):
        q = abs(a)//abs(b) * (-1 if (a < 0) != (b < 0) else 1)
        return q if op == 'div_s' else a-q*b
    if op in ('div_u','rem_u'):
        return x//y if op == 'div_u' else x%y
    if op in ('add_sat_s','add_sat_u','sub_sat_s','sub_sat_u'):
        lo = -(1 << (w-1)) if op.endswith('_s') else 0
        if lo:
            x,y = a,b
        r = x+y if op.startswith('add') else x-y
        return min(max(r,lo),lo+(1 << w)-1)
    n = y % w
    return {
        'add':x+y, 'sub':x-y, 'mul':x*y, 'and':x&y, 'or':x|y, 'xor':x^y,
        'andnot':x & ~y, 'not':~x, 'neg':-x, 'abs':abs(a), 'avgr_u':(x+y+1)//2,
        'shl':x<<n, 'shr_s':a>>n, 'shr_u':x>>n,
        'rotl':(x<<n)|(x>>(w-n)), 'rotr':(x>>n)|(x<<(w-n)),
        'popcnt':x.bit_count(), 'clz':w-x.bit_length(), 'ctz':(x & -x).bit_length()-1 if x else w,
        'min_s':min(a,b), 'min_u':min(x,y), 'max_s':max(a,b), 'max_u':max(x,y),
        'eqz':x==0, 'eq':x==y, 'ne':x!=y, 'gt_s':a>b, 'lt_s':a<b, 'ge_s':a>=b,
        'le_s':a<=b, 'gt_u':x>y, 'lt_u':x<y, 'ge_u':x>=y, 'le_u':x<=y,
    }[op]


def wasm_resize(op,w,x,y):
    def split(v,width,sign):
        fields = [(v>>i) & ((1<<width)-1) for i in range(0,128,width)]
        return [signed(f,width) for f in fields] if sign else fields
    def pack(lanes):
        return sum((v & ((1<<w)-1)) << (i*w) for i,v in enumerate(lanes))
    if op == 'swizzle':
        table = split(x,8,False)
        return pack(table[i] if i<16 else 0 for i in split(y,8,False))
    if op.startswith('narrow_'):
        # Both narrowing modes read signed inputs. The suffix selects the output range.
        lo = -(1<<(w-1)) if op.endswith('_s') else 0
        return pack(min(lo+(1<<w)-1,max(lo,v)) for v in split(x,w*2,True)+split(y,w*2,True))
    if op == 'q15mulr_sat_s':
        return pack(min(32767,(a*b+16384)>>15) for a,b in zip(split(x,16,True),split(y,16,True)))
    left,right = (split(v,w//2,op.endswith('_s')) for v in (x,y))
    if op.startswith(('dot_','extmul_')):
        left = [a*b for a,b in zip(left,right)]
    if op.startswith(('dot_','extadd_')):
        return pack(a+b for a,b in zip(left[::2],left[1::2]))
    n = 128//w
    return pack(left[n:] if '_high_' in op else left[:n])


def wasm_expected(op,w,values):
    mask = (1 << w)-1
    if op.startswith('simd_'):
        op = op[5:]
        a,b,c,d = values
        x,y = a | (b<<64), c | (d<<64)
        if op.startswith(('extend_', 'extadd_', 'extmul_', 'narrow_', 'swizzle', 'dot_', 'q15mulr_')):
            return wasm_resize(op,w,x,y)
        lanes = [(x>>i)&mask for i in range(0,128,w)]
        if op == 'all_true':
            return int(all(lanes))
        if op == 'any_true':
            return int(bool(x))
        if op == 'bitmask':
            return sum((v>>(w-1))<<i for i,v in enumerate(lanes))
        result = 0
        for i,v in enumerate(lanes):
            other = c if op in ('shl','shr_s','shr_u') else y>>(w*i)
            r = math_op(op,v,other&mask,w)
            if isinstance(r,bool):
                r = -int(r)
            result |= (r&mask) << (w*i)
        return result
    x,y = values[0]&mask, values[1]&mask
    if op.startswith('extend'):
        src = int(op.split('_')[1][1:] if op.startswith('extend_i') else op[6:-2])
        v = x & ((1<<src)-1)
        return (signed(v,src) if op.endswith('_s') else v)&mask
    if op == 'wrap_i64':
        return x
    if op.startswith(('div_', 'rem_')) and not y:
        return None
    if op == 'div_s' and x == 1 << (w-1) and y == mask:
        return None
    return math_op(op,x,y,w)&mask


def check(target, op, w, before, after):
    if target == 'vulkan':
        x,y = before['a0'],before['b0']
        if op.startswith('float_'):
            left,right = (struct.unpack('<I',struct.pack('<f',v))[0] for v in (x,y))
            value = property_fp.packed(op[6:],32,left,right)
        elif op == 'insert':
            value = (x & ~(8191<<7)) | ((y&8191)<<7)
        elif op in ('uextract','sextract'):
            value = (x>>7)&8191
            if op == 'sextract':
                value = signed(value,13)
        elif op == 'pick':
            value = y if y&1 else x
        elif op == 'reverse':
            value = int(f'{x:032b}'[::-1],2)
        elif op == 'select':
            value = x if x else y
        elif op.startswith('bool_'):
            a,b = bool(x),bool(y)
            value = dict(bool_eq=a==b,bool_ne=a!=b,bool_and=a and b,
                         bool_or=a or b,bool_not=not a)[op]
        else:
            value = math_op(op,x,y,32)
        return after == dict(a0=x,b0=y,d0=value&0xffffffff)
    if target == 'wasm-vm':
        if op.startswith(('simd_fp_', 'fp_')):
            if after['trap']:
                return False
            name = op.split('fp_')[1]
            vector = op.startswith('simd_')
            x = before['a0'] | before.get('a1',0)<<64
            y = before['b0'] | before.get('b1',0)<<64
            result = after['d0'] | after['d1']<<64
            mask = (1<<w)-1
            for i in range(0,128 if vector else w,w):
                expected = property_fp.packed(name,w,(x>>i)&mask,(y>>i)&mask)
                if vector and name in ('eq','ne','lt','le','gt','ge'):
                    if (result>>i)&mask != expected*mask:
                        return False
                elif not property_fp.matches(name,w,expected,(result>>i)&mask):
                    return False
            return vector or result <= mask
        result = wasm_expected(op,w,tuple(before.values()))
        return after == dict(d0=(result or 0)&MASK,d1=(result or 0)>>64,trap=int(result is None))
    return after == bpf_expected(op,w,*before.values())


def bpf_step(code, a, b, mem, *, registers=None):
    """Decode and execute one RFC 9669 instruction in a bounded test frame.

    A supplied register file is updated in place for multi-step tests.
    The frame models the last eight stack bytes. The PC counts 8-byte slots.
    No host pointers, system calls or kernel execution are involved.
    """
    op, regs, offset, imm = struct.unpack_from('<BBhi',code)
    cls, fun = op & 7, op >> 4
    dst, src = regs & 15, regs >> 4
    r = registers if registers is not None else [a,b]+[0]*8+[512]
    pc = 1
    width = 32 if cls in (4,6) else 64
    mask = (1<<width)-1
    if op == 0x18:
        r[dst] = (imm & 0xffffffff) | struct.unpack_from('<I',code,12)[0] << 32
        pc += 1
    elif cls in (1,2,3):
        base = r[src if cls==1 else dst]
        if base+offset != 504:
            raise ValueError('unexpected stack access')
        n = [32,16,8,64][(op>>3)&3]
        low = (1<<n)-1
        if op == 0xdb:
            old = mem
            if imm == 0xf1:
                if r[0] == old:
                    mem = r[src]
                r[0] = old
            else:
                value = r[src]
                mem = {0:old+value, 64:old|value, 80:old&value, 160:old^value, 225:value}[imm]&MASK
                if imm & 1:
                    r[src] = old
        elif cls == 1:
            value = mem&low
            if (op&0xe0)==0x80 and value>>(n-1):
                value |= ~low
            r[dst] = value&MASK
        else:
            mem = (mem & ~low) | ((imm if cls==2 else r[src]) & low)
    elif cls in (4,5,6,7):
        x = r[dst]&mask
        y = (r[src] if op&8 else imm)&mask
        sign = 1 << (width-1)
        sx,sy = (x^sign)-sign, (y^sign)-sign
        if cls in (5,6):
            if op == 0x95:
                pc = MASK
            elif not fun:
                pc += imm if cls==6 else offset
            elif {1:x==y,2:x>y,3:x>=y,4:x&y,5:x!=y,6:sx>sy,7:sx>=sy,
                  10:x<y,11:x<=y,12:sx<sy,13:sx<=sy}[fun]:
                pc += offset
        elif fun == 13:
            data = r[dst].to_bytes(8,'little')[:imm//8]
            r[dst] = int.from_bytes(data,'big' if op&8 or cls==7 else 'little')
        elif fun in (3,9):
            if y == 0:
                result = 0 if fun==3 else x
            else:
                lhs,rhs = (sx,sy) if offset==1 else (x,y)
                q,rem = divmod(abs(lhs),abs(rhs))
                result = (-q if lhs*rhs<0 else q) if fun==3 else (-rem if lhs<0 else rem)
            r[dst] = result&mask
        else:
            shift = y&(width-1)
            if fun == 11 and offset:
                y &= (1<<offset)-1
                if y>>(offset-1):
                    y -= 1<<offset
            r[dst] = {0:x+y,1:x-y,2:x*y,4:x|y,5:x&y,6:x<<shift,7:x>>shift,
                      8:-x,10:x^y,11:y,12:sx>>shift}[fun]&mask
    else:
        raise ValueError(f'unsupported eBPF opcode {op:#x}')
    return dict(d0=r[0],d1=r[1],memory=mem,pc=pc)


def bpf_expected(model,w,a,b,mem):
    """Source-level contract independent of the instruction fields."""
    op,_,kind = model.partition('_')
    mask = (1<<w)-1
    value = (7 if op in ('lsh','rsh','arsh') else -7) if kind=='imm' else b
    x,y = a&mask,value&mask
    pc = 1
    if op == 'lddw':
        a,pc = 0x76543210fedcba98,2
    elif op == 'exit':
        pc = MASK
    elif op == 'ja':
        pc = 2
    elif op.startswith('j'):
        cond = op[1:]
        if cond == 'set':
            taken = bool(x&y)
        else:
            suffix = '' if cond in ('eq','ne') else '_s' if cond.startswith('s') else '_u'
            taken = math_op(cond.removeprefix('s')+suffix,x,y,w)
        pc += int(taken)
    elif op.startswith('atomic.'):
        action = op[7:]
        if action == 'cmpxchg':
            a,mem = mem,b if mem==a else mem
        elif action == 'xchg':
            b,mem = mem,b
        else:
            mem = math_op(action,mem,b,64)&MASK
    elif op.startswith(('ldx','st')):
        n = 64 if op.endswith('dw') else dict(b=8,h=16,w=32)[op[-1]]
        data = bytearray(mem.to_bytes(8,'little'))
        if op.startswith('ldx'):
            a = int.from_bytes(data[:n//8],'little',signed=op.startswith('ldxs'))&MASK
        else:
            data[:n//8] = (b if op.startswith('stx') else MASK-6).to_bytes(8,'little')[:n//8]
            mem = int.from_bytes(data,'little')
    elif op.startswith(('be','le','bswap')):
        n = int(op[-2:])
        a &= (1<<n)-1
        if not op.startswith('le'):
            a = sum(((a>>i)&255) << (n-i-8) for i in range(0,n,8))
    elif op in ('mov','movsx'):
        a = y if op == 'mov' else signed(y&255,8)&mask
    elif not y and op in ('div','sdiv','mod','smod'):
        a = x if op.endswith('mod') else 0
    else:
        func = dict(div='div_u',sdiv='div_s',mod='rem_u',smod='rem_s',
                    lsh='shl',rsh='shr_u',arsh='shr_s').get(op,op)
        a = math_op(func,x,y,w)&mask
    return dict(d0=a,d1=b,memory=mem,pc=pc)
