"""One distinct readable phrase per named runtime model, within each family."""
import property_rvv
import property_arm

if __package__:
    from .expressions import ROUNDING
else:
    from expressions import ROUNDING

COMMON = dict(add='addition', sub='subtraction', mul='multiplication',
              eq='equality', ne='inequality', neg='negation', abs='absolute value',
              clz='the number of leading zeros', ctz='the number of trailing zeros',
              popcnt='the number of set bits', xor='bitwise XOR')
COMMON.update({'and': 'bitwise AND', 'or': 'bitwise OR', 'not': 'bitwise inversion'})
ORDER = dict(gt='greater than', ge='greater than or equal to', lt='less than', le='less than or equal to')
FP = {k: COMMON[k] for k in ('add', 'sub', 'mul', 'abs', 'neg', 'eq', 'ne')}
FP.update(ORDER, div='division', sqrt='square root', copysign='copying the second sign onto the first magnitude',
          subr='subtraction in reverse order', divr='division in reverse order',
          max='maximum', min='minimum')
for i, mode in enumerate(ROUNDING):
    FP[f'round{i}'] = 'rounding to an integer (' + mode + ')'
for key in ('min', 'max'):
    for prefix, style in [('x86', 'x86'), ('arm', 'Arm'), ('num', 'numeric')]:
        FP[prefix + key] = style + ' ' + FP[key]

LANES = dict(COMMON, subr='subtraction in reverse order', addp='pairwise addition',
             orr='bitwise inclusive OR', eor='bitwise exclusive OR',
             bic='AND with the second input inverted', orn='OR with the second input inverted',
             andn='AND with the first input inverted', sumulh='the high half of a signed times unsigned product',
             sqdmulh='the saturated high half of twice the signed product',
             sqrdmulh='the rounded, saturated high half of twice the signed product',
             imm_shl='a left shift by 3', imm_sli='a left shift by 3 preserving the bottom 3 destination bits',
             imm_sri='a right shift by 3 preserving the top 3 destination bits')
for key, test in dict(eq='equal', ge='at least as large (signed)', gt='greater (signed)',
                      hi='greater (unsigned)', hs='at least as large (unsigned)',
                      tst='sharing a set bit').items():
    LANES['cm' + key] = f'an all-ones mask when {test}, otherwise zero'
for capped, wrapped, direction in [('lsl', 'shl', 'left'), ('lsr', 'shr', 'logical right'),
                                   ('asr', 'sar', 'arithmetic right')]:
    LANES[capped] = f'a {direction} shift capped at the lane width'
    LANES[wrapped] = f'a {direction} shift with the count modulo the lane width'
for key, phrase in FP.items():
    prefix = 'src_' if key in ('abs', 'neg', 'sqrt') or key.startswith('round') else ''
    LANES['fp_' + prefix + key] = 'floating-point ' + phrase
for key, phrase in dict(abs='absolute value', neg='negation', sqabs='saturating signed absolute value',
                        sqneg='saturating signed negation', cnt='the number of set bits',
                        cls='the number of redundant sign bits', clz='the number of leading zeros',
                        cnot='one for zero and zero otherwise', rbit='reversing bits',
                        rev='reversing lane order', revb='reversing byte order',
                        sxtb='sign extension of the low byte', uxtb='zero extension of the low byte',
                        **{'not': 'bitwise inversion'}).items():
    LANES['unary_' + key] = phrase
for key in ('abs', 'neg', 'popcnt', 'clz', 'not'):
    del LANES[key]
for width in (16, 32, 64):
    LANES[f'unary_rev{width}'] = f'reversing lanes within each {width}-bit group'
for i, half, parity in [('1', 'lower', 'even'), ('2', 'upper', 'odd')]:
    for key, phrase in [('zip', f'interleaving the {half} halves'),
                        ('trn', f'interleaving {parity}-indexed lanes'),
                        ('uzp', f'collecting {parity}-indexed lanes from each input in order')]:
        LANES[key + i] = phrase
        LANES['short_' + key + i] = phrase + ' in the low 64 bits'
for key, phrase in dict(xtn='keeping the low half', sqxtn='clamping signed values to the signed range',
                        uqxtn='clamping unsigned values to the unsigned range',
                        sqxtun='clamping signed values to the unsigned range',
                        addhn='taking the high half of the sum', subhn='taking the high half of the difference',
                        raddhn='taking the rounded high half of the sum',
                        rsubhn='taking the rounded high half of the difference').items():
    LANES['short_' + key] = phrase + ' in the low half of the destination, clearing the high half'
    LANES['full_' + key + '2'] = phrase + ' in the high half of the destination, preserving the low half'

