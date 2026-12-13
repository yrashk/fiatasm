"""Select instructions with independent, executable packed-lane contracts."""
import re


def contract(key, target, size, stmt, op, width):
    names = [f'{side}{i}' for side in 'ab' for i in range(size//64)]
    if target == 'merge':
        names.append('pred')
    if target.startswith('rv'):
        names.append('vl')
    return [f'@property run_{key}_{size} {target}', '@given '+', '.join(names),
            f'@when {stmt}', f'@ensure lanes("{op}", {width})']


def arm(op, types):
    supported = """
        add sub subr mul and orr eor bic orn cmeq cmge cmgt cmhi cmhs cmtst
        smin smax umin umax sabd uabd sqadd sqsub uqadd uqsub smulh umulh
        shadd uhadd shsub uhsub srhadd urhadd shsubr uhsubr lsl lsr asr sqdmulh sqrdmulh
        zip1 zip2 uzp1 uzp2 trn1 trn2 addp sminp smaxp uminp umaxp sdiv udiv
    """.split()
    t = types[0]
    if t not in ('v16b','v8h','v4s','v2d','zb','zh','zs','zd'):
        return []
    width = dict(b=8,h=16,s=32,d=64)[t[-1]]
    a, b = (f'{t[0]}{i}.{t[1:]}' for i in (1,2))
    if types == [t,t,'sh'] and op in ('shl','sshr','ushr','srshr','urshr','sli','sri','ssra','usra','srsra','ursra'):
        return contract(op+'_'+t, 'neon',128,f'{op} {a}, {b}, 3','imm_'+op,width)
    if types in ([t,t], [t,'pm',t]):
        unary = 'abs neg cls clz cnot cnt not rbit revb sqabs sqneg sxtb uxtb rev16 rev32 rev64 rev'.split()
        if op not in unary:
            return []
        target = 'merge' if len(types)==3 else ('sve' if t[0]=='z' else 'neon')
        stmt = f'{op} {a}, ' + ('p0.m, ' if target=='merge' else '') + b
        return [line for size in ([128] if target == 'neon' else [128,256])
                for line in contract(op+'_'+t,target,size,stmt,'unary_'+op,width)]
    pred = types == [t, 'pm', t, t]
    if op not in supported or not (pred or types == [t]*3):
        return []
    if t not in ('v16b','v8h','v4s','v2d','zb','zh','zs','zd'):
        return []
    if pred and op.endswith('p'):
        return []
    width = dict(b=8,h=16,s=32,d=64)[t[-1]]
    target = 'merge' if pred else ('sve' if t[0]=='z' else 'neon')
    stmt = f'{op} {a}, ' + ('p0.m, ' if pred else '') + f'{a}, {b}'
    key = f'{op}_{t}_{target}'
    return [line for size in ([128] if target == 'neon' else [128,256])
            for line in contract(key,target,size,stmt,op,width)]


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


def attach(text, arch):
    out = []
    for line in text.splitlines(keepends=True):
        m = re.match(r'^rule ([\w.]+) (.+)', line)
        if m:
            op = m[1]
            types = [arg.split(':')[-1] for arg in m[2].split(' =>')[0].split(', ')]
            if arch == 'a64':
                props = arm(op, types)
            elif arch == 'rv64':
                props = riscv(op)
            else:
                props = intel(op, types)
            out.extend(s+'\n' for s in props)
        out.append(line)
    return ''.join(out)
