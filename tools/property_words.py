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
