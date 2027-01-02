"""Fixed operand types for Core 2.0 numeric and vector instructions (§3.3).

The decoder owns the opcode inventory. Signatures describe stack values in
source order, excluding immediates. Memory and module-dependent instructions
need separate validation. A lane bound is exclusive.
"""

_SIGNATURES = {}
_LANES = {}


def _group(prefix, ops, inputs, outputs):
    for op in ops.split():
        name = f'{prefix}.{op}'
        if name in _SIGNATURES:
            raise ValueError(f'duplicate signature for {name}')
        _SIGNATURES[name] = (inputs, outputs)


def _numeric():
    for prefix, ty in [('i32', 'i'), ('i64', 'I'), ('f32', 'f'), ('f64', 'F')]:
        _group(prefix, 'const', '', ty)
        if prefix.startswith('i'):
            _group(prefix, 'eqz', ty, 'i')
            _group(prefix, 'eq ne lt_s lt_u gt_s gt_u le_s le_u ge_s ge_u', ty * 2, 'i')
            _group(prefix, 'clz ctz popcnt extend8_s extend16_s', ty, ty)
            _group(prefix, 'add sub mul div_s div_u rem_s rem_u and or xor '
                           'shl shr_s shr_u rotl rotr', ty * 2, ty)
            for src, arg in [('f32', 'f'), ('f64', 'F')]:
                _group(prefix, f'trunc_{src}_s trunc_{src}_u '
                               f'trunc_sat_{src}_s trunc_sat_{src}_u', arg, ty)
        else:
            _group(prefix, 'eq ne lt gt le ge', ty * 2, 'i')
            _group(prefix, 'abs neg ceil floor trunc nearest sqrt', ty, ty)
            _group(prefix, 'add sub mul div min max copysign', ty * 2, ty)
            _group(prefix, 'convert_i32_s convert_i32_u', 'i', ty)
            _group(prefix, 'convert_i64_s convert_i64_u', 'I', ty)
    _group('i32', 'wrap_i64', 'I', 'i')
    _group('i64', 'extend_i32_s extend_i32_u', 'i', 'I')
    _group('i64', 'extend32_s', 'I', 'I')
    _group('f32', 'demote_f64', 'F', 'f')
    _group('f64', 'promote_f32', 'f', 'F')
    for width, integer, real in [(32, 'i', 'f'), (64, 'I', 'F')]:
        _group(f'i{width}', f'reinterpret_f{width}', real, integer)
        _group(f'f{width}', f'reinterpret_i{width}', integer, real)


def _vectors():
    _group('v128', 'const', '', 'v')
    _group('v128', 'not', 'v', 'v')
    _group('v128', 'and andnot or xor', 'vv', 'v')
    _group('v128', 'bitselect', 'vvv', 'v')
    _group('v128', 'any_true', 'v', 'i')
    for bits in (8, 16, 32, 64):
        for op in ('load', 'store'):
            _LANES[f'v128.{op}{bits}_lane'] = 128 // bits

    integers = ('i8x16', 'i16x8', 'i32x4', 'i64x2')
    for prefix, ty in zip((*integers, 'f32x4', 'f64x2'), 'iiiIfF'):
        lanes = int(prefix.split('x')[1])
        extract = 'extract_lane_s extract_lane_u' if lanes >= 8 else 'extract_lane'
        for op in [*extract.split(), 'replace_lane']:
            _LANES[f'{prefix}.{op}'] = lanes
        _group(prefix, extract, 'v', ty)
        _group(prefix, 'replace_lane', 'v' + ty, 'v')
        _group(prefix, 'splat', ty, 'v')
        _group(prefix, 'abs neg', 'v', 'v')
        _group(prefix, 'add sub eq ne', 'vv', 'v')
        if prefix != 'i8x16':
            _group(prefix, 'mul', 'vv', 'v')
        if prefix in integers:
            _group(prefix, 'shl shr_s shr_u', 'vi', 'v')
            _group(prefix, 'all_true bitmask', 'v', 'i')
            _group(prefix, 'lt_s gt_s le_s ge_s', 'vv', 'v')
            if lanes >= 4:
                _group(prefix, 'lt_u gt_u le_u ge_u min_s min_u max_s max_u', 'vv', 'v')
            if lanes >= 8:
                _group(prefix, 'add_sat_s add_sat_u sub_sat_s sub_sat_u avgr_u', 'vv', 'v')
        else:
            _group(prefix, 'ceil floor trunc nearest sqrt', 'v', 'v')
            _group(prefix, 'lt gt le ge div min max pmin pmax', 'vv', 'v')

    for narrow, wide in zip(integers, integers[1:]):
        for sign in ('s', 'u'):
            if wide != 'i64x2':
                _group(narrow, f'narrow_{wide}_{sign}', 'vv', 'v')
                _group(wide, f'extadd_pairwise_{narrow}_{sign}', 'v', 'v')
            for half in ('low', 'high'):
                _group(wide, f'extend_{half}_{narrow}_{sign}', 'v', 'v')
                _group(wide, f'extmul_{half}_{narrow}_{sign}', 'vv', 'v')
    _group('i8x16', 'shuffle swizzle', 'vv', 'v')
    _group('i8x16', 'popcnt', 'v', 'v')
    _group('i16x8', 'q15mulr_sat_s', 'vv', 'v')
    _group('i32x4', 'dot_i16x8_s', 'vv', 'v')
    _group('i32x4', 'trunc_sat_f32x4_s trunc_sat_f32x4_u '
                    'trunc_sat_f64x2_s_zero trunc_sat_f64x2_u_zero', 'v', 'v')
    _group('f32x4', 'convert_i32x4_s convert_i32x4_u demote_f64x2_zero', 'v', 'v')
    _group('f64x2', 'convert_low_i32x4_s convert_low_i32x4_u promote_low_f32x4', 'v', 'v')


_numeric()
_vectors()


def signature(name):
    """Return (inputs, outputs) using i/I/f/F/v for i32/i64/f32/f64/v128."""
    return _SIGNATURES.get(name)


def lane_count(name):
    """Return the lane count for single-lane immediates, otherwise zero."""
    return _LANES.get(name, 0)
