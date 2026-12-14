"""AArch64 lane and predicate references, independent of instruction encodings."""
import math
import operator
import property_fp

WIDTH = dict(b=8, h=16, s=32, d=64)
ORDER = dict(eq=operator.eq, ne=operator.ne, gt=operator.gt, ge=operator.ge,
             lt=operator.lt, le=operator.le, hi=operator.gt, hs=operator.ge,
             lo=operator.lt, ls=operator.le, uo=lambda x,y: math.isnan(x) or math.isnan(y))
WORDS = dict(eq='equal to', ne='unequal to', gt='greater than', ge='at least',
             lt='less than', le='at most', uo='unordered with')
for unsigned, key in zip(('hi','hs','lo','ls'), ('gt','ge','lt','le')):
    WORDS[unsigned] = WORDS[key]

PRED = {}
MASK = {}
for op in 'facge facgt fcmeq fcmne fcmgt fcmge fcmlt fcmle fcmuo'.split():
    for zero in (False, True):
        if zero and (op.startswith('fac') or op == 'fcmuo'):
            continue
        lhs, rhs = 'the first floating-point value', 'the second'
        if op.startswith('fac'):
            lhs, rhs = 'the first floating-point magnitude', 'the second magnitude'
        if zero:
            lhs, rhs = 'the floating-point value', 'zero'
        name = op + ('_zero' if zero else '')
        test = f'{lhs} is {WORDS[op[-2:]]} {rhs}'
        PRED[name] = test
        MASK['mask_'+name] = f'all ones when {test}, otherwise zero'

for key in ORDER:
    if key == 'uo':
        continue
    sign = 'unsigned' if key in ('hi','hs','lo','ls') else 'signed'
    for wide in (False,True):
        rhs = f'the {sign} 64-bit value for its group' if wide else 'the second value'
        PRED['cmp'+key+('_wide' if wide else '')] = f'the first {sign} integer is {WORDS[key]} {rhs}'


def floating(op, w, a, b):
    x,y = property_fp.number(w,a), property_fp.number(w,b)
    if op.startswith('fac'):
        x,y = abs(x),abs(y)
    return ORDER[op[-2:]](x,y)


def signed(x, width):
    return x - (1<<width) if x >> (width-1) else x


