"""Regression checks for explanations derived from the real expanded contracts."""
import json
from pathlib import Path
import tempfile
import unittest

from property_check import ROOT
from .explain import FORWARD, REVERSE, checked_contracts, decode, translate, verify
from .properties import site_only, write_catalog


class ExplanationTest(unittest.TestCase):
    def test_branch(self):
        path = ROOT / 'lib/opt-x64.fi'
        _, source, lines = next(row for row in checked_contracts(path) if row[0].name == 'exit_jb_regs')
        self.assertIn('unsigned integers', lines[-2])
        self.assertIn('before execution', lines[-2])
        self.assertEqual(decode(lines)[-1], '@ensure taken == sltu(old(r0), old(r1))')
        self.assertEqual(lines[-1], 'Automatically preserve r0 and r1.')
        for wrong in ([s.replace('unsigned', 'signed') for s in lines], lines[:-1],
                      lines[:2] + lines[3:], lines[:1] + lines[2:3] + lines[1:2] + lines[3:]):
            with self.assertRaises(ValueError):
                verify(path, source, wrong)

    def test_memory(self):
        path = ROOT / 'lib/a64.fi'
        forms = {p.name: (src, lines) for p, src, lines in checked_contracts(path)}
        src, lines = forms['memory_ldr_64_load']
        self.assertIn('Before execution, the 8 bytes starting at x1 + 8 form the first data word (mem1).', lines)
        self.assertIn('Load the 64-bit value from the first data word into x0.', lines)
        self.assertIn('before the data (mem0)', lines[-1])
        self.assertIn('after it (mem2) stay unchanged', lines[-1])
        self.assertEqual(decode(lines), src)
        src, lines = forms['indexed_ldr']
        self.assertIn('8 bytes starting at x2 + 8', lines[1])
        self.assertIn('Copy all 8 bytes that mem1 held before execution into x0.', lines)
        self.assertEqual(decode(lines), src)
        src, lines = forms['pair_ldp']
        self.assertIn('The next 8 bytes form the second data word (mem2).', lines[1])
        self.assertIn('Copy all 8 bytes that mem2 held before execution into x1.', lines)
        self.assertIn('after it (mem3) stay unchanged', lines[-1])
        self.assertEqual(decode(lines), src)
        with self.assertRaises(ValueError):
            verify(path, src, [line.replace('mem3', 'mem2') for line in lines])
        src, lines = forms['edge_memory_ldr_64_load__-256']
        self.assertIn('For this case use disp = -256.', lines)
        self.assertIn('@memory x1 disp', decode(lines))
        self.assertTrue(any(l.startswith('@operand disp in ') for l in decode(lines)))
        self.assertIn('Store', ' '.join(forms['memory_str_64_store'][1]))
        self.assertIn('trap', ' '.join(forms['unmapped_memory_ldr_64_load'][1]))

    def test_runtime_models(self):
        cases = [
            ('lanes("full_saddl", 16)', 'signed lanes from the lower half of both inputs'),
            ('lanes("full_saddl2", 16)', 'signed lanes from the upper half of both inputs'),
            ('lanes("lsr", 32)', 'capped at the lane width'),
            ('lanes("shr", 32)', 'modulo the lane width'),
            ('lanes("fp_src_to_s1", 32)', 'signed integers (toward zero)'),
            ('result("simd_narrow_i16x8_u", 8)', 'signed 16-bit lanes to the unsigned 8-bit range'),
            ('result("atomic.cmpxchg", 64)', 'atomic compare and exchange'),
            ('result("jsge_imm", 64)', 'greater than or equal to the constant −7 as signed integers'),
        ]
        for expression, meaning in cases:
            with self.subTest(expression=expression):
                src = '@ensure ' + expression
                line = translate(src, FORWARD)
                self.assertIn(meaning, line)
                self.assertEqual(translate(line, REVERSE), src)
        with self.assertRaisesRegex(ValueError, 'Unknown lane_model'):
            translate('@ensure lanes("future", 16)', FORWARD)

    def test_nested(self):
        src = '@ensure x0 == select(sltu(old(x0), old(x1)), popcount(old(x1)), old(x0) & 5)'
        line = translate(src, FORWARD)
        self.assertIn('as unsigned integers, otherwise', line)
        self.assertIn('the value of x0 before execution', line)
        self.assertIn('number of set bits', line)
        self.assertNotIn('old(', line)
        self.assertEqual(translate(line, REVERSE), src)
        with self.assertRaisesRegex(ValueError, 'unknown property helper'):
            translate('@ensure r0 == unrecognized(old(r0))', FORWARD)
        line = translate('@ensure x0 == old(mem1) & 5', FORWARD)
        self.assertNotIn('Load', line)
        self.assertIn('bitwise AND', line)

    def test_expression_meanings(self):
        for expr, phrase in [
            ('x10 == asr(old(mem1) << 56, 56)', 'Sign-extend the low 8 bits'),
            ('x10 == asr(old(mem1) << 56, 55)', 'with sign extension'),
            ('x10 == old(x11) >> 4', 'with zero fill'),
            ('x10 == high_product(old(x10), old(x11), 1, 0)', 'and unsigned'),
            ('x0 == select(sltu(old(x0), old(x1)), old(x1), old(x0))', 'larger'),
            ('taken == 1 ^ sltu(old(x1), old(x2))', 'at least'),
            ('x0 == fp_to_arm(64, 1, 32, 0, old(x0))', 'toward zero'),
            ('wasm_bytes("i32.extend16_s") == 1', 'match the WebAssembly encoding'),
            ('word(0) == (3 << 16) | spirv_opcode("OpIAdd")', 'upper 16 bits'),
            ('(x2 >> 8) & 0xff == ((old(x0) >> 8) + (old(x1) >> 8)) & 0xff', 'wrapping to 8 bits'),
            ('rax == (select(sltu((old(rcx) & 255), 32), old(rax) & ((1 << old(rcx)) - 1), old(rax))) & 0xffffffff',
             'reduced modulo 256'),
        ]:
            with self.subTest(expr=expr):
                source = '@ensure ' + expr
                line = translate(source, FORWARD)
                self.assertIn(phrase, line)
                self.assertEqual(translate(line, REVERSE), source)

    def test_website_only(self):
        css = dict(filename='site/assets/verify.css')
        self.assertTrue(site_only(dict(status='ahead', files=[css])))
        self.assertFalse(site_only(dict(status='diverged', files=[css])))
        self.assertFalse(site_only(dict(status='ahead', files=[css] * 300)))
        renamed = dict(css, previous_filename='lib/a64.fi')
        self.assertFalse(site_only(dict(status='ahead', files=[renamed])))

    def test_catalog_changes_when_only_explanation_or_results_change(self):
        key = 'a64.memory_ldr_64_load'
        variant = dict(key=key, cases=[['0x1']])
        entries = {key: dict(key=key, isa='a64', head='ldr', target='a64', variants=[variant])}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)

            def urls():
                index = write_catalog(folder, entries)
                self.assertEqual((folder / index).read_bytes(), (folder / 'index.json').read_bytes())
                batch = json.loads((folder / index).read_text())[0][4] + '.json'
                self.assertEqual(json.loads((folder / batch).read_text())[key], [variant])
                return index, batch

            original = urls()
            self.assertEqual(original, urls())
            variant['explanation'] = ['Load a word.']
            preview = urls()
            variant['result'] = dict(run='2', outcomes=[dict(x0='0x1')])
            verified = urls()
            for paths in zip(original, preview, verified):
                self.assertEqual(len(set(paths)), 3)
