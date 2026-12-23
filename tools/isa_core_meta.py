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


X64_CORE_META = {('addpd', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'ah = xmmh[idx(d)]\n'
                                      'bh = xmmh[idx(s)]\n'
                                      'if fisnan(64, d) | fisnan(64, s)\n'
                                      '    if fisnan(64, d)\n'
                                      '        r = d | 0x8000000000000\n'
                                      '    else\n'
                                      '        r = s | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fadd(64, d, s, rm)\n'
                                      '    if fisnan(64, r)\n'
                                      '        r = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fadd(64, d, s, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'if fisnan(64, ah) | fisnan(64, bh)\n'
                                      '    if fisnan(64, ah)\n'
                                      '        rh = ah | 0x8000000000000\n'
                                      '    else\n'
                                      '        rh = bh | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    rh = fadd(64, ah, bh, rm)\n'
                                      '    if fisnan(64, rh)\n'
                                      '        rh = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'eh = fexc(fadd(64, ah, bh, rm))\n'
                                      'mxcsr = mxcsr | (lshr(eh, 4) & 1) | ((lshr(eh, 3) & 1) << 2) | ((lshr(eh, 2) & '
                                      '1) << 3) | ((lshr(eh, 1) & 1) << 4) | ((eh & 1) << 5)\n'
                                      'd = r\n'
                                      'xmmh[idx(d)] = rh',
                             'props': ['@property extra_addpd concrete-x64',
                                       '@given rax, rcx',
                                       '@memory rdx pair',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when lea r10, [rdx + 8]',
                                       '@when movhps xmm1, [rdx]',
                                       '@when movhps xmm2, [r10]',
                                       '@when addpd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@when movhps [rdx], xmm1',
                                       '@ensure fp_canon(64, mem1) == fp_add(64, 0, old(mem1), old(mem2))',
                                       '@ensure fp_canon(64, rax) == fp_add(64, 0, old(rax), old(rcx))'],
                             'says': []},
 ('addsd', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'if fisnan(64, d) | fisnan(64, s)\n'
                                      '    if fisnan(64, d)\n'
                                      '        r = d | 0x8000000000000\n'
                                      '    else\n'
                                      '        r = s | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fadd(64, d, s, rm)\n'
                                      '    if fisnan(64, r)\n'
                                      '        r = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fadd(64, d, s, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'd = r',
                             'props': ['@property extra_addsd concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when addsd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(64, rax) == fp_add(64, 0, old(rax), old(rcx))'],
                             'says': []},
 ('addss', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'a = d & 0xFFFFFFFF\n'
                                      'b = s & 0xFFFFFFFF\n'
                                      'if fisnan(32, a) | fisnan(32, b)\n'
                                      '    if fisnan(32, a)\n'
                                      '        r = a | 0x400000\n'
                                      '    else\n'
                                      '        r = b | 0x400000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fadd(32, a, b, rm)\n'
                                      '    if fisnan(32, r)\n'
                                      '        r = 0xFFC00000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fadd(32, a, b, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'd = (d & 0xFFFFFFFF00000000) | (r & 0xFFFFFFFF)',
                             'props': ['@property extra_addss concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when addss xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(32, rax) == fp_add(32, 0, old(rax), old(rcx)) | (old(rax) & '
                                       '0xffffffff00000000)'],
                             'says': []},
 ('andpd', 'd:xmm, s:xmm'): {'cost': '@cost 1',
                             'means': '\nd = d & s\nxmmh[idx(d)] = xmmh[idx(d)] & xmmh[idx(s)]',
                             'props': ['@property andpd_bits',
                                       '@given r8, r9',
                                       '@when movq xmm15, r8',
                                       '@when movq xmm1, r9',
                                       '@when andpd xmm15, xmm1',
                                       '@when movq r8, xmm15',
                                       '@ensure r8 == old(r8) & old(r9)',
                                       '@ensure r9 == old(r9)'],
                             'says': []},
 ('bsf', 'd:reg, s:reg'): {'cost': '@cost 3',
                           'means': '\n'
                                    'if s == 0\n'
                                    '    zf = 1\n'
                                    '    d = undefined\n'
                                    'else\n'
                                    '    zf = 0\n'
                                    '    d = ctz(s)\n'
                                    'end\n'
                                    'cf = undefined\n'
                                    'of = undefined\n'
                                    'sf = undefined\n'
                                    'af = undefined\n'
                                    'pf = undefined',
                           'props': ['@property bsf_word',
                                     '@given rdi, rsi',
                                     '@assume rsi != 0',
                                     '@when bsf rdi, rsi',
                                     '@ensure rdi == ctz(old(rsi))',
                                     '@ensure rsi == old(rsi)'],
                           'says': []},
 ('bsr', 'd:reg, s:reg'): {'cost': '@cost 3',
                           'means': '\n'
                                    'if s == 0\n'
                                    '    zf = 1\n'
                                    '    d = undefined\n'
                                    'else\n'
                                    '    zf = 0\n'
                                    '    d = 63 - clz(s)\n'
                                    'end\n'
                                    'cf = undefined\n'
                                    'of = undefined\n'
                                    'sf = undefined\n'
                                    'af = undefined\n'
                                    'pf = undefined',
                           'props': ['@property bsr_word',
                                     '@given rdi, rsi',
                                     '@assume rsi != 0',
                                     '@when bsr rdi, rsi',
                                     '@ensure rdi == 63 - clz(old(rsi))',
                                     '@ensure rsi == old(rsi)'],
                           'says': []},
 ('bt', 'd:reg, s:reg'): {'cost': '@cost 1',
                          'means': '\n'
                                   'k = s & 63\n'
                                   'cf = lshr(d, k) & 1\n'
                                   'of = undefined\n'
                                   'sf = undefined\n'
                                   'af = undefined\n'
                                   'pf = undefined',
                          'props': ['@property extra_bt_64_reg',
                                    '@given rax, rcx, rdx',
                                    '@when bt rax, rcx',
                                    '@when setb dl',
                                    '@ensure rdx == (old(rdx) & -256) | ((old(rax) >> old(rcx)) & 1)'],
                          'says': []},
 ('btc', 'd:reg, s:reg'): {'cost': '@cost 1',
                           'means': '\n'
                                    'k = s & 63\n'
                                    'cf = lshr(d, k) & 1\n'
                                    'of = undefined\n'
                                    'sf = undefined\n'
                                    'af = undefined\n'
                                    'pf = undefined\n'
                                    'd = d ^ (1 << k)',
                           'props': ['@property btc_bit',
                                     '@given rdi, rsi',
                                     '@when btc rdi, rsi',
                                     '@ensure rdi == old(rdi) ^ ((1 << (old(rsi) & 63)))',
                                     '@ensure rsi == old(rsi)'],
                           'says': []},
 ('btr', 'd:reg, s:reg'): {'cost': '@cost 1',
                           'means': '\n'
                                    'k = s & 63\n'
                                    'cf = lshr(d, k) & 1\n'
                                    'of = undefined\n'
                                    'sf = undefined\n'
                                    'af = undefined\n'
                                    'pf = undefined\n'
                                    'd = d & ~(1 << k)',
                           'props': ['@property btr_bit',
                                     '@given rdi, rsi',
                                     '@when btr rdi, rsi',
                                     '@ensure rdi == old(rdi) & ((1 << (old(rsi) & 63)) ^ -1)',
                                     '@ensure rsi == old(rsi)'],
                           'says': []},
 ('bts', 'd:reg, s:reg'): {'cost': '@cost 1',
                           'means': '\n'
                                    'k = s & 63\n'
                                    'cf = lshr(d, k) & 1\n'
                                    'of = undefined\n'
                                    'sf = undefined\n'
                                    'af = undefined\n'
                                    'pf = undefined\n'
                                    'd = d | (1 << k)',
                           'props': ['@property bts_bit',
                                     '@given rdi, rsi',
                                     '@when bts rdi, rsi',
                                     '@ensure rdi == old(rdi) | ((1 << (old(rsi) & 63)))',
                                     '@ensure rsi == old(rsi)'],
                           'says': []},
 ('cdq', ''): {'cost': '@cost 1',
               'means': 'edx = sext(32, eax) >> 63',
               'props': ['@property extra_cdq',
                         '@given rax, rdx',
                         '@when cdq',
                         '@ensure rdx == asr(old(rax) << 32, 63) & 0xffffffff'],
               'says': []},
 ('cmova', 'd:reg, s:reg'): {'cost': '@cost 1',
                             'means': '\nif (cf | zf) == 0\n    d = s\nend',
                             'props': ['@property cmova_select',
                                       '@given rdi, rsi',
                                       '@when cmp rdi, rsi',
                                       '@when cmova rdi, rsi',
                                       '@ensure rdi == select(sltu(old(rsi), old(rdi)), old(rsi), old(rdi))',
                                       '@ensure rsi == old(rsi)'],
                             'says': []},
 ('cmovae', 'd:reg, s:reg'): {'cost': '@cost 1',
                              'means': '\nif cf == 0\n    d = s\nend',
                              'props': ['@property cmovae_select',
                                        '@given rdi, rsi',
                                        '@when cmp rdi, rsi',
                                        '@when cmovae rdi, rsi',
                                        '@ensure rdi == select((1 - sltu(old(rdi), old(rsi))), old(rsi), old(rdi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('cmovb', 'd:reg, s:reg'): {'cost': '@cost 1',
                             'means': '\nif cf\n    d = s\nend',
                             'props': ['@property cmovb_select',
                                       '@given rdi, rsi',
                                       '@when cmp rdi, rsi',
                                       '@when cmovb rdi, rsi',
                                       '@ensure rdi == select(sltu(old(rdi), old(rsi)), old(rsi), old(rdi))',
                                       '@ensure rsi == old(rsi)'],
                             'says': []},
 ('cmovbe', 'd:reg, s:reg'): {'cost': '@cost 1',
                              'means': '\nif (cf | zf) != 0\n    d = s\nend',
                              'props': ['@property cmovbe_select',
                                        '@given rdi, rsi',
                                        '@when cmp rdi, rsi',
                                        '@when cmovbe rdi, rsi',
                                        '@ensure rdi == select((1 - sltu(old(rsi), old(rdi))), old(rsi), old(rdi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('cmove', 'd:reg, s:reg'): {'cost': '@cost 1',
                             'means': '\nif zf\n    d = s\nend',
                             'props': ['@property cmove_select',
                                       '@given rdi, rsi',
                                       '@when cmp rdi, rsi',
                                       '@when cmove rdi, rsi',
                                       '@ensure rdi == select((1 - sltu(old(rdi), old(rsi)) - sltu(old(rsi), '
                                       'old(rdi))), old(rsi), old(rdi))',
                                       '@ensure rsi == old(rsi)'],
                             'says': []},
 ('cmovg', 'd:reg, s:reg'): {'cost': '@cost 1',
                             'means': '\nif (zf == 0) & (sf == of)\n    d = s\nend',
                             'props': ['@property cmovg_select',
                                       '@given rdi, rsi',
                                       '@when cmp rdi, rsi',
                                       '@when cmovg rdi, rsi',
                                       '@ensure rdi == select(slt(old(rsi), old(rdi)), old(rsi), old(rdi))',
                                       '@ensure rsi == old(rsi)'],
                             'says': []},
 ('cmovge', 'd:reg, s:reg'): {'cost': '@cost 1',
                              'means': '\nif sf == of\n    d = s\nend',
                              'props': ['@property cmovge_select',
                                        '@given rdi, rsi',
                                        '@when cmp rdi, rsi',
                                        '@when cmovge rdi, rsi',
                                        '@ensure rdi == select((1 - slt(old(rdi), old(rsi))), old(rsi), old(rdi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('cmovl', 'd:reg, s:reg'): {'cost': '@cost 1',
                             'means': '\nif sf != of\n    d = s\nend',
                             'props': ['@property cmovl_select',
                                       '@given rdi, rsi',
                                       '@when cmp rdi, rsi',
                                       '@when cmovl rdi, rsi',
                                       '@ensure rdi == select(slt(old(rdi), old(rsi)), old(rsi), old(rdi))',
                                       '@ensure rsi == old(rsi)'],
                             'says': []},
 ('cmovle', 'd:reg, s:reg'): {'cost': '@cost 1',
                              'means': '\nif (zf != 0) | (sf != of)\n    d = s\nend',
                              'props': ['@property cmovle_select',
                                        '@given rdi, rsi',
                                        '@when cmp rdi, rsi',
                                        '@when cmovle rdi, rsi',
                                        '@ensure rdi == select((1 - slt(old(rsi), old(rdi))), old(rsi), old(rdi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('cmovne', 'd:reg, s:reg'): {'cost': '@cost 1',
                              'means': '\nif zf == 0\n    d = s\nend',
                              'props': ['@property cmovne_select',
                                        '@given rdi, rsi',
                                        '@when cmp rdi, rsi',
                                        '@when cmovne rdi, rsi',
                                        '@ensure rdi == select((1 - (1 - sltu(old(rdi), old(rsi)) - sltu(old(rsi), '
                                        'old(rdi)))), old(rsi), old(rdi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('cqo', ''): {'cost': '@cost 1',
               'means': 'rdx = rax >> 63',
               'props': ['@property extra_cqo', '@given rax, rdx', '@when cqo', '@ensure rdx == asr(old(rax), 63)'],
               'says': []},
 ('cvtsi2sd', 'd:xmm, s:reg'): {'cost': '@cost 5',
                                'means': '\n'
                                         'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                         'd = i2f(64, s, 64, 1, rm)\n'
                                         'e = fexc(i2f(64, s, 64, 1, rm))\n'
                                         'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & '
                                         '1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)',
                                'props': ['@property extra_cvtsi2sd concrete-x64',
                                          '@given rax',
                                          '@when cvtsi2sd xmm1, rax',
                                          '@when movq rax, xmm1',
                                          '@ensure rax == fp_from_int(64, 0, 64, 1, old(rax))'],
                                'says': []},
 ('cvttsd2si', 'd:reg, s:xmm'): {'cost': '@cost 5',
                                 'means': '\n'
                                          'e = fexc(f2i(64, s, 64, 1, 1))\n'
                                          'if e & 16\n'
                                          '    r = 0x8000000000000000\n'
                                          'else\n'
                                          '    r = f2i(64, s, 64, 1, 1)\n'
                                          'end\n'
                                          'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & '
                                          '1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                          'd = r',
                                 'props': ['@property extra_cvttsd2si concrete-x64',
                                           '@given rax',
                                           '@when movq xmm1, rax',
                                           '@when cvttsd2si rax, xmm1',
                                           '@ensure rax == fp_to_x64(64, 1, 64, 1, old(rax))'],
                                 'says': []},
 ('div', 's:reg'): {'cost': '@cost 20 uops=32',
                    'means': '\n'
                             'if (s == 0) | !ult(rdx, s)\n'
                             '    trap "divide"\n'
                             'end\n'
                             'q = udiv128(rdx, rax, s)\n'
                             'm = urem128(rdx, rax, s)\n'
                             'cf = undefined\n'
                             'of = undefined\n'
                             'sf = undefined\n'
                             'zf = undefined\n'
                             'af = undefined\n'
                             'pf = undefined\n'
                             'rax = q\n'
                             'rdx = m',
                    'props': ['@clobbers rax, rdx',
                              '@property divide',
                              '@given rax, rdx, rsi',
                              '@assume rsi != 0',
                              '@when xor rdx, rdx',
                              '@when div rsi',
                              '@ensure rax == udiv(old(rax), old(rsi))',
                              '@ensure rdx == urem(old(rax), old(rsi))',
                              '@ensure rsi == old(rsi)',
                              '@property zero_trap',
                              '@given rax, rdx, rsi',
                              '@assume rsi == 0',
                              '@when div rsi',
                              '@trap divide'],
                    'says': ['@says "unsigned divide RDX:RAX by s -> quotient RAX, remainder RDX"']},
 ('divpd', 'd:xmm, s:xmm'): {'cost': '@cost 15',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'ah = xmmh[idx(d)]\n'
                                      'bh = xmmh[idx(s)]\n'
                                      'if fisnan(64, d) | fisnan(64, s)\n'
                                      '    if fisnan(64, d)\n'
                                      '        r = d | 0x8000000000000\n'
                                      '    else\n'
                                      '        r = s | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fdiv(64, d, s, rm)\n'
                                      '    if fisnan(64, r)\n'
                                      '        r = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fdiv(64, d, s, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'if fisnan(64, ah) | fisnan(64, bh)\n'
                                      '    if fisnan(64, ah)\n'
                                      '        rh = ah | 0x8000000000000\n'
                                      '    else\n'
                                      '        rh = bh | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    rh = fdiv(64, ah, bh, rm)\n'
                                      '    if fisnan(64, rh)\n'
                                      '        rh = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'eh = fexc(fdiv(64, ah, bh, rm))\n'
                                      'mxcsr = mxcsr | (lshr(eh, 4) & 1) | ((lshr(eh, 3) & 1) << 2) | ((lshr(eh, 2) & '
                                      '1) << 3) | ((lshr(eh, 1) & 1) << 4) | ((eh & 1) << 5)\n'
                                      'd = r\n'
                                      'xmmh[idx(d)] = rh',
                             'props': ['@property extra_divpd concrete-x64',
                                       '@given rax, rcx',
                                       '@memory rdx pair',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when lea r10, [rdx + 8]',
                                       '@when movhps xmm1, [rdx]',
                                       '@when movhps xmm2, [r10]',
                                       '@when divpd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@when movhps [rdx], xmm1',
                                       '@ensure fp_canon(64, mem1) == fp_div(64, 0, old(mem1), old(mem2))',
                                       '@ensure fp_canon(64, rax) == fp_div(64, 0, old(rax), old(rcx))'],
                             'says': []},
 ('divsd', 'd:xmm, s:xmm'): {'cost': '@cost 15',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'if fisnan(64, d) | fisnan(64, s)\n'
                                      '    if fisnan(64, d)\n'
                                      '        r = d | 0x8000000000000\n'
                                      '    else\n'
                                      '        r = s | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fdiv(64, d, s, rm)\n'
                                      '    if fisnan(64, r)\n'
                                      '        r = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fdiv(64, d, s, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'd = r',
                             'props': ['@property extra_divsd concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when divsd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(64, rax) == fp_div(64, 0, old(rax), old(rcx))'],
                             'says': []},
 ('divss', 'd:xmm, s:xmm'): {'cost': '@cost 10',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'a = d & 0xFFFFFFFF\n'
                                      'b = s & 0xFFFFFFFF\n'
                                      'if fisnan(32, a) | fisnan(32, b)\n'
                                      '    if fisnan(32, a)\n'
                                      '        r = a | 0x400000\n'
                                      '    else\n'
                                      '        r = b | 0x400000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fdiv(32, a, b, rm)\n'
                                      '    if fisnan(32, r)\n'
                                      '        r = 0xFFC00000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fdiv(32, a, b, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'd = (d & 0xFFFFFFFF00000000) | (r & 0xFFFFFFFF)',
                             'props': ['@property extra_divss concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when divss xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(32, rax) == fp_div(32, 0, old(rax), old(rcx)) | (old(rax) & '
                                       '0xffffffff00000000)'],
                             'says': []},
 ('ja', 't'): {'cost': '@cost 1',
               'means': '\nif (cf | zf) == 0\n    pc = t\nend',
               'props': ['@property branch_ja',
                         '@given rax, rcx',
                         '@exit taken',
                         '@when cmp rax, rcx',
                         '@when ja taken',
                         '@ensure taken == (1 ^ sltu(old(rcx), old(rax))) ^ 1'],
               'says': []},
 ('jae', 't'): {'cost': '@cost 1',
                'means': '\nif cf == 0\n    pc = t\nend',
                'props': ['@property branch_jae',
                          '@given rax, rcx',
                          '@exit taken',
                          '@when cmp rax, rcx',
                          '@when jae taken',
                          '@ensure taken == sltu(old(rax), old(rcx)) ^ 1'],
                'says': []},
 ('jb', 't'): {'cost': '@cost 1',
               'means': '\nif cf\n    pc = t\nend',
               'props': ['@property branch_jb',
                         '@given rax, rcx',
                         '@exit taken',
                         '@when cmp rax, rcx',
                         '@when jb taken',
                         '@ensure taken == sltu(old(rax), old(rcx))'],
               'says': []},
 ('jbe', 't'): {'cost': '@cost 1',
                'means': '\nif (cf | zf) != 0\n    pc = t\nend',
                'props': ['@property branch_jbe',
                          '@given rax, rcx',
                          '@exit taken',
                          '@when cmp rax, rcx',
                          '@when jbe taken',
                          '@ensure taken == (1 ^ sltu(old(rcx), old(rax)))'],
                'says': []},
 ('je', 't'): {'cost': '@cost 1',
               'means': '\nif zf\n    pc = t\nend',
               'props': ['@property branch_je',
                         '@given rax, rcx',
                         '@exit taken',
                         '@when cmp rax, rcx',
                         '@when je taken',
                         '@ensure taken == select((old(rax) - old(rcx)), 0, 1)'],
               'says': []},
 ('jg', 't'): {'cost': '@cost 1',
               'means': '\nif (zf == 0) & (sf == of)\n    pc = t\nend',
               'props': ['@property branch_jg',
                         '@given rax, rcx',
                         '@exit taken',
                         '@when cmp rax, rcx',
                         '@when jg taken',
                         '@ensure taken == (1 ^ slt(old(rcx), old(rax))) ^ 1'],
               'says': []},
 ('jge', 't'): {'cost': '@cost 1',
                'means': '\nif sf == of\n    pc = t\nend',
                'props': ['@property branch_jge',
                          '@given rax, rcx',
                          '@exit taken',
                          '@when cmp rax, rcx',
                          '@when jge taken',
                          '@ensure taken == slt(old(rax), old(rcx)) ^ 1'],
                'says': []},
 ('jl', 't'): {'cost': '@cost 1',
               'means': '\nif sf != of\n    pc = t\nend',
               'props': ['@property branch_jl',
                         '@given rax, rcx',
                         '@exit taken',
                         '@when cmp rax, rcx',
                         '@when jl taken',
                         '@ensure taken == slt(old(rax), old(rcx))'],
               'says': []},
 ('jle', 't'): {'cost': '@cost 1',
                'means': '\nif (zf != 0) | (sf != of)\n    pc = t\nend',
                'props': ['@property branch_jle',
                          '@given rax, rcx',
                          '@exit taken',
                          '@when cmp rax, rcx',
                          '@when jle taken',
                          '@ensure taken == (1 ^ slt(old(rcx), old(rax)))'],
                'says': []},
 ('jne', 't'): {'cost': '@cost 1',
                'means': '\nif zf == 0\n    pc = t\nend',
                'props': ['@property branch_jne',
                          '@given rax, rcx',
                          '@exit taken',
                          '@when cmp rax, rcx',
                          '@when jne taken',
                          '@ensure taken == select((old(rax) - old(rcx)), 0, 1) ^ 1'],
                'says': []},
 ('jno', 't'): {'cost': '@cost 1',
                'means': '\nif of == 0\n    pc = t\nend',
                'props': ['@property branch_jno',
                          '@given rax, rcx',
                          '@exit taken',
                          '@when cmp rax, rcx',
                          '@when jno taken',
                          '@ensure taken == (((old(rax) ^ old(rcx)) & (old(rax) ^ (old(rax) - old(rcx)))) >> 63) ^ 1'],
                'says': []},
 ('jnp', 't'): {'cost': '@cost 1',
                'means': '\nif pf == 0\n    pc = t\nend',
                'props': ['@property branch_jnp',
                          '@given rax, rcx',
                          '@exit taken',
                          '@when cmp rax, rcx',
                          '@when jnp taken',
                          '@ensure taken == (1 ^ (popcount((old(rax) - old(rcx)) & 255) & 1)) ^ 1'],
                'says': []},
 ('jns', 't'): {'cost': '@cost 1',
                'means': '\nif sf == 0\n    pc = t\nend',
                'props': ['@property branch_jns',
                          '@given rax, rcx',
                          '@exit taken',
                          '@when cmp rax, rcx',
                          '@when jns taken',
                          '@ensure taken == ((old(rax) - old(rcx)) >> 63) ^ 1'],
                'says': []},
 ('jo', 't'): {'cost': '@cost 1',
               'means': '\nif of\n    pc = t\nend',
               'props': ['@property branch_jo',
                         '@given rax, rcx',
                         '@exit taken',
                         '@when cmp rax, rcx',
                         '@when jo taken',
                         '@ensure taken == (((old(rax) ^ old(rcx)) & (old(rax) ^ (old(rax) - old(rcx)))) >> 63)'],
               'says': []},
 ('jp', 't'): {'cost': '@cost 1',
               'means': '\nif pf\n    pc = t\nend',
               'props': ['@property branch_jp',
                         '@given rax, rcx',
                         '@exit taken',
                         '@when cmp rax, rcx',
                         '@when jp taken',
                         '@ensure taken == (1 ^ (popcount((old(rax) - old(rcx)) & 255) & 1))'],
               'says': []},
 ('js', 't'): {'cost': '@cost 1',
               'means': '\nif sf\n    pc = t\nend',
               'props': ['@property branch_js',
                         '@given rax, rcx',
                         '@exit taken',
                         '@when cmp rax, rcx',
                         '@when js taken',
                         '@ensure taken == ((old(rax) - old(rcx)) >> 63)'],
               'says': []},
 ('lfence', ''): {'cost': '@cost 2',
                  'means': 'pc = pc.next',
                  'props': ['@property control_lfence',
                            '@given rax',
                            '@encoding 0faee8',
                            '@when lfence',
                            '@ensure rax == old(rax)'],
                  'says': []},
 ('maxsd', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'if flt(64, s, d)\n'
                                      '    r = d\n'
                                      'else\n'
                                      '    r = s\n'
                                      'end\n'
                                      'e = fexc(flt(64, d, s))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'd = r',
                             'props': ['@property extra_maxsd concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when maxsd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure rax == fp_x86_max(64, 0, old(rax), old(rcx))'],
                             'says': []},
 ('mfence', ''): {'cost': '@cost 3',
                  'means': 'pc = pc.next',
                  'props': ['@property control_mfence',
                            '@given rax',
                            '@encoding 0faef0',
                            '@when mfence',
                            '@ensure rax == old(rax)'],
                  'says': []},
 ('minsd', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'if flt(64, d, s)\n'
                                      '    r = d\n'
                                      'else\n'
                                      '    r = s\n'
                                      'end\n'
                                      'e = fexc(flt(64, d, s))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'd = r',
                             'props': ['@property extra_minsd concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when minsd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure rax == fp_x86_min(64, 0, old(rax), old(rcx))'],
                             'says': []},
 ('mulpd', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'ah = xmmh[idx(d)]\n'
                                      'bh = xmmh[idx(s)]\n'
                                      'if fisnan(64, d) | fisnan(64, s)\n'
                                      '    if fisnan(64, d)\n'
                                      '        r = d | 0x8000000000000\n'
                                      '    else\n'
                                      '        r = s | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fmul(64, d, s, rm)\n'
                                      '    if fisnan(64, r)\n'
                                      '        r = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fmul(64, d, s, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'if fisnan(64, ah) | fisnan(64, bh)\n'
                                      '    if fisnan(64, ah)\n'
                                      '        rh = ah | 0x8000000000000\n'
                                      '    else\n'
                                      '        rh = bh | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    rh = fmul(64, ah, bh, rm)\n'
                                      '    if fisnan(64, rh)\n'
                                      '        rh = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'eh = fexc(fmul(64, ah, bh, rm))\n'
                                      'mxcsr = mxcsr | (lshr(eh, 4) & 1) | ((lshr(eh, 3) & 1) << 2) | ((lshr(eh, 2) & '
                                      '1) << 3) | ((lshr(eh, 1) & 1) << 4) | ((eh & 1) << 5)\n'
                                      'd = r\n'
                                      'xmmh[idx(d)] = rh',
                             'props': ['@property extra_mulpd concrete-x64',
                                       '@given rax, rcx',
                                       '@memory rdx pair',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when lea r10, [rdx + 8]',
                                       '@when movhps xmm1, [rdx]',
                                       '@when movhps xmm2, [r10]',
                                       '@when mulpd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@when movhps [rdx], xmm1',
                                       '@ensure fp_canon(64, mem1) == fp_mul(64, 0, old(mem1), old(mem2))',
                                       '@ensure fp_canon(64, rax) == fp_mul(64, 0, old(rax), old(rcx))'],
                             'says': []},
 ('mulsd', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'if fisnan(64, d) | fisnan(64, s)\n'
                                      '    if fisnan(64, d)\n'
                                      '        r = d | 0x8000000000000\n'
                                      '    else\n'
                                      '        r = s | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fmul(64, d, s, rm)\n'
                                      '    if fisnan(64, r)\n'
                                      '        r = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fmul(64, d, s, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'd = r',
                             'props': ['@property extra_mulsd concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when mulsd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(64, rax) == fp_mul(64, 0, old(rax), old(rcx))'],
                             'says': []},
 ('mulss', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'a = d & 0xFFFFFFFF\n'
                                      'b = s & 0xFFFFFFFF\n'
                                      'if fisnan(32, a) | fisnan(32, b)\n'
                                      '    if fisnan(32, a)\n'
                                      '        r = a | 0x400000\n'
                                      '    else\n'
                                      '        r = b | 0x400000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fmul(32, a, b, rm)\n'
                                      '    if fisnan(32, r)\n'
                                      '        r = 0xFFC00000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fmul(32, a, b, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'd = (d & 0xFFFFFFFF00000000) | (r & 0xFFFFFFFF)',
                             'props': ['@property extra_mulss concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when mulss xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(32, rax) == fp_mul(32, 0, old(rax), old(rcx)) | (old(rax) & '
                                       '0xffffffff00000000)'],
                             'says': []},
 ('neg', 'd:reg'): {'cost': '@cost 1',
                    'means': '\n'
                             'a = d\n'
                             'r = -a\n'
                             'cf = a != 0\n'
                             'of = a == 0x8000000000000000\n'
                             'af = lshr(a ^ r, 4) & 1\n'
                             'sf = lshr(r, 63) & 1\n'
                             'zf = r == 0\n'
                             'pf = (cpop(r & 255) & 1) == 0\n'
                             'd = r',
                    'props': ['@property negate', '@given rdi', '@when neg rdi', '@ensure rdi == -old(rdi)'],
                    'says': []},
 ('nop', ''): {'cost': '@cost 1',
               'means': 'pc = pc.next',
               'props': ['@property control_nop', '@given rax', '@encoding 90', '@when nop', '@ensure rax == old(rax)'],
               'says': []},
 ('not', 'd:reg'): {'cost': '@cost 1',
                    'means': 'd = ~d',
                    'props': ['@property complement', '@given rdi', '@when not rdi', '@ensure rdi == old(rdi) ^ -1'],
                    'says': []},
 ('orpd', 'd:xmm, s:xmm'): {'cost': '@cost 1',
                            'means': '\nd = d | s\nxmmh[idx(d)] = xmmh[idx(d)] | xmmh[idx(s)]',
                            'props': ['@property orpd_bits',
                                      '@given r8, r9',
                                      '@when movq xmm15, r8',
                                      '@when movq xmm1, r9',
                                      '@when orpd xmm15, xmm1',
                                      '@when movq r8, xmm15',
                                      '@ensure r8 == old(r8) | old(r9)',
                                      '@ensure r9 == old(r9)'],
                            'says': []},
 ('popcnt', 'd:reg, s:reg'): {'cost': '@cost 3',
                              'means': '\nzf = s == 0\ncf = 0\nof = 0\nsf = 0\naf = 0\npf = 0\nd = cpop(s)',
                              'props': ['@property popcnt_word',
                                        '@given rdi, rsi',
                                        '@when popcnt rdi, rsi',
                                        '@ensure rdi == popcount(old(rsi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('ret', ''): {'cost': '@cost 5',
               'means': '\nn = load(8, rsp)\nrsp = rsp + 8\npc = n',
               'props': ['@property encoding_ret bytes', '@when ret', '@ensure size == 1', '@ensure little == 0xc3'],
               'says': []},
 ('rol', 'd:reg, n'): {'cost': '@cost 1',
                       'means': '\n'
                                'c = n & 63\n'
                                'if c != 0\n'
                                '    r = (d << c) | lshr(d, 64 - c)\n'
                                '    cf = r & 1\n'
                                '    if c == 1\n'
                                '        of = lshr(r, 63) ^ cf\n'
                                '    else\n'
                                '        of = undefined\n'
                                '    end\n'
                                '    d = r\n'
                                'end',
                       'props': ['@property rol_word',
                                 '@given rdi',
                                 '@when rol rdi, 63',
                                 '@ensure rdi == (old(rdi) >> 1) | (old(rdi) << 63)'],
                       'says': []},
 ('ror', 'd:reg, n'): {'cost': '@cost 1',
                       'means': '\n'
                                'c = n & 63\n'
                                'if c != 0\n'
                                '    r = lshr(d, c) | (d << (64 - c))\n'
                                '    cf = lshr(r, 63)\n'
                                '    if c == 1\n'
                                '        of = (lshr(r, 63) ^ lshr(r, 62)) & 1\n'
                                '    else\n'
                                '        of = undefined\n'
                                '    end\n'
                                '    d = r\n'
                                'end',
                       'props': ['@property ror_word',
                                 '@given rdi',
                                 '@when ror rdi, 1',
                                 '@ensure rdi == (old(rdi) >> 1) | (old(rdi) << 63)'],
                       'says': []},
 ('seta', 'd:reg8'): {'cost': '@cost 1',
                      'means': '\nif (cf | zf) == 0\n    d = 1\nelse\n    d = 0\nend',
                      'props': ['@property seta_byte',
                                '@given rdi, rsi',
                                '@when cmp rdi, rsi',
                                '@when seta dil',
                                '@ensure rdi == (old(rdi) & -256) | sltu(old(rsi), old(rdi))',
                                '@ensure rsi == old(rsi)'],
                      'says': []},
 ('setae', 'd:reg8'): {'cost': '@cost 1',
                       'means': '\nif cf == 0\n    d = 1\nelse\n    d = 0\nend',
                       'props': ['@property setae_byte',
                                 '@given rdi, rsi',
                                 '@when cmp rdi, rsi',
                                 '@when setae dil',
                                 '@ensure rdi == (old(rdi) & -256) | (1 - sltu(old(rdi), old(rsi)))',
                                 '@ensure rsi == old(rsi)'],
                       'says': []},
 ('setb', 'd:reg8'): {'cost': '@cost 1',
                      'means': '\nif cf\n    d = 1\nelse\n    d = 0\nend',
                      'props': ['@property setb_byte',
                                '@given rdi, rsi',
                                '@when cmp rdi, rsi',
                                '@when setb dil',
                                '@ensure rdi == (old(rdi) & -256) | sltu(old(rdi), old(rsi))',
                                '@ensure rsi == old(rsi)'],
                      'says': []},
 ('setbe', 'd:reg8'): {'cost': '@cost 1',
                       'means': '\nif (cf | zf) != 0\n    d = 1\nelse\n    d = 0\nend',
                       'props': ['@property setbe_byte',
                                 '@given rdi, rsi',
                                 '@when cmp rdi, rsi',
                                 '@when setbe dil',
                                 '@ensure rdi == (old(rdi) & -256) | (1 - sltu(old(rsi), old(rdi)))',
                                 '@ensure rsi == old(rsi)'],
                       'says': []},
 ('sete', 'd:reg8'): {'cost': '@cost 1',
                      'means': '\nif zf\n    d = 1\nelse\n    d = 0\nend',
                      'props': ['@property sete_byte',
                                '@given rdi, rsi',
                                '@when cmp rdi, rsi',
                                '@when sete dil',
                                '@ensure rdi == (old(rdi) & -256) | (1 - sltu(old(rdi), old(rsi)) - sltu(old(rsi), '
                                'old(rdi)))',
                                '@ensure rsi == old(rsi)'],
                      'says': []},
 ('setg', 'd:reg8'): {'cost': '@cost 1',
                      'means': '\nif (zf == 0) & (sf == of)\n    d = 1\nelse\n    d = 0\nend',
                      'props': ['@property setg_byte',
                                '@given rdi, rsi',
                                '@when cmp rdi, rsi',
                                '@when setg dil',
                                '@ensure rdi == (old(rdi) & -256) | slt(old(rsi), old(rdi))',
                                '@ensure rsi == old(rsi)'],
                      'says': []},
 ('setge', 'd:reg8'): {'cost': '@cost 1',
                       'means': '\nif sf == of\n    d = 1\nelse\n    d = 0\nend',
                       'props': ['@property setge_byte',
                                 '@given rdi, rsi',
                                 '@when cmp rdi, rsi',
                                 '@when setge dil',
                                 '@ensure rdi == (old(rdi) & -256) | (1 - slt(old(rdi), old(rsi)))',
                                 '@ensure rsi == old(rsi)'],
                       'says': []},
 ('setl', 'd:reg8'): {'cost': '@cost 1',
                      'means': '\nif sf != of\n    d = 1\nelse\n    d = 0\nend',
                      'props': ['@property setl_byte',
                                '@given rdi, rsi',
                                '@when cmp rdi, rsi',
                                '@when setl dil',
                                '@ensure rdi == (old(rdi) & -256) | slt(old(rdi), old(rsi))',
                                '@ensure rsi == old(rsi)'],
                      'says': []},
 ('setle', 'd:reg8'): {'cost': '@cost 1',
                       'means': '\nif (zf != 0) | (sf != of)\n    d = 1\nelse\n    d = 0\nend',
                       'props': ['@property setle_byte',
                                 '@given rdi, rsi',
                                 '@when cmp rdi, rsi',
                                 '@when setle dil',
                                 '@ensure rdi == (old(rdi) & -256) | (1 - slt(old(rsi), old(rdi)))',
                                 '@ensure rsi == old(rsi)'],
                       'says': []},
 ('setne', 'd:reg8'): {'cost': '@cost 1',
                       'means': '\nif zf == 0\n    d = 1\nelse\n    d = 0\nend',
                       'props': ['@property setne_byte',
                                 '@given rdi, rsi',
                                 '@when cmp rdi, rsi',
                                 '@when setne dil',
                                 '@ensure rdi == (old(rdi) & -256) | (1 - (1 - sltu(old(rdi), old(rsi)) - '
                                 'sltu(old(rsi), old(rdi))))',
                                 '@ensure rsi == old(rsi)'],
                       'says': []},
 ('sfence', ''): {'cost': '@cost 2',
                  'means': 'pc = pc.next',
                  'props': ['@property control_sfence',
                            '@given rax',
                            '@encoding 0faef8',
                            '@when sfence',
                            '@ensure rax == old(rax)'],
                  'says': []},
 ('sqrtsd', 'd:xmm, s:xmm'): {'cost': '@cost 15',
                              'means': '\n'
                                       'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                       'if fisnan(64, s)\n'
                                       '    r = s | 0x8000000000000\n'
                                       'else\n'
                                       '    r = fsqrt(64, s, rm)\n'
                                       '    if fisnan(64, r)\n'
                                       '        r = 0xFFF8000000000000\n'
                                       '    end\n'
                                       'end\n'
                                       'e = fexc(fsqrt(64, s, rm))\n'
                                       'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                       '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                       'd = r',
                              'props': ['@property extra_sqrtsd concrete-x64',
                                        '@given rax, rcx',
                                        '@when movq xmm1, rax',
                                        '@when movq xmm2, rcx',
                                        '@when sqrtsd xmm1, xmm1',
                                        '@when movq rax, xmm1',
                                        '@ensure fp_canon(64, rax) == fp_sqrt(64, 0, old(rax))'],
                              'says': []},
 ('sqrtss', 'd:xmm, s:xmm'): {'cost': '@cost 10',
                              'means': '\n'
                                       'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                       'a = d & 0xFFFFFFFF\n'
                                       'b = s & 0xFFFFFFFF\n'
                                       'if fisnan(32, b)\n'
                                       '    r = b | 0x400000\n'
                                       'else\n'
                                       '    r = fsqrt(32, b, rm)\n'
                                       '    if fisnan(32, r)\n'
                                       '        r = 0xFFC00000\n'
                                       '    end\n'
                                       'end\n'
                                       'e = fexc(fsqrt(32, b, rm))\n'
                                       'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                       '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                       'd = (d & 0xFFFFFFFF00000000) | (r & 0xFFFFFFFF)',
                              'props': ['@property extra_sqrtss concrete-x64',
                                        '@given rax, rcx',
                                        '@when movq xmm1, rax',
                                        '@when movq xmm2, rcx',
                                        '@when sqrtss xmm1, xmm1',
                                        '@when movq rax, xmm1',
                                        '@ensure fp_canon(32, rax) == fp_sqrt(32, 0, old(rax)) | (old(rax) & '
                                        '0xffffffff00000000)'],
                              'says': []},
 ('subpd', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'ah = xmmh[idx(d)]\n'
                                      'bh = xmmh[idx(s)]\n'
                                      'if fisnan(64, d) | fisnan(64, s)\n'
                                      '    if fisnan(64, d)\n'
                                      '        r = d | 0x8000000000000\n'
                                      '    else\n'
                                      '        r = s | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fsub(64, d, s, rm)\n'
                                      '    if fisnan(64, r)\n'
                                      '        r = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fsub(64, d, s, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'if fisnan(64, ah) | fisnan(64, bh)\n'
                                      '    if fisnan(64, ah)\n'
                                      '        rh = ah | 0x8000000000000\n'
                                      '    else\n'
                                      '        rh = bh | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    rh = fsub(64, ah, bh, rm)\n'
                                      '    if fisnan(64, rh)\n'
                                      '        rh = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'eh = fexc(fsub(64, ah, bh, rm))\n'
                                      'mxcsr = mxcsr | (lshr(eh, 4) & 1) | ((lshr(eh, 3) & 1) << 2) | ((lshr(eh, 2) & '
                                      '1) << 3) | ((lshr(eh, 1) & 1) << 4) | ((eh & 1) << 5)\n'
                                      'd = r\n'
                                      'xmmh[idx(d)] = rh',
                             'props': ['@property extra_subpd concrete-x64',
                                       '@given rax, rcx',
                                       '@memory rdx pair',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when lea r10, [rdx + 8]',
                                       '@when movhps xmm1, [rdx]',
                                       '@when movhps xmm2, [r10]',
                                       '@when subpd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@when movhps [rdx], xmm1',
                                       '@ensure fp_canon(64, mem1) == fp_sub(64, 0, old(mem1), old(mem2))',
                                       '@ensure fp_canon(64, rax) == fp_sub(64, 0, old(rax), old(rcx))'],
                             'says': []},
 ('subsd', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'if fisnan(64, d) | fisnan(64, s)\n'
                                      '    if fisnan(64, d)\n'
                                      '        r = d | 0x8000000000000\n'
                                      '    else\n'
                                      '        r = s | 0x8000000000000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fsub(64, d, s, rm)\n'
                                      '    if fisnan(64, r)\n'
                                      '        r = 0xFFF8000000000000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fsub(64, d, s, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'd = r',
                             'props': ['@property extra_subsd concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when subsd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(64, rax) == fp_sub(64, 0, old(rax), old(rcx))'],
                             'says': []},
 ('subss', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                      'a = d & 0xFFFFFFFF\n'
                                      'b = s & 0xFFFFFFFF\n'
                                      'if fisnan(32, a) | fisnan(32, b)\n'
                                      '    if fisnan(32, a)\n'
                                      '        r = a | 0x400000\n'
                                      '    else\n'
                                      '        r = b | 0x400000\n'
                                      '    end\n'
                                      'else\n'
                                      '    r = fsub(32, a, b, rm)\n'
                                      '    if fisnan(32, r)\n'
                                      '        r = 0xFFC00000\n'
                                      '    end\n'
                                      'end\n'
                                      'e = fexc(fsub(32, a, b, rm))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & 1) '
                                      '<< 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)\n'
                                      'd = (d & 0xFFFFFFFF00000000) | (r & 0xFFFFFFFF)',
                             'props': ['@property extra_subss concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when subss xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(32, rax) == fp_sub(32, 0, old(rax), old(rcx)) | (old(rax) & '
                                       '0xffffffff00000000)'],
                             'says': []},
 ('syscall', ''): {'cost': None,
                   'means': 'trap "syscall"',
                   'props': ['@property encoding_syscall bytes',
                             '@when syscall',
                             '@ensure size == 2',
                             '@ensure little == 0x050f'],
                   'says': []},
 ('ucomisd', 'd:xmm, s:xmm'): {'cost': '@cost 2',
                               'means': '\n'
                                        'a = d\n'
                                        'b = s\n'
                                        'if fisnan(64, a) | fisnan(64, b)\n'
                                        '    zf = 1\n'
                                        '    pf = 1\n'
                                        '    cf = 1\n'
                                        'else\n'
                                        '    zf = feq(64, a, b)\n'
                                        '    pf = 0\n'
                                        '    cf = flt(64, a, b)\n'
                                        'end\n'
                                        'of = 0\n'
                                        'sf = 0\n'
                                        'af = 0\n'
                                        'e = fexc(feq(64, a, b))\n'
                                        'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & '
                                        '1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)',
                               'props': ['@property extra_ucomisd concrete-x64',
                                         '@given rax, rcx, rdx',
                                         '@when movq xmm1, rax',
                                         '@when movq xmm2, rcx',
                                         '@when ucomisd xmm1, xmm2',
                                         '@when setp dl',
                                         '@ensure rdx == (old(rdx) & -256) | fp_unordered(64, 0, old(rax), old(rcx))'],
                               'says': []},
 ('ucomiss', 'd:xmm, s:xmm'): {'cost': '@cost 2',
                               'means': '\n'
                                        'a = d & 0xFFFFFFFF\n'
                                        'b = s & 0xFFFFFFFF\n'
                                        'if fisnan(32, a) | fisnan(32, b)\n'
                                        '    zf = 1\n'
                                        '    pf = 1\n'
                                        '    cf = 1\n'
                                        'else\n'
                                        '    zf = feq(32, a, b)\n'
                                        '    pf = 0\n'
                                        '    cf = flt(32, a, b)\n'
                                        'end\n'
                                        'of = 0\n'
                                        'sf = 0\n'
                                        'af = 0\n'
                                        'e = fexc(feq(32, a, b))\n'
                                        'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) | ((lshr(e, 2) & '
                                        '1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & 1) << 5)',
                               'props': ['@property extra_ucomiss concrete-x64',
                                         '@given rax, rcx, rdx',
                                         '@when movq xmm1, rax',
                                         '@when movq xmm2, rcx',
                                         '@when ucomiss xmm1, xmm2',
                                         '@when setp dl',
                                         '@ensure rdx == (old(rdx) & -256) | fp_unordered(32, 0, old(rax), old(rcx))'],
                               'says': []},
 ('ud2', ''): {'cost': None,
               'means': 'trap "illegal"',
               'props': ['@property control_ud2', '@given rax', '@encoding 0f0b', '@when ud2', '@trap illegal'],
               'says': []},
 ('xorpd', 'd:xmm, s:xmm'): {'cost': '@cost 1',
                             'means': '\nd = d ^ s\nxmmh[idx(d)] = xmmh[idx(d)] ^ xmmh[idx(s)]',
                             'props': ['@property xorpd_bits',
                                       '@given r8, r9',
                                       '@when movq xmm15, r8',
                                       '@when movq xmm1, r9',
                                       '@when xorpd xmm15, xmm1',
                                       '@when movq r8, xmm15',
                                       '@ensure r8 == old(r8) ^ old(r9)',
                                       '@ensure r9 == old(r9)'],
                             'says': []}}


WASM_CORE_META = {('block', 't'): {'props': ['@property record_block bytes',
                            '@operand ty in 64, 127, 126, 125, 124',
                            '@when block ty',
                            '@ensure wasm_bytes("block", ty) == 1'],
                  'says': []},
 ('br', 'n'): {'props': ['@property br bytes',
                         '@given n:u32',
                         '@when br n',
                         '@ensure size <= 6',
                         '@ensure byte(0) == 12',
                         '@ensure uleb_at(1) == old(n)'],
               'says': []},
 ('br_if', 'n'): {'props': ['@property br_if bytes',
                            '@given n:u32',
                            '@when br_if n',
                            '@ensure size <= 6',
                            '@ensure byte(0) == 13',
                            '@ensure uleb_at(1) == old(n)'],
                  'says': []},
 ('call_indirect', 'ty, tbl'): {'props': ['@property record_call_indirect bytes',
                                          '@given ty:u32, tbl:u32',
                                          '@when call_indirect ty, tbl',
                                          '@ensure wasm_bytes("call_indirect", old(ty), old(tbl)) == 1'],
                                'says': []},
 ('drop', ''): {'props': ['@property record_drop bytes', '@when drop', '@ensure wasm_bytes("drop") == 1'], 'says': []},
 ('global.get', 'n'): {'props': ['@property global_get bytes',
                                 '@given n:u32',
                                 '@when global.get n',
                                 '@ensure size <= 6',
                                 '@ensure byte(0) == 35',
                                 '@ensure uleb_at(1) == old(n)'],
                       'says': []},
 ('global.set', 'n'): {'props': ['@property global_set bytes',
                                 '@given n:u32',
                                 '@when global.set n',
                                 '@ensure size <= 6',
                                 '@ensure byte(0) == 36',
                                 '@ensure uleb_at(1) == old(n)'],
                       'says': []},
 ('i32.add', ''): {'props': ['@property record_i32_add bytes',
                             '@when i32.add',
                             '@ensure wasm_bytes("i32.add") == 1',
                             '@property run_i32_add wasm-vm',
                             '@given a0, b0',
                             '@when i32.add',
                             '@ensure result("add", 32)'],
                   'says': []},
 ('i32.and', ''): {'props': ['@property record_i32_and bytes',
                             '@when i32.and',
                             '@ensure wasm_bytes("i32.and") == 1',
                             '@property run_i32_and wasm-vm',
                             '@given a0, b0',
                             '@when i32.and',
                             '@ensure result("and", 32)'],
                   'says': []},
 ('i32.clz', ''): {'props': ['@property record_i32_clz bytes',
                             '@when i32.clz',
                             '@ensure wasm_bytes("i32.clz") == 1',
                             '@property run_i32_clz wasm-vm',
                             '@given a0, b0',
                             '@when i32.clz',
                             '@ensure result("clz", 32)'],
                   'says': []},
 ('i32.const', 'n'): {'props': ['@property i32_const bytes',
                                '@given n:u32',
                                '@when i32.const n - 2147483648',
                                '@ensure size <= 6',
                                '@ensure byte(0) == 65',
                                '@ensure sleb_at(1) == old(n) - 2147483648'],
                      'says': []},
 ('i32.ctz', ''): {'props': ['@property record_i32_ctz bytes',
                             '@when i32.ctz',
                             '@ensure wasm_bytes("i32.ctz") == 1',
                             '@property run_i32_ctz wasm-vm',
                             '@given a0, b0',
                             '@when i32.ctz',
                             '@ensure result("ctz", 32)'],
                   'says': []},
 ('i32.div_s', ''): {'props': ['@property record_i32_div_s bytes',
                               '@when i32.div_s',
                               '@ensure wasm_bytes("i32.div_s") == 1',
                               '@property run_i32_div_s wasm-vm',
                               '@given a0, b0',
                               '@when i32.div_s',
                               '@ensure result("div_s", 32)'],
                     'says': []},
 ('i32.div_u', ''): {'props': ['@property record_i32_div_u bytes',
                               '@when i32.div_u',
                               '@ensure wasm_bytes("i32.div_u") == 1',
                               '@property run_i32_div_u wasm-vm',
                               '@given a0, b0',
                               '@when i32.div_u',
                               '@ensure result("div_u", 32)'],
                     'says': []},
 ('i32.eq', ''): {'props': ['@property record_i32_eq bytes',
                            '@when i32.eq',
                            '@ensure wasm_bytes("i32.eq") == 1',
                            '@property run_i32_eq wasm-vm',
                            '@given a0, b0',
                            '@when i32.eq',
                            '@ensure result("eq", 32)'],
                  'says': []},
 ('i32.eqz', ''): {'props': ['@property record_i32_eqz bytes',
                             '@when i32.eqz',
                             '@ensure wasm_bytes("i32.eqz") == 1',
                             '@property run_i32_eqz wasm-vm',
                             '@given a0, b0',
                             '@when i32.eqz',
                             '@ensure result("eqz", 32)'],
                   'says': []},
 ('i32.ge_s', ''): {'props': ['@property record_i32_ge_s bytes',
                              '@when i32.ge_s',
                              '@ensure wasm_bytes("i32.ge_s") == 1',
                              '@property run_i32_ge_s wasm-vm',
                              '@given a0, b0',
                              '@when i32.ge_s',
                              '@ensure result("ge_s", 32)'],
                    'says': []},
 ('i32.ge_u', ''): {'props': ['@property record_i32_ge_u bytes',
                              '@when i32.ge_u',
                              '@ensure wasm_bytes("i32.ge_u") == 1',
                              '@property run_i32_ge_u wasm-vm',
                              '@given a0, b0',
                              '@when i32.ge_u',
                              '@ensure result("ge_u", 32)'],
                    'says': []},
 ('i32.gt_s', ''): {'props': ['@property record_i32_gt_s bytes',
                              '@when i32.gt_s',
                              '@ensure wasm_bytes("i32.gt_s") == 1',
                              '@property run_i32_gt_s wasm-vm',
                              '@given a0, b0',
                              '@when i32.gt_s',
                              '@ensure result("gt_s", 32)'],
                    'says': []},
 ('i32.gt_u', ''): {'props': ['@property record_i32_gt_u bytes',
                              '@when i32.gt_u',
                              '@ensure wasm_bytes("i32.gt_u") == 1',
                              '@property run_i32_gt_u wasm-vm',
                              '@given a0, b0',
                              '@when i32.gt_u',
                              '@ensure result("gt_u", 32)'],
                    'says': []},
 ('i32.le_s', ''): {'props': ['@property record_i32_le_s bytes',
                              '@when i32.le_s',
                              '@ensure wasm_bytes("i32.le_s") == 1',
                              '@property run_i32_le_s wasm-vm',
                              '@given a0, b0',
                              '@when i32.le_s',
                              '@ensure result("le_s", 32)'],
                    'says': []},
 ('i32.le_u', ''): {'props': ['@property record_i32_le_u bytes',
                              '@when i32.le_u',
                              '@ensure wasm_bytes("i32.le_u") == 1',
                              '@property run_i32_le_u wasm-vm',
                              '@given a0, b0',
                              '@when i32.le_u',
                              '@ensure result("le_u", 32)'],
                    'says': []},
 ('i32.load', 'a, o'): {'props': ['@property i32_load bytes',
                                  '@given n:u32',
                                  '@operand align in 0, 1, 2',
                                  '@when i32.load align, n',
                                  '@ensure size <= 7',
                                  '@ensure byte(0) == 40',
                                  '@ensure byte(1) == align',
                                  '@ensure uleb_at(2) == old(n)'],
                        'says': []},
 ('i32.load16_s', 'a, o'): {'props': ['@property i32_load16_s bytes',
                                      '@given n:u32',
                                      '@operand align in 0, 1',
                                      '@when i32.load16_s align, n',
                                      '@ensure size <= 7',
                                      '@ensure byte(0) == 46',
                                      '@ensure byte(1) == align',
                                      '@ensure uleb_at(2) == old(n)'],
                            'says': []},
 ('i32.load16_u', 'a, o'): {'props': ['@property i32_load16_u bytes',
                                      '@given n:u32',
                                      '@operand align in 0, 1',
                                      '@when i32.load16_u align, n',
                                      '@ensure size <= 7',
                                      '@ensure byte(0) == 47',
                                      '@ensure byte(1) == align',
                                      '@ensure uleb_at(2) == old(n)'],
                            'says': []},
 ('i32.load8_s', 'a, o'): {'props': ['@property i32_load8_s bytes',
                                     '@given n:u32',
                                     '@when i32.load8_s 0, n',
                                     '@ensure size <= 7',
                                     '@ensure byte(0) == 44',
                                     '@ensure byte(1) == 0',
                                     '@ensure uleb_at(2) == old(n)'],
                           'says': []},
 ('i32.load8_u', 'a, o'): {'props': ['@property i32_load8_u bytes',
                                     '@given n:u32',
                                     '@when i32.load8_u 0, n',
                                     '@ensure size <= 7',
                                     '@ensure byte(0) == 45',
                                     '@ensure byte(1) == 0',
                                     '@ensure uleb_at(2) == old(n)'],
                           'says': []},
 ('i32.lt_s', ''): {'props': ['@property record_i32_lt_s bytes',
                              '@when i32.lt_s',
                              '@ensure wasm_bytes("i32.lt_s") == 1',
                              '@property run_i32_lt_s wasm-vm',
                              '@given a0, b0',
                              '@when i32.lt_s',
                              '@ensure result("lt_s", 32)'],
                    'says': []},
 ('i32.lt_u', ''): {'props': ['@property record_i32_lt_u bytes',
                              '@when i32.lt_u',
                              '@ensure wasm_bytes("i32.lt_u") == 1',
                              '@property run_i32_lt_u wasm-vm',
                              '@given a0, b0',
                              '@when i32.lt_u',
                              '@ensure result("lt_u", 32)'],
                    'says': []},
 ('i32.mul', ''): {'props': ['@property record_i32_mul bytes',
                             '@when i32.mul',
                             '@ensure wasm_bytes("i32.mul") == 1',
                             '@property run_i32_mul wasm-vm',
                             '@given a0, b0',
                             '@when i32.mul',
                             '@ensure result("mul", 32)'],
                   'says': []},
 ('i32.ne', ''): {'props': ['@property record_i32_ne bytes',
                            '@when i32.ne',
                            '@ensure wasm_bytes("i32.ne") == 1',
                            '@property run_i32_ne wasm-vm',
                            '@given a0, b0',
                            '@when i32.ne',
                            '@ensure result("ne", 32)'],
                  'says': []},
 ('i32.or', ''): {'props': ['@property record_i32_or bytes',
                            '@when i32.or',
                            '@ensure wasm_bytes("i32.or") == 1',
                            '@property run_i32_or wasm-vm',
                            '@given a0, b0',
                            '@when i32.or',
                            '@ensure result("or", 32)'],
                  'says': []},
 ('i32.popcnt', ''): {'props': ['@property record_i32_popcnt bytes',
                                '@when i32.popcnt',
                                '@ensure wasm_bytes("i32.popcnt") == 1',
                                '@property run_i32_popcnt wasm-vm',
                                '@given a0, b0',
                                '@when i32.popcnt',
                                '@ensure result("popcnt", 32)'],
                      'says': []},
 ('i32.rem_s', ''): {'props': ['@property record_i32_rem_s bytes',
                               '@when i32.rem_s',
                               '@ensure wasm_bytes("i32.rem_s") == 1',
                               '@property run_i32_rem_s wasm-vm',
                               '@given a0, b0',
                               '@when i32.rem_s',
                               '@ensure result("rem_s", 32)'],
                     'says': []},
 ('i32.rem_u', ''): {'props': ['@property record_i32_rem_u bytes',
                               '@when i32.rem_u',
                               '@ensure wasm_bytes("i32.rem_u") == 1',
                               '@property run_i32_rem_u wasm-vm',
                               '@given a0, b0',
                               '@when i32.rem_u',
                               '@ensure result("rem_u", 32)'],
                     'says': []},
 ('i32.rotl', ''): {'props': ['@property record_i32_rotl bytes',
                              '@when i32.rotl',
                              '@ensure wasm_bytes("i32.rotl") == 1',
                              '@property run_i32_rotl wasm-vm',
                              '@given a0, b0',
                              '@when i32.rotl',
                              '@ensure result("rotl", 32)'],
                    'says': []},
 ('i32.rotr', ''): {'props': ['@property record_i32_rotr bytes',
                              '@when i32.rotr',
                              '@ensure wasm_bytes("i32.rotr") == 1',
                              '@property run_i32_rotr wasm-vm',
                              '@given a0, b0',
                              '@when i32.rotr',
                              '@ensure result("rotr", 32)'],
                    'says': []},
 ('i32.shl', ''): {'props': ['@property record_i32_shl bytes',
                             '@when i32.shl',
                             '@ensure wasm_bytes("i32.shl") == 1',
                             '@property run_i32_shl wasm-vm',
                             '@given a0, b0',
                             '@when i32.shl',
                             '@ensure result("shl", 32)'],
                   'says': []},
 ('i32.shr_s', ''): {'props': ['@property record_i32_shr_s bytes',
                               '@when i32.shr_s',
                               '@ensure wasm_bytes("i32.shr_s") == 1',
                               '@property run_i32_shr_s wasm-vm',
                               '@given a0, b0',
                               '@when i32.shr_s',
                               '@ensure result("shr_s", 32)'],
                     'says': []},
 ('i32.shr_u', ''): {'props': ['@property record_i32_shr_u bytes',
                               '@when i32.shr_u',
                               '@ensure wasm_bytes("i32.shr_u") == 1',
                               '@property run_i32_shr_u wasm-vm',
                               '@given a0, b0',
                               '@when i32.shr_u',
                               '@ensure result("shr_u", 32)'],
                     'says': []},
 ('i32.store', 'a, o'): {'props': ['@property i32_store bytes',
                                   '@given n:u32',
                                   '@operand align in 0, 1, 2',
                                   '@when i32.store align, n',
                                   '@ensure size <= 7',
                                   '@ensure byte(0) == 54',
                                   '@ensure byte(1) == align',
                                   '@ensure uleb_at(2) == old(n)'],
                         'says': []},
 ('i32.store8', 'a, o'): {'props': ['@property i32_store8 bytes',
                                    '@given n:u32',
                                    '@when i32.store8 0, n',
                                    '@ensure size <= 7',
                                    '@ensure byte(0) == 58',
                                    '@ensure byte(1) == 0',
                                    '@ensure uleb_at(2) == old(n)'],
                          'says': []},
 ('i32.sub', ''): {'props': ['@property record_i32_sub bytes',
                             '@when i32.sub',
                             '@ensure wasm_bytes("i32.sub") == 1',
                             '@property run_i32_sub wasm-vm',
                             '@given a0, b0',
                             '@when i32.sub',
                             '@ensure result("sub", 32)'],
                   'says': []},
 ('i32.wrap_i64', ''): {'props': ['@property record_i32_wrap_i64 bytes',
                                  '@when i32.wrap_i64',
                                  '@ensure wasm_bytes("i32.wrap_i64") == 1',
                                  '@property run_i32_wrap_i64 wasm-vm',
                                  '@given a0, b0',
                                  '@when i32.wrap_i64',
                                  '@ensure result("wrap_i64", 32)'],
                        'says': []},
 ('i32.xor', ''): {'props': ['@property record_i32_xor bytes',
                             '@when i32.xor',
                             '@ensure wasm_bytes("i32.xor") == 1',
                             '@property run_i32_xor wasm-vm',
                             '@given a0, b0',
                             '@when i32.xor',
                             '@ensure result("xor", 32)'],
                   'says': []},
 ('i64.add', ''): {'props': ['@property record_i64_add bytes',
                             '@when i64.add',
                             '@ensure wasm_bytes("i64.add") == 1',
                             '@property run_i64_add wasm-vm',
                             '@given a0, b0',
                             '@when i64.add',
                             '@ensure result("add", 64)'],
                   'says': []},
 ('i64.and', ''): {'props': ['@property record_i64_and bytes',
                             '@when i64.and',
                             '@ensure wasm_bytes("i64.and") == 1',
                             '@property run_i64_and wasm-vm',
                             '@given a0, b0',
                             '@when i64.and',
                             '@ensure result("and", 64)'],
                   'says': []},
 ('i64.clz', ''): {'props': ['@property record_i64_clz bytes',
                             '@when i64.clz',
                             '@ensure wasm_bytes("i64.clz") == 1',
                             '@property run_i64_clz wasm-vm',
                             '@given a0, b0',
                             '@when i64.clz',
                             '@ensure result("clz", 64)'],
                   'says': []},
 ('i64.const', 'n'): {'props': ['@property i64_const bytes',
                                '@given n:u64',
                                '@when i64.const n',
                                '@ensure size <= 11',
                                '@ensure byte(0) == 66',
                                '@ensure sleb_at(1) == old(n)'],
                      'says': []},
 ('i64.ctz', ''): {'props': ['@property record_i64_ctz bytes',
                             '@when i64.ctz',
                             '@ensure wasm_bytes("i64.ctz") == 1',
                             '@property run_i64_ctz wasm-vm',
                             '@given a0, b0',
                             '@when i64.ctz',
                             '@ensure result("ctz", 64)'],
                   'says': []},
 ('i64.div_s', ''): {'props': ['@property record_i64_div_s bytes',
                               '@when i64.div_s',
                               '@ensure wasm_bytes("i64.div_s") == 1',
                               '@property run_i64_div_s wasm-vm',
                               '@given a0, b0',
                               '@when i64.div_s',
                               '@ensure result("div_s", 64)'],
                     'says': []},
 ('i64.div_u', ''): {'props': ['@property record_i64_div_u bytes',
                               '@when i64.div_u',
                               '@ensure wasm_bytes("i64.div_u") == 1',
                               '@property run_i64_div_u wasm-vm',
                               '@given a0, b0',
                               '@when i64.div_u',
                               '@ensure result("div_u", 64)'],
                     'says': []},
 ('i64.eq', ''): {'props': ['@property record_i64_eq bytes',
                            '@when i64.eq',
                            '@ensure wasm_bytes("i64.eq") == 1',
                            '@property run_i64_eq wasm-vm',
                            '@given a0, b0',
                            '@when i64.eq',
                            '@ensure result("eq", 64)'],
                  'says': []},
 ('i64.eqz', ''): {'props': ['@property record_i64_eqz bytes',
                             '@when i64.eqz',
                             '@ensure wasm_bytes("i64.eqz") == 1',
                             '@property run_i64_eqz wasm-vm',
                             '@given a0, b0',
                             '@when i64.eqz',
                             '@ensure result("eqz", 64)'],
                   'says': []},
 ('i64.extend_i32_s', ''): {'props': ['@property record_i64_extend_i32_s bytes',
                                      '@when i64.extend_i32_s',
                                      '@ensure wasm_bytes("i64.extend_i32_s") == 1',
                                      '@property run_i64_extend_i32_s wasm-vm',
                                      '@given a0, b0',
                                      '@when i64.extend_i32_s',
                                      '@ensure result("extend_i32_s", 64)'],
                            'says': []},
 ('i64.extend_i32_u', ''): {'props': ['@property record_i64_extend_i32_u bytes',
                                      '@when i64.extend_i32_u',
                                      '@ensure wasm_bytes("i64.extend_i32_u") == 1',
                                      '@property run_i64_extend_i32_u wasm-vm',
                                      '@given a0, b0',
                                      '@when i64.extend_i32_u',
                                      '@ensure result("extend_i32_u", 64)'],
                            'says': []},
 ('i64.ge_s', ''): {'props': ['@property record_i64_ge_s bytes',
                              '@when i64.ge_s',
                              '@ensure wasm_bytes("i64.ge_s") == 1',
                              '@property run_i64_ge_s wasm-vm',
                              '@given a0, b0',
                              '@when i64.ge_s',
                              '@ensure result("ge_s", 64)'],
                    'says': []},
 ('i64.ge_u', ''): {'props': ['@property record_i64_ge_u bytes',
                              '@when i64.ge_u',
                              '@ensure wasm_bytes("i64.ge_u") == 1',
                              '@property run_i64_ge_u wasm-vm',
                              '@given a0, b0',
                              '@when i64.ge_u',
                              '@ensure result("ge_u", 64)'],
                    'says': []},
 ('i64.gt_s', ''): {'props': ['@property record_i64_gt_s bytes',
                              '@when i64.gt_s',
                              '@ensure wasm_bytes("i64.gt_s") == 1',
                              '@property run_i64_gt_s wasm-vm',
                              '@given a0, b0',
                              '@when i64.gt_s',
                              '@ensure result("gt_s", 64)'],
                    'says': []},
 ('i64.gt_u', ''): {'props': ['@property record_i64_gt_u bytes',
                              '@when i64.gt_u',
                              '@ensure wasm_bytes("i64.gt_u") == 1',
                              '@property run_i64_gt_u wasm-vm',
                              '@given a0, b0',
                              '@when i64.gt_u',
                              '@ensure result("gt_u", 64)'],
                    'says': []},
 ('i64.le_s', ''): {'props': ['@property record_i64_le_s bytes',
                              '@when i64.le_s',
                              '@ensure wasm_bytes("i64.le_s") == 1',
                              '@property run_i64_le_s wasm-vm',
                              '@given a0, b0',
                              '@when i64.le_s',
                              '@ensure result("le_s", 64)'],
                    'says': []},
 ('i64.le_u', ''): {'props': ['@property record_i64_le_u bytes',
                              '@when i64.le_u',
                              '@ensure wasm_bytes("i64.le_u") == 1',
                              '@property run_i64_le_u wasm-vm',
                              '@given a0, b0',
                              '@when i64.le_u',
                              '@ensure result("le_u", 64)'],
                    'says': []},
 ('i64.load', 'a, o'): {'props': ['@property i64_load bytes',
                                  '@given n:u32',
                                  '@operand align in 0, 1, 2, 3',
                                  '@when i64.load align, n',
                                  '@ensure size <= 7',
                                  '@ensure byte(0) == 41',
                                  '@ensure byte(1) == align',
                                  '@ensure uleb_at(2) == old(n)'],
                        'says': []},
 ('i64.load32_u', 'a, o'): {'props': ['@property i64_load32_u bytes',
                                      '@given n:u32',
                                      '@operand align in 0, 1, 2',
                                      '@when i64.load32_u align, n',
                                      '@ensure size <= 7',
                                      '@ensure byte(0) == 53',
                                      '@ensure byte(1) == align',
                                      '@ensure uleb_at(2) == old(n)'],
                            'says': []},
 ('i64.load8_u', 'a, o'): {'props': ['@property i64_load8_u bytes',
                                     '@given n:u32',
                                     '@when i64.load8_u 0, n',
                                     '@ensure size <= 7',
                                     '@ensure byte(0) == 49',
                                     '@ensure byte(1) == 0',
                                     '@ensure uleb_at(2) == old(n)'],
                           'says': []},
 ('i64.lt_s', ''): {'props': ['@property record_i64_lt_s bytes',
                              '@when i64.lt_s',
                              '@ensure wasm_bytes("i64.lt_s") == 1',
                              '@property run_i64_lt_s wasm-vm',
                              '@given a0, b0',
                              '@when i64.lt_s',
                              '@ensure result("lt_s", 64)'],
                    'says': []},
 ('i64.lt_u', ''): {'props': ['@property record_i64_lt_u bytes',
                              '@when i64.lt_u',
                              '@ensure wasm_bytes("i64.lt_u") == 1',
                              '@property run_i64_lt_u wasm-vm',
                              '@given a0, b0',
                              '@when i64.lt_u',
                              '@ensure result("lt_u", 64)'],
                    'says': []},
 ('i64.mul', ''): {'props': ['@property record_i64_mul bytes',
                             '@when i64.mul',
                             '@ensure wasm_bytes("i64.mul") == 1',
                             '@property run_i64_mul wasm-vm',
                             '@given a0, b0',
                             '@when i64.mul',
                             '@ensure result("mul", 64)'],
                   'says': []},
 ('i64.ne', ''): {'props': ['@property record_i64_ne bytes',
                            '@when i64.ne',
                            '@ensure wasm_bytes("i64.ne") == 1',
                            '@property run_i64_ne wasm-vm',
                            '@given a0, b0',
                            '@when i64.ne',
                            '@ensure result("ne", 64)'],
                  'says': []},
 ('i64.or', ''): {'props': ['@property record_i64_or bytes',
                            '@when i64.or',
                            '@ensure wasm_bytes("i64.or") == 1',
                            '@property run_i64_or wasm-vm',
                            '@given a0, b0',
                            '@when i64.or',
                            '@ensure result("or", 64)'],
                  'says': []},
 ('i64.popcnt', ''): {'props': ['@property record_i64_popcnt bytes',
                                '@when i64.popcnt',
                                '@ensure wasm_bytes("i64.popcnt") == 1',
                                '@property run_i64_popcnt wasm-vm',
                                '@given a0, b0',
                                '@when i64.popcnt',
                                '@ensure result("popcnt", 64)'],
                      'says': []},
 ('i64.rem_s', ''): {'props': ['@property record_i64_rem_s bytes',
                               '@when i64.rem_s',
                               '@ensure wasm_bytes("i64.rem_s") == 1',
                               '@property run_i64_rem_s wasm-vm',
                               '@given a0, b0',
                               '@when i64.rem_s',
                               '@ensure result("rem_s", 64)'],
                     'says': []},
 ('i64.rem_u', ''): {'props': ['@property record_i64_rem_u bytes',
                               '@when i64.rem_u',
                               '@ensure wasm_bytes("i64.rem_u") == 1',
                               '@property run_i64_rem_u wasm-vm',
                               '@given a0, b0',
                               '@when i64.rem_u',
                               '@ensure result("rem_u", 64)'],
                     'says': []},
 ('i64.rotl', ''): {'props': ['@property record_i64_rotl bytes',
                              '@when i64.rotl',
                              '@ensure wasm_bytes("i64.rotl") == 1',
                              '@property run_i64_rotl wasm-vm',
                              '@given a0, b0',
                              '@when i64.rotl',
                              '@ensure result("rotl", 64)'],
                    'says': []},
 ('i64.rotr', ''): {'props': ['@property record_i64_rotr bytes',
                              '@when i64.rotr',
                              '@ensure wasm_bytes("i64.rotr") == 1',
                              '@property run_i64_rotr wasm-vm',
                              '@given a0, b0',
                              '@when i64.rotr',
                              '@ensure result("rotr", 64)'],
                    'says': []},
 ('i64.shl', ''): {'props': ['@property record_i64_shl bytes',
                             '@when i64.shl',
                             '@ensure wasm_bytes("i64.shl") == 1',
                             '@property run_i64_shl wasm-vm',
                             '@given a0, b0',
                             '@when i64.shl',
                             '@ensure result("shl", 64)'],
                   'says': []},
 ('i64.shr_s', ''): {'props': ['@property record_i64_shr_s bytes',
                               '@when i64.shr_s',
                               '@ensure wasm_bytes("i64.shr_s") == 1',
                               '@property run_i64_shr_s wasm-vm',
                               '@given a0, b0',
                               '@when i64.shr_s',
                               '@ensure result("shr_s", 64)'],
                     'says': []},
 ('i64.shr_u', ''): {'props': ['@property record_i64_shr_u bytes',
                               '@when i64.shr_u',
                               '@ensure wasm_bytes("i64.shr_u") == 1',
                               '@property run_i64_shr_u wasm-vm',
                               '@given a0, b0',
                               '@when i64.shr_u',
                               '@ensure result("shr_u", 64)'],
                     'says': []},
 ('i64.store', 'a, o'): {'props': ['@property i64_store bytes',
                                   '@given n:u32',
                                   '@operand align in 0, 1, 2, 3',
                                   '@when i64.store align, n',
                                   '@ensure size <= 7',
                                   '@ensure byte(0) == 55',
                                   '@ensure byte(1) == align',
                                   '@ensure uleb_at(2) == old(n)'],
                         'says': []},
 ('i64.store32', 'a, o'): {'props': ['@property i64_store32 bytes',
                                     '@given n:u32',
                                     '@operand align in 0, 1, 2',
                                     '@when i64.store32 align, n',
                                     '@ensure size <= 7',
                                     '@ensure byte(0) == 62',
                                     '@ensure byte(1) == align',
                                     '@ensure uleb_at(2) == old(n)'],
                           'says': []},
 ('i64.store8', 'a, o'): {'props': ['@property i64_store8 bytes',
                                    '@given n:u32',
                                    '@when i64.store8 0, n',
                                    '@ensure size <= 7',
                                    '@ensure byte(0) == 60',
                                    '@ensure byte(1) == 0',
                                    '@ensure uleb_at(2) == old(n)'],
                          'says': []},
 ('i64.sub', ''): {'props': ['@property record_i64_sub bytes',
                             '@when i64.sub',
                             '@ensure wasm_bytes("i64.sub") == 1',
                             '@property run_i64_sub wasm-vm',
                             '@given a0, b0',
                             '@when i64.sub',
                             '@ensure result("sub", 64)'],
                   'says': []},
 ('i64.xor', ''): {'props': ['@property record_i64_xor bytes',
                             '@when i64.xor',
                             '@ensure wasm_bytes("i64.xor") == 1',
                             '@property run_i64_xor wasm-vm',
                             '@given a0, b0',
                             '@when i64.xor',
                             '@ensure result("xor", 64)'],
                   'says': []},
 ('local.get', 'n'): {'props': ['@property local_get bytes',
                                '@given n:u32',
                                '@when local.get n',
                                '@ensure size <= 6',
                                '@ensure byte(0) == 32',
                                '@ensure uleb_at(1) == old(n)'],
                      'says': []},
 ('local.set', 'n'): {'props': ['@property local_set bytes',
                                '@given n:u32',
                                '@when local.set n',
                                '@ensure size <= 6',
                                '@ensure byte(0) == 33',
                                '@ensure uleb_at(1) == old(n)'],
                      'says': []},
 ('local.tee', 'n'): {'props': ['@property local_tee bytes',
                                '@given n:u32',
                                '@when local.tee n',
                                '@ensure size <= 6',
                                '@ensure byte(0) == 34',
                                '@ensure uleb_at(1) == old(n)'],
                      'says': []},
 ('loop', 't'): {'props': ['@property record_loop bytes',
                           '@operand ty in 64, 127, 126, 125, 124',
                           '@when loop ty',
                           '@ensure wasm_bytes("loop", ty) == 1'],
                 'says': []},
 ('memory.grow', ''): {'props': ['@property record_memory_grow bytes',
                                 '@when memory.grow',
                                 '@ensure wasm_bytes("memory.grow") == 1'],
                       'says': []},
 ('memory.size', ''): {'props': ['@property record_memory_size bytes',
                                 '@when memory.size',
                                 '@ensure wasm_bytes("memory.size") == 1'],
                       'says': []},
 ('nop', ''): {'props': ['@property record_nop bytes', '@when nop', '@ensure wasm_bytes("nop") == 1'], 'says': []},
 ('select', ''): {'props': ['@property record_select bytes', '@when select', '@ensure wasm_bytes("select") == 1'],
                  'says': []},
 ('unreachable', ''): {'props': ['@property record_unreachable bytes',
                                 '@when unreachable',
                                 '@ensure wasm_bytes("unreachable") == 1'],
                       'says': []}}
