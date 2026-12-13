"""Whole-vector transfer functions for concrete inputs and Z3 bit vectors.

Use a guard bit per lane to stop carries and borrows. The lane specification
in property_check instead extracts elements and uses lane-width operators.
"""
import z3


def transfer(op, target, bits, w, a, b, control):
    signed = op in ('smin', 'smax', 'cmgt', 'cmge')
    count = bits // w
    mask = (1 << bits) - 1
    ones = mask // ((1 << w) - 1)
    top = ones << (w-1)
    low = mask ^ top
    symbolic = z3.is_bv(a)
    def shift(x, n):
        return z3.LShR(x,n) if symbolic else x >> n
    def expand(flags):
        # Subtract the low bit of each selected lane from its high bit.
        return flags | (flags - shift(flags,w-1))
    if target in ('rvx','rvi'):
        b = (b & ((1<<w)-1)) if target == 'rvx' else 7
        step = w
        while step < bits:
            b |= b << step
            step *= 2
    if op in ('add','sub','subr'):
        left,right = (b,a) if op=='subr' else (a,b)
        if op == 'add':
            value = ((left & low) + (right & low)) ^ ((left ^ right) & top)
        else:
            value = ((left | top) - (right & low)) ^ ((left ^ right ^ top) & top)
    elif op in ('smin','smax','umin','umax','cmgt','cmge','cmhi','cmhs','cmeq'):
        x,y = (a ^ top,b ^ top) if signed else (a,b)
        def ge(l,r):
            ge_low = ((l | top) - (r & low)) & top
            return expand((l & ~r & top) | (ge_low & ~(l ^ r)))
        if op == 'cmeq':
            value = ge(x,y) & ge(y,x)
        elif op.startswith('cm'):
            value = ~ge(y,x) if op in ('cmgt','cmhi') else ge(x,y)
        else:
            select = ge(x,y)
            hi,lo = (a,b) if op.endswith('max') else (b,a)
            value = (hi & select) | (lo & ~select)
    else:
        value = {'and':a&b, 'orr':a|b, 'eor':a^b, 'andn':~a&b, 'bic':a&~b, 'orn':a|~b}[op]
    active = mask
    if target == 'merge':
        flags = sum(((control >> (i*w//8)) & 1) << (i*w+w-1) for i in range(count))
        active = expand(flags)
    if target.startswith('rv'):
        if symbolic:
            length = z3.If(z3.ULT(control,count), control, z3.BitVecVal(count,bits))
        else:
            length = min(control,count)
        active = (1 << (length*w))-1
    return ((value & active) | (a & ~active)) & mask


def resize(op, w, a, b, dest):
    """NEON transfer using 128-bit masks, shuffles and carry-isolated arithmetic."""
    length, op = op.split('_')
    mask = (1 << 128) - 1
    half = (1 << 64) - 1
    old = (a, b, ~a & mask)[dest - 1]
    symbolic = z3.is_bv(a)

    def shift(x, n):
        return z3.LShR(x, n) if symbolic else x >> n

    def packed(kind, left, right, width=w):
        return transfer(kind, 'neon', 128, width, left, right, 0)

    def repeat(value, width):
        return (value & ((1 << width) - 1)) * (mask // ((1 << width) - 1))

    def spread(x, stride, width, count):
        field = (1 << min(stride, width)) - 1
        return sum((shift(x, i*stride) & field) << (i*width) for i in range(count))

    if op.startswith(('zip', 'uzp', 'trn')):
        offset = (int(op[-1])-1) * w
        count = 32 // w
        if op.startswith('uzp'):
            return spread(shift((a & half) | (b << 64), offset), 2*w, w, 2*count)
        if op.startswith('zip'):
            x, y = (spread(shift(v, offset*count), w, 2*w, count) for v in (a,b))
        else:
            x, y = (shift(v, offset) & repeat((1 << w)-1, 2*w) & half for v in (a,b))
        return x | (y << w)

    upper = op.endswith('2')
    name = op.removesuffix('2')
    if name.endswith(('xtn','xtun','hn')):
        if name.endswith('hn'):
            x = packed('sub' if 'sub' in name else 'add', a, b, 2*w)
            if name.startswith('r'):
                x = packed('add', x, repeat(1 << (w-1), 2*w), 2*w)
            x = shift(x, w)
        else:
            x = b
            if name != 'xtn':
                lo = -(1 << (w-1)) if name == 'sqxtn' else 0
                hi = lo + (1 << w) - 1
                if name.startswith('s'):
                    x = packed('smax', x, repeat(lo, 2*w), 2*w)
                x = packed(name[0]+'min', x, repeat(hi, 2*w), 2*w)
        result = spread(x, 2*w, w, 64//w)
        return (old & half) | (result << 64) if upper else result

    h = w // 2
    def extend(x):
        low = x & repeat((1 << h)-1, w)
        if name.startswith('u'):
            return low
        sign = low & repeat(1 << (h-1), w)
        step = 1
        while step < h:
            sign |= sign << step
            step *= 2
        return low | (sign << 1)

    if name.endswith('lp'):
        result = packed('add', extend(b), extend(shift(b, h)))
        if 'adalp' in name:
            result = packed('add', old, result)
        return result & half if length == 'short' else result
    x, y = (extend(spread(shift(v, 64 if upper else 0), h, w, 128//w)) for v in (a,b))
    if name.endswith('w'):
        x = a
    if name[1:] in ('abdl', 'abal'):
        # These signed differences fit exactly in the doubled width.
        # Use the sign of the difference before accumulating.
        if symbolic:
            def distance(i):
                d = z3.simplify(z3.Extract(i+w-1,i,x) - z3.Extract(i+w-1,i,y))
                return z3.If(d < 0, -d, d)
            result = z3.Concat(*(distance(i) for i in reversed(range(0,128,w))))
        else:
            diff = packed('sub', x, y)
            result = packed('smax', diff, packed('sub', 0, diff))
        return packed('add', old, result) if name.endswith('abal') else result
    if name[1:] in ('mull', 'mlal', 'mlsl'):
        # Split before multiplying so there are no cross products.
        field = (1 << w) - 1
        if symbolic:
            def part(v,i):
                return z3.simplify(z3.Extract(i+w-1,i,v))
            product = z3.Concat(*(part(x,i) * part(y,i) for i in reversed(range(0,128,w))))
        else:
            product = sum(((shift(x,i) * shift(y,i)) & field) << i for i in range(0,128,w))
        if name.endswith('mull'):
            return product
        if symbolic and name.endswith('mlsl'):
            return z3.Concat(*(part(old,i) - part(product,i) for i in reversed(range(0,128,w))))
        return packed('sub' if name.endswith('mlsl') else 'add', old, product)
    return packed('sub' if 'sub' in name else 'add', x, y)
