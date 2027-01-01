"""Sidecar metadata (@says, @property, @cost, means) for spec-generated core ISA rules.

Encodings (opcodes, bitfields, register shifts) come from the vendored upstream specs in
third_party/isa-specs/; this module preserves the hand-authored semantics, property contracts,
and microarchitectural cost annotations when core rules move from lib/<isa>.fi to lib/gen/.
"""

A64_CORE_META = {('add.lo12', 'd:reg, n:reg, t'): {'cost': '@cost 1',
                                   'means': '\n'
                                            'a = n\n'
                                            'if idx(n) == 31\n'
                                            '    a = sp\n'
                                            'end\n'
                                            'r = a + (t & 0xFFF)\n'
                                            'if idx(d) == 31\n'
                                            '    sp = r\n'
                                            'else\n'
                                            '    d = r\n'
                                            'end',
                                   'props': ['@property extra_low12',
                                             '@given x0',
                                             '@when add.lo12 x0, x0, 0x123abc',
                                             '@ensure x0 == old(x0) + 0xabc'],
                                   'says': ['@says "add low 12 bits of target address to page register (pairs with '
                                            'adrp)"']},
 ('adr', 'd:reg, t'): {'cost': '@cost 1',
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
 ('and.imm', 'd:reg, n:reg, N, immr, imms'): {'cost': '@cost 1',
                                              'means': '\n'
                                                       'r = n & decodebitmasks(N, immr, imms)\n'
                                                       'if idx(d) == 31\n'
                                                       '    sp = r\n'
                                                       'else\n'
                                                       '    d = r\n'
                                                       'end',
                                              'props': ['@property extra_and_mask',
                                                        '@given x0',
                                                        '@when and.imm x0, x0, 1, 5, 7',
                                                        '@ensure x0 == old(x0) & 0xf800000000000007'],
                                              'says': ['@says "64-bit logical bitmask immediate; an all-ones element '
                                                       '(imms low bits all set, or imms 62/63 with N 0) is reserved: '
                                                       'op | (N<<22) | (immr<<16) | (imms<<10) | (Rn<<5) | Rd"']},
 ('asr', 'd:reg, s:reg, n'): {'cost': '@cost 1',
                              'means': 'd = s >> n',
                              'props': ['@property asr_fixed',
                                        '@given x0',
                                        '@when asr x0, x0, 63',
                                        '@ensure x0 == asr(old(x0), 63)'],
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
 ('b.eq', 't'): {'cost': '@cost 1',
                 'means': '\nif zf\n    pc = t\nend',
                 'props': ['@property branch_b_eq',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.eq taken',
                           '@ensure taken == select((old(x0) - old(x1)), 0, 1)'],
                 'says': []},
 ('b.ge', 't'): {'cost': '@cost 1',
                 'means': '\nif nf == vf\n    pc = t\nend',
                 'props': ['@property branch_b_ge',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.ge taken',
                           '@ensure taken == slt(old(x0), old(x1)) ^ 1'],
                 'says': []},
 ('b.gt', 't'): {'cost': '@cost 1',
                 'means': '\nif !zf & (nf == vf)\n    pc = t\nend',
                 'props': ['@property branch_b_gt',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.gt taken',
                           '@ensure taken == (1 ^ slt(old(x1), old(x0))) ^ 1'],
                 'says': []},
 ('b.hi', 't'): {'cost': '@cost 1',
                 'means': '\nif cf & !zf\n    pc = t\nend',
                 'props': ['@property branch_b_hi',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.hi taken',
                           '@ensure taken == (1 ^ sltu(old(x1), old(x0))) ^ 1'],
                 'says': []},
 ('b.hs', 't'): {'cost': '@cost 1',
                 'means': '\nif cf\n    pc = t\nend',
                 'props': ['@property branch_b_hs',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.hs taken',
                           '@ensure taken == sltu(old(x0), old(x1)) ^ 1'],
                 'says': []},
 ('b.le', 't'): {'cost': '@cost 1',
                 'means': '\nif !(!zf & (nf == vf))\n    pc = t\nend',
                 'props': ['@property branch_b_le',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.le taken',
                           '@ensure taken == (1 ^ slt(old(x1), old(x0)))'],
                 'says': []},
 ('b.lo', 't'): {'cost': '@cost 1',
                 'means': '\nif !cf\n    pc = t\nend',
                 'props': ['@property branch_b_lo',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.lo taken',
                           '@ensure taken == sltu(old(x0), old(x1))'],
                 'says': []},
 ('b.ls', 't'): {'cost': '@cost 1',
                 'means': '\nif !(cf & !zf)\n    pc = t\nend',
                 'props': ['@property branch_b_ls',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.ls taken',
                           '@ensure taken == (1 ^ sltu(old(x1), old(x0)))'],
                 'says': []},
 ('b.lt', 't'): {'cost': '@cost 1',
                 'means': '\nif nf != vf\n    pc = t\nend',
                 'props': ['@property branch_b_lt',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.lt taken',
                           '@ensure taken == slt(old(x0), old(x1))'],
                 'says': []},
 ('b.mi', 't'): {'cost': '@cost 1',
                 'means': '\nif nf\n    pc = t\nend',
                 'props': ['@property branch_b_mi',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.mi taken',
                           '@ensure taken == ((old(x0) - old(x1)) >> 63)'],
                 'says': []},
 ('b.ne', 't'): {'cost': '@cost 1',
                 'means': '\nif !zf\n    pc = t\nend',
                 'props': ['@property branch_b_ne',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.ne taken',
                           '@ensure taken == select((old(x0) - old(x1)), 0, 1) ^ 1'],
                 'says': []},
 ('b.pl', 't'): {'cost': '@cost 1',
                 'means': '\nif !nf\n    pc = t\nend',
                 'props': ['@property branch_b_pl',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.pl taken',
                           '@ensure taken == ((old(x0) - old(x1)) >> 63) ^ 1'],
                 'says': []},
 ('b.vc', 't'): {'cost': '@cost 1',
                 'means': '\nif !vf\n    pc = t\nend',
                 'props': ['@property branch_b_vc',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.vc taken',
                           '@ensure taken == (((old(x0) ^ old(x1)) & (old(x0) ^ (old(x0) - old(x1)))) >> 63) ^ 1'],
                 'says': []},
 ('b.vs', 't'): {'cost': '@cost 1',
                 'means': '\nif vf\n    pc = t\nend',
                 'props': ['@property branch_b_vs',
                           '@given x0, x1',
                           '@exit taken',
                           '@when cmp x0, x1',
                           '@when b.vs taken',
                           '@ensure taken == (((old(x0) ^ old(x1)) & (old(x0) ^ (old(x0) - old(x1)))) >> 63)'],
                 'says': []},
 ('bfi', 'd:reg, n:reg, lsb, width'): {'cost': '@cost 2',
                                       'means': '\nk = ((1 << width) - 1) << lsb\nd = (d & ~k) | ((n << lsb) & k)',
                                       'props': ['@property bfi_top',
                                                 '@given x0, x1',
                                                 '@when bfi x0, x1, 48, 16',
                                                 '@ensure x0 == (old(x0) & 0xffffffffffff) | (old(x1) << 48)',
                                                 '@ensure x1 == old(x1)',
                                                 '@property boundary_bfi',
                                                 '@given x0, x1',
                                                 '@when bfi x0, x1, 0, 64',
                                                 '@ensure x0 == old(x1)',
                                                 '@ensure x1 == old(x1)'],
                                       'says': ['@says "bitfield insert: BFI Xd, Xn, #lsb, #width"']},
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
 ('csel.eq', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                      'means': '\nif zf\n    d = n\nelse\n    d = m\nend',
                                      'props': ['@property select_eq',
                                                '@given x0, x1',
                                                '@when cmp x0, x1',
                                                '@when csel.eq x0, x1, x0',
                                                '@ensure x0 == select((1 - sltu(old(x0), old(x1)) - sltu(old(x1), '
                                                'old(x0))), old(x1), old(x0))',
                                                '@ensure x1 == old(x1)'],
                                      'says': []},
 ('csel.ge', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                      'means': '\nif nf == vf\n    d = n\nelse\n    d = m\nend',
                                      'props': ['@property select_ge',
                                                '@given x0, x1',
                                                '@when cmp x0, x1',
                                                '@when csel.ge x0, x1, x0',
                                                '@ensure x0 == select((1 - slt(old(x0), old(x1))), old(x1), old(x0))',
                                                '@ensure x1 == old(x1)'],
                                      'says': []},
 ('csel.gt', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                      'means': '\nif !zf & (nf == vf)\n    d = n\nelse\n    d = m\nend',
                                      'props': ['@property select_gt',
                                                '@given x0, x1',
                                                '@when cmp x0, x1',
                                                '@when csel.gt x0, x1, x0',
                                                '@ensure x0 == select(slt(old(x1), old(x0)), old(x1), old(x0))',
                                                '@ensure x1 == old(x1)'],
                                      'says': []},
 ('csel.hs', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                      'means': '\nif cf\n    d = n\nelse\n    d = m\nend',
                                      'props': ['@property select_hs',
                                                '@given x0, x1',
                                                '@when cmp x0, x1',
                                                '@when csel.hs x0, x1, x0',
                                                '@ensure x0 == select((1 - sltu(old(x0), old(x1))), old(x1), old(x0))',
                                                '@ensure x1 == old(x1)'],
                                      'says': []},
 ('csel.le', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                      'means': '\nif !(!zf & (nf == vf))\n    d = n\nelse\n    d = m\nend',
                                      'props': ['@property select_le',
                                                '@given x0, x1',
                                                '@when cmp x0, x1',
                                                '@when csel.le x0, x1, x0',
                                                '@ensure x0 == select((1 - slt(old(x1), old(x0))), old(x1), old(x0))',
                                                '@ensure x1 == old(x1)'],
                                      'says': []},
 ('csel.lo', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                      'means': '\nif !cf\n    d = n\nelse\n    d = m\nend',
                                      'props': ['@property select_lo',
                                                '@given x0, x1',
                                                '@when cmp x0, x1',
                                                '@when csel.lo x0, x1, x0',
                                                '@ensure x0 == select(sltu(old(x0), old(x1)), old(x1), old(x0))',
                                                '@ensure x1 == old(x1)'],
                                      'says': []},
 ('csel.lt', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                      'means': '\nif nf != vf\n    d = n\nelse\n    d = m\nend',
                                      'props': ['@property select_lt',
                                                '@given x0, x1',
                                                '@when cmp x0, x1',
                                                '@when csel.lt x0, x1, x0',
                                                '@ensure x0 == select(slt(old(x0), old(x1)), old(x1), old(x0))',
                                                '@ensure x1 == old(x1)'],
                                      'says': []},
 ('csel.ne', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                      'means': '\nif !zf\n    d = n\nelse\n    d = m\nend',
                                      'props': ['@property select_ne',
                                                '@given x0, x1',
                                                '@when cmp x0, x1',
                                                '@when csel.ne x0, x1, x0',
                                                '@ensure x0 == select((1 - (1 - sltu(old(x0), old(x1)) - sltu(old(x1), '
                                                'old(x0)))), old(x1), old(x0))',
                                                '@ensure x1 == old(x1)'],
                                      'says': []},
 ('cset.eq', 'd:reg'): {'cost': '@cost 1',
                        'means': 'd = zf',
                        'props': ['@property set_eq',
                                  '@given x0, x1',
                                  '@when cmp x0, x1',
                                  '@when cset.eq x0',
                                  '@ensure x0 == (1 - sltu(old(x0), old(x1)) - sltu(old(x1), old(x0)))',
                                  '@ensure x1 == old(x1)'],
                        'says': []},
 ('cset.ge', 'd:reg'): {'cost': '@cost 1',
                        'means': 'd = nf == vf',
                        'props': ['@property set_ge',
                                  '@given x0, x1',
                                  '@when cmp x0, x1',
                                  '@when cset.ge x0',
                                  '@ensure x0 == (1 - slt(old(x0), old(x1)))',
                                  '@ensure x1 == old(x1)'],
                        'says': []},
 ('cset.gt', 'd:reg'): {'cost': '@cost 1',
                        'means': 'd = !zf & (nf == vf)',
                        'props': ['@property set_gt',
                                  '@given x0, x1',
                                  '@when cmp x0, x1',
                                  '@when cset.gt x0',
                                  '@ensure x0 == slt(old(x1), old(x0))',
                                  '@ensure x1 == old(x1)'],
                        'says': []},
 ('cset.hs', 'd:reg'): {'cost': '@cost 1',
                        'means': 'd = cf',
                        'props': ['@property set_hs',
                                  '@given x0, x1',
                                  '@when cmp x0, x1',
                                  '@when cset.hs x0',
                                  '@ensure x0 == (1 - sltu(old(x0), old(x1)))',
                                  '@ensure x1 == old(x1)'],
                        'says': []},
 ('cset.le', 'd:reg'): {'cost': '@cost 1',
                        'means': 'd = !(!zf & (nf == vf))',
                        'props': ['@property set_le',
                                  '@given x0, x1',
                                  '@when cmp x0, x1',
                                  '@when cset.le x0',
                                  '@ensure x0 == (1 - slt(old(x1), old(x0)))',
                                  '@ensure x1 == old(x1)'],
                        'says': []},
 ('cset.lo', 'd:reg'): {'cost': '@cost 1',
                        'means': 'd = !cf',
                        'props': ['@property set_lo',
                                  '@given x0, x1',
                                  '@when cmp x0, x1',
                                  '@when cset.lo x0',
                                  '@ensure x0 == sltu(old(x0), old(x1))',
                                  '@ensure x1 == old(x1)'],
                        'says': []},
 ('cset.lt', 'd:reg'): {'cost': '@cost 1',
                        'means': 'd = nf != vf',
                        'props': ['@property set_lt',
                                  '@given x0, x1',
                                  '@when cmp x0, x1',
                                  '@when cset.lt x0',
                                  '@ensure x0 == slt(old(x0), old(x1))',
                                  '@ensure x1 == old(x1)'],
                        'says': []},
 ('cset.ne', 'd:reg'): {'cost': '@cost 1',
                        'means': 'd = !zf',
                        'props': ['@property set_ne',
                                  '@given x0, x1',
                                  '@when cmp x0, x1',
                                  '@when cset.ne x0',
                                  '@ensure x0 == (1 - (1 - sltu(old(x0), old(x1)) - sltu(old(x1), old(x0))))',
                                  '@ensure x1 == old(x1)'],
                        'says': []},
 ('dmb.ish', ''): {'cost': '@cost 10',
                   'means': 'pc = pc.next',
                   'props': ['@property control_dmb_ish',
                             '@given x0',
                             '@encoding bf3b03d5',
                             '@when dmb.ish',
                             '@ensure x0 == old(x0)'],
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
 ('eor.imm', 'd:reg, n:reg, N, immr, imms'): {'cost': '@cost 1',
                                              'means': '\n'
                                                       'r = n ^ decodebitmasks(N, immr, imms)\n'
                                                       'if idx(d) == 31\n'
                                                       '    sp = r\n'
                                                       'else\n'
                                                       '    d = r\n'
                                                       'end',
                                              'props': ['@property extra_eor_mask',
                                                        '@given x0',
                                                        '@when eor.imm x0, x0, 1, 5, 7',
                                                        '@ensure x0 == old(x0) ^ 0xf800000000000007'],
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
 ('ldp', 'd1:reg, d2:reg, [b:reg + o]'): {'cost': '@cost 4',
                                          'means': '\n'
                                                   'a = b\n'
                                                   'if idx(b) == 31\n'
                                                   '    a = sp\n'
                                                   'end\n'
                                                   'v1 = load(8, a + o)\n'
                                                   'v2 = load(8, a + o + 8)\n'
                                                   'd1 = v1\n'
                                                   'd2 = v2\n'
                                                   'if idx(d1) == idx(d2)\n'
                                                   '    d2 = undefined\n'
                                                   'end',
                                          'props': ['@property pair_ldp',
                                                    '@memory x2 16 pair',
                                                    '@given x0, x1',
                                                    '@when ldp x0, x1, [x2 + 16]',
                                                    '@ensure x2 == old(x2)',
                                                    '@ensure x0 == old(mem1)',
                                                    '@ensure x1 == old(mem2)',
                                                    '@ensure mem1 == old(mem1)',
                                                    '@ensure mem2 == old(mem2)',
                                                    '@property edge_pair_ldp',
                                                    '@operand disp in -512, 504',
                                                    '@memory x2 disp pair',
                                                    '@given x0, x1',
                                                    '@when ldp x0, x1, [x2 + disp]',
                                                    '@ensure x2 == old(x2)',
                                                    '@ensure x0 == old(mem1)',
                                                    '@ensure x1 == old(mem2)',
                                                    '@ensure mem1 == old(mem1)',
                                                    '@ensure mem2 == old(mem2)'],
                                          'says': ['@says "load pair of 64-bit registers: LDP Xt1, Xt2, [Xn, #imm] '
                                                   '(8-byte aligned, -512..504)"']},
 ('lsl', 'd:reg, s:reg, n'): {'cost': '@cost 1',
                              'means': 'd = s << n',
                              'props': ['@property lsl_fixed',
                                        '@given x0',
                                        '@when lsl x0, x0, 63',
                                        '@ensure x0 == old(x0) << 63'],
                              'says': []},
 ('lslv', 'd:reg, n:reg, m:reg'): {'cost': '@cost 1',
                                   'means': 'd = n << (m & 63)',
                                   'props': ['@property lslv_variable',
                                             '@given x0, x1',
                                             '@when lslv x0, x0, x1',
                                             '@ensure x0 == old(x0) << (old(x1) & 63)',
                                             '@ensure x1 == old(x1)'],
                                   'says': []},
 ('lsr', 'd:reg, s:reg, n'): {'cost': '@cost 1',
                              'means': 'd = lshr(s, n)',
                              'props': ['@property lsr_fixed',
                                        '@given x0',
                                        '@when lsr x0, x0, 63',
                                        '@ensure x0 == old(x0) >> 63'],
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
 ('mul', 'd:reg, n:reg, m:reg'): {'cost': '@cost 3',
                                  'means': 'd = n * m',
                                  'props': ['@property mul_words',
                                            '@given x0, x1',
                                            '@when mul x0, x0, x1',
                                            '@ensure x0 == old(x0) * old(x1)',
                                            '@ensure x1 == old(x1)',
                                            '@property aliases_mul',
                                            '@operand dst in x0, x2',
                                            '@operand rhs in x0, x1',
                                            '@operand lhs in x0, x1',
                                            '@given dst, lhs, rhs',
                                            '@when mul dst, lhs, rhs',
                                            '@ensure dst == (old(lhs) * old(rhs))'],
                                  'says': []},
 ('mvn', 'd:reg, m:reg'): {'cost': '@cost 1',
                           'means': 'd = ~m',
                           'props': ['@property complement',
                                     '@given x0, x1',
                                     '@when mvn x0, x1',
                                     '@ensure x0 == old(x1) ^ -1',
                                     '@ensure x1 == old(x1)'],
                           'says': []},
 ('neg', 'd:reg, m:reg'): {'cost': '@cost 1',
                           'means': 'd = 0 - m',
                           'props': ['@property negate',
                                     '@given x0, x1',
                                     '@when neg x0, x1',
                                     '@ensure x0 == -old(x1)',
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
 ('orr.imm', 'd:reg, n:reg, N, immr, imms'): {'cost': '@cost 1',
                                              'means': '\n'
                                                       'r = n | decodebitmasks(N, immr, imms)\n'
                                                       'if idx(d) == 31\n'
                                                       '    sp = r\n'
                                                       'else\n'
                                                       '    d = r\n'
                                                       'end',
                                              'props': ['@property extra_orr_mask',
                                                        '@given x0',
                                                        '@when orr.imm x0, x0, 1, 5, 7',
                                                        '@ensure x0 == old(x0) | 0xf800000000000007'],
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
 ('sbfx', 'd:reg, n:reg, lsb, width'): {'cost': '@cost 1',
                                        'means': 'd = sext(width, lshr(n, lsb))',
                                        'props': ['@property sbfx_top',
                                                  '@given x0, x1',
                                                  '@when sbfx x0, x1, 48, 16',
                                                  '@ensure x0 == asr(old(x1), 48)',
                                                  '@ensure x1 == old(x1)',
                                                  '@property boundary_sbfx',
                                                  '@given x0, x1',
                                                  '@when sbfx x0, x1, 0, 64',
                                                  '@ensure x0 == old(x1)',
                                                  '@ensure x1 == old(x1)'],
                                        'says': ['@says "signed bitfield extract: SBFX Xd, Xn, #lsb, #width"']},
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
 ('stp', 's1:reg, s2:reg, [b:reg + o]'): {'cost': '@cost 1',
                                          'means': '\n'
                                                   'a = b\n'
                                                   'if idx(b) == 31\n'
                                                   '    a = sp\n'
                                                   'end\n'
                                                   'store(8, a + o, s1)\n'
                                                   'store(8, a + o + 8, s2)',
                                          'props': ['@property pair_stp',
                                                    '@memory x2 16 pair',
                                                    '@given x0, x1',
                                                    '@when stp x0, x1, [x2 + 16]',
                                                    '@ensure x2 == old(x2)',
                                                    '@ensure mem1 == old(x0)',
                                                    '@ensure mem2 == old(x1)'],
                                          'says': ['@says "store pair of 64-bit registers: STP Xt1, Xt2, [Xn, #imm] '
                                                   '(8-byte aligned, -512..504)"']},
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
 ('tst', 'n:reg, m:reg'): {'cost': '@cost 1',
                           'means': '\nr = n & m\nnf = lshr(r, 63)\nzf = r == 0\ncf = 0\nvf = 0',
                           'props': ['@property extra_tst',
                                     '@given x0, x1, x2',
                                     '@when tst x0, x1',
                                     '@when cset.eq x2',
                                     '@ensure x2 == select(old(x0) & old(x1), 0, 1)'],
                           'says': []},
 ('ubfx', 'd:reg, n:reg, lsb, width'): {'cost': '@cost 1',
                                        'means': 'd = lshr(n, lsb) & ((1 << width) - 1)',
                                        'props': ['@property ubfx_top',
                                                  '@given x0, x1',
                                                  '@when ubfx x0, x1, 48, 16',
                                                  '@ensure x0 == (old(x1) >> 48) & 65535',
                                                  '@ensure x1 == old(x1)',
                                                  '@property boundary_ubfx',
                                                  '@given x0, x1',
                                                  '@when ubfx x0, x1, 0, 64',
                                                  '@ensure x0 == old(x1)',
                                                  '@ensure x1 == old(x1)'],
                                        'says': ['@says "unsigned bitfield extract: UBFX Xd, Xn, #lsb, #width"']},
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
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
                                      'mxcsr = mxcsr | (lshr(eh, 4) & 1) | ((lshr(eh, 3) & 1) << '
                                      '2) | ((lshr(eh, 2) & 1) << 3) | ((lshr(eh, 1) & 1) << 4) | '
                                      '((eh & 1) << 5)\n'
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
                                       '@ensure fp_canon(64, mem1) == fp_add(64, 0, old(mem1), '
                                       'old(mem2))',
                                       '@ensure fp_canon(64, rax) == fp_add(64, 0, old(rax), '
                                       'old(rcx))'],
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
                                      'd = r',
                             'props': ['@property extra_addsd concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when addsd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(64, rax) == fp_add(64, 0, old(rax), '
                                       'old(rcx))'],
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
                                      'd = (d & 0xFFFFFFFF00000000) | (r & 0xFFFFFFFF)',
                             'props': ['@property extra_addss concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when addss xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(32, rax) == fp_add(32, 0, old(rax), '
                                       'old(rcx)) | (old(rax) & 0xffffffff00000000)'],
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
                                    '@ensure rdx == (old(rdx) & -256) | ((old(rax) >> old(rcx)) & '
                                    '1)'],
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
                                       '@ensure rdi == select(sltu(old(rsi), old(rdi)), old(rsi), '
                                       'old(rdi))',
                                       '@ensure rsi == old(rsi)'],
                             'says': []},
 ('cmovae', 'd:reg, s:reg'): {'cost': '@cost 1',
                              'means': '\nif cf == 0\n    d = s\nend',
                              'props': ['@property cmovae_select',
                                        '@given rdi, rsi',
                                        '@when cmp rdi, rsi',
                                        '@when cmovae rdi, rsi',
                                        '@ensure rdi == select((1 - sltu(old(rdi), old(rsi))), '
                                        'old(rsi), old(rdi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('cmovb', 'd:reg, s:reg'): {'cost': '@cost 1',
                             'means': '\nif cf\n    d = s\nend',
                             'props': ['@property cmovb_select',
                                       '@given rdi, rsi',
                                       '@when cmp rdi, rsi',
                                       '@when cmovb rdi, rsi',
                                       '@ensure rdi == select(sltu(old(rdi), old(rsi)), old(rsi), '
                                       'old(rdi))',
                                       '@ensure rsi == old(rsi)'],
                             'says': []},
 ('cmovbe', 'd:reg, s:reg'): {'cost': '@cost 1',
                              'means': '\nif (cf | zf) != 0\n    d = s\nend',
                              'props': ['@property cmovbe_select',
                                        '@given rdi, rsi',
                                        '@when cmp rdi, rsi',
                                        '@when cmovbe rdi, rsi',
                                        '@ensure rdi == select((1 - sltu(old(rsi), old(rdi))), '
                                        'old(rsi), old(rdi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('cmove', 'd:reg, s:reg'): {'cost': '@cost 1',
                             'means': '\nif zf\n    d = s\nend',
                             'props': ['@property cmove_select',
                                       '@given rdi, rsi',
                                       '@when cmp rdi, rsi',
                                       '@when cmove rdi, rsi',
                                       '@ensure rdi == select((1 - sltu(old(rdi), old(rsi)) - '
                                       'sltu(old(rsi), old(rdi))), old(rsi), old(rdi))',
                                       '@ensure rsi == old(rsi)'],
                             'says': []},
 ('cmovg', 'd:reg, s:reg'): {'cost': '@cost 1',
                             'means': '\nif (zf == 0) & (sf == of)\n    d = s\nend',
                             'props': ['@property cmovg_select',
                                       '@given rdi, rsi',
                                       '@when cmp rdi, rsi',
                                       '@when cmovg rdi, rsi',
                                       '@ensure rdi == select(slt(old(rsi), old(rdi)), old(rsi), '
                                       'old(rdi))',
                                       '@ensure rsi == old(rsi)'],
                             'says': []},
 ('cmovge', 'd:reg, s:reg'): {'cost': '@cost 1',
                              'means': '\nif sf == of\n    d = s\nend',
                              'props': ['@property cmovge_select',
                                        '@given rdi, rsi',
                                        '@when cmp rdi, rsi',
                                        '@when cmovge rdi, rsi',
                                        '@ensure rdi == select((1 - slt(old(rdi), old(rsi))), '
                                        'old(rsi), old(rdi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('cmovl', 'd:reg, s:reg'): {'cost': '@cost 1',
                             'means': '\nif sf != of\n    d = s\nend',
                             'props': ['@property cmovl_select',
                                       '@given rdi, rsi',
                                       '@when cmp rdi, rsi',
                                       '@when cmovl rdi, rsi',
                                       '@ensure rdi == select(slt(old(rdi), old(rsi)), old(rsi), '
                                       'old(rdi))',
                                       '@ensure rsi == old(rsi)'],
                             'says': []},
 ('cmovle', 'd:reg, s:reg'): {'cost': '@cost 1',
                              'means': '\nif (zf != 0) | (sf != of)\n    d = s\nend',
                              'props': ['@property cmovle_select',
                                        '@given rdi, rsi',
                                        '@when cmp rdi, rsi',
                                        '@when cmovle rdi, rsi',
                                        '@ensure rdi == select((1 - slt(old(rsi), old(rdi))), '
                                        'old(rsi), old(rdi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('cmovne', 'd:reg, s:reg'): {'cost': '@cost 1',
                              'means': '\nif zf == 0\n    d = s\nend',
                              'props': ['@property cmovne_select',
                                        '@given rdi, rsi',
                                        '@when cmp rdi, rsi',
                                        '@when cmovne rdi, rsi',
                                        '@ensure rdi == select((1 - (1 - sltu(old(rdi), old(rsi)) '
                                        '- sltu(old(rsi), old(rdi)))), old(rsi), old(rdi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('cqo', ''): {'cost': '@cost 1',
               'means': 'rdx = rax >> 63',
               'props': ['@property extra_cqo',
                         '@given rax, rdx',
                         '@when cqo',
                         '@ensure rdx == asr(old(rax), 63)'],
               'says': []},
 ('cvtsi2sd', 'd:xmm, s:reg'): {'cost': '@cost 5',
                                'means': '\n'
                                         'rm = (0x1320 >> (((mxcsr >> 13) & 3) << 2)) & 15\n'
                                         'd = i2f(64, s, 64, 1, rm)\n'
                                         'e = fexc(i2f(64, s, 64, 1, rm))\n'
                                         'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << '
                                         '2) | ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | '
                                         '((e & 1) << 5)',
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
                                          'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << '
                                          '2) | ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) '
                                          '| ((e & 1) << 5)\n'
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
                    'says': ['@says "unsigned divide RDX:RAX by s -> quotient RAX, remainder '
                             'RDX"']},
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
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
                                      'mxcsr = mxcsr | (lshr(eh, 4) & 1) | ((lshr(eh, 3) & 1) << '
                                      '2) | ((lshr(eh, 2) & 1) << 3) | ((lshr(eh, 1) & 1) << 4) | '
                                      '((eh & 1) << 5)\n'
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
                                       '@ensure fp_canon(64, mem1) == fp_div(64, 0, old(mem1), '
                                       'old(mem2))',
                                       '@ensure fp_canon(64, rax) == fp_div(64, 0, old(rax), '
                                       'old(rcx))'],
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
                                      'd = r',
                             'props': ['@property extra_divsd concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when divsd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(64, rax) == fp_div(64, 0, old(rax), '
                                       'old(rcx))'],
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
                                      'd = (d & 0xFFFFFFFF00000000) | (r & 0xFFFFFFFF)',
                             'props': ['@property extra_divss concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when divss xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(32, rax) == fp_div(32, 0, old(rax), '
                                       'old(rcx)) | (old(rax) & 0xffffffff00000000)'],
                             'says': []},
 ('imul', 'd:reg, s:reg'): {'cost': '@cost 3',
                            'means': 'r = d * s\n'
                                     'h = mulh(d, s)\n'
                                     'cf = h != (r >> 63)\n'
                                     'of = h != (r >> 63)\n'
                                     'sf = undefined\n'
                                     'zf = undefined\n'
                                     'af = undefined\n'
                                     'pf = undefined\n'
                                     'd = r',
                            'props': ['@property imul_words',
                                      '@given rdi, rsi',
                                      '@when imul rdi, rsi',
                                      '@ensure rdi == old(rdi) * old(rsi)',
                                      '@ensure rsi == old(rsi)',
                                      '@property aliases_imul',
                                      '@operand dst in rax, r8',
                                      '@operand rhs in rax, r9',
                                      '@given dst, rhs',
                                      '@when imul dst, rhs',
                                      '@ensure dst == (old(dst) * old(rhs))'],
                            'says': []},
 ('imul', 'd:reg, s:reg, v'): {'cost': '@cost 3',
                               'means': 'r = s * v\n'
                                        'h = mulh(s, v)\n'
                                        'cf = h != (r >> 63)\n'
                                        'of = h != (r >> 63)\n'
                                        'sf = undefined\n'
                                        'zf = undefined\n'
                                        'af = undefined\n'
                                        'pf = undefined\n'
                                        'd = r',
                               'props': ['@property product_imm',
                                         '@given rdi, rsi',
                                         '@when imul rdi, rsi, (-129)',
                                         '@ensure rdi == old(rsi) * -129',
                                         '@ensure rsi == old(rsi)'],
                               'says': ['@says "signed multiply by an immediate: imm8 '
                                        'sign-extended (6B) or imm32 (69); CF and OF set when the '
                                        'product overflows"']},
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
 ('jmp.near', 't'): {'cost': '@cost 1',
                     'means': 'pc = t',
                     'props': ['@property control_jmp_near',
                               '@given rax',
                               '@exit always',
                               '@when jmp.near taken',
                               '@ensure taken == 1'],
                     'says': []},
 ('jmp.short', 't'): {'cost': '@cost 1',
                      'means': 'pc = t',
                      'props': ['@property control_jmp_short',
                                '@given rax',
                                '@exit always',
                                '@when jmp.short taken',
                                '@ensure taken == 1'],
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
                          '@ensure taken == (((old(rax) ^ old(rcx)) & (old(rax) ^ (old(rax) - '
                          'old(rcx)))) >> 63) ^ 1'],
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
                         '@ensure taken == (((old(rax) ^ old(rcx)) & (old(rax) ^ (old(rax) - '
                         'old(rcx)))) >> 63)'],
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
 ('lock.cmpxchg', '[b:reg + o], s:reg'): {'cost': '@cost 10',
                                          'means': 'a = b + o\n'
                                                   'm = load(8, a)\n'
                                                   'x = rax\n'
                                                   'r = x - m\n'
                                                   'cf = ult(x, m)\n'
                                                   'of = lshr((x ^ m) & (x ^ r), 63) & 1\n'
                                                   'af = lshr(x ^ m ^ r, 4) & 1\n'
                                                   'sf = lshr(r, 63) & 1\n'
                                                   'zf = r == 0\n'
                                                   'pf = (cpop(r & 255) & 1) == 0\n'
                                                   'if x == m\n'
                                                   '    store(8, a, s)\n'
                                                   'else\n'
                                                   '    rax = m\n'
                                                   'end',
                                          'props': ['@property locked_lock_cmpxchg',
                                                    '@given rax, rcx',
                                                    '@memory rdx 8',
                                                    '@when lock.cmpxchg [rdx + 8], rcx',
                                                    '@ensure mem1 == select(old(rax) ^ old(mem1), '
                                                    'old(mem1), old(rcx))',
                                                    '@ensure rax == old(mem1)',
                                                    '@ensure rcx == old(rcx)'],
                                          'says': ['@says "atomic compare-and-exchange [b + o] '
                                                   'with RAX -> s"']},
 ('lock.xadd', '[b:reg + o], s:reg'): {'cost': '@cost 10',
                                       'means': 'a = b + o\n'
                                                'm = load(8, a)\n'
                                                'y = s\n'
                                                'r = m + y\n'
                                                'cf = ult(r, m)\n'
                                                'of = lshr((m ^ r) & (y ^ r), 63) & 1\n'
                                                'af = lshr(m ^ y ^ r, 4) & 1\n'
                                                'sf = lshr(r, 63) & 1\n'
                                                'zf = r == 0\n'
                                                'pf = (cpop(r & 255) & 1) == 0\n'
                                                'store(8, a, r)\n'
                                                's = m',
                                       'props': ['@property locked_lock_xadd',
                                                 '@given rax, rcx',
                                                 '@memory rdx 8',
                                                 '@when lock.xadd [rdx + 8], rax',
                                                 '@ensure mem1 == old(mem1) + old(rax)',
                                                 '@ensure rax == old(mem1)',
                                                 '@ensure rcx == old(rcx)'],
                                       'says': ['@says "atomic fetch-and-add [b + o] += s (old '
                                                'value returned in s)"']},
 ('maxsd', 'd:xmm, s:xmm'): {'cost': '@cost 4',
                             'means': '\n'
                                      'if flt(64, s, d)\n'
                                      '    r = d\n'
                                      'else\n'
                                      '    r = s\n'
                                      'end\n'
                                      'e = fexc(flt(64, d, s))\n'
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
                                      'd = r',
                             'props': ['@property extra_minsd concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when minsd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure rax == fp_x86_min(64, 0, old(rax), old(rcx))'],
                             'says': []},
 ('movq', 'd:reg, s:xmm'): {'cost': '@cost 2',
                            'means': 'd = s',
                            'props': ['@property movq_out',
                                      '@given r8, r9',
                                      '@when movq xmm15, r9',
                                      '@when movq r8, xmm15',
                                      '@ensure r8 == old(r9)',
                                      '@ensure r9 == old(r9)'],
                            'says': []},
 ('movq', 'd:xmm, s:reg'): {'cost': '@cost 1',
                            'means': 'd = s\nxmmh[idx(d)] = 0',
                            'props': ['@property movq_in',
                                      '@given r8, r9',
                                      '@when movq xmm15, r9',
                                      '@when movq r8, xmm15',
                                      '@ensure r8 == old(r9)',
                                      '@ensure r9 == old(r9)'],
                            'says': []},
 ('movsd', '[b:reg + o], s:xmm'): {'cost': '@cost 1',
                                   'means': 'store(8, b + o, s)',
                                   'props': ['@property transfer_write_movsd',
                                             '@given rax',
                                             '@memory rdx 8',
                                             '@when movq xmm15, rax',
                                             '@when movsd [rdx + 8], xmm15',
                                             '@ensure mem1 == (old(mem1) & (-1 ^ '
                                             '0xffffffffffffffff)) | (old(rax) & '
                                             '0xffffffffffffffff)'],
                                   'says': []},
 ('movsd', 'd:xmm, [b:reg + o]'): {'cost': '@cost 5',
                                   'means': 'd = load(8, b + o)\nxmmh[idx(d)] = 0',
                                   'props': ['@property transfer_read_movsd',
                                             '@given rax',
                                             '@memory rdx 8',
                                             '@when movq xmm15, rax',
                                             '@when movsd xmm15, [rdx + 8]',
                                             '@when movq rax, xmm15',
                                             '@ensure rax == old(mem1) & 0xffffffffffffffff',
                                             '@ensure mem1 == old(mem1)'],
                                   'says': []},
 ('movsd', 'd:xmm, s:xmm'): {'cost': '@cost 1',
                             'means': 'd = s',
                             'props': ['@property movsd_bits',
                                       '@given r8, r9',
                                       '@when movq xmm15, r8',
                                       '@when movq xmm1, r9',
                                       '@when movsd xmm15, xmm1',
                                       '@when movq r8, xmm15',
                                       '@ensure r8 == old(r9)',
                                       '@ensure r9 == old(r9)'],
                             'says': []},
 ('movss', '[b:reg + o], s:xmm'): {'cost': '@cost 1',
                                   'means': 'store(4, b + o, s)',
                                   'props': ['@property transfer_write_movss',
                                             '@given rax',
                                             '@memory rdx 8',
                                             '@when movq xmm15, rax',
                                             '@when movss [rdx + 8], xmm15',
                                             '@ensure mem1 == (old(mem1) & (-1 ^ 0xffffffff)) | '
                                             '(old(rax) & 0xffffffff)'],
                                   'says': []},
 ('movss', 'd:xmm, [b:reg + o]'): {'cost': '@cost 5',
                                   'means': 'd = load(4, b + o)\nxmmh[idx(d)] = 0',
                                   'props': ['@property transfer_read_movss',
                                             '@given rax',
                                             '@memory rdx 8',
                                             '@when movq xmm15, rax',
                                             '@when movss xmm15, [rdx + 8]',
                                             '@when movq rax, xmm15',
                                             '@ensure rax == old(mem1) & 0xffffffff',
                                             '@ensure mem1 == old(mem1)'],
                                   'says': []},
 ('movss', 'd:xmm, s:xmm'): {'cost': '@cost 1',
                             'means': 'd = (d & 0xFFFFFFFF00000000) | (s & 0xFFFFFFFF)',
                             'props': ['@property movss_bits',
                                       '@given r8, r9',
                                       '@when movq xmm15, r8',
                                       '@when movq xmm1, r9',
                                       '@when movss xmm15, xmm1',
                                       '@when movq r8, xmm15',
                                       '@ensure r8 == (old(r8) & 0xffffffff00000000) | (old(r9) & '
                                       '0xffffffff)',
                                       '@ensure r9 == old(r9)'],
                             'says': []},
 ('movsx', 'd:reg, s:reg16'): {'cost': '@cost 1',
                               'means': 'd = sext(16, s)',
                               'props': ['@property movsx16',
                                         '@given rdi, rsi',
                                         '@when movsx rdi, si',
                                         '@ensure rdi == asr(old(rsi) << 48, 48)',
                                         '@ensure rsi == old(rsi)'],
                               'says': []},
 ('movsx', 'd:reg, s:reg32'): {'cost': '@cost 1',
                               'means': 'd = sext(32, s)',
                               'props': ['@property movsx32',
                                         '@given rdi, rsi',
                                         '@when movsx rdi, esi',
                                         '@ensure rdi == asr(old(rsi) << 32, 32)',
                                         '@ensure rsi == old(rsi)'],
                               'says': []},
 ('movsx', 'd:reg, s:reg8'): {'cost': '@cost 1',
                              'means': 'd = sext(8, s)',
                              'props': ['@property movsx8',
                                        '@given rdi, rsi',
                                        '@when movsx rdi, sil',
                                        '@ensure rdi == asr(old(rsi) << 56, 56)',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('movzx', 'd:reg, s:reg16'): {'cost': '@cost 1',
                               'means': 'd = s',
                               'props': ['@property movzx16',
                                         '@given rdi, rsi',
                                         '@when movzx rdi, si',
                                         '@ensure rdi == old(rsi) & 65535',
                                         '@ensure rsi == old(rsi)'],
                               'says': []},
 ('movzx', 'd:reg, s:reg8'): {'cost': '@cost 1',
                              'means': 'd = s',
                              'props': ['@property movzx8',
                                        '@given rdi, rsi',
                                        '@when movzx rdi, sil',
                                        '@ensure rdi == old(rsi) & 255',
                                        '@ensure rsi == old(rsi)'],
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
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
                                      'mxcsr = mxcsr | (lshr(eh, 4) & 1) | ((lshr(eh, 3) & 1) << '
                                      '2) | ((lshr(eh, 2) & 1) << 3) | ((lshr(eh, 1) & 1) << 4) | '
                                      '((eh & 1) << 5)\n'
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
                                       '@ensure fp_canon(64, mem1) == fp_mul(64, 0, old(mem1), '
                                       'old(mem2))',
                                       '@ensure fp_canon(64, rax) == fp_mul(64, 0, old(rax), '
                                       'old(rcx))'],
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
                                      'd = r',
                             'props': ['@property extra_mulsd concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when mulsd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(64, rax) == fp_mul(64, 0, old(rax), '
                                       'old(rcx))'],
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
                                      'd = (d & 0xFFFFFFFF00000000) | (r & 0xFFFFFFFF)',
                             'props': ['@property extra_mulss concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when mulss xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(32, rax) == fp_mul(32, 0, old(rax), '
                                       'old(rcx)) | (old(rax) & 0xffffffff00000000)'],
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
                    'props': ['@property negate',
                              '@given rdi',
                              '@when neg rdi',
                              '@ensure rdi == -old(rdi)'],
                    'says': []},
 ('nop', ''): {'cost': '@cost 1',
               'means': 'pc = pc.next',
               'props': ['@property control_nop',
                         '@given rax',
                         '@encoding 90',
                         '@when nop',
                         '@ensure rax == old(rax)'],
               'says': []},
 ('not', 'd:reg'): {'cost': '@cost 1',
                    'means': 'd = ~d',
                    'props': ['@property complement',
                              '@given rdi',
                              '@when not rdi',
                              '@ensure rdi == old(rdi) ^ -1'],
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
 ('pop', 'r:reg'): {'cost': '@cost 5',
                    'means': 'v = load(8, rsp)\nrsp = rsp + 8\nr = v',
                    'props': ['@property control_pop',
                              '@given rax',
                              '@memory rsp',
                              '@when pop rax',
                              '@ensure rax == old(mem1)',
                              '@ensure rsp == old(rsp) + 8'],
                    'says': []},
 ('popcnt', 'd:reg, s:reg'): {'cost': '@cost 3',
                              'means': '\n'
                                       'zf = s == 0\n'
                                       'cf = 0\n'
                                       'of = 0\n'
                                       'sf = 0\n'
                                       'af = 0\n'
                                       'pf = 0\n'
                                       'd = cpop(s)',
                              'props': ['@property popcnt_word',
                                        '@given rdi, rsi',
                                        '@when popcnt rdi, rsi',
                                        '@ensure rdi == popcount(old(rsi))',
                                        '@ensure rsi == old(rsi)'],
                              'says': []},
 ('push', 'r:reg'): {'cost': '@cost 2',
                     'means': 'v = r\na = rsp - 8\nstore(8, a, v)\nrsp = a',
                     'props': ['@property control_push',
                               '@given rax',
                               '@memory rsp -8',
                               '@when push rax',
                               '@ensure mem1 == old(rax)',
                               '@ensure rsp == old(rsp) - 8'],
                     'says': []},
 ('ret', ''): {'cost': '@cost 5',
               'means': '\nn = load(8, rsp)\nrsp = rsp + 8\npc = n',
               'props': ['@property encoding_ret bytes',
                         '@when ret',
                         '@ensure size == 1',
                         '@ensure little == 0xc3'],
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
 ('sar', 'd:reg, "cl"'): {'cost': '@cost 1',
                          'means': 'c = rcx & 63\n'
                                   'if c != 0\n'
                                   '    r = d >> c\n'
                                   '    cf = lshr(d, c - 1) & 1\n'
                                   '    if c == 1\n'
                                   '        of = 0\n'
                                   '    else\n'
                                   '        of = undefined\n'
                                   '    end\n'
                                   '    af = undefined\n'
                                   '    sf = lshr(r, 63) & 1\n'
                                   '    zf = r == 0\n'
                                   '    pf = (cpop(r & 255) & 1) == 0\n'
                                   '    d = r\n'
                                   'end',
                          'props': ['@property sar_variable',
                                    '@given rdi, rcx',
                                    '@when sar rdi, cl',
                                    '@ensure rdi == asr(old(rdi), (old(rcx) & 63))',
                                    '@ensure rcx == old(rcx)'],
                          'says': []},
 ('sar', 'd:reg, n'): {'cost': '@cost 1',
                       'means': 'c = n & 63\n'
                                'if c != 0\n'
                                '    r = d >> c\n'
                                '    cf = lshr(d, c - 1) & 1\n'
                                '    if c == 1\n'
                                '        of = 0\n'
                                '    else\n'
                                '        of = undefined\n'
                                '    end\n'
                                '    af = undefined\n'
                                '    sf = lshr(r, 63) & 1\n'
                                '    zf = r == 0\n'
                                '    pf = (cpop(r & 255) & 1) == 0\n'
                                '    d = r\n'
                                'end',
                       'props': ['@property sar_fixed',
                                 '@given rdi',
                                 '@when sar rdi, 63',
                                 '@ensure rdi == asr(old(rdi), 63)'],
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
                                 '@ensure rdi == (old(rdi) & -256) | (1 - sltu(old(rdi), '
                                 'old(rsi)))',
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
                                 '@ensure rdi == (old(rdi) & -256) | (1 - sltu(old(rsi), '
                                 'old(rdi)))',
                                 '@ensure rsi == old(rsi)'],
                       'says': []},
 ('sete', 'd:reg8'): {'cost': '@cost 1',
                      'means': '\nif zf\n    d = 1\nelse\n    d = 0\nend',
                      'props': ['@property sete_byte',
                                '@given rdi, rsi',
                                '@when cmp rdi, rsi',
                                '@when sete dil',
                                '@ensure rdi == (old(rdi) & -256) | (1 - sltu(old(rdi), old(rsi)) '
                                '- sltu(old(rsi), old(rdi)))',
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
                                 '@ensure rdi == (old(rdi) & -256) | (1 - (1 - sltu(old(rdi), '
                                 'old(rsi)) - sltu(old(rsi), old(rdi))))',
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
 ('shl', 'd:reg, "cl"'): {'cost': '@cost 1',
                          'means': 'c = rcx & 63\n'
                                   'if c != 0\n'
                                   '    r = d << c\n'
                                   '    cf = lshr(d, 64 - c) & 1\n'
                                   '    if c == 1\n'
                                   '        of = lshr(r, 63) ^ cf\n'
                                   '    else\n'
                                   '        of = undefined\n'
                                   '    end\n'
                                   '    af = undefined\n'
                                   '    sf = lshr(r, 63) & 1\n'
                                   '    zf = r == 0\n'
                                   '    pf = (cpop(r & 255) & 1) == 0\n'
                                   '    d = r\n'
                                   'end',
                          'props': ['@property shl_variable',
                                    '@given rdi, rcx',
                                    '@when shl rdi, cl',
                                    '@ensure rdi == old(rdi) << (old(rcx) & 63)',
                                    '@ensure rcx == old(rcx)'],
                          'says': []},
 ('shl', 'd:reg, n'): {'cost': '@cost 1',
                       'means': 'c = n & 63\n'
                                'if c != 0\n'
                                '    r = d << c\n'
                                '    cf = lshr(d, 64 - c) & 1\n'
                                '    if c == 1\n'
                                '        of = lshr(r, 63) ^ cf\n'
                                '    else\n'
                                '        of = undefined\n'
                                '    end\n'
                                '    af = undefined\n'
                                '    sf = lshr(r, 63) & 1\n'
                                '    zf = r == 0\n'
                                '    pf = (cpop(r & 255) & 1) == 0\n'
                                '    d = r\n'
                                'end',
                       'props': ['@property shl_fixed',
                                 '@given rdi',
                                 '@when shl rdi, 63',
                                 '@ensure rdi == old(rdi) << 63'],
                       'says': []},
 ('shr', 'd:reg, "cl"'): {'cost': '@cost 1',
                          'means': 'c = rcx & 63\n'
                                   'if c != 0\n'
                                   '    r = lshr(d, c)\n'
                                   '    cf = lshr(d, c - 1) & 1\n'
                                   '    if c == 1\n'
                                   '        of = lshr(d, 63)\n'
                                   '    else\n'
                                   '        of = undefined\n'
                                   '    end\n'
                                   '    af = undefined\n'
                                   '    sf = lshr(r, 63) & 1\n'
                                   '    zf = r == 0\n'
                                   '    pf = (cpop(r & 255) & 1) == 0\n'
                                   '    d = r\n'
                                   'end',
                          'props': ['@property shr_variable',
                                    '@given rdi, rcx',
                                    '@when shr rdi, cl',
                                    '@ensure rdi == old(rdi) >> (old(rcx) & 63)',
                                    '@ensure rcx == old(rcx)'],
                          'says': []},
 ('shr', 'd:reg, n'): {'cost': '@cost 1',
                       'means': 'c = n & 63\n'
                                'if c != 0\n'
                                '    r = lshr(d, c)\n'
                                '    cf = lshr(d, c - 1) & 1\n'
                                '    if c == 1\n'
                                '        of = lshr(d, 63)\n'
                                '    else\n'
                                '        of = undefined\n'
                                '    end\n'
                                '    af = undefined\n'
                                '    sf = lshr(r, 63) & 1\n'
                                '    zf = r == 0\n'
                                '    pf = (cpop(r & 255) & 1) == 0\n'
                                '    d = r\n'
                                'end',
                       'props': ['@property shr_fixed',
                                 '@given rdi',
                                 '@when shr rdi, 63',
                                 '@ensure rdi == old(rdi) >> 63'],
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
                                       'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                       '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e '
                                       '& 1) << 5)\n'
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
                                       'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                       '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e '
                                       '& 1) << 5)\n'
                                       'd = (d & 0xFFFFFFFF00000000) | (r & 0xFFFFFFFF)',
                              'props': ['@property extra_sqrtss concrete-x64',
                                        '@given rax, rcx',
                                        '@when movq xmm1, rax',
                                        '@when movq xmm2, rcx',
                                        '@when sqrtss xmm1, xmm1',
                                        '@when movq rax, xmm1',
                                        '@ensure fp_canon(32, rax) == fp_sqrt(32, 0, old(rax)) | '
                                        '(old(rax) & 0xffffffff00000000)'],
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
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
                                      'mxcsr = mxcsr | (lshr(eh, 4) & 1) | ((lshr(eh, 3) & 1) << '
                                      '2) | ((lshr(eh, 2) & 1) << 3) | ((lshr(eh, 1) & 1) << 4) | '
                                      '((eh & 1) << 5)\n'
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
                                       '@ensure fp_canon(64, mem1) == fp_sub(64, 0, old(mem1), '
                                       'old(mem2))',
                                       '@ensure fp_canon(64, rax) == fp_sub(64, 0, old(rax), '
                                       'old(rcx))'],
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
                                      'd = r',
                             'props': ['@property extra_subsd concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when subsd xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(64, rax) == fp_sub(64, 0, old(rax), '
                                       'old(rcx))'],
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
                                      'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << 2) '
                                      '| ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | ((e & '
                                      '1) << 5)\n'
                                      'd = (d & 0xFFFFFFFF00000000) | (r & 0xFFFFFFFF)',
                             'props': ['@property extra_subss concrete-x64',
                                       '@given rax, rcx',
                                       '@when movq xmm1, rax',
                                       '@when movq xmm2, rcx',
                                       '@when subss xmm1, xmm2',
                                       '@when movq rax, xmm1',
                                       '@ensure fp_canon(32, rax) == fp_sub(32, 0, old(rax), '
                                       'old(rcx)) | (old(rax) & 0xffffffff00000000)'],
                             'says': []},
 ('syscall', ''): {'cost': None,
                   'means': 'trap "syscall"',
                   'props': ['@property encoding_syscall bytes',
                             '@when syscall',
                             '@ensure size == 2',
                             '@ensure little == 0x050f'],
                   'says': []},
 ('test', 'd:reg, s:reg'): {'cost': '@cost 1',
                            'means': 'r = d & s\n'
                                     'cf = 0\n'
                                     'of = 0\n'
                                     'af = undefined\n'
                                     'sf = lshr(r, 63) & 1\n'
                                     'zf = r == 0\n'
                                     'pf = (cpop(r & 255) & 1) == 0',
                            'props': ['@property extra_test_64_reg',
                                      '@given rax, rcx, rdx',
                                      '@when test rax, rcx',
                                      '@when sete dl',
                                      '@ensure rdx == (old(rdx) & -256) | (select((old(rax) & '
                                      'old(rcx)) & 0xffffffffffffffff, 0, 1))'],
                            'says': []},
 ('test', 'd:reg, v'): {'cost': '@cost 1',
                        'means': 'r = d & v\n'
                                 'cf = 0\n'
                                 'of = 0\n'
                                 'af = undefined\n'
                                 'sf = lshr(r, 63) & 1\n'
                                 'zf = r == 0\n'
                                 'pf = (cpop(r & 255) & 1) == 0',
                        'props': ['@property extra_test_64_imm',
                                  '@given rax, rcx, rdx',
                                  '@when test rax, 127',
                                  '@when sete dl',
                                  '@ensure rdx == (old(rdx) & -256) | (select((old(rax) & 127) & '
                                  '0xffffffffffffffff, 0, 1))'],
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
                                        'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << '
                                        '2) | ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | '
                                        '((e & 1) << 5)',
                               'props': ['@property extra_ucomisd concrete-x64',
                                         '@given rax, rcx, rdx',
                                         '@when movq xmm1, rax',
                                         '@when movq xmm2, rcx',
                                         '@when ucomisd xmm1, xmm2',
                                         '@when setp dl',
                                         '@ensure rdx == (old(rdx) & -256) | fp_unordered(64, 0, '
                                         'old(rax), old(rcx))'],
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
                                        'mxcsr = mxcsr | (lshr(e, 4) & 1) | ((lshr(e, 3) & 1) << '
                                        '2) | ((lshr(e, 2) & 1) << 3) | ((lshr(e, 1) & 1) << 4) | '
                                        '((e & 1) << 5)',
                               'props': ['@property extra_ucomiss concrete-x64',
                                         '@given rax, rcx, rdx',
                                         '@when movq xmm1, rax',
                                         '@when movq xmm2, rcx',
                                         '@when ucomiss xmm1, xmm2',
                                         '@when setp dl',
                                         '@ensure rdx == (old(rdx) & -256) | fp_unordered(32, 0, '
                                         'old(rax), old(rcx))'],
                               'says': []},
 ('ud2', ''): {'cost': None,
               'means': 'trap "illegal"',
               'props': ['@property control_ud2',
                         '@given rax',
                         '@encoding 0f0b',
                         '@when ud2',
                         '@trap illegal'],
               'says': []},
 ('xchg', '[b:reg + o], s:reg'): {'cost': '@cost 10 uops=8',
                                  'means': 'a = b + o\nt = load(8, a)\nstore(8, a, s)\ns = t',
                                  'props': ['@property locked_xchg',
                                            '@given rax, rcx',
                                            '@memory rdx 8',
                                            '@when xchg [rdx + 8], rax',
                                            '@ensure mem1 == old(rax)',
                                            '@ensure rax == old(mem1)',
                                            '@ensure rcx == old(rcx)'],
                                  'says': ['@says "atomic exchange with memory (LOCK is implicit '
                                           'for XCHG with memory operand)"']},
 ('xchg', 'd:reg, s:reg'): {'cost': '@cost 2 uops=3',
                            'means': 't = d\nd = s\ns = t',
                            'props': ['@property exchange',
                                      '@given rdi, rsi',
                                      '@when xchg rdi, rsi',
                                      '@ensure rdi == old(rsi)',
                                      '@ensure rsi == old(rdi)'],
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

EBPF_CORE_META = {('add', 'd:reg, s:reg'): {'cost': '@cost 1',
                           'means': 'd = d + s',
                           'props': ['@property fields_add_reg bytes',
                                     '@given rd:u8, rs:u8',
                                     '@assume rd < 10',
                                     '@assume rs < 11',
                                     '@when let .d : reg = rd',
                                     '@when let .s : reg = rs',
                                     '@when add .d, .s',
                                     '@ensure size == 8',
                                     '@ensure byte(0) == 0xf',
                                     '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                     '@ensure word(0) >> 16 == 0',
                                     '@ensure word(4) == 0',
                                     '@property run_add_reg ebpf-vm',
                                     '@given a0, b0, mem',
                                     '@when add r0, r1',
                                     '@ensure result("add_reg", 64)']},
 ('add', 'd:reg, v'): {'cost': '@cost 1',
                       'means': 'd = d + sext(32, v)',
                       'props': ['@property add bytes',
                                 '@given n:u32',
                                 '@when add r9, n - 2147483648',
                                 '@ensure size == 8',
                                 '@ensure word(0) == 0x907',
                                 '@ensure word(4) == old(n) ^ 2147483648',
                                 '@property run_add_imm ebpf-vm',
                                 '@given a0, b0, mem',
                                 '@when add r0, -7',
                                 '@ensure result("add_imm", 64)']},
 ('add32', 'd:reg, s:reg'): {'props': ['@property fields_add32_reg bytes',
                                       '@given rd:u8, rs:u8',
                                       '@assume rd < 10',
                                       '@assume rs < 11',
                                       '@when let .d : reg = rd',
                                       '@when let .s : reg = rs',
                                       '@when add32 .d, .s',
                                       '@ensure size == 8',
                                       '@ensure byte(0) == 0xc',
                                       '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                       '@ensure word(0) >> 16 == 0',
                                       '@ensure word(4) == 0',
                                       '@property run_add32_reg ebpf-vm',
                                       '@given a0, b0, mem',
                                       '@when add32 r0, r1',
                                       '@ensure result("add_reg", 32)']},
 ('add32', 'd:reg, v'): {'props': ['@property fields_add32 bytes',
                                   '@given rd:u8, k:u32',
                                   '@assume rd < 10',
                                   '@when let .d : reg = rd',
                                   '@when add32 .d, k - 2147483648',
                                   '@ensure size == 8',
                                   '@ensure byte(0) == 0x4',
                                   '@ensure byte(1) == old(rd) | (0 << 4)',
                                   '@ensure word(0) >> 16 == 0',
                                   '@ensure word(4) == (old(k) ^ 0x80000000)',
                                   '@property run_add32_imm ebpf-vm',
                                   '@given a0, b0, mem',
                                   '@when add32 r0, -7',
                                   '@ensure result("add_imm", 32)']},
 ('and', 'd:reg, s:reg'): {'cost': '@cost 1',
                           'means': 'd = d & s',
                           'props': ['@property fields_and_reg bytes',
                                     '@given rd:u8, rs:u8',
                                     '@assume rd < 10',
                                     '@assume rs < 11',
                                     '@when let .d : reg = rd',
                                     '@when let .s : reg = rs',
                                     '@when and .d, .s',
                                     '@ensure size == 8',
                                     '@ensure byte(0) == 0x5f',
                                     '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                     '@ensure word(0) >> 16 == 0',
                                     '@ensure word(4) == 0',
                                     '@property run_and_reg ebpf-vm',
                                     '@given a0, b0, mem',
                                     '@when and r0, r1',
                                     '@ensure result("and_reg", 64)']},
 ('and', 'd:reg, v'): {'cost': '@cost 1',
                       'means': 'd = d & sext(32, v)',
                       'props': ['@property and bytes',
                                 '@given n:u32',
                                 '@when and r9, n - 2147483648',
                                 '@ensure size == 8',
                                 '@ensure word(0) == 0x957',
                                 '@ensure word(4) == old(n) ^ 2147483648',
                                 '@property run_and_imm ebpf-vm',
                                 '@given a0, b0, mem',
                                 '@when and r0, -7',
                                 '@ensure result("and_imm", 64)']},
 ('arsh', 'd:reg, s:reg'): {'cost': '@cost 1',
                            'means': 'd = d >> (s & 63)',
                            'props': ['@property fields_arsh_reg bytes',
                                      '@given rd:u8, rs:u8',
                                      '@assume rd < 10',
                                      '@assume rs < 11',
                                      '@when let .d : reg = rd',
                                      '@when let .s : reg = rs',
                                      '@when arsh .d, .s',
                                      '@ensure size == 8',
                                      '@ensure byte(0) == 0xcf',
                                      '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                      '@ensure word(0) >> 16 == 0',
                                      '@ensure word(4) == 0',
                                      '@property run_arsh_reg ebpf-vm',
                                      '@given a0, b0, mem',
                                      '@when arsh r0, r1',
                                      '@ensure result("arsh_reg", 64)']},
 ('arsh', 'd:reg, v'): {'props': ['@property arsh bytes',
                                  '@given n:u32',
                                  '@when arsh r9, n & 63',
                                  '@ensure size == 8',
                                  '@ensure word(0) == 0x9c7',
                                  '@ensure word(4) == old(n) & 63',
                                  '@property run_arsh_imm ebpf-vm',
                                  '@given a0, b0, mem',
                                  '@when arsh r0, 7',
                                  '@ensure result("arsh_imm", 64)']},
 ('call', 'id'): {'props': ['@property fields_call bytes',
                            '@given k:u32',
                            '@when call k - 2147483648',
                            '@ensure size == 8',
                            '@ensure byte(0) == 0x85',
                            '@ensure byte(1) == 0 | (0 << 4)',
                            '@ensure word(0) >> 16 == 0',
                            '@ensure word(4) == (old(k) ^ 0x80000000)']},
 ('div', 'd:reg, s:reg'): {'props': ['@property fields_div_reg bytes',
                                     '@given rd:u8, rs:u8',
                                     '@assume rd < 10',
                                     '@assume rs < 11',
                                     '@when let .d : reg = rd',
                                     '@when let .s : reg = rs',
                                     '@when div .d, .s',
                                     '@ensure size == 8',
                                     '@ensure byte(0) == 0x3f',
                                     '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                     '@ensure word(0) >> 16 == 0',
                                     '@ensure word(4) == 0',
                                     '@property run_div_reg ebpf-vm',
                                     '@given a0, b0, mem',
                                     '@when div r0, r1',
                                     '@ensure result("div_reg", 64)']},
 ('div', 'd:reg, v'): {'props': ['@property div bytes',
                                 '@given n:u32',
                                 '@when div r9, n - 2147483648',
                                 '@ensure size == 8',
                                 '@ensure word(0) == 0x937',
                                 '@ensure word(4) == old(n) ^ 2147483648',
                                 '@property run_div_imm ebpf-vm',
                                 '@given a0, b0, mem',
                                 '@when div r0, -7',
                                 '@ensure result("div_imm", 64)']},
 ('exit', ''): {'props': ['@property fields_exit bytes',
                          '@when exit',
                          '@ensure size == 8',
                          '@ensure byte(0) == 0x95',
                          '@ensure byte(1) == 0 | (0 << 4)',
                          '@ensure word(0) >> 16 == 0',
                          '@ensure word(4) == 0',
                          '@property run_exit ebpf-vm',
                          '@given a0, b0, mem',
                          '@when exit',
                          '@ensure result("exit", 64)']},
 ('ja', 't'): {'props': ['@property fields_ja bytes',
                         '@given dist:u16',
                         '@when ja $ + 8 + (dist - 32768) * 8',
                         '@ensure size == 8',
                         '@ensure byte(0) == 0x5',
                         '@ensure byte(1) == 0 | (0 << 4)',
                         '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                         '@ensure word(4) == 0',
                         '@property run_ja ebpf-vm',
                         '@given a0, b0, mem',
                         '@when ja $ + 16',
                         '@ensure result("ja", 64)']},
 ('jeq', 'd:reg, s:reg, t'): {'cost': '@cost 1',
                              'means': 'if d == s\n    pc = t\nend',
                              'props': ['@property fields_jeq_reg bytes',
                                        '@given rd:u8, rs:u8, dist:u16',
                                        '@assume rd < 10',
                                        '@assume rs < 11',
                                        '@when let .d : reg = rd',
                                        '@when let .s : reg = rs',
                                        '@when jeq .d, .s, $ + 8 + (dist - 32768) * 8',
                                        '@ensure size == 8',
                                        '@ensure byte(0) == 0x1d',
                                        '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                        '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                        '@ensure word(4) == 0',
                                        '@property run_jeq_reg ebpf-vm',
                                        '@given a0, b0, mem',
                                        '@when jeq r0, r1, $ + 16',
                                        '@ensure result("jeq_reg", 64)']},
 ('jeq', 'd:reg, v, t'): {'props': ['@property fields_jeq bytes',
                                    '@given rd:u8, k:u32, dist:u16',
                                    '@assume rd < 10',
                                    '@when let .d : reg = rd',
                                    '@when jeq .d, k - 2147483648, $ + 8 + (dist - 32768) * 8',
                                    '@ensure size == 8',
                                    '@ensure byte(0) == 0x15',
                                    '@ensure byte(1) == old(rd) | (0 << 4)',
                                    '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                    '@ensure word(4) == (old(k) ^ 0x80000000)',
                                    '@property run_jeq_imm ebpf-vm',
                                    '@given a0, b0, mem',
                                    '@when jeq r0, -7, $ + 16',
                                    '@ensure result("jeq_imm", 64)']},
 ('jge', 'd:reg, s:reg, t'): {'cost': '@cost 1',
                              'means': 'if ule(s, d)\n    pc = t\nend',
                              'props': ['@property fields_jge_reg bytes',
                                        '@given rd:u8, rs:u8, dist:u16',
                                        '@assume rd < 10',
                                        '@assume rs < 11',
                                        '@when let .d : reg = rd',
                                        '@when let .s : reg = rs',
                                        '@when jge .d, .s, $ + 8 + (dist - 32768) * 8',
                                        '@ensure size == 8',
                                        '@ensure byte(0) == 0x3d',
                                        '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                        '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                        '@ensure word(4) == 0',
                                        '@property run_jge_reg ebpf-vm',
                                        '@given a0, b0, mem',
                                        '@when jge r0, r1, $ + 16',
                                        '@ensure result("jge_reg", 64)']},
 ('jge', 'd:reg, v, t'): {'props': ['@property fields_jge bytes',
                                    '@given rd:u8, k:u32, dist:u16',
                                    '@assume rd < 10',
                                    '@when let .d : reg = rd',
                                    '@when jge .d, k - 2147483648, $ + 8 + (dist - 32768) * 8',
                                    '@ensure size == 8',
                                    '@ensure byte(0) == 0x35',
                                    '@ensure byte(1) == old(rd) | (0 << 4)',
                                    '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                    '@ensure word(4) == (old(k) ^ 0x80000000)',
                                    '@property run_jge_imm ebpf-vm',
                                    '@given a0, b0, mem',
                                    '@when jge r0, -7, $ + 16',
                                    '@ensure result("jge_imm", 64)']},
 ('jgt', 'd:reg, s:reg, t'): {'cost': '@cost 1',
                              'means': 'if ult(s, d)\n    pc = t\nend',
                              'props': ['@property fields_jgt_reg bytes',
                                        '@given rd:u8, rs:u8, dist:u16',
                                        '@assume rd < 10',
                                        '@assume rs < 11',
                                        '@when let .d : reg = rd',
                                        '@when let .s : reg = rs',
                                        '@when jgt .d, .s, $ + 8 + (dist - 32768) * 8',
                                        '@ensure size == 8',
                                        '@ensure byte(0) == 0x2d',
                                        '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                        '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                        '@ensure word(4) == 0',
                                        '@property run_jgt_reg ebpf-vm',
                                        '@given a0, b0, mem',
                                        '@when jgt r0, r1, $ + 16',
                                        '@ensure result("jgt_reg", 64)']},
 ('jgt', 'd:reg, v, t'): {'props': ['@property fields_jgt bytes',
                                    '@given rd:u8, k:u32, dist:u16',
                                    '@assume rd < 10',
                                    '@when let .d : reg = rd',
                                    '@when jgt .d, k - 2147483648, $ + 8 + (dist - 32768) * 8',
                                    '@ensure size == 8',
                                    '@ensure byte(0) == 0x25',
                                    '@ensure byte(1) == old(rd) | (0 << 4)',
                                    '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                    '@ensure word(4) == (old(k) ^ 0x80000000)',
                                    '@property run_jgt_imm ebpf-vm',
                                    '@given a0, b0, mem',
                                    '@when jgt r0, -7, $ + 16',
                                    '@ensure result("jgt_imm", 64)']},
 ('jle', 'd:reg, s:reg, t'): {'cost': '@cost 1',
                              'means': 'if ule(d, s)\n    pc = t\nend',
                              'props': ['@property fields_jle_reg bytes',
                                        '@given rd:u8, rs:u8, dist:u16',
                                        '@assume rd < 10',
                                        '@assume rs < 11',
                                        '@when let .d : reg = rd',
                                        '@when let .s : reg = rs',
                                        '@when jle .d, .s, $ + 8 + (dist - 32768) * 8',
                                        '@ensure size == 8',
                                        '@ensure byte(0) == 0xbd',
                                        '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                        '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                        '@ensure word(4) == 0',
                                        '@property run_jle_reg ebpf-vm',
                                        '@given a0, b0, mem',
                                        '@when jle r0, r1, $ + 16',
                                        '@ensure result("jle_reg", 64)']},
 ('jle', 'd:reg, v, t'): {'props': ['@property fields_jle bytes',
                                    '@given rd:u8, k:u32, dist:u16',
                                    '@assume rd < 10',
                                    '@when let .d : reg = rd',
                                    '@when jle .d, k - 2147483648, $ + 8 + (dist - 32768) * 8',
                                    '@ensure size == 8',
                                    '@ensure byte(0) == 0xb5',
                                    '@ensure byte(1) == old(rd) | (0 << 4)',
                                    '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                    '@ensure word(4) == (old(k) ^ 0x80000000)',
                                    '@property run_jle_imm ebpf-vm',
                                    '@given a0, b0, mem',
                                    '@when jle r0, -7, $ + 16',
                                    '@ensure result("jle_imm", 64)']},
 ('jlt', 'd:reg, s:reg, t'): {'cost': '@cost 1',
                              'means': 'if ult(d, s)\n    pc = t\nend',
                              'props': ['@property fields_jlt_reg bytes',
                                        '@given rd:u8, rs:u8, dist:u16',
                                        '@assume rd < 10',
                                        '@assume rs < 11',
                                        '@when let .d : reg = rd',
                                        '@when let .s : reg = rs',
                                        '@when jlt .d, .s, $ + 8 + (dist - 32768) * 8',
                                        '@ensure size == 8',
                                        '@ensure byte(0) == 0xad',
                                        '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                        '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                        '@ensure word(4) == 0',
                                        '@property run_jlt_reg ebpf-vm',
                                        '@given a0, b0, mem',
                                        '@when jlt r0, r1, $ + 16',
                                        '@ensure result("jlt_reg", 64)']},
 ('jlt', 'd:reg, v, t'): {'props': ['@property fields_jlt bytes',
                                    '@given rd:u8, k:u32, dist:u16',
                                    '@assume rd < 10',
                                    '@when let .d : reg = rd',
                                    '@when jlt .d, k - 2147483648, $ + 8 + (dist - 32768) * 8',
                                    '@ensure size == 8',
                                    '@ensure byte(0) == 0xa5',
                                    '@ensure byte(1) == old(rd) | (0 << 4)',
                                    '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                    '@ensure word(4) == (old(k) ^ 0x80000000)',
                                    '@property run_jlt_imm ebpf-vm',
                                    '@given a0, b0, mem',
                                    '@when jlt r0, -7, $ + 16',
                                    '@ensure result("jlt_imm", 64)']},
 ('jne', 'd:reg, s:reg, t'): {'cost': '@cost 1',
                              'means': 'if d != s\n    pc = t\nend',
                              'props': ['@property fields_jne_reg bytes',
                                        '@given rd:u8, rs:u8, dist:u16',
                                        '@assume rd < 10',
                                        '@assume rs < 11',
                                        '@when let .d : reg = rd',
                                        '@when let .s : reg = rs',
                                        '@when jne .d, .s, $ + 8 + (dist - 32768) * 8',
                                        '@ensure size == 8',
                                        '@ensure byte(0) == 0x5d',
                                        '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                        '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                        '@ensure word(4) == 0',
                                        '@property run_jne_reg ebpf-vm',
                                        '@given a0, b0, mem',
                                        '@when jne r0, r1, $ + 16',
                                        '@ensure result("jne_reg", 64)']},
 ('jne', 'd:reg, v, t'): {'props': ['@property fields_jne bytes',
                                    '@given rd:u8, k:u32, dist:u16',
                                    '@assume rd < 10',
                                    '@when let .d : reg = rd',
                                    '@when jne .d, k - 2147483648, $ + 8 + (dist - 32768) * 8',
                                    '@ensure size == 8',
                                    '@ensure byte(0) == 0x55',
                                    '@ensure byte(1) == old(rd) | (0 << 4)',
                                    '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                    '@ensure word(4) == (old(k) ^ 0x80000000)',
                                    '@property run_jne_imm ebpf-vm',
                                    '@given a0, b0, mem',
                                    '@when jne r0, -7, $ + 16',
                                    '@ensure result("jne_imm", 64)']},
 ('jsgt', 'd:reg, s:reg, t'): {'cost': '@cost 1',
                               'means': 'if s < d\n    pc = t\nend',
                               'props': ['@property fields_jsgt_reg bytes',
                                         '@given rd:u8, rs:u8, dist:u16',
                                         '@assume rd < 10',
                                         '@assume rs < 11',
                                         '@when let .d : reg = rd',
                                         '@when let .s : reg = rs',
                                         '@when jsgt .d, .s, $ + 8 + (dist - 32768) * 8',
                                         '@ensure size == 8',
                                         '@ensure byte(0) == 0x6d',
                                         '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                         '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                         '@ensure word(4) == 0',
                                         '@property run_jsgt_reg ebpf-vm',
                                         '@given a0, b0, mem',
                                         '@when jsgt r0, r1, $ + 16',
                                         '@ensure result("jsgt_reg", 64)']},
 ('jsgt', 'd:reg, v, t'): {'props': ['@property fields_jsgt bytes',
                                     '@given rd:u8, k:u32, dist:u16',
                                     '@assume rd < 10',
                                     '@when let .d : reg = rd',
                                     '@when jsgt .d, k - 2147483648, $ + 8 + (dist - 32768) * 8',
                                     '@ensure size == 8',
                                     '@ensure byte(0) == 0x65',
                                     '@ensure byte(1) == old(rd) | (0 << 4)',
                                     '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                     '@ensure word(4) == (old(k) ^ 0x80000000)',
                                     '@property run_jsgt_imm ebpf-vm',
                                     '@given a0, b0, mem',
                                     '@when jsgt r0, -7, $ + 16',
                                     '@ensure result("jsgt_imm", 64)']},
 ('ldxb', 'd:reg, [b:reg + o]'): {'props': ['@property fields_ldxb bytes',
                                            '@given rd:u8, rs:u8, dist:u16',
                                            '@assume rd < 10',
                                            '@assume rs < 11',
                                            '@when let .d : reg = rd',
                                            '@when let .s : reg = rs',
                                            '@when ldxb .d, [.s + (dist - 32768)]',
                                            '@ensure size == 8',
                                            '@ensure byte(0) == 0x71',
                                            '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                            '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                            '@ensure word(4) == 0',
                                            '@property run_ldxb ebpf-vm',
                                            '@given a0, b0, mem',
                                            '@when ldxb r0, [r10 + -8]',
                                            '@ensure result("ldxb", 64)']},
 ('ldxdw', 'd:reg, [b:reg + o]'): {'cost': '@cost 1',
                                   'means': 'd = load(8, b + o)',
                                   'props': ['@property fields_ldxdw bytes',
                                             '@given rd:u8, rs:u8, dist:u16',
                                             '@assume rd < 10',
                                             '@assume rs < 11',
                                             '@when let .d : reg = rd',
                                             '@when let .s : reg = rs',
                                             '@when ldxdw .d, [.s + (dist - 32768)]',
                                             '@ensure size == 8',
                                             '@ensure byte(0) == 0x79',
                                             '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                             '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                             '@ensure word(4) == 0',
                                             '@property run_ldxdw ebpf-vm',
                                             '@given a0, b0, mem',
                                             '@when ldxdw r0, [r10 + -8]',
                                             '@ensure result("ldxdw", 64)']},
 ('ldxh', 'd:reg, [b:reg + o]'): {'props': ['@property fields_ldxh bytes',
                                            '@given rd:u8, rs:u8, dist:u16',
                                            '@assume rd < 10',
                                            '@assume rs < 11',
                                            '@when let .d : reg = rd',
                                            '@when let .s : reg = rs',
                                            '@when ldxh .d, [.s + (dist - 32768)]',
                                            '@ensure size == 8',
                                            '@ensure byte(0) == 0x69',
                                            '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                            '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                            '@ensure word(4) == 0',
                                            '@property run_ldxh ebpf-vm',
                                            '@given a0, b0, mem',
                                            '@when ldxh r0, [r10 + -8]',
                                            '@ensure result("ldxh", 64)']},
 ('ldxw', 'd:reg, [b:reg + o]'): {'props': ['@property fields_ldxw bytes',
                                            '@given rd:u8, rs:u8, dist:u16',
                                            '@assume rd < 10',
                                            '@assume rs < 11',
                                            '@when let .d : reg = rd',
                                            '@when let .s : reg = rs',
                                            '@when ldxw .d, [.s + (dist - 32768)]',
                                            '@ensure size == 8',
                                            '@ensure byte(0) == 0x61',
                                            '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                            '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                            '@ensure word(4) == 0',
                                            '@property run_ldxw ebpf-vm',
                                            '@given a0, b0, mem',
                                            '@when ldxw r0, [r10 + -8]',
                                            '@ensure result("ldxw", 64)']},
 ('lsh', 'd:reg, s:reg'): {'cost': '@cost 1',
                           'means': 'd = d << (s & 63)',
                           'props': ['@property fields_lsh_reg bytes',
                                     '@given rd:u8, rs:u8',
                                     '@assume rd < 10',
                                     '@assume rs < 11',
                                     '@when let .d : reg = rd',
                                     '@when let .s : reg = rs',
                                     '@when lsh .d, .s',
                                     '@ensure size == 8',
                                     '@ensure byte(0) == 0x6f',
                                     '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                     '@ensure word(0) >> 16 == 0',
                                     '@ensure word(4) == 0',
                                     '@property run_lsh_reg ebpf-vm',
                                     '@given a0, b0, mem',
                                     '@when lsh r0, r1',
                                     '@ensure result("lsh_reg", 64)']},
 ('lsh', 'd:reg, v'): {'cost': '@cost 1',
                       'means': 'd = d << (v & 63)',
                       'props': ['@property lsh bytes',
                                 '@given n:u32',
                                 '@when lsh r9, n & 63',
                                 '@ensure size == 8',
                                 '@ensure word(0) == 0x967',
                                 '@ensure word(4) == old(n) & 63',
                                 '@property run_lsh_imm ebpf-vm',
                                 '@given a0, b0, mem',
                                 '@when lsh r0, 7',
                                 '@ensure result("lsh_imm", 64)']},
 ('mod', 'd:reg, s:reg'): {'props': ['@property fields_mod_reg bytes',
                                     '@given rd:u8, rs:u8',
                                     '@assume rd < 10',
                                     '@assume rs < 11',
                                     '@when let .d : reg = rd',
                                     '@when let .s : reg = rs',
                                     '@when mod .d, .s',
                                     '@ensure size == 8',
                                     '@ensure byte(0) == 0x9f',
                                     '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                     '@ensure word(0) >> 16 == 0',
                                     '@ensure word(4) == 0',
                                     '@property run_mod_reg ebpf-vm',
                                     '@given a0, b0, mem',
                                     '@when mod r0, r1',
                                     '@ensure result("mod_reg", 64)']},
 ('mod', 'd:reg, v'): {'props': ['@property mod bytes',
                                 '@given n:u32',
                                 '@when mod r9, n - 2147483648',
                                 '@ensure size == 8',
                                 '@ensure word(0) == 0x997',
                                 '@ensure word(4) == old(n) ^ 2147483648',
                                 '@property run_mod_imm ebpf-vm',
                                 '@given a0, b0, mem',
                                 '@when mod r0, -7',
                                 '@ensure result("mod_imm", 64)']},
 ('mov', 'd:reg, s:reg'): {'cost': '@cost 1',
                           'means': 'd = s',
                           'props': ['@property fields_mov_reg bytes',
                                     '@given rd:u8, rs:u8',
                                     '@assume rd < 10',
                                     '@assume rs < 11',
                                     '@when let .d : reg = rd',
                                     '@when let .s : reg = rs',
                                     '@when mov .d, .s',
                                     '@ensure size == 8',
                                     '@ensure byte(0) == 0xbf',
                                     '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                     '@ensure word(0) >> 16 == 0',
                                     '@ensure word(4) == 0',
                                     '@property run_mov_reg ebpf-vm',
                                     '@given a0, b0, mem',
                                     '@when mov r0, r1',
                                     '@ensure result("mov_reg", 64)']},
 ('mov', 'd:reg, v'): {'cost': '@cost 1',
                       'means': 'd = sext(32, v)',
                       'props': ['@property mov bytes',
                                 '@given n:u32',
                                 '@when mov r9, n - 2147483648',
                                 '@ensure size == 8',
                                 '@ensure word(0) == 0x9b7',
                                 '@ensure word(4) == old(n) ^ 2147483648',
                                 '@property run_mov_imm ebpf-vm',
                                 '@given a0, b0, mem',
                                 '@when mov r0, -7',
                                 '@ensure result("mov_imm", 64)']},
 ('mov32', 'd:reg, s:reg'): {'props': ['@property fields_mov32_reg bytes',
                                       '@given rd:u8, rs:u8',
                                       '@assume rd < 10',
                                       '@assume rs < 11',
                                       '@when let .d : reg = rd',
                                       '@when let .s : reg = rs',
                                       '@when mov32 .d, .s',
                                       '@ensure size == 8',
                                       '@ensure byte(0) == 0xbc',
                                       '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                       '@ensure word(0) >> 16 == 0',
                                       '@ensure word(4) == 0',
                                       '@property run_mov32_reg ebpf-vm',
                                       '@given a0, b0, mem',
                                       '@when mov32 r0, r1',
                                       '@ensure result("mov_reg", 32)']},
 ('mov32', 'd:reg, v'): {'props': ['@property fields_mov32 bytes',
                                   '@given rd:u8, k:u32',
                                   '@assume rd < 10',
                                   '@when let .d : reg = rd',
                                   '@when mov32 .d, k - 2147483648',
                                   '@ensure size == 8',
                                   '@ensure byte(0) == 0xb4',
                                   '@ensure byte(1) == old(rd) | (0 << 4)',
                                   '@ensure word(0) >> 16 == 0',
                                   '@ensure word(4) == (old(k) ^ 0x80000000)',
                                   '@property run_mov32_imm ebpf-vm',
                                   '@given a0, b0, mem',
                                   '@when mov32 r0, -7',
                                   '@ensure result("mov_imm", 32)']},
 ('mul', 'd:reg, s:reg'): {'cost': '@cost 1',
                           'means': 'd = d * s',
                           'props': ['@property fields_mul_reg bytes',
                                     '@given rd:u8, rs:u8',
                                     '@assume rd < 10',
                                     '@assume rs < 11',
                                     '@when let .d : reg = rd',
                                     '@when let .s : reg = rs',
                                     '@when mul .d, .s',
                                     '@ensure size == 8',
                                     '@ensure byte(0) == 0x2f',
                                     '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                     '@ensure word(0) >> 16 == 0',
                                     '@ensure word(4) == 0',
                                     '@property run_mul_reg ebpf-vm',
                                     '@given a0, b0, mem',
                                     '@when mul r0, r1',
                                     '@ensure result("mul_reg", 64)']},
 ('mul', 'd:reg, v'): {'cost': '@cost 1',
                       'means': 'd = d * sext(32, v)',
                       'props': ['@property mul bytes',
                                 '@given n:u32',
                                 '@when mul r9, n - 2147483648',
                                 '@ensure size == 8',
                                 '@ensure word(0) == 0x927',
                                 '@ensure word(4) == old(n) ^ 2147483648',
                                 '@property run_mul_imm ebpf-vm',
                                 '@given a0, b0, mem',
                                 '@when mul r0, -7',
                                 '@ensure result("mul_imm", 64)']},
 ('neg', 'd:reg'): {'props': ['@property fields_neg bytes',
                              '@given rd:u8',
                              '@assume rd < 10',
                              '@when let .d : reg = rd',
                              '@when neg .d',
                              '@ensure size == 8',
                              '@ensure byte(0) == 0x87',
                              '@ensure byte(1) == old(rd) | (0 << 4)',
                              '@ensure word(0) >> 16 == 0',
                              '@ensure word(4) == 0',
                              '@property run_neg ebpf-vm',
                              '@given a0, b0, mem',
                              '@when neg r0',
                              '@ensure result("neg", 64)']},
 ('or', 'd:reg, s:reg'): {'cost': '@cost 1',
                          'means': 'd = d | s',
                          'props': ['@property fields_or_reg bytes',
                                    '@given rd:u8, rs:u8',
                                    '@assume rd < 10',
                                    '@assume rs < 11',
                                    '@when let .d : reg = rd',
                                    '@when let .s : reg = rs',
                                    '@when or .d, .s',
                                    '@ensure size == 8',
                                    '@ensure byte(0) == 0x4f',
                                    '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                    '@ensure word(0) >> 16 == 0',
                                    '@ensure word(4) == 0',
                                    '@property run_or_reg ebpf-vm',
                                    '@given a0, b0, mem',
                                    '@when or r0, r1',
                                    '@ensure result("or_reg", 64)']},
 ('or', 'd:reg, v'): {'cost': '@cost 1',
                      'means': 'd = d | sext(32, v)',
                      'props': ['@property or bytes',
                                '@given n:u32',
                                '@when or r9, n - 2147483648',
                                '@ensure size == 8',
                                '@ensure word(0) == 0x947',
                                '@ensure word(4) == old(n) ^ 2147483648',
                                '@property run_or_imm ebpf-vm',
                                '@given a0, b0, mem',
                                '@when or r0, -7',
                                '@ensure result("or_imm", 64)']},
 ('rsh', 'd:reg, s:reg'): {'cost': '@cost 1',
                           'means': 'd = lshr(d, s & 63)',
                           'props': ['@property fields_rsh_reg bytes',
                                     '@given rd:u8, rs:u8',
                                     '@assume rd < 10',
                                     '@assume rs < 11',
                                     '@when let .d : reg = rd',
                                     '@when let .s : reg = rs',
                                     '@when rsh .d, .s',
                                     '@ensure size == 8',
                                     '@ensure byte(0) == 0x7f',
                                     '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                     '@ensure word(0) >> 16 == 0',
                                     '@ensure word(4) == 0',
                                     '@property run_rsh_reg ebpf-vm',
                                     '@given a0, b0, mem',
                                     '@when rsh r0, r1',
                                     '@ensure result("rsh_reg", 64)']},
 ('rsh', 'd:reg, v'): {'props': ['@property rsh bytes',
                                 '@given n:u32',
                                 '@when rsh r9, n & 63',
                                 '@ensure size == 8',
                                 '@ensure word(0) == 0x977',
                                 '@ensure word(4) == old(n) & 63',
                                 '@property run_rsh_imm ebpf-vm',
                                 '@given a0, b0, mem',
                                 '@when rsh r0, 7',
                                 '@ensure result("rsh_imm", 64)']},
 ('stxb', '[b:reg + o], s:reg'): {'props': ['@property fields_stxb_reg bytes',
                                            '@given rd:u8, rs:u8, dist:u16',
                                            '@assume rd < 10',
                                            '@assume rs < 11',
                                            '@when let .d : reg = rd',
                                            '@when let .s : reg = rs',
                                            '@when stxb [.d + (dist - 32768)], .s',
                                            '@ensure size == 8',
                                            '@ensure byte(0) == 0x73',
                                            '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                            '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                            '@ensure word(4) == 0',
                                            '@property run_stxb ebpf-vm',
                                            '@given a0, b0, mem',
                                            '@when stxb [r10 + -8], r1',
                                            '@ensure result("stxb", 64)']},
 ('stxdw', '[b:reg + o], s:reg'): {'cost': '@cost 1',
                                   'means': 'store(8, b + o, s)',
                                   'props': ['@property fields_stxdw_reg bytes',
                                             '@given rd:u8, rs:u8, dist:u16',
                                             '@assume rd < 10',
                                             '@assume rs < 11',
                                             '@when let .d : reg = rd',
                                             '@when let .s : reg = rs',
                                             '@when stxdw [.d + (dist - 32768)], .s',
                                             '@ensure size == 8',
                                             '@ensure byte(0) == 0x7b',
                                             '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                             '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                             '@ensure word(4) == 0',
                                             '@property run_stxdw ebpf-vm',
                                             '@given a0, b0, mem',
                                             '@when stxdw [r10 + -8], r1',
                                             '@ensure result("stxdw", 64)']},
 ('stxh', '[b:reg + o], s:reg'): {'props': ['@property fields_stxh_reg bytes',
                                            '@given rd:u8, rs:u8, dist:u16',
                                            '@assume rd < 10',
                                            '@assume rs < 11',
                                            '@when let .d : reg = rd',
                                            '@when let .s : reg = rs',
                                            '@when stxh [.d + (dist - 32768)], .s',
                                            '@ensure size == 8',
                                            '@ensure byte(0) == 0x6b',
                                            '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                            '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                            '@ensure word(4) == 0',
                                            '@property run_stxh ebpf-vm',
                                            '@given a0, b0, mem',
                                            '@when stxh [r10 + -8], r1',
                                            '@ensure result("stxh", 64)']},
 ('stxw', '[b:reg + o], s:reg'): {'props': ['@property fields_stxw_reg bytes',
                                            '@given rd:u8, rs:u8, dist:u16',
                                            '@assume rd < 10',
                                            '@assume rs < 11',
                                            '@when let .d : reg = rd',
                                            '@when let .s : reg = rs',
                                            '@when stxw [.d + (dist - 32768)], .s',
                                            '@ensure size == 8',
                                            '@ensure byte(0) == 0x63',
                                            '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                            '@ensure word(0) >> 16 == (old(dist) ^ 32768)',
                                            '@ensure word(4) == 0',
                                            '@property run_stxw ebpf-vm',
                                            '@given a0, b0, mem',
                                            '@when stxw [r10 + -8], r1',
                                            '@ensure result("stxw", 64)']},
 ('sub', 'd:reg, s:reg'): {'cost': '@cost 1',
                           'means': 'd = d - s',
                           'props': ['@property fields_sub_reg bytes',
                                     '@given rd:u8, rs:u8',
                                     '@assume rd < 10',
                                     '@assume rs < 11',
                                     '@when let .d : reg = rd',
                                     '@when let .s : reg = rs',
                                     '@when sub .d, .s',
                                     '@ensure size == 8',
                                     '@ensure byte(0) == 0x1f',
                                     '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                     '@ensure word(0) >> 16 == 0',
                                     '@ensure word(4) == 0',
                                     '@property run_sub_reg ebpf-vm',
                                     '@given a0, b0, mem',
                                     '@when sub r0, r1',
                                     '@ensure result("sub_reg", 64)']},
 ('sub', 'd:reg, v'): {'cost': '@cost 1',
                       'means': 'd = d - sext(32, v)',
                       'props': ['@property sub bytes',
                                 '@given n:u32',
                                 '@when sub r9, n - 2147483648',
                                 '@ensure size == 8',
                                 '@ensure word(0) == 0x917',
                                 '@ensure word(4) == old(n) ^ 2147483648',
                                 '@property run_sub_imm ebpf-vm',
                                 '@given a0, b0, mem',
                                 '@when sub r0, -7',
                                 '@ensure result("sub_imm", 64)']},
 ('sub32', 'd:reg, s:reg'): {'props': ['@property fields_sub32_reg bytes',
                                       '@given rd:u8, rs:u8',
                                       '@assume rd < 10',
                                       '@assume rs < 11',
                                       '@when let .d : reg = rd',
                                       '@when let .s : reg = rs',
                                       '@when sub32 .d, .s',
                                       '@ensure size == 8',
                                       '@ensure byte(0) == 0x1c',
                                       '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                       '@ensure word(0) >> 16 == 0',
                                       '@ensure word(4) == 0',
                                       '@property run_sub32_reg ebpf-vm',
                                       '@given a0, b0, mem',
                                       '@when sub32 r0, r1',
                                       '@ensure result("sub_reg", 32)']},
 ('sub32', 'd:reg, v'): {'props': ['@property fields_sub32 bytes',
                                   '@given rd:u8, k:u32',
                                   '@assume rd < 10',
                                   '@when let .d : reg = rd',
                                   '@when sub32 .d, k - 2147483648',
                                   '@ensure size == 8',
                                   '@ensure byte(0) == 0x14',
                                   '@ensure byte(1) == old(rd) | (0 << 4)',
                                   '@ensure word(0) >> 16 == 0',
                                   '@ensure word(4) == (old(k) ^ 0x80000000)',
                                   '@property run_sub32_imm ebpf-vm',
                                   '@given a0, b0, mem',
                                   '@when sub32 r0, -7',
                                   '@ensure result("sub_imm", 32)']},
 ('xor', 'd:reg, s:reg'): {'cost': '@cost 1',
                           'means': 'd = d ^ s',
                           'props': ['@property fields_xor_reg bytes',
                                     '@given rd:u8, rs:u8',
                                     '@assume rd < 10',
                                     '@assume rs < 11',
                                     '@when let .d : reg = rd',
                                     '@when let .s : reg = rs',
                                     '@when xor .d, .s',
                                     '@ensure size == 8',
                                     '@ensure byte(0) == 0xaf',
                                     '@ensure byte(1) == old(rd) | (old(rs) << 4)',
                                     '@ensure word(0) >> 16 == 0',
                                     '@ensure word(4) == 0',
                                     '@property run_xor_reg ebpf-vm',
                                     '@given a0, b0, mem',
                                     '@when xor r0, r1',
                                     '@ensure result("xor_reg", 64)']},
 ('xor', 'd:reg, v'): {'cost': '@cost 1',
                       'means': 'd = d ^ sext(32, v)',
                       'props': ['@property xor bytes',
                                 '@given n:u32',
                                 '@when xor r9, n - 2147483648',
                                 '@ensure size == 8',
                                 '@ensure word(0) == 0x9a7',
                                 '@ensure word(4) == old(n) ^ 2147483648',
                                 '@property run_xor_imm ebpf-vm',
                                 '@given a0, b0, mem',
                                 '@when xor r0, -7',
                                 '@ensure result("xor_imm", 64)']}}


def _wasm_bin32(expr):
    return (
        'b = zext(32, load(8, sp - 8))\n'
        'a = zext(32, load(8, sp - 16))\n'
        'sp = sp - 8\n'
        f'store(8, sp - 8, {expr})'
    )


def _wasm_un32(expr):
    return (
        'a = zext(32, load(8, sp - 8))\n'
        f'store(8, sp - 8, {expr})'
    )


def _wasm_bin64(expr):
    return (
        'b = load(8, sp - 8)\n'
        'a = load(8, sp - 16)\n'
        'sp = sp - 8\n'
        f'store(8, sp - 8, {expr})'
    )


def _wasm_un64(expr):
    return (
        'a = load(8, sp - 8)\n'
        f'store(8, sp - 8, {expr})'
    )


def _wasm_load(nb, res_expr):
    return (
        'ea = zext(32, load(8, sp - 8)) + zext(32, o)\n'
        f'if ule(memsize, ea) | ult(memsize - ea, {nb})\n'
        '    trap "out of bounds memory access"\n'
        'end\n'
        f'raw = load({nb}, membase + ea)\n'
        f'store(8, sp - 8, {res_expr})'
    )


def _wasm_store(nb):
    return (
        'val = load(8, sp - 8)\n'
        'ea = zext(32, load(8, sp - 16)) + zext(32, o)\n'
        f'if ule(memsize, ea) | ult(memsize - ea, {nb})\n'
        '    trap "out of bounds memory access"\n'
        'end\n'
        'sp = sp - 16\n'
        f'store({nb}, membase + ea, val)'
    )


def _wasm_fminmax(w, fn, qnan):
    mask = 'zext(32, a)' if w == 32 else 'a'
    pop = (
        f'b = {"zext(32, load(8, sp - 8))" if w == 32 else "load(8, sp - 8)"}\n'
        f'a = {"zext(32, load(8, sp - 16))" if w == 32 else "load(8, sp - 16)"}\n'
        'sp = sp - 8\n'
    )
    res = f'zext(32, {fn}({w}, a, b))' if w == 32 else f'{fn}({w}, a, b)'
    return (
        pop
        + f'if fisnan({w}, a) | fisnan({w}, b)\n'
        + f'    store(8, sp - 8, {qnan})\n'
        + 'else\n'
        + f'    store(8, sp - 8, {res})\n'
        + 'end'
    )


def _wasm_trunc_sat(fw, iw, signed):
    load_a = 'zext(32, load(8, sp - 8))' if fw == 32 else 'load(8, sp - 8)'
    conv = f'f2i({fw}, a, {iw}, {signed}, 1)'
    res = f'zext(32, {conv})' if iw == 32 else conv
    return (
        f'a = {load_a}\n'
        f'if fisnan({fw}, a)\n'
        '    store(8, sp - 8, 0)\n'
        'else\n'
        f'    store(8, sp - 8, {res})\n'
        'end'
    )


def _wasm_trunc_trap(fw, iw, signed):
    load_a = 'zext(32, load(8, sp - 8))' if fw == 32 else 'load(8, sp - 8)'
    conv = f'f2i({fw}, a, {iw}, {signed}, 1)'
    res = f'zext(32, {conv})' if iw == 32 else conv
    return (
        f'a = {load_a}\n'
        f'if (fexc({conv}) & 16) != 0\n'
        '    trap "invalid conversion to integer"\n'
        'end\n'
        f'store(8, sp - 8, {res})'
    )


WASM_MEANS = {
    # Control, parametric, variable instructions
    'unreachable': 'trap "unreachable"',
    'nop': 'pc = pc.next',
    'drop': 'sp = sp - 8',
    'select': (
        'c = zext(32, load(8, sp - 8))\n'
        'v2 = load(8, sp - 16)\n'
        'v1 = load(8, sp - 24)\n'
        'sp = sp - 16\n'
        'if c != 0\n'
        '    store(8, sp - 8, v1)\n'
        'else\n'
        '    store(8, sp - 8, v2)\n'
        'end'
    ),
    'local.get': (
        'v = load(8, locbase + zext(32, n) * 8)\n'
        'store(8, sp, v)\n'
        'sp = sp + 8'
    ),
    'local.set': (
        'sp = sp - 8\n'
        'v = load(8, sp)\n'
        'store(8, locbase + zext(32, n) * 8, v)'
    ),
    'local.tee': (
        'v = load(8, sp - 8)\n'
        'store(8, locbase + zext(32, n) * 8, v)'
    ),
    'global.get': (
        'v = load(8, globbase + zext(32, n) * 8)\n'
        'store(8, sp, v)\n'
        'sp = sp + 8'
    ),
    'global.set': (
        'sp = sp - 8\n'
        'v = load(8, sp)\n'
        'store(8, globbase + zext(32, n) * 8, v)'
    ),

    # Constants
    'i32.const': 'store(8, sp, zext(32, n))\nsp = sp + 8',
    'i64.const': 'store(8, sp, n)\nsp = sp + 8',
    'f32.const': 'store(8, sp, zext(32, bits))\nsp = sp + 8',
    'f64.const': 'store(8, sp, bits)\nsp = sp + 8',

    # i32 numeric instructions
    'i32.eqz': _wasm_un32('a == 0'),
    'i32.eq': _wasm_bin32('a == b'),
    'i32.ne': _wasm_bin32('a != b'),
    'i32.lt_s': _wasm_bin32('sext(32, a) < sext(32, b)'),
    'i32.lt_u': _wasm_bin32('ult(a, b)'),
    'i32.gt_s': _wasm_bin32('sext(32, a) > sext(32, b)'),
    'i32.gt_u': _wasm_bin32('ult(b, a)'),
    'i32.le_s': _wasm_bin32('sext(32, a) <= sext(32, b)'),
    'i32.le_u': _wasm_bin32('ule(a, b)'),
    'i32.ge_s': _wasm_bin32('sext(32, a) >= sext(32, b)'),
    'i32.ge_u': _wasm_bin32('ule(b, a)'),
    'i32.clz': _wasm_un32('clz(a) - 32'),
    'i32.ctz': _wasm_un32('ctz(a | (1 << 32))'),
    'i32.popcnt': _wasm_un32('cpop(a)'),
    'i32.add': _wasm_bin32('zext(32, a + b)'),
    'i32.sub': _wasm_bin32('zext(32, a - b)'),
    'i32.mul': _wasm_bin32('zext(32, a * b)'),
    'i32.div_s': (
        'b = zext(32, load(8, sp - 8))\n'
        'a = zext(32, load(8, sp - 16))\n'
        'if b == 0\n'
        '    trap "integer divide by zero"\n'
        'end\n'
        'if (a == 0x80000000) & (b == 0xFFFFFFFF)\n'
        '    trap "integer overflow"\n'
        'end\n'
        'sp = sp - 8\n'
        'store(8, sp - 8, zext(32, sext(32, a) / sext(32, b)))'
    ),
    'i32.div_u': (
        'b = zext(32, load(8, sp - 8))\n'
        'a = zext(32, load(8, sp - 16))\n'
        'if b == 0\n'
        '    trap "integer divide by zero"\n'
        'end\n'
        'sp = sp - 8\n'
        'store(8, sp - 8, zext(32, udiv(a, b)))'
    ),
    'i32.rem_s': (
        'b = zext(32, load(8, sp - 8))\n'
        'a = zext(32, load(8, sp - 16))\n'
        'if b == 0\n'
        '    trap "integer divide by zero"\n'
        'end\n'
        'sp = sp - 8\n'
        'if (a == 0x80000000) & (b == 0xFFFFFFFF)\n'
        '    store(8, sp - 8, 0)\n'
        'else\n'
        '    store(8, sp - 8, zext(32, sext(32, a) % sext(32, b)))\n'
        'end'
    ),
    'i32.rem_u': (
        'b = zext(32, load(8, sp - 8))\n'
        'a = zext(32, load(8, sp - 16))\n'
        'if b == 0\n'
        '    trap "integer divide by zero"\n'
        'end\n'
        'sp = sp - 8\n'
        'store(8, sp - 8, zext(32, urem(a, b)))'
    ),
    'i32.and': _wasm_bin32('a & b'),
    'i32.or': _wasm_bin32('a | b'),
    'i32.xor': _wasm_bin32('a ^ b'),
    'i32.shl': _wasm_bin32('zext(32, a << (b & 31))'),
    'i32.shr_s': _wasm_bin32('zext(32, sext(32, a) >> (b & 31))'),
    'i32.shr_u': _wasm_bin32('zext(32, lshr(a, b & 31))'),
    'i32.rotl': _wasm_bin32('zext(32, (a << (b & 31)) | lshr(a, (32 - (b & 31)) & 31))'),
    'i32.rotr': _wasm_bin32('zext(32, lshr(a, b & 31) | (a << ((32 - (b & 31)) & 31)))'),
    'i32.wrap_i64': _wasm_un64('zext(32, a)'),
    'i32.extend8_s': _wasm_un32('zext(32, sext(8, a))'),
    'i32.extend16_s': _wasm_un32('zext(32, sext(16, a))'),
    'i32.reinterpret_f32': _wasm_un32('a'),
    'i32.trunc_f32_s': _wasm_trunc_trap(32, 32, 1),
    'i32.trunc_f32_u': _wasm_trunc_trap(32, 32, 0),
    'i32.trunc_f64_s': _wasm_trunc_trap(64, 32, 1),
    'i32.trunc_f64_u': _wasm_trunc_trap(64, 32, 0),
    'i32.trunc_sat_f32_s': _wasm_trunc_sat(32, 32, 1),
    'i32.trunc_sat_f32_u': _wasm_trunc_sat(32, 32, 0),
    'i32.trunc_sat_f64_s': _wasm_trunc_sat(64, 32, 1),
    'i32.trunc_sat_f64_u': _wasm_trunc_sat(64, 32, 0),

    # i64 numeric instructions
    'i64.eqz': _wasm_un64('a == 0'),
    'i64.eq': _wasm_bin64('a == b'),
    'i64.ne': _wasm_bin64('a != b'),
    'i64.lt_s': _wasm_bin64('a < b'),
    'i64.lt_u': _wasm_bin64('ult(a, b)'),
    'i64.gt_s': _wasm_bin64('a > b'),
    'i64.gt_u': _wasm_bin64('ult(b, a)'),
    'i64.le_s': _wasm_bin64('a <= b'),
    'i64.le_u': _wasm_bin64('ule(a, b)'),
    'i64.ge_s': _wasm_bin64('a >= b'),
    'i64.ge_u': _wasm_bin64('ule(b, a)'),
    'i64.clz': _wasm_un64('clz(a)'),
    'i64.ctz': _wasm_un64('ctz(a)'),
    'i64.popcnt': _wasm_un64('cpop(a)'),
    'i64.add': _wasm_bin64('a + b'),
    'i64.sub': _wasm_bin64('a - b'),
    'i64.mul': _wasm_bin64('a * b'),
    'i64.div_s': (
        'b = load(8, sp - 8)\n'
        'a = load(8, sp - 16)\n'
        'if b == 0\n'
        '    trap "integer divide by zero"\n'
        'end\n'
        'if (a == 0x8000000000000000) & (b == 0xFFFFFFFFFFFFFFFF)\n'
        '    trap "integer overflow"\n'
        'end\n'
        'sp = sp - 8\n'
        'store(8, sp - 8, a / b)'
    ),
    'i64.div_u': (
        'b = load(8, sp - 8)\n'
        'a = load(8, sp - 16)\n'
        'if b == 0\n'
        '    trap "integer divide by zero"\n'
        'end\n'
        'sp = sp - 8\n'
        'store(8, sp - 8, udiv(a, b))'
    ),
    'i64.rem_s': (
        'b = load(8, sp - 8)\n'
        'a = load(8, sp - 16)\n'
        'if b == 0\n'
        '    trap "integer divide by zero"\n'
        'end\n'
        'sp = sp - 8\n'
        'if (a == 0x8000000000000000) & (b == 0xFFFFFFFFFFFFFFFF)\n'
        '    store(8, sp - 8, 0)\n'
        'else\n'
        '    store(8, sp - 8, a % b)\n'
        'end'
    ),
    'i64.rem_u': (
        'b = load(8, sp - 8)\n'
        'a = load(8, sp - 16)\n'
        'if b == 0\n'
        '    trap "integer divide by zero"\n'
        'end\n'
        'sp = sp - 8\n'
        'store(8, sp - 8, urem(a, b))'
    ),
    'i64.and': _wasm_bin64('a & b'),
    'i64.or': _wasm_bin64('a | b'),
    'i64.xor': _wasm_bin64('a ^ b'),
    'i64.shl': _wasm_bin64('a << (b & 63)'),
    'i64.shr_s': _wasm_bin64('a >> (b & 63)'),
    'i64.shr_u': _wasm_bin64('lshr(a, b & 63)'),
    'i64.rotl': _wasm_bin64('(a << (b & 63)) | lshr(a, (64 - (b & 63)) & 63)'),
    'i64.rotr': _wasm_bin64('lshr(a, b & 63) | (a << ((64 - (b & 63)) & 63))'),
    'i64.extend_i32_s': _wasm_un32('sext(32, a)'),
    'i64.extend_i32_u': _wasm_un32('a'),
    'i64.extend8_s': _wasm_un64('sext(8, a)'),
    'i64.extend16_s': _wasm_un64('sext(16, a)'),
    'i64.extend32_s': _wasm_un64('sext(32, a)'),
    'i64.reinterpret_f64': _wasm_un64('a'),
    'i64.trunc_f32_s': _wasm_trunc_trap(32, 64, 1),
    'i64.trunc_f32_u': _wasm_trunc_trap(32, 64, 0),
    'i64.trunc_f64_s': _wasm_trunc_trap(64, 64, 1),
    'i64.trunc_f64_u': _wasm_trunc_trap(64, 64, 0),
    'i64.trunc_sat_f32_s': _wasm_trunc_sat(32, 64, 1),
    'i64.trunc_sat_f32_u': _wasm_trunc_sat(32, 64, 0),
    'i64.trunc_sat_f64_s': _wasm_trunc_sat(64, 64, 1),
    'i64.trunc_sat_f64_u': _wasm_trunc_sat(64, 64, 0),

    # f32 numeric instructions
    'f32.eq': _wasm_bin32('feq(32, a, b)'),
    'f32.ne': _wasm_bin32('feq(32, a, b) == 0'),
    'f32.lt': _wasm_bin32('flt(32, a, b)'),
    'f32.gt': _wasm_bin32('flt(32, b, a)'),
    'f32.le': _wasm_bin32('fle(32, a, b)'),
    'f32.ge': _wasm_bin32('fle(32, b, a)'),
    'f32.abs': _wasm_un32('a & 0x7FFFFFFF'),
    'f32.neg': _wasm_un32('a ^ 0x80000000'),
    'f32.ceil': _wasm_un32('zext(32, frint(32, a, 3))'),
    'f32.floor': _wasm_un32('zext(32, frint(32, a, 2))'),
    'f32.trunc': _wasm_un32('zext(32, frint(32, a, 1))'),
    'f32.nearest': _wasm_un32('zext(32, frint(32, a, 0))'),
    'f32.sqrt': _wasm_un32('zext(32, fsqrt(32, a, 0))'),
    'f32.add': _wasm_bin32('zext(32, fadd(32, a, b, 0))'),
    'f32.sub': _wasm_bin32('zext(32, fsub(32, a, b, 0))'),
    'f32.mul': _wasm_bin32('zext(32, fmul(32, a, b, 0))'),
    'f32.div': _wasm_bin32('zext(32, fdiv(32, a, b, 0))'),
    'f32.min': _wasm_fminmax(32, 'fmin', '0x7FC00000'),
    'f32.max': _wasm_fminmax(32, 'fmax', '0x7FC00000'),
    'f32.copysign': _wasm_bin32('(a & 0x7FFFFFFF) | (b & 0x80000000)'),
    'f32.convert_i32_s': _wasm_un32('zext(32, i2f(32, sext(32, a), 32, 1, 0))'),
    'f32.convert_i32_u': _wasm_un32('zext(32, i2f(32, a, 32, 0, 0))'),
    'f32.convert_i64_s': _wasm_un64('zext(32, i2f(32, a, 64, 1, 0))'),
    'f32.convert_i64_u': _wasm_un64('zext(32, i2f(32, a, 64, 0, 0))'),
    'f32.demote_f64': _wasm_un64('zext(32, f2f(32, 64, a, 0))'),
    'f32.reinterpret_i32': _wasm_un32('a'),

    # f64 numeric instructions
    'f64.eq': _wasm_bin64('feq(64, a, b)'),
    'f64.ne': _wasm_bin64('feq(64, a, b) == 0'),
    'f64.lt': _wasm_bin64('flt(64, a, b)'),
    'f64.gt': _wasm_bin64('flt(64, b, a)'),
    'f64.le': _wasm_bin64('fle(64, a, b)'),
    'f64.ge': _wasm_bin64('fle(64, b, a)'),
    'f64.abs': _wasm_un64('a & 0x7FFFFFFFFFFFFFFF'),
    'f64.neg': _wasm_un64('a ^ 0x8000000000000000'),
    'f64.ceil': _wasm_un64('frint(64, a, 3)'),
    'f64.floor': _wasm_un64('frint(64, a, 2)'),
    'f64.trunc': _wasm_un64('frint(64, a, 1)'),
    'f64.nearest': _wasm_un64('frint(64, a, 0)'),
    'f64.sqrt': _wasm_un64('fsqrt(64, a, 0)'),
    'f64.add': _wasm_bin64('fadd(64, a, b, 0)'),
    'f64.sub': _wasm_bin64('fsub(64, a, b, 0)'),
    'f64.mul': _wasm_bin64('fmul(64, a, b, 0)'),
    'f64.div': _wasm_bin64('fdiv(64, a, b, 0)'),
    'f64.min': _wasm_fminmax(64, 'fmin', '0x7FF8000000000000'),
    'f64.max': _wasm_fminmax(64, 'fmax', '0x7FF8000000000000'),
    'f64.copysign': _wasm_bin64('(a & 0x7FFFFFFFFFFFFFFF) | (b & 0x8000000000000000)'),
    'f64.convert_i32_s': _wasm_un32('i2f(64, sext(32, a), 32, 1, 0)'),
    'f64.convert_i32_u': _wasm_un32('i2f(64, a, 32, 0, 0)'),
    'f64.convert_i64_s': _wasm_un64('i2f(64, a, 64, 1, 0)'),
    'f64.convert_i64_u': _wasm_un64('i2f(64, a, 64, 0, 0)'),
    'f64.promote_f32': _wasm_un32('f2f(64, 32, a, 0)'),
    'f64.reinterpret_i64': _wasm_un64('a'),

    # Linear memory instructions
    'memory.size': 'store(8, sp, lshr(memsize, 16))\nsp = sp + 8',
    'i32.load': _wasm_load(4, 'zext(32, raw)'),
    'i64.load': _wasm_load(8, 'raw'),
    'f32.load': _wasm_load(4, 'zext(32, raw)'),
    'f64.load': _wasm_load(8, 'raw'),
    'i32.load8_s': _wasm_load(1, 'zext(32, sext(8, raw))'),
    'i32.load8_u': _wasm_load(1, 'zext(8, raw)'),
    'i32.load16_s': _wasm_load(2, 'zext(32, sext(16, raw))'),
    'i32.load16_u': _wasm_load(2, 'zext(16, raw)'),
    'i64.load8_s': _wasm_load(1, 'sext(8, raw)'),
    'i64.load8_u': _wasm_load(1, 'zext(8, raw)'),
    'i64.load16_s': _wasm_load(2, 'sext(16, raw)'),
    'i64.load16_u': _wasm_load(2, 'zext(16, raw)'),
    'i64.load32_s': _wasm_load(4, 'sext(32, raw)'),
    'i64.load32_u': _wasm_load(4, 'zext(32, raw)'),
    'i32.store': _wasm_store(4),
    'i64.store': _wasm_store(8),
    'f32.store': _wasm_store(4),
    'f64.store': _wasm_store(8),
    'i32.store8': _wasm_store(1),
    'i32.store16': _wasm_store(2),
    'i64.store8': _wasm_store(1),
    'i64.store16': _wasm_store(2),
    'i64.store32': _wasm_store(4),
}

