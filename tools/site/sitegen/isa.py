"""ISA Progress & Coverage pages (/isa/ and /isa/<id>/) driven directly by docs/isa/*.json and tools/isa_coverage.py."""

from html import escape
import json
from pathlib import Path
import subprocess
import sys

from .layout import Page, REPO_URL


def load_isa_coverage(repo: Path) -> list[dict]:
    out = subprocess.check_output(
        [sys.executable, str(repo / 'tools' / 'isa_coverage.py'), '--json'],
        cwd=str(repo),
        text=True,
    )
    return json.loads(out)


def llvm_coverage(repo: Path) -> str:
    """Group typed rules by the wire instruction they implement."""
    from .rules import parse_lib_file
    import re

    rel = 'lib/gen/llvm-ext.fi'
    rules, _ = parse_lib_file(repo / rel, rel)
    manifest = json.loads((repo / 'docs/isa/llvm.json').read_text())
    covers = json.loads((repo / 'tools/llvm_covers.json').read_text())
    wire = [r for r in rules if r['head'].startswith('llvm.inst.')]
    typed = {}
    for r in rules:
        if r.get('resolved'):
            name = r['head'].removeprefix('llvm.inst.')
            typed[name] = [dict(head='llvm.' + name, line=r['line'], resolved=r['resolved'])]
        if r.get('meaning'):
            key, = manifest['mnemonic_aliases'][r['head']]
            typed.setdefault(key, []).append(r)
    rows = []
    for r in sorted(wire, key=lambda r: r['head']):
        name = r['head'].removeprefix('llvm.inst.')
        ref = re.search(r'LangRef.md#L(\d+)', r['from'])[1]
        url = f'{REPO_URL}/blob/master/third_party/isa-specs/llvm/LangRef.md#L{ref}'
        meanings = ' '.join(
            f'<a href="../../rules/?lib={rel}&amp;line={t["line"]}">{escape(t["head"][5:])}{" (resolved)" if "resolved" in t else ""}</a>'
            for t in typed.get(name, [])
        )
        rows.append(
            f'<tr><td><a href="../../rules/?lib={rel}&amp;line={r["line"]}">{escape(name)}</a></td>'
            f'<td>{escape(r["cost"])}</td><td><a href="{url}">LangRef</a></td>'
            f'<td>{meanings or "—"}</td><td>{"yes" if name in covers else "—"}</td></tr>'
        )
    return f"""
<h2>LLVM bitcode support</h2>
<p>Each of the {len(wire)} record forms costs one virtual instruction. The
<a href="../../guides/llvm/">LLVM guide</a> gives operand restrictions.
Fiat has a meaning for at least one profile of each of {len(typed)} instruction IDs.
Resolved meanings require decoded inputs. Calls and exception handling need a runtime.
The native importer
accepts {len(covers)} binary operations and a final return.</p>
<details open><summary>Encoding, semantics and native support by instruction</summary>
<div style="overflow-x:auto"><table>
<thead><tr><th>Record</th><th>Cost</th><th>Definition</th><th>Fiat meanings</th><th>Binary cover</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div></details>"""


