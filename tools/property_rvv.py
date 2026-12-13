"""RISC-V V reference results for independent destination, sources and mask.

Inputs are packed from least significant lane to most significant. The model
never decodes the instruction bytes. QEMU alone executes the emitted word.
"""
from dataclasses import dataclass
import math
import property_fp as fp
from property_rvv_memory import Transfer, transfers


@dataclass(frozen=True)
class Model:
    operation: str
    form: str
    text: str
    mask_result: bool = False
    fractional: bool = False
    floating: bool = False
    scalar: bool = False

    @property
    def config(self):
        return self.operation.startswith('set')

    def output_size(self, size):
        return 24 if self.config else 8 if self.scalar else size

    @property
    def key(self):
        return ('rv_fp_' if self.floating else 'rv_') + self.operation + ('_' + self.form if self.form else '')

    @property
    def widths(self):
        if self.config or (self.floating and self.fractional):
            return (32, 32)
        if self.floating:
            return (32, 64)
        if self.form.startswith('vf') and self.form[-1].isdigit():
            return (64, 64) if self.form == 'vf8' else (32, 64)
        if self.operation == 'gather16':
            return (16, 32)
        return (8, 32)


RULES = {}
MODELS = {}
SOURCES = dict(s='lane zero', vv='vector', vx='integer scalar', vi='immediate 3', vf='floating-point scalar',
               w='double-width input', wf='wide vector and floating-point scalar', wv='wide vector and vector', wx='wide vector and scalar', wi='wide vector and immediate 3',
               vvm='vector and mask', vxm='integer scalar and mask', vim='immediate 3 and mask',
               vfm='floating-point scalar and mask', mm='two masks', m='mask', vs='vector and seed',
               vm='vector and selection mask', v='vector source', x='integer register',
               i='constant 3', f='floating-point register', vf2='double width', vf4='quadruple width',
               vf8='eight times the width')


def add(name, forms, operation, text, **options):
    for form in forms.split() or ['']:
        model = Model(operation, form, text + (' (' + SOURCES[form] + ')' if form else ''), **options)
        rule = name + '.' + form if form else name
        if rule in RULES or model.key in MODELS:
            raise ValueError(f'duplicate vector model {rule}')
        RULES[rule] = MODELS[model.key] = model


for op, test in dict(eq='equal', ne='unequal', lt='signed less than', ltu='unsigned less than',
                     le='signed less than or equal', leu='unsigned less than or equal',
                     gt='signed greater than', gtu='unsigned greater than').items():
    forms = 'vv vx' if op.startswith('lt') else 'vx vi' if op.startswith('gt') else 'vv vx vi'
    add('vms'+op, forms, op, 'one mask bit per comparison for ' + test, mask_result=True)
for op, name in [('adc','addition with carry'), ('sbc','subtraction with borrow')]:
    forms = 'vv vx vi' if op == 'adc' else 'vv vx'
    masked = ' '.join(f+'m' for f in forms.split())
    add('v'+op, masked, op, name + ' from the corresponding bit of v0')
    add('vm'+op, forms+' '+masked, 'm'+op, 'the outgoing bit of ' + name, mask_result=True)
add('vmerge','vvm vxm vim','merge','selecting the second operand where v0 is set and the first elsewhere')
for op, label in dict(andn='AND with inverted second input', orn='OR with inverted second input',
                      nand='NAND', nor='NOR', xor='XOR', xnor='XNOR').items():
    add('vm'+op,'mm','mask'+op,'mask '+label,mask_result=True)
for op in ('and','or'):
    add('vm'+op,'mm','mask'+op,'mask '+op.upper(),mask_result=True)
for op, label in [('sbf','before'), ('sof','at'), ('sif','up to and including')]:
    add('vm'+op,'m',op,'setting mask bits '+label+' the first set bit',mask_result=True)
add('viota','m','iota','counting earlier set bits at each index')
add('vid','v','index','numbering active lanes from zero')
add('vcompress','vm','compress','packing selected lanes in order and preserving the rest')
add('vrgather','vv vx vi','gather','looking up lanes by index, returning zero outside the register')
add('vrgatherei16','vv','gather16','looking up lanes by 16-bit index, returning zero outside the register')
add('vmv.v','v x i','broadcast','copying into every active lane')
add('vmv.s','x','first','writing only lane zero when the vector length is nonzero')
add('vmv1r','v','whole','copying the whole register regardless of vector length')
for direction, action in [('up','higher'),('down','lower')]:
    add('vslide'+direction,'vx vi','slide'+direction,'sliding lanes toward '+action+' indices')
    for prefix, form in [('v','vx'), ('vf','vf')]:
        add(prefix+'slide1'+direction,form,'slide1'+direction,
            'sliding one lane toward '+action+' indices and inserting the scalar',floating=form=='vf')
