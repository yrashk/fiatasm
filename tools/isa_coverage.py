#!/usr/bin/env python3
"""Formal ISA coverage analyzer and CI gate over `docs/isa/*.json` (Schema v2) and `lib/*.fi`.

Usage:
  python3 tools/isa_coverage.py                         # Markdown summary across all ISAs (implemented & planned)
  python3 tools/isa_coverage.py --check                 # Strict offline schema + parity gate (run by `make lint`)
  python3 tools/isa_coverage.py --detail ISA            # Per-family coverage breakdown for one ISA
  python3 tools/isa_coverage.py --missing [ISA]         # List formal missing instructions (optional --family / --limit)
  python3 tools/isa_coverage.py --forms ISA             # Show exact operand forms extracted from lib/<isa>.fi
  python3 tools/isa_coverage.py --json                  # Machine-readable coverage report (with operand forms)
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ISA_DIR = os.path.join(ROOT, 'docs', 'isa')

sys.path.insert(0, os.path.join(ROOT, 'tools'))
import lint  # noqa: E402

RULE_LINE_RE = re.compile(r'^\s*rule\s+([A-Za-z0-9_.]+)(.*)$')
SHAPE_HEAD_RE = re.compile(r'^([A-Za-z0-9_.]+)(?=\s|;|$)(.*)$')
LET_CLASS_RE = re.compile(r'^\s*let\s+([A-Za-z0-9_.]+)\s*:\s*([A-Za-z0-9_.]+)\s*=')
AT_FROM_RE = re.compile(r'^\s*@from\s+"([^"]+)"')
VALID_KINDS = {'host', 'target'}
VALID_STATUSES = {'implemented', 'planned'}


GEN_INCLUDE_RE = re.compile(r'^\s*include\s+"(gen/[^"]+)"')


def _read_fi_lines(path, follow_gen=True, seen=None):
    if seen is None:
        seen = set()
    real = os.path.realpath(path)
    if real in seen:
        return []
    seen.add(real)
    lines = open(path, encoding='utf-8').read().splitlines()
    if not follow_gen:
        return lines
    out = []
    base_dir = os.path.dirname(os.path.abspath(path))
    for line in lines:
        out.append(line)
        m = GEN_INCLUDE_RE.match(line.split(';', 1)[0])
        if m:
            inc = os.path.join(base_dir, m.group(1))
            if os.path.isfile(inc):
                out.extend(_read_fi_lines(inc, follow_gen=True, seen=seen))
    return out


def parse_fi(path, follow_gen=True):
    return parse_fi_list([path], follow_gen=follow_gen)


def parse_fi_list(paths, follow_gen=True):
    """Extract rule heads, exact operand-form signatures, register classes, and @from count from .fi files."""
    rule_forms = {}
    reg_classes = {}
    froms = []
    seen = set()
    for path in paths:
        first_pattern = False
        for line in _read_fi_lines(path, follow_gen=follow_gen, seen=seen):
            source = line.split(';', 1)[0].strip()
            if not source:
                continue
            if first_pattern:
                first_pattern = False
                m = SHAPE_HEAD_RE.match(source)
                if not m or m.group(2).lstrip().startswith(':'):
                    continue
            elif source == 'rule':
                first_pattern = True
                continue
            else:
                m = RULE_LINE_RE.match(line)
            if m:
                head = m.group(1)
                rest = m.group(2)
                # Strip inline `=> ...` body and `; ...` comment to keep only the operand pattern
                rest = rest.split('=>', 1)[0].split(';', 1)[0].strip()
                rule_forms.setdefault(head, []).append(rest)
                continue
            m = LET_CLASS_RE.match(line)
            if m:
                reg, cls = m.group(1), m.group(2)
                reg_classes.setdefault(cls, []).append(reg)
                continue
            m = AT_FROM_RE.match(line)
            if m:
                froms.append(m.group(1))
    return {
        'rule_forms': rule_forms,
        'rule_heads': sorted(rule_forms.keys()),
        'total_rule_defs': sum(len(v) for v in rule_forms.values()),
        'reg_classes': {k: sorted(v) for k, v in sorted(reg_classes.items())},
        'from_count': len(froms),
        'unique_from': sorted(set(froms)),
    }


def doc_lib_paths(doc):
    paths = [os.path.join(ROOT, doc['library'])]
    for ext in doc.get('extension_libraries', []):
        paths.append(os.path.join(ROOT, ext))
    return paths


def is_internal(head, internal_prefixes, internal_rules):
    if head in internal_rules:
        return True
    return any(head.startswith(p) for p in internal_prefixes)


def load_manifests():
    manifests = []
    if not os.path.isdir(ISA_DIR):
        return manifests
    for name in sorted(os.listdir(ISA_DIR)):
        if name.endswith('.json'):
            p = os.path.join(ISA_DIR, name)
            manifests.append((p, json.load(open(p, encoding='utf-8'))))
    return manifests


def map_public_heads(public_heads, pseudo_rules, aliases):
    """Return (mapped_spec_mnemonics, unmapped_heads)."""
    mapped = set()
    unmapped = []
    for h in sorted(public_heads):
        if h in pseudo_rules:
            continue
        if h in aliases:
            mapped.update(aliases[h])
        else:
            mapped.add(h)
            unmapped.append(h)  # checked against spec_all by caller
    return mapped, unmapped


def validate_all():
    errors = []
    manifests = load_manifests()
    by_lib = {}

    for path, doc in manifests:
        rel = os.path.relpath(path, ROOT)
        if doc.get('schema_version') != 2:
            errors.append(f'{rel}: expected schema_version == 2, got {doc.get("schema_version")!r}')
        for req in ('isa', 'name', 'status', 'kind', 'spec_source', 'oracle', 'manuals', 'register_classes', 'families'):
            if req not in doc:
                errors.append(f'{rel}: missing required key {req!r}')
        status = doc.get('status')
        if status not in VALID_STATUSES:
            errors.append(f'{rel}: invalid status {status!r} (expected {sorted(VALID_STATUSES)})')
        if doc.get('kind') not in VALID_KINDS:
            errors.append(f'{rel}: invalid kind {doc.get("kind")!r} (expected {sorted(VALID_KINDS)})')

        manuals = doc.get('manuals', [])
        if not manuals:
            errors.append(f'{rel}: manuals list must not be empty')
        manual_ids = set()
        for m in manuals:
            for k in ('id', 'title', 'url'):
                if not m.get(k):
                    errors.append(f'{rel}: manual entry missing {k!r}')
            if m.get('id'):
                manual_ids.add(m['id'])

        spec_all = set()
        for fam in doc.get('families', []):
            fid = fam.get('id', '<unnamed>')
            mref = fam.get('manual_ref', '')
            mid = mref.split(':', 1)[0].strip() if mref else ''
            if mid and mid not in manual_ids:
                errors.append(f'{rel}: family {fid!r} manual_ref {mref!r} references unknown manual id {mid!r}')
            insns = fam.get('instructions', [])
            if not insns:
                errors.append(f'{rel}: family {fid!r} has empty instructions list')
            if len(insns) != len(set(insns)):
                errors.append(f'{rel}: family {fid!r} contains duplicate instructions')
            spec_all.update(insns)

        lib_rel = doc.get('library')
        if status == 'planned':
            if lib_rel is not None:
                errors.append(f'{rel}: planned ISA must have library: null (got {lib_rel!r})')
            continue

        # status == 'implemented'
        if not lib_rel or not os.path.isfile(os.path.join(ROOT, lib_rel)):
            errors.append(f'{rel}: implemented ISA missing library file: {lib_rel!r}')
            continue
        by_lib[lib_rel] = rel

        lira_rel = doc.get('lira_library')
        if doc.get('kind') == 'host':
            if not lira_rel or not os.path.isfile(os.path.join(ROOT, lira_rel)):
                errors.append(f'{rel}: host ISA missing valid lira_library ({lira_rel!r})')
        elif lira_rel is not None and not os.path.isfile(os.path.join(ROOT, lira_rel)):
            errors.append(f'{rel}: lira_library not found: {lira_rel}')

        parsed = parse_fi_list(doc_lib_paths(doc))
        actual_heads = set(parsed['rule_heads'])
        internal_prefixes = doc.get('internal_prefixes', [])
        internal_rules = set(doc.get('internal_rules', []))
        pseudo_rules = set(doc.get('pseudo_rules', []))
        aliases = doc.get('mnemonic_aliases', {})

        for ir in internal_rules:
            if ir not in actual_heads:
                errors.append(f'{rel}: internal_rules lists {ir!r} which is not in {lib_rel}')
        for pr in pseudo_rules:
            if pr not in actual_heads:
                errors.append(f'{rel}: pseudo_rules lists {pr!r} which is not in {lib_rel}')
        for ak, targets in aliases.items():
            if ak not in actual_heads:
                errors.append(f'{rel}: mnemonic_aliases key {ak!r} not found in {lib_rel}')
            for t in targets:
                if t not in spec_all:
                    errors.append(f'{rel}: mnemonic_aliases[{ak!r}] target {t!r} not in any formal family')

        rc = doc.get('register_classes', {})
        impl_classes = set(rc.get('implemented', {}).keys())
        actual_classes = set(parsed['reg_classes'].keys())
        if impl_classes != actual_classes:
            errors.append(
                f'{rel}: register_classes.implemented {sorted(impl_classes)} != '
                f'actual in {lib_rel} {sorted(actual_classes)}'
            )

        public_heads = {h for h in actual_heads if not is_internal(h, internal_prefixes, internal_rules)}
        unknown = []
        for h in sorted(public_heads):
            if h in pseudo_rules or h in aliases or h in spec_all:
                continue
            unknown.append(h)
        if unknown:
            errors.append(f'{rel}: public rules in {lib_rel} not in formal spec, aliases, or pseudo_rules: {unknown}')

    for lib_rel in lint.DEFAULT_FILES:
        if lib_rel not in by_lib:
            errors.append(f'missing implemented coverage manifest in docs/isa/ for {lib_rel}')

    return errors


def build_report():
    rows = []
    for path, doc in load_manifests():
        status = doc['status']
        lib_rel = doc.get('library')
        internal_prefixes = doc.get('internal_prefixes', [])
        internal_rules = set(doc.get('internal_rules', []))
        pseudo_rules = set(doc.get('pseudo_rules', []))
        aliases = doc.get('mnemonic_aliases', {})

        if status == 'implemented' and lib_rel:
            parsed = parse_fi_list(doc_lib_paths(doc))
            public_heads = sorted(h for h in parsed['rule_heads'] if not is_internal(h, internal_prefixes, internal_rules))
            mapped, _ = map_public_heads(public_heads, pseudo_rules, aliases)
            reg_classes = sorted(parsed['reg_classes'].keys())
            total_forms = sum(len(parsed['rule_forms'][h]) for h in public_heads)
            public_forms = {h: parsed['rule_forms'][h] for h in public_heads}
        else:
            public_heads = []
            mapped = set()
            reg_classes = []
            total_forms = 0
            public_forms = {}

        spec_all = set()
        fam_reports = []
        for fam in doc.get('families', []):
            insns = fam['instructions']
            spec_all.update(insns)
            impl = [i for i in insns if i in mapped]
            miss = [i for i in insns if i not in mapped]
            pct = (100.0 * len(impl) / len(insns)) if insns else 0.0
            fam_reports.append({
                'id': fam['id'],
                'name': fam['name'],
                'extension': fam.get('extension', ''),
                'manual_ref': fam.get('manual_ref', ''),
                'total': len(insns),
                'implemented_count': len(impl),
                'missing_count': len(miss),
                'pct': round(pct, 1),
                'implemented': impl,
                'missing': miss,
            })

        impl_unique = len(spec_all & mapped)
        total_unique = len(spec_all)
        overall_pct = (100.0 * impl_unique / total_unique) if total_unique else 0.0

        rows.append({
            'isa': doc['isa'],
            'name': doc['name'],
            'status': status,
            'kind': doc['kind'],
            'library': lib_rel,
            'public_rules': len(public_heads),
            'operand_forms': total_forms,
            'implemented_spec': impl_unique,
            'total_spec': total_unique,
            'pct': round(overall_pct, 1),
            'register_classes': reg_classes,
            'spec_source': doc.get('spec_source', {}),
            'oracle': doc.get('oracle', {}),
            'manuals': doc.get('manuals', []),
            'families': fam_reports,
            'public_forms': public_forms,
        })
    return rows


def print_summary(rows):
    print('| ISA | Status | Kind | Library | Spec coverage | Public rules / forms | Reg classes | Upstream spec |')
    print('|---|---|---|---|---:|---:|---|---|')
    for r in rows:
        lib = f"`{r['library']}`" if r['library'] else '–'
        cov = f"{r['implemented_spec']} / {r['total_spec']} ({r['pct']:.1f}%)"
        rf = f"{r['public_rules']} / {r['operand_forms']}" if r['library'] else '–'
        rc = ', '.join(r['register_classes']) or '–'
        up = r['spec_source'].get('upstream', '').replace('https://github.com/', '').replace('https://raw.githubusercontent.com/', '')
        if len(up) > 38:
            up = up[:35] + '...'
        print(f"| `{r['isa']}` | {r['status']} | {r['kind']} | {lib} | {cov} | {rf} | {rc} | {up} |")


def print_detail(rows, isa):
    matches = [r for r in rows if r['isa'] == isa]
    if not matches:
        print(f'unknown ISA: {isa}', file=sys.stderr)
        sys.exit(2)
    r = matches[0]
    print(f"## {r['isa']} – {r['name']} ({r['status']}, {r['implemented_spec']}/{r['total_spec']} = {r['pct']:.1f}%)")
    print('| Family | Extension | Coverage | % | Manual ref |')
    print('|---|---|---:|---:|---|')
    for f in r['families']:
        print(f"| `{f['id']}` | {f['extension']} | {f['implemented_count']} / {f['total']} | {f['pct']:.1f}% | {f['manual_ref']} |")


def print_missing(rows, target_isa=None, family_id=None, limit=25):
    for r in rows:
        if target_isa and r['isa'] != target_isa:
            continue
        print(f"## {r['isa']} – {r['name']} ({r['status']}, {r['implemented_spec']}/{r['total_spec']} = {r['pct']:.1f}%)")
        for f in r['families']:
            if family_id and f['id'] != family_id:
                continue
            if not f['missing']:
                continue
            shown = f['missing'][:limit]
            more = len(f['missing']) - len(shown)
            suffix = f', ... (+{more} more)' if more > 0 else ''
            print(f"  - `{f['id']}` ({f['implemented_count']}/{f['total']}, {f['pct']:.1f}%): {', '.join(shown)}{suffix}")


def print_forms(rows, isa):
    matches = [r for r in rows if r['isa'] == isa]
    if not matches:
        print(f'unknown ISA: {isa}', file=sys.stderr)
        sys.exit(2)
    r = matches[0]
    if not r['library']:
        print(f"{isa} is planned (no library implemented yet)")
        return
    print(f"## {r['isa']} implemented operand forms (`{r['library']}` – {r['public_rules']} rules, {r['operand_forms']} forms)")
    for head, forms in sorted(r['public_forms'].items()):
        fmt = ' | '.join(f if f else '(no operands)' for f in forms)
        print(f"  - `{head}`: {fmt}")


def main():
    ap = argparse.ArgumentParser(description='Formal ISA coverage analyzer and CI gate.')
    ap.add_argument('--check', action='store_true', help='Validate docs/isa/*.json against lib/*.fi (offline CI gate)')
    ap.add_argument('--detail', metavar='ISA', help='Show per-family coverage breakdown for an ISA')
    ap.add_argument('--missing', nargs='?', const='', help='List formal missing instructions (optional ISA filter)')
    ap.add_argument('--family', help='Filter --missing to a specific family id')
    ap.add_argument('--limit', type=int, default=25, help='Max missing mnemonics printed per family (default: 25)')
    ap.add_argument('--forms', metavar='ISA', help='Show exact operand forms extracted from lib/<isa>.fi')
    ap.add_argument('--json', action='store_true', help='Print machine-readable JSON report')
    args = ap.parse_args()

    if args.check:
        errs = validate_all()
        if errs:
            for e in errs:
                print(f'ISA-COV {e}', file=sys.stderr)
            sys.exit(1)
        rows = build_report()
        impl_isas = [r for r in rows if r['status'] == 'implemented']
        plan_isas = [r for r in rows if r['status'] == 'planned']
        total_spec = sum(r['total_spec'] for r in rows)
        total_impl = sum(r['implemented_spec'] for r in impl_isas)
        print(
            f'isa-coverage: {len(impl_isas)} implemented + {len(plan_isas)} planned ISAs valid '
            f'({total_impl}/{total_spec} formal spec mnemonics covered across implemented ISAs)'
        )
        return

    rows = build_report()
    if args.json:
        print(json.dumps(rows, indent=2))
    elif args.detail:
        print_detail(rows, args.detail)
    elif args.forms:
        print_forms(rows, args.forms)
    elif args.missing is not None:
        print_missing(rows, args.missing or None, args.family, args.limit)
    else:
        print_summary(rows)


if __name__ == '__main__':
    main()
