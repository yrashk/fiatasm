"""Build an offline property index and fetchable batches of real generator rows."""
import ast
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from local_checks import select
from .issues import REPO

from property_report import inputs, verified
from property_check import Samples, declarations, oracle_pair
from property_invalid import cases
from .layout import Page
from .explain import explain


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
                           text=describe(p), explanation=explain(p), cases=inputs(rows))
            if p.oracle:
                variant['instructions'] = [oracle_pair(p, sample.names, row) for row in rows]
            elif len(p.when) <= 3:
                variant['steps'] = p.when
            group['variants'].append(variant)
    if len(entries) != sum(len(r['properties']) for r in owners.values()):
        raise ValueError('rule and property indexes disagree')
    for i, c in enumerate(cases(root / 'lib', 144), 1):
        key = f'invalid-{i}'
        entries[key] = dict(key=key, isa=c.isa, head=c.bad, target='invalid',
                            variants=[dict(key=key, names=['Accept', 'Reject', 'Diagnostic'],
                                           text=c.extension,
                                           explanation=['Accept the control instruction, then reject the '
                                                        'changed operand with the expected diagnostic.'],
                                           cases=[[c.good, c.bad, c.reason]])])
    return entries


def site_only(change):
    # GitHub Compare truncates at 300 files and reports a rename as one path.
    files = change.get('files', [])
    paths = {f[k] for f in files for k in ('filename', 'previous_filename') if k in f}
    return (change.get('status') == 'ahead' and 0 < len(files) < 300 and
            select(paths, linux=True) == ['check-site'])


def previous_snapshot(commit, entries):
    """A site-only push has no property jobs. Keep the original CI attribution."""
    def api(path):
        return json.loads(subprocess.check_output(['gh', 'api', f'repos/{REPO}/{path}'], timeout=30))

    artifacts = api('actions/artifacts?name=property-results')['artifacts']
    candidates = [a['workflow_run'] for a in artifacts if not a['expired']
                  and a['workflow_run']['head_branch'] == 'master']
    if not candidates:
        return None
    run = max(candidates, key=lambda r: r['id'])
    sha, number = run['head_sha'], str(run['id'])
    if sha != commit and not site_only(api(f'compare/{sha}...{commit}')):
        return None
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(['gh', 'run', 'download', number, '--repo', REPO, '--name',
                        'property-results', '--dir', folder], timeout=90, check=True)
        return verified(Path(folder) / 'property-results.jsonl', sha, number, entries)


def load_snapshot(root, entries, fetch):
    run = os.environ.get('PROPERTY_RESULT_RUN')
    if not run and not fetch:
        return None
    try:
        commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
        if run:
            return verified(root / 'build/site-data/property-results.jsonl', commit, run, entries)
        return previous_snapshot(commit, entries)
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        if os.environ.get('REQUIRE_PROPERTY_RESULTS'):
            raise
        print(f'Using previews only: {exc}')
        return None


def write_catalog(folder, entries):
    """Version both levels, including when only CI outcomes change."""
    def write(prefix, data):
        payload = json.dumps(data, separators=(',', ':')).encode()
        stem = prefix + hashlib.sha256(payload).hexdigest()[:20]
        (folder / f'{stem}.json').write_bytes(payload)
        return stem

    groups = list(entries.values())
    index = []
    for i in range(0, len(groups), 48):
        batch = groups[i:i+48]
        stem = write('cases-', {g['key']: g['variants'] for g in batch})
        index.extend([g['key'], g['isa'], g['head'], g['target'], stem] for g in batch)
    name = write('index-', index) + '.json'
    # Keep a stable discovery URL for machine readers.
    (folder / 'index.json').write_bytes((folder / name).read_bytes())
    return name


def build_properties_page(root, out, rules, fetch):
    subprocess.run(['make', '-s', 'build/prop_choices.so'], cwd=root, check=True)
    entries = catalog(root, rules)
    results = load_snapshot(root, entries, fetch)
    if results:
        for entry in entries.values():
            for variant in entry['variants']:
                variant['result'] = results[variant['key']]
        print(f'Loaded {len(results)} verified property results')
    folder = out / 'properties'
    folder.mkdir(exist_ok=True)

    index_name = write_catalog(folder, entries)
    body = f"""
<p class="kicker"><a href="../verification/">Verification</a> / Test explorer</p>
<h1>Property Browser</h1>
<p class="lead">Inspect a contract and replay its generated tests.
<a href="../guides/properties/">Read the guide →</a></p>
<div id="explorer" data-index="{index_name}">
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