for op, desc in dict(sum='sum', min='signed minimum', max='signed maximum', minu='unsigned minimum',
                     maxu='unsigned maximum', xor='XOR', and_='AND', or_='OR').items():
    op = op.rstrip('_')
    add('vred'+op,'vs','reduce'+op,'the seeded '+desc+' of active lanes in lane zero')
for op, desc in dict(aadd='signed average', aaddu='unsigned average', asub='half the signed difference',
                     asubu='half the unsigned difference', smul='saturating signed fractional product',
                     ssrl='logical right shift', ssra='arithmetic right shift').items():
    add('v'+op,'vv vx vi' if op.startswith('ss') else 'vv vx',op,desc+' rounded to nearest with ties up')
for op, label in dict(macc='adding the product to the destination', nmsac='subtracting the product from the destination',
                      madd='multiplying the destination by the first operand and adding the second',
                      nmsub='subtracting the product of the destination and first operand from the second').items():
    add('v'+op,'vv vx',op,label)
for factor in (2,4,8):
    for sign, label in [('s','sign'),('z','zero')]:
        add('v'+sign+'ext','vf'+str(factor),sign+'ext',label+' extension of narrow lanes')
for op, desc in dict(nsrl='logical right shift', nsra='arithmetic right shift',
                     nclip='rounded right shift with signed saturation',
                     nclipu='rounded right shift with unsigned saturation').items():
    add('v'+op,'wv wx wi',op,'narrowing after a '+desc,fractional=True)
for op, desc in dict(wadd='signed sum', waddu='unsigned sum', wsub='signed difference',
                     wsubu='unsigned difference', wmul='signed product', wmulu='unsigned product',
                     wmulsu='signed times unsigned product', wmacc='signed multiply and accumulate',
                     wmaccu='unsigned multiply and accumulate', wmaccsu='signed times unsigned accumulation',
                     wmaccus='unsigned times signed accumulation').items():
    forms = 'vv vx wv wx' if op.startswith(('wadd','wsub')) else 'vx' if op=='wmaccus' else 'vv vx'
    add('v'+op,forms,op,'the double-width '+desc,fractional=True)
for op, desc in dict(add='addition', sub='subtraction', mul='multiplication', div='division',
                     min='numeric minimum', max='numeric maximum', rdiv='reverse division',
                     rsub='reverse subtraction', sgnj='copying the sign', sgnjn='inverting the second sign',
                     sgnjx='XOR of sign bits').items():
    add('vf'+op,'vv vf' if op.startswith('sgnj') else 'vf',op,'floating-point '+desc,floating=True)
for op, desc in dict(eq='equality', ne='inequality', lt='less than', le='less than or equal',
                     gt='greater than', ge='greater than or equal').items():
    add('vmf'+op,'vf' if op in ('gt','ge') else 'vv vf',op,'the floating-point '+desc+' comparison mask',
        floating=True,mask_result=True)
for op, desc in dict(madd='destination times first operand plus second', nmadd='negated product of destination and first operand minus second',
                     msub='destination times first operand minus second', nmsub='second minus destination times first operand',
                     macc='destination plus product', nmacc='negated destination minus product',
                     msac='product minus destination', nmsac='destination minus product').items():
    add('vf'+op,'vv vf',op,'the fused floating-point result of '+desc,floating=True)
add('vfmerge','vfm','merge','selecting the floating-point scalar where v0 is set',floating=True)
add('vfmv.v','f','broadcast','copying floating-point bits into every active lane',floating=True)
add('vfmv.s','f','first','copying floating-point bits into lane zero for nonzero vector length',floating=True)
add('vfsqrt','v','sqrt','floating-point square root',floating=True)
add('vfclass','v','class','the RISC-V floating-point classification bit',floating=True)
for signed, sign in [('x','signed'),('xu','unsigned')]:
    add('vfcvt.f.'+signed,'v','from_'+signed,'converting '+sign+' integers to floating point',floating=True)
    for qualifier, mode in [('', 'nearest with ties to even'), ('rtz.', 'toward zero')]:
        add('vfcvt.'+qualifier+signed+'.f','v','to_'+qualifier.replace('.','_')+signed,
            'converting floating point to '+sign+' integers, rounding '+mode,floating=True)


