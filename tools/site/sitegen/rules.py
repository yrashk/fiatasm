"""Parse all lib/*.fi libraries and build the interactive Rule Browser (/rules/ + rules.json)."""

from html import escape
import json
from pathlib import Path
import re

from .highlight import highlight_code
from .layout import Page, REPO_URL

NATIVE_ISAS = {
    'lib/x64.fi': 'x64',
    'lib/a64.fi': 'a64',
    'lib/rv64.fi': 'rv64',
    'lib/wasm.fi': 'wasm',
    'lib/ebpf.fi': 'ebpf',
    'lib/air.fi': 'air',
    'lib/llvm.fi': 'llvm',
    'lib/spirv.fi': 'spirv',
    'lib/tileir.fi': 'tileir',
}

LAYER_META = {
    'native': 'Native ISA encodings',
    'lira': 'Lira lowerings',
    'optimize': 'Optimization overlays (lib/opt-*.fi)',
    'format': 'Binary formats (ELF / Mach-O)',
    'types': 'High-level assembly (lib/types.fi)',
    'translate': 'Static translation',
    'runtime': 'OS & device runtime',
}


def classify_lib(rel: str) -> tuple[str, str]:
    if rel in NATIVE_ISAS:
        return 'native', NATIVE_ISAS[rel]
    if rel.startswith('lib/gen/') and '-' in rel[len('lib/gen/'):]:
        return 'native', rel[len('lib/gen/'):].split('-', 1)[0]
    if rel.startswith('lib/lira-'):
        return 'lira', rel[len('lib/lira-'):-len('.fi')]
    if rel == 'lib/opt-ghost.fi':
        return 'optimize', ''
    if rel.startswith('lib/opt-'):
        return 'optimize', rel[len('lib/opt-'):-len('.fi')]
    if rel.startswith(('lib/elf', 'lib/macho')):
        return 'format', ''
    if rel == 'lib/types.fi':
        return 'types', ''
    if rel == 'lib/x64-on-a64.fi':
        return 'translate', 'a64'
    return 'runtime', ''


_AT_RE = re.compile(r'^\s*@([A-Za-z_][A-Za-z0-9_.]*)\s*(?:"([^"]*)"|(.*?))?\s*(?:;.*)?$')
_RULE_RE = re.compile(r'^\s*rule\b(.*)$')
_LET_CLS_RE = re.compile(r'^\s*let\s+([A-Za-z0-9_.]+)\s*:\s*([A-Za-z0-9_.]+)\s*=\s*([^;\n]+)')


