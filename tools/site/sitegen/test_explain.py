"""Regression checks for explanations derived from the real expanded contracts."""
import ast
import json
from pathlib import Path
import tempfile
from dataclasses import replace
import unittest

from property_check import ROOT, declarations
from .explain import explain
from .properties import site_only, write_catalog


class ExplanationTest(unittest.TestCase):
    def test_load(self):
        forms = {p.name: p for p in declarations(ROOT / 'lib/a64.fi')}
        load = forms['memory_ldr_64_load']
        self.assertEqual(explain(load), [
            'Load the 64-bit value at x1 + 8 into x0.',
            'Keep x1, the word at x1 + 8, and both neighboring guard words unchanged.'])
        self.assertIn('x1 − 256', explain(forms['edge_memory_ldr_64_load__-256'])[0])
        self.assertIn('Store', explain(forms['memory_str_64_store'])[0])
        self.assertIn('trap', ' '.join(explain(forms['unmapped_memory_ldr_64_load'])))
        # A non-contiguous mask cannot be described as a plain load.
        changed = replace(load, ensure=[ast.parse('x0 == old(mem1) & 5', mode='eval').body])
        self.assertNotIn('Load', ' '.join(explain(changed)))
        self.assertIn('& 5', ' '.join(explain(changed)))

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