for name, source in [('ivli','the immediate 3 and type e32,m1'), ('vli','the requested length and type e32,m1'),
                     ('vl','registers containing the requested length and e32,m1 type')]:
    add('vset'+name,'','set'+name,'the returned length and the vl and vtype registers after configuration from '+source)
add('vcpop','m','count','the number of active set bits',scalar=True)
add('vfirst','m','find','the index of the first active set bit or −1 if absent',scalar=True)
add('vmv.x','s','extract','sign extension of the first lane into the integer register',scalar=True)
add('vfmv.f','s','extract','moving the first lane to a NaN-boxed floating-point register',floating=True,scalar=True)
add('vwredsum','vs','wreduce','the double-width seeded sum of signed lanes',fractional=True)
add('vwredsumu','vs','wreduceu','the double-width seeded sum of unsigned lanes',fractional=True)
for op, desc in [('min','numeric minimum'),('max','numeric maximum'),('osum','ordered sum')]:
    add('vfred'+op,'vs','reduce'+op,'the seeded floating-point '+desc,floating=True)
add('vfrec7','v','recip','the seven-bit reciprocal estimate',floating=True)
add('vfrsqrt7','v','rsqrt','the seven-bit reciprocal square-root estimate',floating=True)
add('vfredusum','vs','reduceusum','the unordered sum of exact values from 0 through 15 with seed 1',floating=True)
add('vfwredusum','vs','wreduceusum','the double-width unordered sum of exact values from 0 through 15 with seed 1',
    fractional=True,floating=True)
add('vfwredosum','vs','wreduceosum','the seeded double-width ordered floating-point sum',
    fractional=True,floating=True)
for op, desc in dict(add='sum',sub='difference',mul='product',macc='destination plus product',
                     nmacc='negated destination minus product',msac='product minus destination',
                     nmsac='destination minus product').items():
    forms = 'vv vf wv wf' if op in ('add','sub') else 'vv vf'
    add('vfw'+op,forms,'w'+op,'the double-width floating-point '+desc,floating=True,fractional=True)
for prefix, form, op, size in [('vfwcvt','v','w','widening'),('vfncvt','w','n','narrowing')]:
    add(prefix+'.f.f',form,op+'convert',size+' floating point with ties to even',floating=True,fractional=True)
    for integer_type, sign in [('x','signed'),('xu','unsigned')]:
        add(prefix+'.f.'+integer_type,form,op+'from_'+integer_type,
            size+' from '+sign+' integer to floating point',floating=True,fractional=True)
        for marker, mode in [('', 'nearest with ties to even'),('rtz.', 'toward zero')]:
            add(prefix+'.'+marker+integer_type+'.f',form,op+'to_'+marker.replace('.','_')+integer_type,
                size+' from floating point to '+sign+' integer, rounding '+mode,floating=True,fractional=True)
add('vfncvt.rod.f.f','w','nodd','narrowing floating point with round-to-odd',floating=True,fractional=True)


for rule, transfer in transfers():
    RULES[rule] = MODELS[transfer.key] = transfer