def build_isa_pages(repo: Path, rows: list[dict]) -> list[Page]:
    pages: list[Page] = []

    impl_count = sum(1 for r in rows if r['status'] == 'implemented')
    plan_count = sum(1 for r in rows if r['status'] == 'planned')
    cov_total = sum(r['implemented_spec'] for r in rows)
    spec_total = sum(r['total_spec'] for r in rows)
    pub_rules = sum(r['public_rules'] for r in rows)

    architecture_links = []
    tr_html = []
    md_rows = [
        '| ISA | Status | Kind | Library | Spec Coverage | Public Rules / Forms | Oracle |',
        '|---|---|---|---|---:|---:|---|',
    ]
    for r in rows:
        st_cls = 'badge-ok' if r['status'] == 'implemented' else 'badge-warn'
        lib_html = (
            f'<a href="../rules/?lib={escape(r["library"])}"><code>{escape(r["library"])}</code></a>'
            if r['library'] else '<span class="mono" style="color:var(--ink-dim)">planned</span>'
        )
        oracle = r.get('oracle', {})
        proof_badge = '<span class="badge badge-ok">Z3</span>' if oracle.get('smt_prover') else ''
        dis_badge = '<span class="badge badge-gold">dis</span>' if oracle.get('dis_roundtrip') else ''
        bar_cls = 'isa-bar is-planned' if r['status'] == 'planned' else 'isa-bar'
        architecture_links.append(
            f'<a href="{escape(r["isa"])}/" class="arch-row">'
            f'<strong>{escape(r["isa"])}</strong><span>{escape(r["name"])}</span>'
            f'<span class="meter"><i style="width:{r["pct"]}%"></i></span>'
            f'<code>{r["implemented_spec"]} / {r["total_spec"]}</code>'
            f'<b>{r["pct"]:.1f}%</b><span aria-hidden="true">→</span></a>'
        )
        tr_html.append(
            f'<tr>'
            f'<td><a href="{escape(r["isa"])}/"><strong><code>{escape(r["isa"])}</code></strong></a><br><span style="font-size:12px;color:var(--ink-muted)">{escape(r["name"])}</span></td>'
            f'<td><span class="badge {st_cls}">{escape(r["status"])}</span></td>'
            f'<td><span class="badge">{escape(r["kind"])}</span></td>'
            f'<td>{lib_html}</td>'
            f'<td><div class="isa-bar-wrap"><div class="{bar_cls}"><span style="width:{r["pct"]}%"></span></div><span class="mono" style="font-size:12px">{r["implemented_spec"]}/{r["total_spec"]} ({r["pct"]:.1f}%)</span></div></td>'
            f'<td class="num">{r["public_rules"]} / {r["operand_forms"]}</td>'
            f'<td>{proof_badge} {dis_badge}</td>'
            f'</tr>'
        )
        md_rows.append(
            f'| `{r["isa"]}` | {r["status"]} | {r["kind"]} | `{r["library"] or "-"}` | {r["implemented_spec"]}/{r["total_spec"]} ({r["pct"]:.1f}%) | {r["public_rules"]} / {r["operand_forms"]} | {oracle.get("tool", "-")} |'
        )

    overview_body = f'''
<p class="kicker">0x04 // ISA COVERAGE</p>
<h1>ISAs &amp; Spec Coverage</h1>
<p class="lead">See which instructions each library implements. <code>tools/isa_coverage.py --check</code> compares <code>lib/*.fi</code> against the Schema v2 catalogs in <code>docs/isa/*.json</code> offline. The catalogs come from the upstream architecture specs.</p>

<div class="metrics-grid">
  <div class="metric-card"><div class="metric-val">{impl_count} + {plan_count}</div><div class="metric-label">Implemented + planned ISAs</div><div class="metric-sub">hosts &amp; targets</div></div>
  <div class="metric-card"><div class="metric-val">{cov_total}</div><div class="metric-label">Covered spec mnemonics</div><div class="metric-sub">of {spec_total} cataloged</div></div>
  <div class="metric-card"><div class="metric-val">{pub_rules}</div><div class="metric-label">Public ISA rules</div><div class="metric-sub">every encoding carries @from</div></div>
  <div class="metric-card"><div class="metric-val">100%</div><div class="metric-label">Offline parity gate</div><div class="metric-sub">tools/lint.py + isa_coverage.py</div></div>
</div>

<h2 id="coverage">Architecture coverage</h2>
<div class="architectures">{"".join(architecture_links)}</div>
<details class="isa-details"><summary>Libraries, operand forms and checks</summary>
<div class="table-wrap">
  <table>
    <thead>
      <tr><th>ISA</th><th>Status</th><th>Kind</th><th>Library</th><th>Spec Coverage</th><th class="num">Rules / Forms</th><th>Checks</th></tr>
    </thead>
    <tbody>{"".join(tr_html)}</tbody>
  </table>
</div>

</details>
<div class="card">
  <h3>Contribute missing ISA coverage</h3>
  <p>Pick any missing instruction family from an ISA page below and follow <a href="../guides/isa-protocol/">ISA Contribution Protocol</a>. Run locally:</p>
  <pre><code>python3 tools/isa_coverage.py --missing x64 --limit 30
python3 tools/isa_coverage.py --detail air</code></pre>
</div>
'''

    overview_md = '\n'.join([
        '# ISAs & Spec Coverage',
        '',
        f'- Implemented ISAs: **{impl_count}**; Planned: **{plan_count}**',
        f'- Covered spec mnemonics: **{cov_total} / {spec_total}**',
        '',
        *md_rows,
    ])

    pages.append(Page(
        path='isa/',
        title='ISAs & Coverage',
        description=f'Formal Schema v2 instruction coverage across {impl_count} implemented and {plan_count} planned ISAs.',
        nav='isa',
        body=overview_body,
        markdown=overview_md,
        css=['isa.css'],
        wide=True,
    ))

    # Per-ISA detail pages
    for r in rows:
        isa_id = r['isa']
        st_cls = 'badge-ok' if r['status'] == 'implemented' else 'badge-warn'
        oracle = r.get('oracle', {})
        manuals = r.get('manuals', [])
        spec_src = r.get('spec_source', {})

        manual_links = ''.join(
            f'<li><a href="{escape(m["url"])}" target="_blank" rel="noopener">{escape(m["title"])}</a> <span class="mono" style="color:var(--ink-muted)">({escape(m.get("revision", ""))})</span></li>'
            for m in manuals
        )

        reg_badges = ''.join(f'<span class="badge badge-gold">:{escape(c)}</span> ' for c in r.get('register_classes', [])) or '<span class="mono" style="color:var(--ink-dim)">none (SSA / stack)</span>'

        fam_cards = []
        md_fams = []
        for idx, fam in enumerate(r.get('families', [])):
            open_attr = ' open' if idx < 3 or fam['implemented_count'] > 0 else ''
            tiles = []
            for m in fam.get('implemented', []):
                href = f'../../rules/#{escape(isa_id)}:{escape(m)}'
                tiles.append(f'<a class="mnem mnem-ok" data-mnem="{escape(m)}" href="{href}" title="Open {escape(m)} in Rule Browser">{escape(m)}</a>')
            for m in fam.get('missing', []):
                cmd = f'python3 tools/isa_coverage.py --missing {isa_id} --family {fam["id"]}'
                tiles.append(f'<button type="button" class="mnem mnem-miss" data-mnem="{escape(m)}" data-copy="{escape(cmd)}" title="Missing – click to copy isa_coverage command">{escape(m)}</button>')
            fam_cards.append(f'''
<details class="fam-card"{open_attr}>
  <summary>
    <div>
      <span class="fam-title">{escape(fam["name"])}</span>
      <span class="badge" style="margin-left:8px">{escape(fam.get("extension", fam["id"]))}</span>
    </div>
    <div class="fam-meta">
      <span>{escape(fam.get("manual_ref", ""))}</span>
      <span class="badge {"badge-ok" if fam["implemented_count"] else ""}">{fam["implemented_count"]} / {fam["total"]} ({fam["pct"]:.1f}%)</span>
    </div>
  </summary>
  <div class="meter"><i style="width:{fam["pct"]}%"></i></div>
  <div class="mnem-grid">{"".join(tiles)}</div>
</details>''')
            md_fams.append(f'- **{fam["name"]}** (`{fam["id"]}`): {fam["implemented_count"]} / {fam["total"]} ({fam["pct"]:.1f}%)')

        lib_cta = (
            f'<a class="btn btn-primary btn-sm" href="../../rules/?isa={escape(isa_id)}&amp;layer=native">Browse {escape(isa_id)} encodings &rarr;</a>'
            if r['library'] else ''
        )

        siblings = ''.join(
            f'<a href="../{escape(other["isa"])}/"'
            + (' aria-current="page"' if other["isa"] == isa_id else '')
            + f'>{escape(other["isa"])}</a>' for other in rows
        )
        detail_body = f'''
<p class="kicker"><a href="../" style="color:var(--ink-muted)">0x04 // ISAs</a> / {escape(isa_id)}</p>
<h1>{escape(r["name"])}</h1>
<div class="btn-row" style="margin-bottom:20px">
  <span class="badge {st_cls}">{escape(r["status"])}</span>
  <span class="badge">{escape(r["kind"])}</span>
  <span class="badge badge-gold">{r["implemented_spec"]} / {r["total_spec"]} spec mnemonics ({r["pct"]:.1f}%)</span>
  {lib_cta}
  <a class="btn btn-sm" href="{REPO_URL}/blob/master/docs/isa/{escape(isa_id)}.json" target="_blank" rel="noopener">docs/isa/{escape(isa_id)}.json</a>
</div>

<nav class="isa-nav" aria-label="Architectures">{siblings}</nav>
{llvm_coverage(repo) if isa_id == "llvm" else ""}
<details class="isa-details"><summary>Verification, registers and manuals</summary>
<div class="card-grid">
  <div class="card">
    <h3>Oracle &amp; Verification</h3>
    <p><strong>Tool:</strong> <code>{escape(str(oracle.get("tool") or "-"))}</code></p>
    <p><strong>Spike:</strong> <code>{escape(str(oracle.get("spike") or "-"))}</code></p>
    <p><strong>Disasm round-trip:</strong> {("yes" if oracle.get("dis_roundtrip") else "no")} &middot; <strong>SMT prover:</strong> <code>{escape(str(oracle.get("smt_prover") or "none"))}</code></p>
  </div>
  <div class="card">
    <h3>Register Classes &amp; Upstream Spec</h3>
    <p style="margin-bottom:8px">{reg_badges}</p>
    <p><strong>Upstream:</strong> <a href="{escape(spec_src.get("upstream", "#"))}" target="_blank" rel="noopener">{escape(spec_src.get("upstream", "-"))}</a></p>
    <p><strong>Extractor:</strong> <code>{escape(spec_src.get("extractor", "-"))}</code></p>
  </div>
  <div class="card">
    <h3>Official Manuals</h3>
    <ul style="margin:0;padding-left:18px;font-size:13px">{manual_links}</ul>
  </div>
</div>

</details>
<h2>Instruction families</h2>
<p class="lead" style="margin-bottom:12px">Select a green tile to open its rule. Select a dim tile to copy the coverage command for that missing mnemonic.</p>

<div class="isa-filter-bar">
  <input id="isa-search" type="search" placeholder="Find a family or mnemonic…" aria-label="Filter mnemonics">
  <button type="button" class="chip is-on" data-isa-filter="all">All</button>
  <button type="button" class="chip" data-isa-filter="ok">Covered ({r["implemented_spec"]})</button>
  <button type="button" class="chip" data-isa-filter="miss">Missing ({r["total_spec"] - r["implemented_spec"]})</button>
  <button type="button" id="fold-all" class="chip">Collapse all</button><span class="rules-status" id="isa-filter-status" aria-live="polite"></span>
</div>

{"".join(fam_cards)}
'''

        detail_md = '\n'.join([
            f'# {r["name"]} (`{isa_id}`)',
            '',
            f'- Status: **{r["status"]}** ({r["kind"]})',
            f'- Library: `{r["library"] or "planned"}`',
            f'- Spec coverage: **{r["implemented_spec"]} / {r["total_spec"]} ({r["pct"]:.1f}%)**',
            f'- Public rules / operand forms: **{r["public_rules"]} / {r["operand_forms"]}**',
            '',
            '## Instruction Families',
            '',
            *md_fams,
        ])

        pages.append(Page(
            path=f'isa/{isa_id}/',
            title=f'{isa_id} – {r["name"]}',
            description=f'Schema v2 coverage for {r["name"]}: {r["implemented_spec"]}/{r["total_spec"]} ({r["pct"]:.1f}%) spec mnemonics.',
            nav='isa',
            body=detail_body,
            markdown=detail_md,
            css=['isa.css'],
            js=['isa.js'],
            wide=True,
            llms_section='ISAs',
        ))

    return pages
