"""Regression checks for explanations derived from the real expanded contracts."""
import ast
from dataclasses import replace
import unittest

from property_check import ROOT, declarations
from .explain import explain
from .properties import site_only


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