def inputs(size):
    return ['mask'] + [f'{r}{i}' for r in 'abc' for i in range(size//8)] + ['vl']


def statement(op, model):
    if isinstance(model, Transfer):
        return model.statement(op)
    if model.config:
        args = dict(setivli='3, 0xD0', setvli='x28, 0xD0', setvl='x28, x29')
        return f'{op} x14, {args[model.operation]}'
    if model.scalar:
        dest = 'f14' if model.floating else 'x14'
        return f'{op} {dest}, v2'
    dest = 'v4' if model.mask_result else 'v1'
    form = model.form
    if model.operation == 'index':
        return f'{op} {dest}'
    if form in ('m','v','w','vf2','vf4','vf8'):
        args = 'v2'
    else:
        source = dict(v='v3',x='x13',f='f13',i='3',s='v3',m='v3')[form.removesuffix('m')[-1]]
        if form in ('x','f','i'):
            args = source
        elif model.operation.startswith(('macc','nmsac','madd','nmsub','wmacc','wnmacc','wmsac','wnmsac','nmacc','nmadd','msub','msac')):
            args = source+', v2'
        else:
            args = 'v2, '+source
    return f'{op} {dest}, {args}'


def guest(model, size, w):
    # m1 normally, mf2 when one operand or the result occupies twice the SEW.
    # v1 is initialized independently so destructive operations and tails are visible.
    lmul = 'mf2' if model.fractional else 'm1'
    setup = f'vsetvli t2,t3,e{w},{lmul},tu,mu'
    load = [f'ld t3,{8+3*size}(t0)', setup,
            'vl1re8.v v0,(t0)', 'addi t1,t0,8', 'vl1re8.v v1,(t1)',
            f'addi t1,t1,{size}', 'vl1re8.v v2,(t1)', f'addi t1,t1,{size}',
            'vl1re8.v v3,(t1)', 'ld a3,0(t1)', 'csrwi vxrm,0']
    if isinstance(model, Transfer):
        init, save = model.guest(size,setup)
        return load + init, save
    if model.floating:
        load.append(('flw' if w == 32 else 'fld')+' f13,0(t1)')
    if model.operation.endswith('usum'):
        # A legal reduction tree can round differently. Use exactly representable
        # summands and a nonzero seed so every allowed order gives the same bits.
        seed = 0x3ff0000000000000 if w==64 or model.fractional else 0x3f800000
        load += ['vand.vi v2,v2,15', 'vfcvt.f.x.v v2,v2', f'li t4,{seed}',
                 'vsetivli t2,1,e64,m1,tu,mu','vmv.s.x v3,t4',setup]
    save = []
    if model.config:
        load += ['li t4,0xD0','li a4,-1']
        save = ['csrr t5,vl','csrr t6,vtype','sd a4,0(sp)','sd t5,8(sp)','sd t6,16(sp)']
    elif model.scalar:
        load += ['li a4,42','fmv.d.x f14,a4']
        save = ['fsd f14,0(sp)' if model.floating else 'sd a4,0(sp)']
    elif model.mask_result:
        # Mask tails are agnostic. Expand only the active bits onto a known background.
        load.append('vmv1r.v v4,v1')
        save = ['vmv1r.v v0,v4','vmv.v.i v1,0','vmerge.vim v1,v1,-1,v0']
    if not (model.scalar or model.config):
        save.append('vs1r.v v1,(sp)')
    return load, save


def boundaries(size, model, w):
    n = size//8
    last = size*8//w//(2 if model.fractional else 1)
    for vl, mask, count in [(last,0x55,1),(0,0,0),(1,1,0),(last-1,0xaa,2),
                            (last,-1,0),(last,0,last),(last,0x55,last-1)]:
        a = [0x807fff01807fff01,0xdeadbeeffeedface]*(n//2)
        b = [0xffffffffffffffff,0x800000007fffffff]*(n//2)
        c = [count,0x0003000200010000]*(n//2)
        yield (mask & fp.MASK,*a,*b,*c,vl)


def signed(x, w):
    return x - (1 << w) if x >> (w-1) else x


def rounded(x, n):
    return x if not n else (x + (1 << (n-1))) >> n


def estimate(op, w, bits):
    # Reconstruct the RVV estimate tables by rounding the function at each
    # bin midpoint. Normalize subnormals first and round only the significand.
    import struct
    x = fp.number(w,bits)
    sign = bits & (1 << (w-1))
    inf = 0x7f800000 if w==32 else 0x7ff0000000000000
    if math.isnan(x) or (op=='rsqrt' and x<0):
        return fp.canonical(w,fp.MASK) & ((1<<w)-1)
    if not x:
        return sign | inf
    if math.isinf(x):
        return sign
    fraction, exponent = math.frexp(abs(x))
    if op == 'recip':
        index = int(fraction*256)
        digits = round(128*256/(index+0.5))
        scale = -exponent
    else:
        index = int(fraction*128)
        midpoint = (index+0.5)/128
        digits = round(128/math.sqrt(midpoint/(2 if exponent%2 else 1)))
        scale = -(exponent // 2 + exponent % 2)
    try:
        value = math.ldexp(digits/128,scale)
        return sign | int.from_bytes(struct.pack('<f' if w==32 else '<d',value),'little')
    except OverflowError:
        return sign | inf


def floating(op, w, a, b, c):
    if op in ('recip','rsqrt'):
        return estimate(op,w,b)
    sign = 1 << (w-1)
    if op in ('eq','ne','lt','gt','le','ge'):
        return fp.packed(op,w,b,c)
    if op.startswith('sgnj'):
        s = {'sgnj':c,'sgnjn':~c,'sgnjx':b^c}[op]
        return (b & ~sign) | (s & sign)
    if op == 'class':
        return fp.evaluate('class',w,b)
    if op.startswith('from_'):
        return fp.evaluate('from_int',w,0,w,int(op=='from_x'),b)
    if op.startswith('to_'):
        return fp.evaluate('to_rv',w,int('rtz' in op),w,int(op.endswith('_x')),b)
    if op in ('madd','nmadd','msub','nmsub','macc','nmacc','msac','nmsac'):
        x,y,z = (a,c,b) if op.endswith(('add','sub')) else (b,c,a)
        if op.startswith('n'):
            x ^= sign
        if op in ('nmadd','msub','nmacc','msac'):
            z ^= sign
        return fp.evaluate('fma',w,0,x,y,z)
    return fp.packed(dict(min='nummin',max='nummax',rsub='subr',rdiv='divr').get(op,op),w,b,c)


def mixed_float(op, a, b, c, wide_input):
    src, dst = (32,64) if op.startswith('w') else (64,32)
    kind = op[1:]
    if kind == 'convert':
        return fp.evaluate('convert',dst,0,src,b)
    if kind == 'odd':
        # Round toward zero and set the sticky bit exactly when inexact.
        value = fp.evaluate('convert',32,1,64,b)
        if math.isnan(fp.number(64,b)):
            return value
        return value | int(fp.evaluate('convert',64,0,32,value) != b)
    if kind.startswith('from_'):
        return fp.evaluate('from_int',dst,0,src,int(kind.endswith('_x')),b)
    if kind.startswith('to_'):
        return fp.evaluate('to_rv',src,int('rtz' in kind),dst,int(kind.endswith('_x')),b)
    x = b if wide_input else fp.evaluate('convert',64,0,32,b)
    y = fp.evaluate('convert',64,0,32,c)
    return floating(kind,64,a,x,y)


def integer(op, w, a, b, c, carry):
    x,y = signed(b,w),signed(c,w)
    if op in ('ssra','ssrl'):
        return rounded(x if op=='ssra' else b,c%w)
    if op == 'smul':
        return min((1<<(w-1))-1,rounded(x*y,w-1))
    if op in ('aadd','aaddu','asub','asubu'):
        left,right = (b,c) if op.endswith('u') else (x,y)
        return rounded(left-right if 'sub' in op else left+right,1)
    if op in ('adc','madc','sbc','msbc'):
        value = b-c-carry if op.endswith('sbc') else b+c+carry
        return (value >> w) & 1 if op.startswith('m') else value
    return dict(eq=b==c,ne=b!=c,lt=x<y,ltu=b<c,le=x<=y,leu=b<=c,gt=x>y,gtu=b>c,
                macc=a+b*c,nmsac=a-b*c,madd=a*c+b,nmsub=b-a*c)[op]


def narrow_lane(op, w, b, c):
    if op in ('nsra','nsrl','nclip','nclipu'):
        shift = c % (2*w)
        value = signed(b,2*w) if op in ('nsra','nclip') else b
        if op.startswith('ns'):
            return value >> shift
        lo = -(1 << (w-1)) if op=='nclip' else 0
        return min(lo+(1<<w)-1,max(lo,rounded(value,shift)))
    raise ValueError(op)


def matches(model, w, before, after):
    words = (len(before)-2)//3
    bits = 64*words
    n = bits//w//(2 if model.fractional else 1)
    vl = min(before['vl'], n)
    def word(prefix, values=before):
        return sum(values[f'{prefix}{i}'] << (64*i) for i in range(words))
    a,b,c = (word(k) for k in 'abc')
    if isinstance(model, Transfer):
        observed = b''.join(after[f'd{i}'].to_bytes(8,'little') for i in range(len(after)))
        return model.matches(bits//8,vl,before['mask'],a,b,c,observed)
    op, form = model.operation, model.form
    if model.config:
        length = 3 if op == 'setivli' else vl
        return after == dict(d0=length,d1=length,d2=0xd0)
    if model.scalar:
        active = b & ((1<<vl)-1)
        if op == 'extract':
            first = b & ((1<<w)-1)
            value = first | (fp.MASK << w) if model.floating else signed(first,w)
        elif op == 'count':
            value = active.bit_count()
        else:
            value = (active & -active).bit_length()-1
        return after == dict(d0=value & fp.MASK)
    if op == 'whole':
        return b == word('d',after)
    out_w = 2*w if op.startswith('w') else w
    out_mask = (1 << out_w)-1
    result = a

    def lane(v,i,width=w):
        return (v >> (i*width)) & ((1 << width)-1)

    def put(i,value):
        nonlocal result
        result = (result & ~(out_mask << (i*out_w))) | ((value & out_mask) << (i*out_w))

    if op.endswith('usum') and vl:
        total = 1 + sum(lane(b,i) & 15 for i in range(vl))
        put(0,fp.evaluate('from_int',out_w,0,32,0,total))
    elif op.startswith(('reduce','wreduce')) and model.floating and vl:
        total = lane(c,0,out_w)
        for i in range(vl):
            v = lane(b,i)
            if op.startswith('w'):
                v = fp.evaluate('convert',64,0,32,v)
            kind = 'add' if op.endswith('sum') else 'num'+op[-3:]
            total = fp.packed(kind,out_w,total,v)
        put(0,total)
    elif op.startswith('wreduce') and vl:
        values = [lane(b,i) for i in range(vl)]
        put(0,lane(c,0,out_w)+sum(values if op.endswith('u') else [signed(v,w) for v in values]))
    elif op.startswith('reduce') and vl:
        total = lane(c,0)
        for i in range(vl):
            v = lane(b,i)
            x,y = signed(total,w),signed(v,w)
            total = dict(sum=total+v, min=min(x,y), max=max(x,y), minu=min(total,v), maxu=max(total,v),
                         xor=total^v, **{'and':total&v, 'or':total|v})[op[6:]] & out_mask
        put(0,total)
    elif op == 'compress':
        j = 0
        for i in range(vl):
            if lane(c,i,1):
                put(j,lane(b,i))
                j += 1
    else:
        for i in range(vl):
            old = lane(a,i,out_w)
            x = lane(b,i,2*w if form.startswith('w') else w)
            y = lane(c,i)
            selector = form.removesuffix('m')[-1:]
            if selector in ('x','f'):
                y = lane(c,0)
            if selector == 'i':
                y = 3
            carry = lane(before['mask'],i,1) if form.endswith('m') else 0
            if op == 'index':
                value = i
            elif op == 'iota':
                value = (b & ((1<<i)-1)).bit_count()
            elif op in ('sbf','sof','sif'):
                first = (b & -b).bit_length()-1 if b else bits
                value = dict(sbf=i<first,sof=i==first,sif=i<=first)[op]
            elif op.startswith('mask'):
                l,r = lane(b,i,1),lane(c,i,1)
                value = dict(andn=l & ~r, orn=l | ~r, nand=~(l&r), nor=~(l|r),
                             xor=l^r, xnor=~(l^r), **{'and':l&r,'or':l|r})[op[4:]] & 1
            elif op == 'merge':
                value = y if carry else x
            elif op == 'broadcast':
                value = x if form=='v' else y
            elif op == 'first':
                value = old if i else y
            elif op in ('sext','zext'):
                narrow = w//int(form[-1])
                v = lane(b,i,narrow)
                value = signed(v,narrow) if op=='sext' else v
            elif op in ('gather','gather16','slideup','slidedown'):
                # Scalar indices and offsets use XLEN, even when SEW is smaller.
                idx = before['c0'] if form=='vx' else lane(c,i,16) if op=='gather16' else y
                if op == 'slideup':
                    value = old if i < idx else lane(b,i-idx)
                else:
                    if op == 'slidedown':
                        idx += i
                    value = lane(b,idx) if idx < n else 0
            elif op == 'slide1up':
                value = lane(b,i-1) if i else y
            elif op == 'slide1down':
                value = lane(b,i+1) if i+1 < vl else y
            elif model.floating and model.fractional:
                value = mixed_float(op,old,x,y,form.startswith('w'))
            elif op.startswith('w'):
                lhs = x if op in ('waddu','wsubu','wmulu','wmaccu','wmaccsu') else signed(x,2*w if form.startswith('w') else w)
                rhs = y if op in ('waddu','wsubu','wmulu','wmulsu','wmaccu','wmaccus') else signed(y,w)
                if op.startswith('wadd'):
                    value = lhs+rhs
                elif op.startswith('wsub'):
                    value = lhs-rhs
                else:
                    value = lhs*rhs + (old if op.startswith('wmacc') else 0)
            elif form.startswith('w'):
                value = narrow_lane(op,w,x,y)
            elif model.floating:
                value = floating(op,w,old,x,y)
            else:
                value = integer(op,w,old,x,y,carry)
            put(i,-int(value) if model.mask_result else value)
    return result == word('d',after)