VM = dict(COMMON, eqz='a test for zero', rotl='rotation left', rotr='rotation right',
          shl='left shift', shr_s='arithmetic right shift', shr_u='logical right shift',
          wrap_i64='keeping the low 32 bits of a 64-bit integer',
          pick='choosing the second input if it is odd and the first otherwise',
          select='choosing the first input if nonzero and the second otherwise',
          insert='replacing bits 7 through 19 of the first input with the low 13 bits of the second',
          reverse='reversing all 32 bits', exit='program termination', ja='an unconditional jump',
          movsx='moving the sign-extended low byte', lddw='loading the constant 0x76543210fedcba98',
          simd_all_true='whether every lane is nonzero', simd_any_true='whether any lane is nonzero',
          simd_bitmask='packing the sign bits into a mask', simd_andnot='per-lane AND with the second input inverted',
          simd_avgr_u='per-lane unsigned average rounded up', simd_swizzle='selecting bytes by index, zero outside the vector',
          simd_dot_i16x8_s='sums of adjacent pairs of signed 16-bit products',
          simd_q15mulr_sat_s='rounded, saturating signed Q15 multiplication')
for width in (8, 16, 32):
    VM[f'extend{width}_s'] = f'sign extension from the low {width} bits'
for key in ('and', 'or', 'not', 'eq', 'ne'):
    VM['bool_' + key] = 'Boolean ' + COMMON[key].removeprefix('bitwise ')
for key, phrase in FP.items():
    VM['fp_' + key] = 'floating-point ' + phrase
    VM['float_' + key] = 'SPIR-V floating-point ' + phrase
for suffix, sign in [('s', 'signed'), ('u', 'unsigned')]:
    LANES['fp_src_from_' + suffix] = f'conversion from {sign} integers to floating point'
    for i, mode in enumerate(ROUNDING):
        LANES[f'fp_src_to_{suffix}{i}'] = f'conversion from floating point to {sign} integers ({mode})'
    for key, phrase in dict(min='minimum', max='maximum', minp='pairwise minimum', maxp='pairwise maximum',
                            div='division', rem='remainder', abd='absolute difference',
                            mulh='high half of the product', qadd='saturating addition', qsub='saturating subtraction',
                            hadd='half the sum rounded down', rhadd='half the sum rounded up',
                            hsub='half the difference rounded down', hsubr='half the reversed difference rounded down').items():
        LANES[suffix + key] = sign + ' ' + phrase
    for key, phrase in dict(shr='', rshr=' with rounding', sra=' and accumulation',
                            rsra=' with rounding and accumulation').items():
        LANES['imm_' + suffix + key] = f'a {sign} right shift by 3' + phrase
    for prefix, size in [('short_', 64), ('full_', 128)]:
        for op, extra in [('addlp', ''), ('adalp', ' and accumulating the sums')]:
            LANES[prefix + suffix + op] = f'widening adjacent {sign} lanes of the {size}-bit input and adding each pair' + extra
    for end, half in [('', 'lower'), ('2', 'upper')]:
        for op, action in dict(addl='adding', subl='subtracting', mull='multiplying',
                               mlal='accumulating their products', mlsl='subtracting their products from the destination',
                               abdl='taking absolute differences', abal='accumulating absolute differences',
                               addw='adding them to the first input', subw='subtracting them from the first input').items():
            inputs = 'the second input' if op.endswith('w') else 'both inputs'
            LANES['full_' + suffix + op + end] = f'widening {sign} lanes from the {half} half of {inputs} and {action}'
    VM[suffix + 'extract'] = f'extracting bits 7 through 19 as a {sign} integer'
    VM['extend_i32_' + suffix] = f'widening a {sign} 32-bit integer to 64 bits'
    for key, phrase in dict(ORDER, div='division', rem='remainder', min='minimum', max='maximum',
                            add_sat='saturating addition', sub_sat='saturating subtraction').items():
        VM[key + '_' + suffix] = sign + ' ' + phrase
    for w in (8, 16, 32):
        shape = f'i{w}x{128//w}_{suffix}'
        VM['simd_extadd_pairwise_' + shape] = f'widening {sign} {w}-bit lanes and summing adjacent pairs'
        VM['simd_narrow_' + shape] = f'clamping signed {w}-bit lanes to the {sign} {w//2}-bit range'
        for half in ('low', 'high'):
            base = f'widening {sign} {w}-bit lanes from the {half} half'
            VM['simd_extend_' + half + '_' + shape] = base
            VM['simd_extmul_' + half + '_' + shape] = base + ' of both inputs and multiplying them'
