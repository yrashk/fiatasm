"""Select instructions with independent, executable packed-lane contracts."""
import re
import property_rvv
import property_arm


def contract(key, target, size, stmt, op, width):
    names = [f'{side}{i}' for side in 'ab' for i in range(size//64)]
    if target in ('merge','svepred'):
        names.append('pred')
    if target.startswith('rv'):
        names.append('vl')
    proof = [f'@prove words {op}'] if target == 'neon' and op.startswith(('full_', 'short_')) else []
    if (target in ('avx','merge','sve','rvv','rvx','rvi') and op in
            'add sub subr and orr eor andn bic orn smin smax umin umax cmgt cmge cmhi cmhs cmeq'.split()):
        proof = [f'@prove words {op}']
    return [f'@property run_{key}_{size} {target}', *proof, '@given '+', '.join(names),
            f'@when {stmt}', f'@ensure lanes("{op}", {width})']


def resize(op, types):
    if not all(re.fullmatch(r'v[0-9]+[bhsd]', t) for t in types):
        return []
    base = op.removesuffix('2')
    narrow = base in ('xtn','sqxtn','uqxtn','sqxtun')
    high = base in ('addhn','subhn','raddhn','rsubhn')
    long = base in 'saddl uaddl ssubl usubl saddw uaddw ssubw usubw smull umull sabdl uabdl smlal umlal smlsl umlsl sabal uabal'.split()
    pair = base in ('saddlp','uaddlp','sadalp','uadalp')
    permute = op in ('zip1','zip2','uzp1','uzp2','trn1','trn2') and types[0] in ('v8b','v4h','v2s')
    if not (narrow or high or long or pair or permute):
        return []
    dest = types[0]
    width = dict(b=8,h=16,s=32,d=64)[dest[-1]]
    model = ('short_' if int(dest[1:-1])*width == 64 else 'full_') + op
    lines = []
    for d in ([1,2] if len(types)==2 else [1,2,3]):
        regs = [d,2] if len(types)==2 else [d,1,2]
        args = ', '.join(f'v{i}.{t[1:]}' for i,t in zip(regs,types))
        lines.extend(contract(f'{op}_{dest}_d{d}', 'neon', 128, f'{op} {args}', model, width))
    return lines


SHORT_NEON = ('v8b', 'v4h', 'v2s')
NEON = SHORT_NEON + ('v16b', 'v8h', 'v4s', 'v2d')


def arm_model(t, op):
    return 'low64_' + op if t in SHORT_NEON else op


def arm(op, types):
    supported = """
        add sub subr mul and orr eor bic orn cmeq cmge cmgt cmhi cmhs cmtst
        smin smax umin umax sabd uabd sqadd sqsub uqadd uqsub smulh umulh
        shadd uhadd shsub uhsub srhadd urhadd shsubr uhsubr lsl lsr asr sqdmulh sqrdmulh
        zip1 zip2 uzp1 uzp2 trn1 trn2 addp sminp smaxp uminp umaxp sdiv udiv
    """.split()
    t = types[0]
    if t not in NEON + ('zb','zh','zs','zd'):
        return []
    width = dict(b=8,h=16,s=32,d=64)[t[-1]]
    a, b = (f'{t[0]}{i}.{t[1:]}' for i in (1,2))
    if t in NEON:
        if types == [t,t,'z'] and op in ('cmeq','cmgt','cmge','cmlt','cmle'):
            return contract(op+'_'+t+'_zero','neon',128,f'{op} {a}, {b}, 0',arm_model(t,'zero_'+op),width)
        if types == [t]*3 and re.fullmatch('[su]q?r?shl', op):
            return contract(op+'_'+t+'_reg','neon',128,f'{op} {a}, {a}, {b}',arm_model(t,'var_'+op),width)
        if types == [t,t,'sh'] and op in ('sqshl','uqshl','sqshlu'):
            return contract(op+'_'+t+'_imm','neon',128,f'{op} {a}, {b}, 3',arm_model(t,'imm_'+op),width)
    if types == [t,t,'sh'] and op in ('shl','sshr','ushr','srshr','urshr','sli','sri','ssra','usra','srsra','ursra'):
        return contract(op+'_'+t, 'neon',128,f'{op} {a}, {b}, 3',arm_model(t,'imm_'+op),width)
    if types in ([t,t], [t,'pm',t]):
        unary = 'abs neg cls clz cnot cnt not rbit revb sqabs sqneg sxtb uxtb rev16 rev32 rev64 rev'.split()
        if op not in unary:
            return []
        target = 'merge' if len(types)==3 else ('sve' if t[0]=='z' else 'neon')
        stmt = f'{op} {a}, ' + ('p0.m, ' if target=='merge' else '') + b
        return [line for size in ([128] if target == 'neon' else [128,256])
                for line in contract(op+'_'+t,target,size,stmt,arm_model(t,'unary_'+op),width)]
    pred = types == [t, 'pm', t, t]
    if op not in supported or not (pred or types == [t]*3):
        return []
    # Other short binary operations already have inline properties or resize models.
    if t in SHORT_NEON and op not in ('and','orr','eor','bic','orn','sqadd','sqsub','uqadd','uqsub','sqdmulh','sqrdmulh'):
        return []
    if pred and op.endswith('p'):
        return []
    width = dict(b=8,h=16,s=32,d=64)[t[-1]]
    target = 'merge' if pred else ('sve' if t[0]=='z' else 'neon')
    stmt = f'{op} {a}, ' + ('p0.m, ' if pred else '') + f'{a}, {b}'
    key = f'{op}_{t}_{target}'
    return [line for size in ([128] if target == 'neon' else [128,256])
            for line in contract(key,target,size,stmt,arm_model(t,op),width)]


def intel(op, types):
    reg = types[0]
    vex = op.startswith('v')
    if reg not in ('xmm','ymm'):
        return []
    base = op.removeprefix('v')
    target = 'avx' if vex else 'sse'
    size = 128 if reg=='xmm' else 256
    if types == [reg,reg] and base in ('pabsb','pabsw','pabsd'):
        return contract(op,target,size,f'{op} {reg}1, {reg}2','unary_abs',dict(b=8,w=16,d=32)[base[-1]])
    if types == [reg]*(2 if vex else 1)+['imm'] and base[:-1] in ('psll','psrl','psra'):
        model = dict(psll='shl', psrl='ushr', psra='sshr')[base[:-1]]
        stmt = f'{op} {reg}1, ' + (f'{reg}1, ' if vex else '') + '3'
        return contract(op+'_imm',target,size,stmt,'imm_'+model,dict(w=16,d=32,q=64)[base[-1]])
    if types != [reg]*(3 if vex else 2):
        return []
    logic = dict(pand='and', pandn='andn', pxor='eor', por='orr')
    for suffix in ('ps', 'pd'):
        logic.update({'and'+suffix:'and', 'andn'+suffix:'andn', 'xor'+suffix:'eor', 'or'+suffix:'orr'})
    operations = dict(padd='add', psub='sub', padds='sqadd', paddus='uqadd',
                      psubs='sqsub', psubus='uqsub', pavg='urhadd', pcmpeq='cmeq',
                      pcmpgt='cmgt', pmaxs='smax', pmaxu='umax', pmins='smin',
                      pminu='umin', pmull='mul', pmulh='smulh', pmulhu='umulh',
                      psllv='lsl', psrlv='lsr', psrav='asr')
    if base in logic:
        model, w = logic[base], 64
    elif base[:-1] in operations and base[-1] in 'bwdq':
        model, w = operations[base[:-1]], dict(b=8,w=16,d=32,q=64)[base[-1]]
    else:
        return []
    stmt = f'{op} {reg}1, ' + (f'{reg}1, ' if vex else '') + f'{reg}2'
    return contract(op,target,size,stmt,model,w)


def riscv(op):
    if op in property_rvv.RULES:
        model = property_rvv.RULES[op]
        stmt = property_rvv.statement(op, model)
        lines = []
        for size, width in zip((16, 32), model.widths):
            lines.extend([f"@property run_{op.replace('.', '_')}_{size*8} rvpack",
                          '@given ' + ', '.join(property_rvv.inputs(size)),
                          f'@when {stmt}', f'@ensure lanes("{model.key}", {width})'])
        return lines
    name, _, suffix = op.partition('.')
    models = dict(vadd='add', vsub='sub', vrsub='subr', vmin='smin', vmax='smax',
                  vminu='umin', vmaxu='umax', vand='and', vor='orr', vxor='eor',
                  vsadd='sqadd', vsaddu='uqadd', vssub='sqsub', vssubu='uqsub',
                  vsll='shl', vsrl='shr', vsra='sar', vdiv='sdiv', vdivu='udiv',
                  vrem='srem', vremu='urem', vmul='mul', vmulh='smulh',
                  vmulhu='umulh', vmulhsu='sumulh')
    if name not in models or suffix not in ('vv','vx','vi'):
        return []
    arg = dict(vv='v2', vx='x13', vi='7')[suffix]
    stmt = f'{op} v1, v1, {arg}'
    return [line for size,width in ((128,8),(256,32))
            for line in contract(name+'_'+suffix,'r'+suffix,size,stmt,models[name],width)]


def packed_body(target, op, width):
    """Build both words before either write, including destructive aliases."""
    high = 'fregh' if target == 'neon' else 'xmmh'
    left, right = ('o1','o2') if target == 'neon' else ('o0','o1')
    words = lambda r: (r, f'{high}[idx({r})]')
    a, b = words(left), words(right)
    dest = words('o0')
    result = ['lo', 'hi']
    body = []
    logic = {'and': 'a & b', 'andn': '~a & b', 'orr': 'a | b',
             'orn': 'a | ~b', 'eor': 'a ^ b', 'bic': 'a & ~b'}
    # NEON saturation also updates FPSR.QC. Keep it out of this pure model.
    if op in ('sqadd','sqsub','uqadd','uqsub') and (target != 'sse' or width not in (8,16)):
        return []
    if op.startswith('low64_'):
        op = op.removeprefix('low64_')
        if op not in logic:
            return []
        result = ['lo', '0']
        a, b = a[:1], b[:1]
    if op in logic:
        for name,x,y in zip(result,a,b):
            body += [f'a = {x}', f'b = {y}', f'{name} = {logic[op]}']
    elif op in ('add','sub'):
        # Do the arithmetic in parallel with one guard bit per element.
        top = sum(1 << i for i in range(width-1,64,width))
        low = (1 << 64)-1-top
        for name,x,y in zip(result,a,b):
            if op == 'add':
                body += [f't = ({x} & {low:#x}) + ({y} & {low:#x})',
                         f'{name} = t ^ (({x} ^ {y}) & {top:#x})']
            else:
                body += [f't = ({x} | {top:#x}) - ({y} & {low:#x})',
                         f'{name} = t ^ (({x} ^ {y} ^ {top:#x}) & {top:#x})']
    else:
        body = lane_body(op,width,a,b)
        if not body:
            return []
    body += [f'{d} = {v}' for d,v in zip(dest,result)]
    return ['means', *('    '+s for s in body), 'end']


def lane_body(op, w, xs, ys):
    n = 128//w
    mask = (1 << w)-1
    pair = op in ('addp','sminp','smaxp','uminp','umaxp')
    name = op[:-1] if pair else op
    signed = name in ('smin','smax','cmgt','cmge','sabd','shsub','shadd','srhadd','smulh','sqadd','sqsub')
    shuffle = op.startswith(('zip','uzp','trn'))
    def read(source, lane):
        word, shift = divmod(lane*w,64)
        bits = f'lshr({source[word]}, {shift})'
        return f'sext({w}, {bits})' if signed else f'{bits} & {mask:#x}'
    body = ['lo = 0','hi = 0']
    for i in range(n):
        if shuffle:
            part = int(op[-1])-1
            if op.startswith('zip'):
                src, j = i%2, (i+part*n)//2
            elif op.startswith('uzp'):
                src, j = divmod(2*i+part,n)
            else:
                src, j = i%2, (i & ~1)+part
            val = read((xs,ys)[src],j)
        else:
            if pair:
                src,j = divmod(2*i,n)
                a,b = (read((xs,ys)[src],j+k) for k in (0,1))
            else:
                a,b = read(xs,i),read(ys,i)
            body += [f'a = {a}', f'b = {b}']
            if name in ('smin','smax','umin','umax'):
                cmp = '<' if name.endswith('min') else '>'
                body.append(f'choose = 0 - (a {cmp} b)')
                val = 'b ^ ((a ^ b) & choose)'
            elif name in ('sqadd','sqsub','uqadd','uqsub'):
                low = -(1 << (w-1)) if signed else 0
                high = low + mask
                sign = '+' if name.endswith('add') else '-'
                body += [f't = a {sign} b', f'below = 0 - (t < {low})',
                         f'above = 0 - (t > {high})']
                val = f'(t & ~(below | above)) | (below & {low}) | (above & {high})'
            elif name in ('sabd','uabd'):
                val = '((a - b) ^ ((a - b) >> 63)) - ((a - b) >> 63)'
            elif name in ('shadd','uhadd','shsub','uhsub','srhadd','urhadd'):
                sign = '-' if name.endswith('sub') else '+'
                val = f'(a {sign} b + {int(name[1]=="r")}) >> 1'
            elif name in ('cmhs','cmhi'):
                bias = 1 << (w-1)
                cmp = '>=' if name == 'cmhs' else '>'
                if w == 64:
                    val = f'0 - ((a ^ {bias:#x}) {cmp} (b ^ {bias:#x}))'
                else:
                    val = f'0 - (a {cmp} b)'
            else:
                val = {'add':'a+b', 'mul':'a*b', 'cmeq':'0 - (a == b)',
                       'cmgt':'0 - (a > b)', 'cmge':'0 - (a >= b)',
                       'cmtst':'0 - ((a & b) != 0)', 'smulh':f'(a*b) >> {w}',
                       'umulh':f'lshr(a*b, {w})'}.get(name)
                if val is None:
                    return []
        word, shift = divmod(i*w,64)
        d = ('lo','hi')[word]
        body.append(f'{d} = {d} | ((({val}) & {mask:#x}) << {shift})')
    return body


def floating(arch, op, types):
    t = types[0]
    if arch == 'rv64':
        if op not in ('vfadd.vv','vfsub.vv','vfmul.vv','vfdiv.vv','vfmin.vv','vfmax.vv'):
            return []
        model = op[2:-3]
        if model in ('min','max'):
            model = 'num'+model
        return [s for bits,w in ((128,32),(256,64)) for s in
                contract(op.replace('.','_'),'rvv',bits,op+' v1, v1, v2','fp_'+model,w)]
    if arch == 'x64':
        m = re.fullmatch(r'(v?)(add|sub|div|mul|min|max|sqrt)p([sd])',op)
        if not m or t not in ('xmm','ymm'):
            return []
        vex,model,fmt = m.groups()
        three = vex and model!='sqrt'
        if types != [t]*(3 if three else 2):
            return []
        if model in ('min','max'):
            model = 'x86'+model
        if model == 'sqrt':
            model = 'src_sqrt'
        stmt = f'{op} {t}1, ' + (f'{t}1, ' if three else '') + f'{t}2'
        return contract(op,'avx' if vex else 'sse',128 if t=='xmm' else 256,
                        stmt,'fp_'+model,32 if fmt=='s' else 64)
    if t not in ('v2s','v4s','v2d','zs','zd','v4h','v8h','zh'):
        return []
    pred = types[1:2] == ['pm']
    regs = types[2:] if pred else types[1:]
    if regs not in ([t],[t,t]):
        return []
    if len(regs)==2:
        models = {f'f{k}':k for k in ('add','sub','mul','div','min','max','divr','subr')}
        models.update(fminnm='armmin', fmaxnm='armmax')
    else:
        models = dict(fabs='abs', fneg='neg', fsqrt='sqrt', scvtf='from_s', ucvtf='from_u')
        for mode, suffix in enumerate('nzmpa'):
            models['frint'+suffix] = f'round{mode}'
            for sign in 'su':
                models['fcvt'+suffix+sign] = f'to_{sign}{mode}'
    if op not in models:
        return []
    target = 'merge' if pred else 'neon' if t.startswith('v') else 'sve'
    a,b = (f'{t[0]}{i}.{t[1:]}' for i in (1,2))
    stmt = f'{op} {a}, ' + ('p0.m, ' if pred else '') + (a+', ' if len(regs)==2 else '') + b
    model = ('src_' if len(regs)==1 else '') + models[op]
    return [line for size in ([128] if target=='neon' else [128,256])
            for line in contract(f'{op}_{t}_{target}',target,size,stmt,arm_model(t,'fp_'+model),property_arm.WIDTH[t[-1]])]


def wasm_float(op):
    ty,_,name = op.partition('.')
    if ty not in ('f32','f64','f32x4','f64x2'):
        return []
    names = {k:k for k in ('add','sub','mul','div','min','max','neg','abs','sqrt','copysign',
                             'eq','ne','lt','le','gt','ge')}
    names.update(nearest='round0',trunc='round1',floor='round2',ceil='round3')
    if name not in names:
        return []
    simd = 'x' in ty
    args = 'a0, a1, b0, b1' if simd else 'a0, b0'
    model = ('simd_' if simd else '')+'fp_'+names[name]
    return [f'@property run_{ty}_{name} wasm-vm','@given '+args,'@when '+op,
            f'@ensure result("{model}", {ty[1:3]})']


def attach(text, arch):
    raw_lines = text.splitlines(keepends=True)
    out = []
    for idx, line in enumerate(raw_lines):
        m = re.match(r'^rule ([\w.]+) (.+)', line)
        meaning = []
        has_means = idx + 1 < len(raw_lines) and raw_lines[idx + 1].startswith('means')
        if m and not (arch == 'x64' and has_means):
            op = m[1]
            types = [arg.split(':')[-1] for arg in m[2].split(' =>')[0].split(', ')]
            if arch == 'a64':
                extra = resize(op, types)
                if extra:
                    out.extend(s+'\n' for s in extra)
                props = arm(op, types) or property_arm.comparisons(op, types, contract)
            elif arch == 'rv64':
                props = riscv(op)
            else:
                props = intel(op, types)
            if not props:
                props = floating(arch, op, types)
            if props and props[0].split()[-1] in ('neon','sse') and ' => ' in line:
                target = props[0].split()[-1]
                model, width = re.findall(r'"(\w+)", (\d+)',props[-1])[0]
                if not has_means and not model.removeprefix('low64_').startswith('fp_'):
                    meaning = packed_body(target, model, int(width))
                if meaning:
                    props.insert(1, '@prove lanes')
                    if target == 'neon':
                        original = props[:]
                        for d in (2,3):
                            alias = original[:]
                            alias[0] = alias[0].replace('_128 ', f'_d{d}_128 ')
                            alias[3] = alias[3].replace(' v1.', f' v{d}.', 1)
                            props.extend(alias)
            out.extend(s+'\n' for s in props)
        out.append(line)
        out.extend(s+'\n' for s in meaning)
    return ''.join(out)


def wasm(op):
    if op.startswith(('f32','f64')):
        return wasm_float(op)
    m = re.fullmatch(r'(i32|i64|v128|i8x16|i16x8|i32x4|i64x2)\.(\w+)',op)
    if not m:
        return []
    ty,name = m.groups()
    allowed = """
        add sub mul and or xor andnot not neg abs avgr_u shl shr_s shr_u rotl rotr
        popcnt clz ctz eqz eq ne gt_s gt_u lt_s lt_u ge_s ge_u le_s le_u
        min_s min_u max_s max_u add_sat_s add_sat_u sub_sat_s sub_sat_u
        div_s div_u rem_s rem_u extend8_s extend16_s extend32_s extend_i32_s
        extend_i32_u wrap_i64 all_true any_true bitmask
    """.split()
    changes_width = re.fullmatch(r'(?:extend_low|extend_high|extmul_low|extmul_high|extadd_pairwise|narrow)_i[0-9]+x[0-9]+_[su]', name)
    if name not in allowed and not changes_width and name not in ('swizzle','dot_i16x8_s','q15mulr_sat_s'):
        return []
    width = int(ty[1:].split('x')[0]) if ty!='v128' else 64
    simd = ty not in ('i32','i64')
    args = 'a0, a1, b0, b1' if simd else 'a0, b0'
    model = 'simd_'+name if simd else name
    return [f'@property run_{ty}_{name} wasm-vm', '@given '+args, '@when '+op,
            f'@ensure result("{model}", {width})']


def vm_properties(text, target):
    import isa_core_meta
    core_meta = getattr(isa_core_meta, f'{target.upper()}_CORE_META', {})
    out = []
    for line in text.splitlines(keepends=True):
        if line.startswith('rule '):
            sig = line[5:].split('=>')[0].strip()
            parts = sig.split(None, 1)
            key = (parts[0], re.sub(r'\s+', ' ', parts[1].strip()) if len(parts) > 1 else '')
            if key not in core_meta:
                if target == 'spirv':
                    props = spirv(line.split()[1])
                else:
                    props = wasm(line.split()[1]) if target == 'wasm' else ebpf(line)
                out.extend(p+'\n' for p in props)
        out.append(line)
    return ''.join(out)


def ebpf(line):
    """Vary r0, r1 and the word at r10-8. Branch targets are two slots ahead."""
    head = line.partition('=>')[0].split()
    name = head[1]
    if name in ('bpf.insn', 'bpf.jcc', 'call'):
        return []
    w = 32 if name.endswith('32') and not name.startswith(('be','le','bswap')) else 64
    op = name[:-2] if w==32 else name
    key, model = name.replace('.','_'), op
    if name.startswith('ldx'):
        args = 'r0, [r10 + -8]'
    elif name.startswith(('stx','atomic.')):
        args = '[r10 + -8], r1'
    elif name.startswith('st'):
        args = '[r10 + -8], -7'
    elif name == 'lddw':
        args = 'r0, 0x76543210fedcba98'
    elif op == 'ja':
        args = '$ + 16'
    elif op == 'exit':
        args = ''
    elif op == 'movsx':
        args = 'r0, r1, 8'
    elif len(head) == 3:
        args = 'r0'
    else:
        imm = head[3].rstrip(',') == 'v'
        key += '_imm' if imm else '_reg'
        model += '_imm' if imm else '_reg'
        value = '7' if op in ('lsh','rsh','arsh') else '-7'
        args = 'r0, ' + (value if imm else 'r1')
        if op.startswith('j'):
            args += ', $ + 16'
    return [f'@property run_{key} ebpf-vm', '@given a0, b0, mem',
            f'@when {name} {args}'.rstrip(), f'@ensure result("{model}", {w})']


def spirv(name):
    ops = dict(IAdd='add',ISub='sub',IMul='mul',UDiv='div_u',UMod='rem_u',SDiv='div_s',
               ShiftLeftLogical='shl',ShiftRightLogical='shr_u',ShiftRightArithmetic='shr_s',
               BitwiseAnd='and',BitwiseOr='or',BitwiseXor='xor',Not='not',SNegate='neg',
               BitCount='popcnt',BitReverse='reverse',Select='select')
    compares = dict(IEqual='eq',INotEqual='ne',LogicalEqual='bool_eq',LogicalNotEqual='bool_ne',
                    LogicalAnd='bool_and',LogicalOr='bool_or',LogicalNot='bool_not')
    for prefix,sign in [('U','u'),('S','s')]:
        for cmp,key in [('GreaterThan','gt'),('LessThan','lt')]:
            compares[prefix+cmp] = key+'_'+sign
            compares[prefix+cmp+'Equal'] = key[0]+'e_'+sign
    op = name.removeprefix('Op')
    # The fixture converts bounded integers exactly to f32 in IDs 25 and 26.
    fp = dict(FAdd='add', FSub='sub', FMul='mul', FNegate='neg',
              FOrdEqual='eq', FOrdNotEqual='ne', FOrdLessThan='lt', FOrdGreaterThan='gt',
              FOrdLessThanEqual='le', FOrdGreaterThanEqual='ge')
    if op in fp:
        ty = 2 if op.startswith('FOrd') else 3
        args = '25' if op=='FNegate' else '25, 26'
        return [f'@property run_{name} vulkan', '@given a0, b0',
                '@assume a0 < 4096', '@assume b0 < 4096',
                f'@when {name} {ty}, 22, {args}', f'@ensure result("float_{fp[op]}", 32)']
    bits = {'BitFieldInsert':('insert','20, 21, 27, 28'),
            'BitFieldUExtract':('uextract','20, 27, 28'),
            'BitFieldSExtract':('sextract','20, 27, 28'),
            'VectorExtractDynamic':('pick','29, 30')}
    if op in bits:
        model,args = bits[op]
        return [f'@property run_{name} vulkan', '@given a0, b0',
                f'@when {name} 1, 22, {args}', f'@ensure result("{model}", 32)']
    if op not in ops and op not in compares:
        return []
    args = '23, 24' if op.startswith('Logical') else '20, 21'
    if op in ('Not','SNegate','BitCount','BitReverse','LogicalNot'):
        args = args.split(',')[0]
    if op == 'Select':
        args = '23, 20, 21'
    guards = []
    if op in ('UDiv','UMod','SDiv'):
        guards.append('@assume b0 != 0')
    if op == 'SDiv':
        guards.append('@assume ((a0 ^ 2147483648) | (b0 ^ 4294967295)) != 0')
    if op.startswith('Shift'):
        guards.append('@assume b0 < 32')
    model = ops.get(op) or compares[op]
    return [f'@property run_{name} vulkan', '@given a0, b0', *guards,
            f'@when {name} {2 if op in compares else 1}, 22, {args}',
            f'@ensure result("{model}", 32)']