def parse_lib_file(path: Path, rel: str) -> tuple[list[dict], dict[str, list[str]]]:
    lines = path.read_text(encoding='utf-8').splitlines()
    layer, isa = classify_lib(rel)
    rules: list[dict] = []
    reg_classes: dict[str, list[str]] = {}
    pending_at: dict[str, list[str]] = {}

    i = 0
    n = len(lines)
    while i < n:
        raw = lines[i]
        s = raw.strip()
        if not s or s.startswith(';'):
            i += 1
            continue

        am = _AT_RE.match(s)
        if am:
            k = am.group(1)
            val = (am.group(2) if am.group(2) is not None else (am.group(3) or '')).strip()
            pending_at.setdefault(k, []).append(val)
            i += 1
            continue

        lm = _LET_CLS_RE.match(raw)
        if lm:
            reg_classes.setdefault(lm.group(2), []).append(lm.group(1))
            pending_at = {}
            i += 1
            continue

        rm = _RULE_RE.match(raw)
        if rm:
            start_line = i + 1
            rest = rm.group(1).strip()
            is_shape = False
            body_lines: list[str] = []

            if not rest:
                # Multi-line shape rule:
                # rule
                #   pat1
                #   pat2
                # =>
                #   body...
                # end
                is_shape = True
                pats = []
                i += 1
                while i < n and not lines[i].strip().startswith('=>'):
                    ps = lines[i].split(';', 1)[0].strip()
                    if ps:
                        pats.append(ps)
                    i += 1
                head = pats[0].split()[0] if pats else 'shape'
                pattern = ' ; '.join(pats)[len(head):].strip() if pats else ''
                if i < n and lines[i].strip().startswith('=>'):
                    after = lines[i].strip()[2:].strip()
                    if after:
                        body_lines.append(after)
                    i += 1
                depth = 1
                while i < n and depth > 0:
                    ls = lines[i].split(';', 1)[0].strip()
                    if ls == 'end':
                        depth -= 1
                        if depth == 0:
                            i += 1
                            break
                    elif ls.startswith(('if ', 'begin')) or ls == 'begin':
                        depth += 1
                    body_lines.append(lines[i])
                    i += 1
            else:
                # Single-line or block rule: rule HEAD PAT => BODY | ... end
                if '=>' in rest:
                    lhs, rhs = rest.split('=>', 1)
                    lhs = lhs.strip()
                    rhs_clean = rhs.split(';', 1)[0].strip()
                    parts = lhs.split(None, 1)
                    head = parts[0]
                    pattern = parts[1] if len(parts) > 1 else ''
                    if rhs_clean:
                        body_lines.append(rhs.strip())
                        i += 1
                    else:
                        i += 1
                        depth = 1
                        while i < n and depth > 0:
                            ls = lines[i].split(';', 1)[0].strip()
                            if ls == 'end':
                                depth -= 1
                                if depth == 0:
                                    i += 1
                                    break
                            elif ls.startswith(('if ', 'begin')) or ls == 'begin':
                                depth += 1
                            body_lines.append(lines[i])
                            i += 1
                else:
                    parts = rest.split(';', 1)[0].strip().split(None, 1)
                    head = parts[0] if parts else 'rule'
                    pattern = parts[1] if len(parts) > 1 else ''
                    i += 1
                    depth = 1
                    while i < n and depth > 0:
                        ls = lines[i].split(';', 1)[0].strip()
                        if ls == 'end':
                            depth -= 1
                            if depth == 0:
                                i += 1
                                break
                        elif ls.startswith(('if ', 'begin')) or ls == 'begin':
                            depth += 1
                        body_lines.append(lines[i])
                        i += 1

            # A means clause follows its encoding. Keep its source separate
            # from the assembly preview, including nested if blocks.
            meaning = ''
            if i < n and re.match(r'^means(?:\s|$)', lines[i]):
                start = i
                i += 1
                if lines[start].strip() == 'means':
                    while i < n and lines[i].rstrip() != 'end':
                        i += 1
                    if i < n:
                        i += 1
                meaning = '\n'.join(lines[start:i])

            # Dedent body preview (cap at 14 lines for clean browsing)
            non_empty = [bl for bl in body_lines if bl.strip()]
            if non_empty:
                min_indent = min(len(bl) - len(bl.lstrip()) for bl in non_empty)
                trimmed = [bl[min_indent:] if len(bl) >= min_indent else bl for bl in body_lines]
            else:
                trimmed = []
            full_body = '\n'.join(trimmed).strip()
            preview_lines = trimmed[:14]
            if len(trimmed) > 14:
                preview_lines.append(f'; ... ({len(trimmed) - 14} more lines in {rel})')
            preview = '\n'.join(preview_lines).strip()

            # Count ratchet arms (`|` at start of line or standalone `|`)
            arm_count = 1 + sum(1 for bl in trimmed if bl.strip().startswith('|') or bl.strip() == '|')
            uses_ghost = bool(re.search(r'\b(ghost|last)\b', full_body))
            is_guard = bool(re.search(r'\bassert\s+0\b', full_body))

            rules.append({
                'file': rel,
                'line': start_line,
                'layer': layer,
                'isa': isa,
                'head': head,
                'pattern': pattern,
                'is_shape': is_shape,
                'arms': arm_count,
                'uses_ghost': uses_ghost,
                'is_guard': is_guard,
                'from': '; '.join(pending_at.get('from', [])),
                'says': ' '.join(pending_at.get('says', [])),
                'proven': ' '.join(pending_at.get('proven', [])),
                'tested': ' '.join(pending_at.get('tested', [])),
                **({'properties': [v.split()[0] for v in pending_at['property'] if v]}
                   if 'property' in pending_at else {}),
                'todo': ' '.join(pending_at.get('todo', [])),
                **({'cost': pending_at['cost'][-1]} if pending_at.get('cost') else {}),
                **({'meaning': meaning} if meaning else {}),
                'body_text': full_body[:400],
                'body_html': highlight_code(preview, 'fi') if preview else '',
            })
            pending_at = {}
            continue

        pending_at = {}
        i += 1

    # Standalone SSA equations operate on resolved operands. Group them
    # under the corresponding wire rule without counting extra encodings.
    if isa == 'llvm':
        wire = {r['head'][10:]: r for r in rules if r['head'].startswith('llvm.inst.')}
        for number, line in enumerate(lines):
            match = re.match(r'^means llvm\.(\w+)(?:\.\w+)? .*=>$', line)
            if match:
                end = lines.index('end', number + 1)
                wire[match[1]].setdefault('resolved', []).append(
                    '\n'.join(lines[number:end + 1]))
    return rules, reg_classes


