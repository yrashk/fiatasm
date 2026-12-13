"""Build an offline property index and fetchable batches of real generator rows."""
import ast
import json
import os
import subprocess

from property_report import inputs, verified
from property_check import Samples, declarations, oracle_pair
from property_invalid import cases
from .layout import Page


def describe(p):
    lines = [f'assume  {ast.unparse(e)}' for e in p.assume]
    if p.word_model:
        lines.append("prove   words " + p.word_model)
    elif p.prove_lanes:
        lines.append("prove   lanes")
    if p.memory:
        lines.append(f'memory  {p.memory} {p.offset:+d}')
    lines.extend('when    ' + stmt for stmt in p.when)
    for label, value in [('branch', p.branch), ('trap', p.trap), ('relative', p.relative),
                         ('oracle', p.oracle), ('bytes', p.encoding.hex())]:
        if value:
            lines.append(f'{label:8}{value}')
    lines.extend(f'ensure  {ast.unparse(e)}' for e in p.ensure)
    return '\n'.join(lines)


def catalog(root, rules):
    owners = {(r['file'], r['line']): r for r in rules if r.get('properties')}
    entries = {}
    for file in sorted({file for file, _ in owners}):
        for p in declarations(root / file):
            rule = owners[file, p.line]
            name = max((n for n in rule['properties'] if p.name == n or
                        p.name.startswith(n + '__')), key=len)
            key = p.path.stem + '.' + name
            group = entries.setdefault(key, dict(key=key, isa=rule['isa'], file=file,
                                                line=p.line, head=rule['head'],
                                                target=p.target, variants=[]))
            sample = Samples(p, 1)
            rows = sample.generate(32) if sample.names else [()]
            variant = dict(key=p.key, file=file, line=p.line, names=sample.names,
                           text=describe(p), cases=inputs(rows))
            if p.oracle:
                variant['instructions'] = [oracle_pair(p, sample.names, row) for row in rows]
            group['variants'].append(variant)
    if len(entries) != sum(len(r['properties']) for r in owners.values()):
        raise ValueError('rule and property indexes disagree')
    for i, c in enumerate(cases(root / 'lib', 144), 1):
        key = f'invalid-{i}'
        entries[key] = dict(key=key, isa=c.isa, head=c.bad, target='invalid',
                            variants=[dict(key=key, names=['Accept', 'Reject', 'Diagnostic'],
                                           text=c.extension, cases=[[c.good, c.bad, c.reason]])])
    return entries


def build_properties_page(root, out, rules):
    subprocess.run(['make', '-s', 'build/prop_choices.so'], cwd=root, check=True)
    entries = catalog(root, rules)
    run = os.environ.get('PROPERTY_RESULT_RUN')
    if run:
        commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
        path = root / 'build/site-data/property-results.jsonl'
        try:
            results = verified(path, commit, run, entries)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            if os.environ.get('REQUIRE_PROPERTY_RESULTS'):
                raise
            print(f'Using previews only: {exc}')
        else:
            for entry in entries.values():
                for variant in entry['variants']:
                    variant['result'] = results[variant['key']]
            print(f'Loaded {len(results)} verified property results')
    folder = out / 'properties'
    folder.mkdir(exist_ok=True)

    def write(name, data):
        (folder / name).write_text(json.dumps(data, separators=(',', ':')))

    groups = list(entries.values())
    index = []
    for i in range(0, len(groups), 48):
        batch = groups[i:i+48]
        write(f'{i//48}.json', {g['key']: g['variants'] for g in batch})
        index.extend([g['key'], g['isa'], g['head'], g['target'], i//48] for g in batch)
    write('index.json', index)
    body = """
<p class="kicker"><a href="../verification/">Verification</a> / Test explorer</p>
<h1>Property Browser</h1>
<p class="lead">Inspect a contract and replay its generated tests.
<a href="../guides/properties/">Read the guide →</a></p>
<div id="explorer">
  <div class="queries">
    <input id="pq" type="search" placeholder="Search instruction or property" aria-label="Search properties">
    <select id="pisa" aria-label="Architecture"><option value="">All architectures</option></select>
    <select id="ptarget" aria-label="Target"><option value="">All targets</option></select>
  </div>
  <div class="workspace">
    <aside><div id="pmatches" role="status">Loading properties…</div><div id="plist"></div></aside>
    <section id="pdetail" aria-live="polite"></section>
  </div>
</div>"""
    return Page(path='properties/', title='Property Browser', nav='verify', wide=True,
                description='Explore generated test cases and replay Fiat properties.',
                markdown='# Property Browser\n\n[Machine-readable index](index.json)',
                body=body, css=['properties.css'], js=['properties.js'])
