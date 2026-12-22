"""Sidecar metadata (@says, @property, @cost, means) for spec-generated core ISA rules.

Encodings (opcodes, bitfields, register shifts) come from the vendored upstream specs in
third_party/isa-specs/; this module preserves the hand-authored semantics, property contracts,
and microarchitectural cost annotations when core rules move from lib/<isa>.fi to lib/gen/.
"""

A64_CORE_META = {('adr', 'd:reg, t'): {'cost': '@cost 1',
                       'means': 'd = t',
                       'props': ['@property control_adr',
                                 '@given x0',
                                 '@relative x0',
                                 '@when adr x0, origin + 259',
                                 '@ensure x0 == 259'],
                       'says': ['@says "PC-relative address within +/- 1 MiB (signed 21-bit byte offset)"']},
 ('adrp', 'd:reg, t'): {'cost': '@cost 1',
                        'means': 'd = t & -4096',
                        'props': ['@property control_adrp',
                                  '@given x0',
                                  '@relative x0 page',
                                  '@when adrp x0, origin - 8192',
                                  '@ensure x0 == -8192'],
                        'says': ['@says "PC-relative 4 KiB page address within +/- 4 GiB (signed 21-bit page delta)"']},
 ('and', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                  'means': 'd = n & m',
                                  'props': ['@property and_words',
                                            '@given x0, x1',
                                            '@when and x0, x0, x1',
                                            '@ensure x0 == old(x0) & old(x1)',
                                            '@ensure x1 == old(x1)',
                                            '@property aliases_and',
                                            '@operand dst in x0, x2',
                                            '@operand rhs in x0, x1',
                                            '@operand lhs in x0, x1',
                                            '@given dst, lhs, rhs',
                                            '@when and dst, lhs, rhs',
                                            '@ensure dst == (old(lhs) & old(rhs))'],
                                  'says': []},
 ('and', 'd:wreg, n:wreg, m:wreg'): {'cost': '@cost 1',
                                     'means': 'd = n & m',
                                     'props': ['@property and_low32',
                                               '@given x0, x1',
                                               '@when and w0, w0, w1',
                                               '@ensure x0 == (old(x0) & old(x1)) & 0xffffffff',
                                               '@ensure x1 == old(x1)'],
                                     'says': []},
 ('asrv', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                   'means': 'd = n >> (m & 63)',
                                   'props': ['@property asrv_variable',
                                             '@given x0, x1',
                                             '@when asrv x0, x0, x1',
                                             '@ensure x0 == asr(old(x0), (old(x1) & 63))',
                                             '@ensure x1 == old(x1)'],
                                   'says': []},
 ('b', 't'): {'cost': '@cost 1',
              'means': 'pc = t',
              'props': ['@property control_b', '@given x0', '@exit always', '@when b taken', '@ensure taken == 1'],
              'says': []},
 ('bl', 't'): {'cost': '@cost 1',
               'means': '\nx30 = pc.next\npc = t',
               'props': ['@property control_bl',
                         '@given x30',
                         '@relative x30',
                         '@exit always',
                         '@when bl taken',
                         '@ensure taken == 1',
                         '@ensure x30 == 4'],
               'says': []},
 ('blr', 'n:reg'): {'cost': '@cost 1',
                    'means': '\na = n\nx30 = pc.next\npc = a',
                    'props': ['@property control_blr',
                              '@given x30',
                              '@relative x30',
                              '@exit always via x16',
                              '@when blr x16',
                              '@ensure taken == 1',
                              '@ensure x30 == 4'],
                    'says': []},
 ('br', 'n:reg'): {'cost': '@cost 1',
                   'means': 'pc = n',
                   'props': ['@property control_br',
                             '@given x0',
                             '@exit always via x16',
                             '@when br x16',
                             '@ensure taken == 1'],
                   'says': []},
 ('casal', 's:reg, t:reg, [b:reg]'): {'cost': '@cost 10',
                                      'means': '\n'
                                               'a = b\n'
                                               'if idx(b) == 31\n'
                                               '    a = sp\n'
                                               'end\n'
                                               'if ((a & 15) + 8) > 16       ; FEAT_LSE2: inside one 16-byte block\n'
                                               '    trap "misaligned"\n'
                                               'end\n'
                                               'v = load(8, a)\n'
                                               'if v == s\n'
                                               '    store(8, a, t)\n'
                                               'end\n'
                                               's = v',
                                      'props': ['@property atomic_casal',
                                                '@given x0, x1',
                                                '@memory x2',
                                                '@when casal x0, x1, [x2]',
                                                '@ensure x0 == old(mem1)',
                                                '@ensure mem1 == select(old(x0) ^ old(mem1), old(mem1), old(x1))',
                                                '@ensure x2 == old(x2)'],
                                      'says': ['@says "atomic compare-and-swap with acquire-release semantics: CASAL '
                                               'Xs, Xt, [Xn]"']},
 ('cbnz', 'n:reg, t'): {'cost': '@cost 1',
                        'means': '\nif n != 0\n    pc = t\nend',
                        'props': ['@property branch_cbnz',
                                  '@given x0',
                                  '@exit taken',
                                  '@when cbnz x0, taken',
                                  '@ensure taken == select(old(x0), 1, 0)'],
                        'says': []},
 ('cbz', 'n:reg, t'): {'cost': '@cost 1',
                       'means': '\nif n == 0\n    pc = t\nend',
                       'props': ['@property branch_cbz',
                                 '@given x0',
                                 '@exit taken',
                                 '@when cbz x0, taken',
                                 '@ensure taken == select(old(x0), 0, 1)'],
                       'says': []},
 ('clz', 'd:reg, n:reg'): {'cost': '@cost 1',
                           'means': 'd = clz(n)',
                           'props': ['@property clz_word',
                                     '@given x0, x1',
                                     '@when clz x0, x1',
                                     '@ensure x0 == clz(old(x1))',
                                     '@ensure x1 == old(x1)'],
                           'says': []},
 ('eor', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                  'means': 'd = n ^ m',
                                  'props': ['@property eor_words',
                                            '@given x0, x1',
                                            '@when eor x0, x0, x1',
                                            '@ensure x0 == old(x0) ^ old(x1)',
                                            '@ensure x1 == old(x1)',
                                            '@property aliases_eor',
                                            '@operand dst in x0, x2',
                                            '@operand rhs in x0, x1',
                                            '@operand lhs in x0, x1',
                                            '@given dst, lhs, rhs',
                                            '@when eor dst, lhs, rhs',
                                            '@ensure dst == (old(lhs) ^ old(rhs))'],
                                  'says': []},
 ('eor', 'd:wreg, n:wreg, m:wreg'): {'cost': '@cost 1',
                                     'means': 'd = n ^ m',
                                     'props': ['@property eor_low32',
                                               '@given x0, x1',
                                               '@when eor w0, w0, w1',
                                               '@ensure x0 == (old(x0) ^ old(x1)) & 0xffffffff',
                                               '@ensure x1 == old(x1)'],
                                     'says': []},
 ('fabs', 'd:freg, n:freg'): {'cost': '@cost 2',
                              'means': '\nd = n & 0x7FFFFFFFFFFFFFFF\nfregh[idx(d)] = 0',
                              'props': ['@property fabs_bits',
                                        '@given x0, x1',
                                        '@when fmov d31, x1',
                                        '@when fabs d0, d31',
                                        '@when fmov x0, d0',
                                        '@ensure x0 == old(x1) & 0x7fffffffffffffff',
                                        '@ensure x1 == old(x1)'],
                              'says': []},
 ('fadd', 'd:freg, n:freg, m:freg'): {'cost': '@cost 2',
                                      'means': '\n'
                                               'if fisnan(64, n) | fisnan(64, m)\n'
                                               '    d = fprop(64, n, m)\n'
                                               'else\n'
                                               '    d = fadd(64, n, m, 0)\n'
                                               'end\n'
                                               'fregh[idx(d)] = 0',
                                      'props': ['@property numeric_fadd_64_64 concrete-a64',
                                                '@given x0, x1',
                                                '@when fmov d17, x0',
                                                '@when fmov d18, x1',
                                                '@when fadd d20, d17, d18',
                                                '@when fmov x0, d20',
                                                '@ensure fp_canon(64, x0) == fp_add(64, 0, old(x0), old(x1))'],
                                      'says': []},
 ('fadd', 'd:sreg, n:sreg, m:sreg'): {'cost': '@cost 2',
                                      'means': '\n'
                                               'if fisnan(32, n) | fisnan(32, m)\n'
                                               '    d = fprop(32, n, m)\n'
                                               'else\n'
                                               '    d = fadd(32, n, m, 0)\n'
                                               'end\n'
                                               'fregh[idx(d)] = 0',
                                      'props': ['@property numeric_fadd_32_64 concrete-a64',
                                                '@given x0, x1',
                                                '@when fmov d17, x0',
                                                '@when fmov d18, x1',
                                                '@when fadd f20, f17, f18',
                                                '@when fmov x0, d20',
                                                '@ensure fp_canon(32, x0) == fp_add(32, 0, old(x0), old(x1))'],
                                      'says': []},
 ('fcmp', 'n:freg, m:freg'): {'cost': '@cost 2',
                              'means': '\n'
                                       'if fisnan(64, n) | fisnan(64, m)\n'
                                       '    nf = 0\n'
                                       '    zf = 0\n'
                                       '    cf = 1\n'
                                       '    vf = 1\n'
                                       'else\n'
                                       '    if feq(64, n, m)\n'
                                       '        nf = 0\n'
                                       '        zf = 1\n'
                                       '        cf = 1\n'
                                       '        vf = 0\n'
                                       '    else\n'
                                       '        nf = flt(64, n, m)\n'
                                       '        zf = 0\n'
                                       '        cf = !flt(64, n, m)\n'
                                       '        vf = 0\n'
                                       '    end\n'
                                       'end',
                              'props': ['@property extra_compare_64 concrete-a64',
                                        '@given x0, x1, x2, x3',
                                        '@when fmov d16, x0',
                                        '@when fmov d17, x1',
                                        '@when fcmp d16, d17',
                                        '@when cset.eq x2',
                                        '@when cset.lo x3',
                                        '@ensure x2 == fp_eq(64, 0, old(x0), old(x1))',
                                        '@ensure x3 == fp_lt(64, 0, old(x0), old(x1))'],
                              'says': []},
 ('fcmp', 'n:sreg, m:sreg'): {'cost': '@cost 2',
                              'means': '\n'
                                       'if fisnan(32, n) | fisnan(32, m)\n'
                                       '    nf = 0\n'
                                       '    zf = 0\n'
                                       '    cf = 1\n'
                                       '    vf = 1\n'
                                       'else\n'
                                       '    if feq(32, n, m)\n'
                                       '        nf = 0\n'
                                       '        zf = 1\n'
                                       '        cf = 1\n'
                                       '        vf = 0\n'
                                       '    else\n'
                                       '        nf = flt(32, n, m)\n'
                                       '        zf = 0\n'
                                       '        cf = !flt(32, n, m)\n'
                                       '        vf = 0\n'
                                       '    end\n'
                                       'end',
                              'props': ['@property extra_compare_32 concrete-a64',
                                        '@given x0, x1, x2, x3',
                                        '@when fmov d16, x0',
                                        '@when fmov d17, x1',
                                        '@when fcmp f16, f17',
                                        '@when cset.eq x2',
                                        '@when cset.lo x3',
                                        '@ensure x2 == fp_eq(32, 0, old(x0), old(x1))',
                                        '@ensure x3 == fp_lt(32, 0, old(x0), old(x1))'],
                              'says': []},
 ('fcvtzs', 'd:reg, n:freg'): {'cost': '@cost 4',
                               'means': '\nif fisnan(64, n)\n    d = 0\nelse\n    d = f2i(64, n, 64, 1, 1)\nend',
                               'props': ['@property numeric_fcvtzs_64_64 concrete-a64',
                                         '@given x0',
                                         '@when fmov d17, x0',
                                         '@when fcvtzs x0, d17',
                                         '@ensure x0 == fp_to_arm(64, 1, 64, 1, old(x0))'],
                               'says': []},
 ('fdiv', 'd:freg, n:freg, m:freg'): {'cost': '@cost 15',
                                      'means': '\n'
                                               'if fisnan(64, n) | fisnan(64, m)\n'
                                               '    d = fprop(64, n, m)\n'
                                               'else\n'
                                               '    d = fdiv(64, n, m, 0)\n'
                                               'end\n'
                                               'fregh[idx(d)] = 0',
                                      'props': ['@property numeric_fdiv_64_64 concrete-a64',
                                                '@given x0, x1',
                                                '@when fmov d17, x0',
                                                '@when fmov d18, x1',
                                                '@when fdiv d20, d17, d18',
                                                '@when fmov x0, d20',
                                                '@ensure fp_canon(64, x0) == fp_div(64, 0, old(x0), old(x1))'],
                                      'says': []},
 ('fdiv', 'd:sreg, n:sreg, m:sreg'): {'cost': '@cost 10',
                                      'means': '\n'
                                               'if fisnan(32, n) | fisnan(32, m)\n'
                                               '    d = fprop(32, n, m)\n'
                                               'else\n'
                                               '    d = fdiv(32, n, m, 0)\n'
                                               'end\n'
                                               'fregh[idx(d)] = 0',
                                      'props': ['@property numeric_fdiv_32_64 concrete-a64',
                                                '@given x0, x1',
                                                '@when fmov d17, x0',
                                                '@when fmov d18, x1',
                                                '@when fdiv f20, f17, f18',
                                                '@when fmov x0, d20',
                                                '@ensure fp_canon(32, x0) == fp_div(32, 0, old(x0), old(x1))'],
                                      'says': []},
 ('fmov', 'd:freg, n:freg'): {'cost': '@cost 2',
                              'means': '\nd = n\nfregh[idx(d)] = 0',
                              'props': ['@property fmov_bits',
                                        '@given x0, x1',
                                        '@when fmov d31, x1',
                                        '@when fmov d0, d31',
                                        '@when fmov x0, d0',
                                        '@ensure x0 == old(x1)',
                                        '@ensure x1 == old(x1)'],
                              'says': []},
 ('fmov', 'd:freg, n:reg'): {'cost': '@cost 3',
                             'means': '\nd = n\nfregh[idx(d)] = 0',
                             'props': ['@property fmov_in',
                                       '@given x0, x1',
                                       '@when fmov d31, x1',
                                       '@when fmov x0, d31',
                                       '@ensure x0 == old(x1)',
                                       '@ensure x1 == old(x1)'],
                             'says': []},
 ('fmov', 'd:reg, n:freg'): {'cost': '@cost 2',
                             'means': 'd = n',
                             'props': ['@property fmov_out',
                                       '@given x0, x1',
                                       '@when fmov d31, x1',
                                       '@when fmov x0, d31',
                                       '@ensure x0 == old(x1)',
                                       '@ensure x1 == old(x1)'],
                             'says': []},
 ('fmul', 'd:freg, n:freg, m:freg'): {'cost': '@cost 3',
                                      'means': '\n'
                                               'if fisnan(64, n) | fisnan(64, m)\n'
                                               '    d = fprop(64, n, m)\n'
                                               'else\n'
                                               '    d = fmul(64, n, m, 0)\n'
                                               'end\n'
                                               'fregh[idx(d)] = 0',
                                      'props': ['@property numeric_fmul_64_64 concrete-a64',
                                                '@given x0, x1',
                                                '@when fmov d17, x0',
                                                '@when fmov d18, x1',
                                                '@when fmul d20, d17, d18',
                                                '@when fmov x0, d20',
                                                '@ensure fp_canon(64, x0) == fp_mul(64, 0, old(x0), old(x1))'],
                                      'says': []},
 ('fmul', 'd:sreg, n:sreg, m:sreg'): {'cost': '@cost 3',
                                      'means': '\n'
                                               'if fisnan(32, n) | fisnan(32, m)\n'
                                               '    d = fprop(32, n, m)\n'
                                               'else\n'
                                               '    d = fmul(32, n, m, 0)\n'
                                               'end\n'
                                               'fregh[idx(d)] = 0',
                                      'props': ['@property numeric_fmul_32_64 concrete-a64',
                                                '@given x0, x1',
                                                '@when fmov d17, x0',
                                                '@when fmov d18, x1',
                                                '@when fmul f20, f17, f18',
                                                '@when fmov x0, d20',
                                                '@ensure fp_canon(32, x0) == fp_mul(32, 0, old(x0), old(x1))'],
                                      'says': []},
 ('fneg', 'd:freg, n:freg'): {'cost': '@cost 2',
                              'means': '\nd = n ^ 0x8000000000000000\nfregh[idx(d)] = 0',
                              'props': ['@property fneg_bits',
                                        '@given x0, x1',
                                        '@when fmov d31, x1',
                                        '@when fneg d0, d31',
                                        '@when fmov x0, d0',
                                        '@ensure x0 == old(x1) ^ 0x8000000000000000',
                                        '@ensure x1 == old(x1)'],
                              'says': []},
 ('fsqrt', 'd:freg, n:freg'): {'cost': '@cost 15',
                               'means': '\n'
                                        'if fisnan(64, n)\n'
                                        '    d = fprop(64, n, n)\n'
                                        'else\n'
                                        '    d = fsqrt(64, n, 0)\n'
                                        'end\n'
                                        'fregh[idx(d)] = 0',
                               'props': ['@property numeric_fsqrt_64_64 concrete-a64',
                                         '@given x0',
                                         '@when fmov d17, x0',
                                         '@when fsqrt d20, d17',
                                         '@when fmov x0, d20',
                                         '@ensure fp_canon(64, x0) == fp_sqrt(64, 0, old(x0))'],
                               'says': []},
 ('fsqrt', 'd:sreg, n:sreg'): {'cost': '@cost 10',
                               'means': '\n'
                                        'if fisnan(32, n)\n'
                                        '    d = fprop(32, n, n)\n'
                                        'else\n'
                                        '    d = fsqrt(32, n, 0)\n'
                                        'end\n'
                                        'fregh[idx(d)] = 0',
                               'props': ['@property numeric_fsqrt_32_64 concrete-a64',
                                         '@given x0',
                                         '@when fmov d17, x0',
                                         '@when fsqrt f20, f17',
                                         '@when fmov x0, d20',
                                         '@ensure fp_canon(32, x0) == fp_sqrt(32, 0, old(x0))'],
                               'says': []},
 ('fsub', 'd:freg, n:freg, m:freg'): {'cost': '@cost 2',
                                      'means': '\n'
                                               'if fisnan(64, n) | fisnan(64, m)\n'
                                               '    d = fprop(64, n, m)\n'
                                               'else\n'
                                               '    d = fsub(64, n, m, 0)\n'
                                               'end\n'
                                               'fregh[idx(d)] = 0',
                                      'props': ['@property numeric_fsub_64_64 concrete-a64',
                                                '@given x0, x1',
                                                '@when fmov d17, x0',
                                                '@when fmov d18, x1',
                                                '@when fsub d20, d17, d18',
                                                '@when fmov x0, d20',
                                                '@ensure fp_canon(64, x0) == fp_sub(64, 0, old(x0), old(x1))'],
                                      'says': []},
 ('fsub', 'd:sreg, n:sreg, m:sreg'): {'cost': '@cost 2',
                                      'means': '\n'
                                               'if fisnan(32, n) | fisnan(32, m)\n'
                                               '    d = fprop(32, n, m)\n'
                                               'else\n'
                                               '    d = fsub(32, n, m, 0)\n'
                                               'end\n'
                                               'fregh[idx(d)] = 0',
                                      'props': ['@property numeric_fsub_32_64 concrete-a64',
                                                '@given x0, x1',
                                                '@when fmov d17, x0',
                                                '@when fmov d18, x1',
                                                '@when fsub f20, f17, f18',
                                                '@when fmov x0, d20',
                                                '@ensure fp_canon(32, x0) == fp_sub(32, 0, old(x0), old(x1))'],
                                      'says': []},
 ('ldaddal', 's:reg, t:reg, [b:reg]'): {'cost': '@cost 10',
                                        'means': '\n'
                                                 'a = b\n'
                                                 'if idx(b) == 31\n'
                                                 '    a = sp\n'
                                                 'end\n'
                                                 'if ((a & 15) + 8) > 16       ; FEAT_LSE2: inside one 16-byte block\n'
                                                 '    trap "misaligned"\n'
                                                 'end\n'
                                                 'v = load(8, a)\n'
                                                 'store(8, a, v + s)\n'
                                                 't = v',
                                        'props': ['@property atomic_ldaddal',
                                                  '@given x0, x1',
                                                  '@memory x2',
                                                  '@when ldaddal x0, x1, [x2]',
                                                  '@ensure x1 == old(mem1)',
                                                  '@ensure mem1 == old(x0) + old(mem1)',
                                                  '@ensure x2 == old(x2)'],
                                        'says': ['@says "atomic fetch-and-add with acquire-release semantics: LDADDAL '
                                                 'Xs, Xt, [Xn]; under FEAT_LSE2 (Armv8.4) an access that crosses a '
                                                 '16-byte block faults"']},
 ('lslv', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                   'means': 'd = n << (m & 63)',
                                   'props': ['@property lslv_variable',
                                             '@given x0, x1',
                                             '@when lslv x0, x0, x1',
                                             '@ensure x0 == old(x0) << (old(x1) & 63)',
                                             '@ensure x1 == old(x1)'],
                                   'says': []},
 ('lsrv', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                   'means': 'd = lshr(n, m & 63)',
                                   'props': ['@property lsrv_variable',
                                             '@given x0, x1',
                                             '@when lsrv x0, x0, x1',
                                             '@ensure x0 == old(x0) >> (old(x1) & 63)',
                                             '@ensure x1 == old(x1)'],
                                   'says': []},
 ('madd', 'd:reg, n:reg, m:reg, a:reg'): {'cost': '@cost 3',
                                          'means': 'd = a + n * m',
                                          'props': ['@property madd_alias',
                                                    '@given x0, x1',
                                                    '@when madd x0, x0, x1, x0',
                                                    '@ensure x0 == old(x0) + old(x0) * old(x1)',
                                                    '@ensure x1 == old(x1)'],
                                          'says': []},
 ('msub', 'd:reg, n:reg, m:reg, a:reg'): {'cost': '@cost 3',
                                          'means': 'd = a - n * m',
                                          'props': ['@property msub_alias',
                                                    '@given x0, x1',
                                                    '@when msub x0, x0, x1, x0',
                                                    '@ensure x0 == old(x0) - old(x0) * old(x1)',
                                                    '@ensure x1 == old(x1)'],
                                          'says': []},
 ('nop', ''): {'cost': '@cost 1',
               'means': 'pc = pc.next',
               'props': ['@property control_nop',
                         '@given x0',
                         '@encoding 1f2003d5',
                         '@when nop',
                         '@ensure x0 == old(x0)'],
               'says': []},
 ('orr', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                  'means': 'd = n | m',
                                  'props': ['@property orr_words',
                                            '@given x0, x1',
                                            '@when orr x0, x0, x1',
                                            '@ensure x0 == old(x0) | old(x1)',
                                            '@ensure x1 == old(x1)',
                                            '@property aliases_orr',
                                            '@operand dst in x0, x2',
                                            '@operand rhs in x0, x1',
                                            '@operand lhs in x0, x1',
                                            '@given dst, lhs, rhs',
                                            '@when orr dst, lhs, rhs',
                                            '@ensure dst == (old(lhs) | old(rhs))'],
                                  'says': []},
 ('orr', 'd:wreg, n:wreg, m:wreg'): {'cost': '@cost 1',
                                     'means': 'd = n | m',
                                     'props': ['@property orr_low32',
                                               '@given x0, x1',
                                               '@when orr w0, w0, w1',
                                               '@ensure x0 == (old(x0) | old(x1)) & 0xffffffff',
                                               '@ensure x1 == old(x1)'],
                                     'says': []},
 ('rbit', 'd:reg, n:reg'): {'cost': '@cost 1',
                            'means': '\n'
                                     'x = n\n'
                                     'x = (lshr(x, 1) & 0x5555555555555555) | ((x & 0x5555555555555555) << 1)\n'
                                     'x = (lshr(x, 2) & 0x3333333333333333) | ((x & 0x3333333333333333) << 2)\n'
                                     'x = (lshr(x, 4) & 0xf0f0f0f0f0f0f0f) | ((x & 0xf0f0f0f0f0f0f0f) << 4)\n'
                                     'x = (lshr(x, 8) & 0xff00ff00ff00ff) | ((x & 0xff00ff00ff00ff) << 8)\n'
                                     'x = (lshr(x, 16) & 0xffff0000ffff) | ((x & 0xffff0000ffff) << 16)\n'
                                     'x = (lshr(x, 32) & 0xffffffff) | ((x & 0xffffffff) << 32)\n'
                                     'd = x',
                            'props': ['@property rbit_word',
                                      '@given x0, x1',
                                      '@when rbit x0, x1',
                                      '@ensure x0 == reverse(old(x1))',
                                      '@ensure x1 == old(x1)'],
                            'says': []},
 ('ret', ''): {'cost': '@cost 1',
               'means': 'pc = x30',
               'props': ['@property control_ret',
                         '@given x0',
                         '@exit always via x30',
                         '@when ret',
                         '@ensure taken == 1'],
               'says': []},
 ('rev', 'd:reg, n:reg'): {'cost': '@cost 1',
                           'means': '\n'
                                    'x = n\n'
                                    'x = (lshr(x, 8) & 0xff00ff00ff00ff) | ((x & 0xff00ff00ff00ff) << 8)\n'
                                    'x = (lshr(x, 16) & 0xffff0000ffff) | ((x & 0xffff0000ffff) << 16)\n'
                                    'x = (lshr(x, 32) & 0xffffffff) | ((x & 0xffffffff) << 32)\n'
                                    'd = x',
                           'props': ['@property rev_word',
                                     '@given x0, x1',
                                     '@when rev x0, x1',
                                     '@ensure x0 == bswap(old(x1))',
                                     '@ensure x1 == old(x1)'],
                           'says': []},
 ('rorv', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                   'means': '\nk = m & 63\nd = lshr(n, k) | (n << ((64 - k) & 63))',
                                   'props': ['@property rotate',
                                             '@given x0, x1',
                                             '@when rorv x0, x0, x1',
                                             '@ensure x0 == (old(x0) >> old(x1)) | (old(x0) << -old(x1))',
                                             '@ensure x1 == old(x1)'],
                                   'says': []},
 ('scvtf', 'd:freg, n:reg'): {'cost': '@cost 5',
                              'means': '\nd = i2f(64, n, 64, 1, 0)\nfregh[idx(d)] = 0',
                              'props': ['@property numeric_scvtf_64_64 concrete-a64',
                                        '@given x0',
                                        '@when scvtf d17, x0',
                                        '@when fmov x0, d17',
                                        '@ensure x0 == fp_from_int(64, 0, 64, 1, old(x0))'],
                              'says': []},
 ('sdiv', 'd:reg, n:reg, m:reg'): {'cost': '@cost 20',
                                   'means': '\nif m == 0\n    d = 0\nelse\n    d = n / m\nend',
                                   'props': ['@property sdiv_nonzero',
                                             '@given x0, x1',
                                             '@assume x1 != 0',
                                             '@when sdiv x0, x0, x1',
                                             '@ensure x0 == sdiv(old(x0), old(x1))',
                                             '@ensure x1 == old(x1)',
                                             '@property sdiv_zero',
                                             '@given x0',
                                             '@when sdiv x0, x0, xzr',
                                             '@ensure x0 == 0'],
                                   'says': []},
 ('svc', 'n'): {'cost': None,
                'means': 'trap "svc"',
                'props': ['@property encoding_svc bytes',
                          '@given n:u16',
                          '@when svc n',
                          '@ensure size == 4',
                          '@ensure word(0) == 0xd4000001 | (old(n) << 5)'],
                'says': []},
 ('swpal', 's:reg, t:reg, [b:reg]'): {'cost': '@cost 10',
                                      'means': '\n'
                                               'a = b\n'
                                               'if idx(b) == 31\n'
                                               '    a = sp\n'
                                               'end\n'
                                               'if ((a & 15) + 8) > 16       ; FEAT_LSE2: inside one 16-byte block\n'
                                               '    trap "misaligned"\n'
                                               'end\n'
                                               'v = load(8, a)\n'
                                               'store(8, a, s)\n'
                                               't = v',
                                      'props': ['@property atomic_swpal',
                                                '@given x0, x1',
                                                '@memory x2',
                                                '@when swpal x0, x1, [x2]',
                                                '@ensure x1 == old(mem1)',
                                                '@ensure mem1 == old(x0)',
                                                '@ensure x2 == old(x2)'],
                                      'says': ['@says "atomic swap with acquire-release semantics: SWPAL Xs, Xt, '
                                               '[Xn]"']},
 ('udiv', 'd:reg, n:reg, m:reg'): {'cost': '@cost 20',
                                   'means': '\nif m == 0\n    d = 0\nelse\n    d = udiv(n, m)\nend',
                                   'props': ['@property udiv_nonzero',
                                             '@given x0, x1',
                                             '@assume x1 != 0',
                                             '@when udiv x0, x0, x1',
                                             '@ensure x0 == udiv(old(x0), old(x1))',
                                             '@ensure x1 == old(x1)',
                                             '@property udiv_zero',
                                             '@given x0',
                                             '@when udiv x0, x0, xzr',
                                             '@ensure x0 == 0'],
                                   'says': []}}