def collect_rules(repo: Path) -> tuple[list[dict], dict[str, dict[str, list[str]]], dict]:
    lib_dir = repo / 'lib'
    all_rules: list[dict] = []
    all_regs: dict[str, dict[str, list[str]]] = {}
    lib_files = sorted(lib_dir.rglob('*.fi'))
    for p in lib_files:
        rel = p.relative_to(repo).as_posix()
        rs, regs = parse_lib_file(p, rel)
        all_rules.extend(rs)
        if regs:
            all_regs[rel] = regs
    stats = {
        'lib_count': len(lib_files),
        'rule_count': len(all_rules),
        'optimization_count': sum(r['layer'] == 'optimize' for r in all_rules),
        'optimization_shapes': sum(r['layer'] == 'optimize' and r['is_shape'] for r in all_rules),
        'from_count': sum(1 for r in all_rules if r['from']),
        'says_count': sum(1 for r in all_rules if r['says']),
        'proven_count': sum(1 for r in all_rules if r['proven']),
        'shape_count': sum(1 for r in all_rules if r['is_shape']),
        'ratchet_count': sum(1 for r in all_rules if r['arms'] > 1),
        'ghost_count': sum(1 for r in all_rules if r['uses_ghost']),
    }
    return all_rules, all_regs, stats