for key, phrase in list(VM.items()):
    if not key.startswith('simd_'):
        VM['simd_' + key] = 'per-lane ' + phrase
for size, w in [('b', 8), ('h', 16), ('w', 32), ('dw', 64)]:
    VM['ldx' + size] = f'loading {w} bits as an unsigned value'
    VM['ldxs' + size] = f'loading and sign-extending {w} bits'
    VM['st' + size] = f'storing the low {w} bits of the constant −7'
    VM['stx' + size] = f'storing the low {w} bits of a register'
    for key, phrase in [('be', 'conversion to big-endian'), ('le', 'conversion to little-endian'),
                        ('bswap', 'byte reversal')]:
        VM[key + str(w)] = f'{w}-bit ' + phrase
for key in ('add', 'and', 'or', 'xor', 'cmpxchg', 'xchg'):
    VM['atomic.' + key] = 'atomic ' + dict(COMMON, cmpxchg='compare and exchange', xchg='exchange')[key]
for suffix in ('imm', 'reg'):
    for key in ('add', 'sub', 'mul', 'and', 'or', 'xor', 'div', 'mod', 'sdiv', 'smod', 'lsh', 'rsh', 'arsh', 'mov'):
        op = dict(div='div_u', mod='rem_u', sdiv='div_s', smod='rem_s', lsh='shl', rsh='shr_u', arsh='shr_s').get(key, key)
        arg = 'a register' if suffix == 'reg' else 'the constant 7' if key.endswith('sh') else 'the constant −7'
        VM[key + '_' + suffix] = VM.get(op, 'a move') + ' using ' + arg
    for key, test in dict(eq='equal to', ne='different from', set='sharing a set bit with', **ORDER,
                          **{'s'+k: v for k, v in ORDER.items()}).items():
        arg = 'a register' if suffix == 'reg' else 'the constant −7'
        if key == 'set':
            condition = f'the first input shares a set bit with {arg}'
        else:
            comparison = ' as unsigned integers' if key in ORDER else ' as signed integers' if key.startswith('s') else ''
            condition = f'the first input is {test} {arg}{comparison}'
        VM['j' + key + '_' + suffix] = 'jumping exactly when ' + condition

for key, comparison in dict(eq='equal to', gt='greater than', ge='at least',
                            lt='less than', le='at most').items():
    LANES['zero_cm' + key] = f'all bits set if the signed input is {comparison} zero, otherwise all bits clear'
for prefix, sign in [('s', 'signed'), ('u', 'unsigned')]:
    LANES['imm_' + prefix + 'qshl'] = f'a left shift by 3 clamped to the {sign} range'
    for sat, left in [('', 'left'), ('q', f'left with saturation to the {sign} range')]:
        for rounding, right in [('', 'right'), ('r', 'right with rounding')]:
            LANES[f'var_{prefix}{sat}{rounding}shl'] = (
                f'a {sign} shift by the signed low byte of the second input '
                f'({left} for positive counts, {right} for negative counts, unchanged for zero)')
LANES['imm_sqshlu'] = 'a left shift of the signed input by 3 clamped to the unsigned range'
LANES.update(property_arm.MASK)
for key, description in list(LANES.items()):
    if not key.startswith(('full_', 'short_')):
        LANES['low64_' + key] = description + ' in the low 64 bits and verify that the upper 64 bits are cleared'

RVV = {key.removeprefix('rv_'): model.text for key, model in property_rvv.MODELS.items()}

MODELS = {'bits_model': property_arm.BITS, 'pred_model': property_arm.PRED, 'rv_model': RVV, 'lane_model': LANES, 'vm_model': VM}
INVERSE = {field: {v: k for k, v in models.items()} for field, models in MODELS.items()}
for field, models in MODELS.items():
    if len(models) != len(INVERSE[field]):
        raise ValueError(f'Ambiguous English in {field}')