def predicate(op, w, a, b, control):
    """One bit per byte. Only the first bit of an active element can be set."""
    step = w//8
    bits = 0
    for i in range(len(a)*8//step):
        if not control & (1 << (i*step)):
            continue
        def element(words, width):
            offset = i*w
            return (words[offset//64] >> (offset%64 if width == w else 0)) & ((1<<width)-1)
        x = element(a,w)
        width = 64 if op.endswith('_wide') else w
        y = element(b,width)
        if op.startswith('f'):
            ok = floating(op.removesuffix('_zero'),w,x,0 if op.endswith('_zero') else y)
        else:
            cmp = op[3:5]
            if cmp in ('lt','le','gt','ge','eq','ne'):
                x,y = signed(x,w),signed(y,width)
            ok = ORDER[cmp](x,y)
        bits |= int(ok) << (i*step)
    return bits


def comparisons(op, types, contract):
    t = types[0]
    if t[0] == 'p' and t[1:] in WIDTH:
        if types[1:2] != ['pz'] or types[2:3] == ['pb']:
            return bit_contract(op, types, contract)
        z = 'z'+t[1]
        if types[:3] != [t,'pz',z] or len(types)!=4:
            return []
        last = types[-1]
        if last not in (z,'zd','z'):
            return []
        key = op + ('_zero' if last=='z' else '_wide' if last!=z else '')
        if key not in PRED:
            return []
        rhs = '0' if last=='z' else 'z2.'+last[-1]
        stmt = f'{op} p1.{t[1]}, p0.z, z1.{t[1]}, {rhs}'
        return [line for size in (128,256) for line in
                contract(key+'_'+t,'svepred',size,stmt,'pred_'+key,WIDTH[t[1]])]
    if t not in ('v2s','v4s','v2d','v4h','v8h') or types not in ([t,t,'z'],[t,t,t]):
        return []
    key = 'mask_'+op+('_zero' if types[-1]=='z' else '')
    if key not in MASK:
        return []
    a,b = (f'v{i}.{t[1:]}' for i in (1,2))
    stmt = f'{op} {a}, {a}, ' + ('0' if types[-1]=='z' else b)
    model = ('low64_' if t in ('v2s','v4h') else '')+key
    return contract(key+'_'+t,'neon',128,stmt,model,WIDTH[t[-1]])


LOGIC = dict(bic='only the first input', eor='exactly one input',
             nand='at most one input', nor='neither input', orn='the first input or the inverse of the second',
             orr='at least one input')
LOGIC['and'] = 'both inputs'
BITS = {'ptrue':'set the first bit of each element and clear the rest',
        'pfalse':'clear all predicate bits',
        'sel':'select the first predicate bit where the control bit is set and the second elsewhere',
        'rev':'reverse the order of predicate groups, preserving bits within each group'}
for key, test in LOGIC.items():
    BITS[key] = f'keep only active bits satisfying the condition “{test}”'
for i in (1,2):
    half = 'first' if i==1 else 'second'
    parity = 'even' if i==1 else 'odd'
    BITS[f'zip{i}'] = f'interleave the {half} half of each predicate in element-sized groups'
    BITS[f'trn{i}'] = f'interleave {parity}-indexed groups from both predicates, counting from zero'
    BITS[f'uzp{i}'] = f'concatenate the {parity}-indexed groups from each predicate, counting from zero'
for key in ('lt','le','gt','ge','hi','hs','lo','ls'):
    sign = 'unsigned' if key in ('hi','hs','lo','ls') else 'signed'
    direction = 'increment' if key in ('lt','le','lo','ls') else 'decrement'
    for width in (32,64):
        end = 'low' if direction=='increment' else 'high'
        BITS[f'while{key}_{width}'] = (
            f'start at the {end} end and set successive element bits while the {sign} {width}-bit counter is {WORDS[key]} '
            f'the limit, {direction} after each test and clear all remaining bits')


def bit_contract(op, types, contract):
    t = types[0]
    arr = t[1:]
    key = op.removesuffix('s') if op.endswith('s') and op[:-1] in (*LOGIC,'ptrue') else op
    args = f'p1.{arr}'
    if op.startswith('while') and types[1:] in (['reg']*2,['wreg']*2):
        wide = types[1]=='reg'
        key += '_64' if wide else '_32'
        args += ', x11, x12' if wide else ', w11, w12'
    elif types == [t,'pz',t,t] and key in LOGIC:
        args += ', p0.z, p2.b, p3.b'
    elif types == [t,'preg',t,t] and op=='sel':
        args += ', p0, p2.b, p3.b'
    elif types == [t]*3 and op.startswith(('zip','uzp','trn')):
        args += f', p2.{arr}, p3.{arr}'
    elif types == [t,t] and op=='rev':
        args += f', p2.{arr}'
    elif types != [t]:
        return []
    if key not in BITS:
        return []
    return [line for size in (128,256) for line in
            contract(op+'_'+t+'_'+types[-1],'svepred',size,op+' '+args,'bits_'+key,WIDTH[arr])]


def predicate_bits(op, w, a, b, control):
    """P2 and P3 are loaded from the low bytes of the corresponding vector."""
    n = len(a)*8
    step = w//8
    mask = (1<<n)-1
    x,y = a[0],b[0]
    if op.startswith('while'):
        key, width = op[5:].split('_')
        width = int(width)
        change = 1 if key in ('lt','le','lo','ls') else -1
        result = 0
        for i in range(0,n,step):
            v,r = (u % (1<<width) for u in (x+change*(i//step), y))
            if key in ('lt','le','gt','ge'):
                v,r = signed(v,width),signed(r,width)
            if not ORDER[key](v,r):
                break
            result |= 1 << (i if change == 1 else n-step-i)
        return result
    if op == 'ptrue':
        return sum(1<<i for i in range(0,n,step))
    if op == 'pfalse':
        return 0
    if op == 'sel':
        return ((control & x) | (~control & y)) & mask
    if op in LOGIC:
        return {'and':x&y, 'bic':x&~y, 'eor':x^y, 'orr':x|y, 'orn':x|~y,
                'nor':~(x|y), 'nand':~(x&y)}[op] & control & mask
    def groups(value):
        return [(value >> i) & ((1<<step)-1) for i in range(0,n,step)]
    l,r = groups(x),groups(y)
    if op=='rev':
        result = l[::-1]
    else:
        k = int(op[-1])-1
        if op.startswith('uzp'):
            result = (l+r)[k::2]
        else:
            if op.startswith('zip'):
                start = k*len(l)//2
                l,r = (v[start:start+len(v)//2] for v in (l,r))
            else:
                l,r = l[k::2],r[k::2]
            result = [item for pair in zip(l,r) for item in pair]
    return sum(v << (i*step) for i,v in enumerate(result))