def build_rules_page(repo: Path, out_dir: Path, all_rules: list[dict], all_regs: dict, stats: dict) -> Page:
    # Write rules.json for client-side instant search
    rules_dir = out_dir / 'rules'
    rules_dir.mkdir(parents=True, exist_ok=True)
    (rules_dir / 'rules.json').write_text(
        json.dumps({'stats': stats, 'rules': all_rules}, separators=(',', ':')),
        encoding='utf-8',
    )

    libs = sorted({r['file'] for r in all_rules})
    layer_opts = ['<option value="all">All layers</option>'] + [
        f'<option value="{escape(k)}">{escape(v)}</option>' for k, v in LAYER_META.items()
    ]
    lib_opts = [f'<option value="all">All libraries ({len(libs)})</option>'] + [
        f'<option value="isa:{isa}">{isa} – all libraries</option>'
        for isa in sorted(NATIVE_ISAS.values())
    ] + [
        f'<option value="{escape(lb)}">{escape(lb)}</option>' for lb in libs
    ]

    reg_cards = []
    for lib_rel, classes in sorted(all_regs.items()):
        rows = []
        for cls, names in sorted(classes.items()):
            preview = ', '.join(names[:12]) + (f' (+{len(names) - 12})' if len(names) > 12 else '')
            rows.append(f'<div><span class="badge badge-gold">:{escape(cls)}</span> <span class="mono" style="font-size:12px;color:var(--ink-muted)">{escape(preview)}</span></div>')
        reg_cards.append(f'<div class="card"><h3>{escape(lib_rel)}</h3><div style="display:flex;flex-direction:column;gap:6px">{"".join(rows)}</div></div>')

    body = f'''
<p class="kicker">0x05 // RULE BROWSER</p>
<h1>Rule Browser</h1>
<p class="lead">Search <code>lib/*.fi</code> for instruction encodings, Lira lowerings, optimization overlays, formats and types. Within each mnemonic, later rules take precedence (SPEC §3.2).</p>
<p class="btn-row"><a class="btn btn-primary" href="../properties/">Browse properties →</a></p>

<div class="metrics-grid">
  <div class="metric-card"><div class="metric-val">{stats["rule_count"]}</div><div class="metric-label">Total rules &amp; shapes</div><div class="metric-sub">across {stats["lib_count"]} lib/*.fi files</div></div>
  <div class="metric-card"><div class="metric-val">{stats["from_count"]}</div><div class="metric-label">@from citations</div><div class="metric-sub">manual sections</div></div>
  <div class="metric-card"><div class="metric-val">{stats["ratchet_count"]}</div><div class="metric-label">Ratcheted (|) rules</div><div class="metric-sub">shortest-first settling arms</div></div>
  <div class="metric-card"><div class="metric-val">{stats["ghost_count"]}</div><div class="metric-label">Ghost-state rules</div><div class="metric-sub">compile-time facts &amp; tables</div></div>
</div>

<div id="rules-app" data-json="rules.json" data-repo="{REPO_URL}">
  <aside class="rule-filters">
    <div class="filter-title">Filters <button class="copy-mini" type="button" id="reset-rules">Clear all</button></div>
  <div class="rules-toolbar">
    <input id="rule-search" type="search" placeholder="Search code or mnemonic…" aria-label="Search rules">
    <label for="rule-layer">Layer</label><select id="rule-layer" aria-label="Filter by layer">{"".join(layer_opts)}</select>
    <label for="rule-lib">ISA or library</label><select id="rule-lib" aria-label="Filter by library">{"".join(lib_opts)}</select>
    <label for="rule-group-mode">Results</label><select id="rule-group-mode" aria-label="Grouping mode">
      <option value="head">By mnemonic</option>
      <option value="flat">Flat list</option>
    </select>
  </div>
  <div class="rules-chips">
    <span class="filter-label">Rule properties</span>
    <button type="button" class="chip" data-rule-chip="from">@from cited</button>
    <button type="button" class="chip" data-rule-chip="says">@says noted</button>
    <button type="button" class="chip" data-rule-chip="proven">@proven</button>
    <button type="button" class="chip" data-rule-chip="ratchet">Multi-arm |</button>
    <button type="button" class="chip" data-rule-chip="ghost">Uses ghost</button>
    <button type="button" class="chip" data-rule-chip="shape">Shapes</button>
    <button type="button" class="chip" data-rule-chip="guard">Class guards</button>
    <span class="rules-status" id="rules-status">Loading {stats["rule_count"]} rules...</span>
  </div>
  </aside>
  <div id="rules-list">
    <noscript><p>Enable JavaScript to filter rules interactively, or inspect <a href="rules.json">rules.json</a>.</p></noscript>
  </div>
</div>

<h2>Register &amp; Value Classes (<code>let name : class = val</code>)</h2>
<div class="reg-grid">{"".join(reg_cards)}</div>
'''

    md_lines = [
        '# Rule Browser',
        '',
        'The index covers instruction encodings, Lira lowerings, optimization overlays, formats and types in `lib/*.fi`. Later rules take precedence (SPEC §3.2).',
        '',
        f'- Total rules & shapes across `{stats["lib_count"]}` libraries: **{stats["rule_count"]}**',
        f'- Rules carrying `@from` manual citations: **{stats["from_count"]}**',
        f'- Rules carrying `@proven` formal proof notes: **{stats["proven_count"]}**',
        f'- Multi-arm ratcheted (`|`) rules: **{stats["ratchet_count"]}**',
        f'- Ghost-state rules: **{stats["ghost_count"]}**',
        '',
        'Machine-readable index: `rules.json`.',
        '',
        '## Libraries',
        '',
    ]
    for lb in libs:
        cnt = sum(1 for r in all_rules if r['file'] == lb)
        md_lines.append(f'- `{lb}`: {cnt} rules')

    return Page(
        path='rules/',
        title='Rule Browser',
        description=f'Search {stats["rule_count"]} rules across {stats["lib_count"]} Fiat libraries. Read rule bodies and their @from citations.',
        nav='rules',
        body=body,
        markdown='\n'.join(md_lines),
        css=['rules.css'],
        js=['rules.js'],
        wide=True,
    )
