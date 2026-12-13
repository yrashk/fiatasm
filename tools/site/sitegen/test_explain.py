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
        self.assertIn('Place one word at x1 + 8.', lines)
        self.assertIn('Load the 64-bit value from the first data word into x0.', lines)
        self.assertIn('Automatically keep guard words mem0 and mem2 unchanged.', lines)
        self.assertEqual(decode(lines), src)
        src, lines = forms['edge_memory_ldr_64_load__-256']
        self.assertIn('For this case use disp = -256.', lines)
        self.assertIn('@memory x1 disp', decode(lines))
        self.assertTrue(any(l.startswith('@operand disp in ') for l in decode(lines)))
        self.assertIn('Store', ' '.join(forms['memory_str_64_store'][1]))
        self.assertIn('trap', ' '.join(forms['unmapped_memory_ldr_64_load'][1]))

    def test_nested(self):
        src = '@ensure x0 == select(sltu(old(x0), old(x1)), popcount(old(x1)), old(x0) & 5)'
        line = translate(src, FORWARD)
        self.assertIn('unsigned less-than flag', line)
        self.assertIn('the value of x0 before execution', line)
        self.assertIn('number of set bits', line)
        self.assertNotIn('old(', line)
        self.assertEqual(translate(line, REVERSE), src)
        with self.assertRaisesRegex(ValueError, 'unknown property helper'):
            translate('@ensure r0 == unrecognized(old(r0))', FORWARD)
        line = translate('@ensure x0 == old(mem1) & 5', FORWARD)
        self.assertNotIn('Load', line)
        self.assertIn('& 5', line)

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
