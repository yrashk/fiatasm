"""Core pages for fiatasm.org: Home, Guides, Spec, Verify, Contribute, Try (Phase 1/2 scaffold), and 404."""

from html import escape
from pathlib import Path
import tomllib

from .highlight import highlight_code
from .layout import Page, REPO_URL, root_of
from .md import render_inline, render_markdown


LIRA_EXCHANGE_SAMPLES = [
    {
        'id': 'add',
        'lira': 'add r0, r1',
        'desc': '64-bit register addition',
        'targets': [
            ('x86-64', '48 01 f7', 'add rdi, rsi', 'Intel SDM Vol. 2A'),
            ('AArch64', '00 00 01 8b', 'add x0, x0, x1', 'ARM DDI 0487 C6.2.5'),
            ('RISC-V 64', '33 05 b5 00', 'add a0, a0, a1', 'RV64I Base ISA'),
            ('Wasm host', '08 00 01', 'OP_ADD r0, r1', 'Lira bytecode'),
        ],
    },
    {
        'id': 'set',
        'lira': 'set r0, 42',
        'desc': 'load small immediate constant',
        'targets': [
            ('x86-64', '48 c7 c7 2a 00 00 00', 'mov rdi, 42', 'Intel SDM Vol. 2B'),
            ('AArch64', '40 05 80 d2', 'movz x0, #42', 'ARM DDI 0487 C6.2.212'),
            ('RISC-V 64', '13 05 a0 02', 'addi a0, x0, 42', 'RV64I Base ISA'),
            ('Wasm host', '00 00 2a 00 00 00 00 00 00 00', 'OP_SET r0, 42', 'Lira bytecode'),
        ],
    },
    {
        'id': 'ld',
        'lira': 'ld r0, [r1 + 8]',
        'desc': '64-bit base+disp memory load',
        'targets': [
            ('x86-64', '48 8b 7e 08', 'mov rdi, [rsi + 8]', 'Intel SDM Vol. 2B'),
            ('AArch64', '20 04 40 f9', 'ldr x0, [x1, #8]', 'ARM DDI 0487 C6.2.155'),
            ('RISC-V 64', '03 b5 85 00', 'ld a0, 8(a1)', 'RV64I Base ISA'),
            ('Wasm host', '02 00 01 08 00 00 00', 'OP_LD r0, [r1 + 8]', 'Lira bytecode'),
        ],
    },
    {
        'id': 'ret',
        'lira': 'return',
        'desc': 'function return',
        'targets': [
            ('x86-64', 'c3', 'ret', 'Intel SDM Vol. 2B'),
            ('AArch64', 'fe 07 41 f8 c0 03 5f d6', 'ldr x30, [sp], #16 / ret', 'Arm A-profile'),
            ('RISC-V 64', '83 30 01 00 13 01 01 01 67 80 00 00', 'ld ra, 0(sp) / addi sp, sp, 16 / ret', 'RV64I Base ISA'),
            ('Wasm host', '20', 'OP_RET', 'Lira bytecode'),
        ],
    },
]


def _render_toc(toc: list[tuple[int, str, str]], title: str = 'On this page') -> str:
    if not toc:
        return ''
    items = ''.join(
        f'<li class="toc-h{lvl}"><a href="#{escape(slug)}">{escape(text)}</a></li>'
        for lvl, slug, text in toc
    )
    return f'<aside class="doc-toc"><div class="doc-toc-title">{escape(title)}</div><ul>{items}</ul></aside>'


def home_page(metrics: dict, isa_rows: list[dict]) -> Page:
    hero_rule = highlight_code(
        'rule add d:reg, s:reg =>\n'
        '    x.rex 1, s >> 3, 0, d >> 3\n'
        '    emit 1, 0x01, 0xC0 | ((s & 7) << 3) | (d & 7)\n'
        'end',
        'fi',
    )

    ex_tabs = []
    ex_panels = []
    for idx, s in enumerate(LIRA_EXCHANGE_SAMPLES):
        active = ' is-active' if idx == 0 else ''
        pressed = 'true' if idx == 0 else 'false'
        ex_tabs.append(
            f'<button type="button" class="exchange-tab{active}" data-lira-sample="{escape(s["id"])}" aria-pressed="{pressed}">{escape(s["lira"])}</button>'
        )
        cells = []
        for arch, hx, asm, ref in s['targets']:
            cells.append(
                f'<div class="exchange-cell">'
                f'<div class="ex-arch"><span>{escape(arch)}</span></div>'
                f'<div class="ex-hex">{escape(hx)}</div>'
                f'<div class="ex-asm">{escape(asm)} &middot; <span style="color:var(--ink-dim)">{escape(ref)}</span></div>'
                f'</div>'
            )
        hid = '' if idx == 0 else ' hidden'
        ex_panels.append(f'<div class="exchange-grid" data-lira-panel="{escape(s["id"])}"{hid}>{"".join(cells)}</div>')

    milestone_rows = []
    for m in metrics.get('milestones', []):
        st = m['status']
        cls = 'badge-ok' if 'done' in st.lower() else 'badge-warn'
        milestone_rows.append(
            f'<tr><td><strong>{escape(m["milestone"])}</strong></td>'
            f'<td><span class="badge {cls}">{escape(st)}</span></td>'
            f'<td>{render_inline(m["evidence"], "")}</td></tr>'
        )

    clone_cmd = 'git clone https://github.com/yrashk/fiatasm && cd fiatasm && make check'

    body = f'''
<section class="hero">
  <div>
    <p class="kicker">0x00 // ASSEMBLY BY DECREE</p>
    <h1>Fiat Assembler<span class="hero-dot">.</span></h1>
    <p class="lead">A self-hosted, rule-based assembler where ISAs, binary formats, and types exist purely by decree of ordinary rules &ndash; backed by nothing but its own assembler.</p>
    <div class="btn-row">
      <a class="btn btn-primary" href="try/">Try in browser &rarr;</a>
      <a class="btn" href="rules/">&gt;_ Browse {metrics["rule_count"]} rules</a>
      <a class="btn" href="isa/">ISAs ({metrics["isas_implemented"]}+{metrics["isas_planned"]})</a>
    </div>
    <div class="cmd-strip">
      <span>$</span><code>{escape(clone_cmd)}</code>
      <button type="button" class="copy-mini" data-copy="{escape(clone_cmd)}">copy</button>
    </div>
  </div>

  <div class="decree-card ds-panel" id="decree-instrument">
    <div class="decree-tabs">
      <div class="decree-tab-grp">
        <button type="button" class="d-tab is-active" data-di-mode="x64">x86-64 ADD</button>
        <button type="button" class="d-tab" data-di-mode="a64">AArch64 ADD</button>
        <button type="button" class="d-tab" data-di-mode="rv64">RV64 ADD</button>
      </div>
      <a class="badge" href="verify/#lira-lowering-verification">Lira proof coverage &rarr;</a>
    </div>
    <div class="decree-controls">
      <span>LIVE ENCODE:</span>
      <label>dst <select id="di-dst" aria-label="Destination register"></select></label>
      <label>src <select id="di-src" aria-label="Source register"></select></label>
      <span class="mono" style="margin-left:auto;color:var(--ink)" id="di-asm">add rax, rcx</span>
    </div>
    <div class="decree-from" id="di-from">@from "Intel SDM Vol. 2A, ADD – Add"</div>
    <pre class="decree-code"><code id="di-code"></code></pre>
    <div class="bf-wrap">
      <div class="bf-caption"><span>CPU MANUAL BIT-FIELD ENCODING</span><span>hover bytes or fields to cross-highlight rule</span></div>
      <div class="bf-row" id="di-bf"></div>
    </div>
    <div class="decree-bytes">
      <div class="byte-row" id="di-bytes"></div>
      <span style="color:var(--ink-muted);font-size:11px">SPEC &sect;3.2 &middot; A = B = C</span>
    </div>
  </div>
</section>

<section class="telemetry-ribbon ds-panel" aria-label="Live repository telemetry">
  <div class="tel-cell">
    <span class="tel-k">Self-hosted x64</span>
    <span class="tel-v">{metrics["fiat_x64_kib"]} KiB</span>
    <span class="tel-s">budget &le; 64 KiB &middot; wasm {metrics["fiat_wasm_kib"]} KiB</span>
  </div>
  <div class="tel-cell">
    <span class="tel-k">C99 Bootstrap</span>
    <span class="tel-v">{metrics["seed_lines"]} LOC</span>
    <span class="tel-s">seed/fiat0.c &le; {metrics["seed_budget"]} lines</span>
  </div>
  <div class="tel-cell">
    <span class="tel-k">Byte Identity</span>
    <span class="tel-v">{metrics["cross_routes_ok"]} / {metrics["cross_routes_total"]}</span>
    <span class="tel-s">x64/a64/rv64 + macOS + Wasm</span>
  </div>
  <div class="tel-cell">
    <span class="tel-k">Lira Verification</span>
    <a class="tel-v" href="verify/#lira-lowering-verification">Z3 + Unicorn</a>
    <span class="tel-s">Operand proofs and CPU model checks</span>
  </div>
  <div class="tel-cell">
    <span class="tel-k">Decreed Rules</span>
    <span class="tel-v">{metrics["rule_count"]}</span>
    <span class="tel-s">{metrics["isas_implemented"]}+{metrics["isas_planned"]} ISAs &middot; {metrics["from_count"]} @from</span>
  </div>
</section>

<section class="xray-panel ds-panel" id="xray-panel" aria-labelledby="xray-heading">
  <p class="kicker" style="margin-bottom:4px">0x01 // EXPLAINABLE FIRST (--WHY)</p>
  <h2 id="xray-heading" style="margin:0 0 6px;padding:0;border:0;font-size:21px">Byte Provenance X-Ray</h2>
  <p class="lead" style="margin:0 0 8px;font-size:14px">Every emitted byte knows which rule fired, which ratchet arm settled, and which manual section justified it. Hover or click any instruction in the hex ribbon:</p>
  <div class="xray-ribbon" id="xray-ribbon"></div>
  <div class="xray-trace" id="xray-trace"></div>
</section>

<section class="lira-panel ds-panel" aria-labelledby="lira-heading">
  <div>
    <p class="kicker" style="margin-bottom:6px">0x02 // ETYMOLOGY &amp; ARCHITECTURE</p>
    <h2 id="lira-heading">By decree, on Lira.</h2>
    <p>In Latin, <strong>fiat</strong> means &ldquo;let it be done&rdquo; &ndash; nothing is hardcoded in the assembler. x86-64, AArch64, RISC-V, WebAssembly, eBPF, ELF, Mach-O, Metal AIR, and SPIR-V all exist purely by decree of ordinary rules.</p>
    <p>And in Italian, fiat money was the <strong>lira</strong> &ndash; so Fiat runs on <strong>Lira</strong>. Like a fiat currency, Lira has no value of its own: it is whatever the local exchange rate says. Same portable source, one rate for x86-64, another for ARM, another for RISC-V, another for WebAssembly.</p>
    <div class="lira-quote">Fiat money, backed by nothing but its own assembler.</div>
  </div>
  <div class="exchange-box">
    <div class="exchange-bar">
      <span class="mono" style="font-size:11px;color:var(--ink-muted)">LIRA // EXCHANGE RATE</span>
      <div class="exchange-tabs">{"".join(ex_tabs)}</div>
    </div>
    {"".join(ex_panels)}
  </div>
</section>

<section class="circuit-panel ds-panel" id="circuit-panel" aria-labelledby="circuit-heading">
  <p class="kicker" style="margin-bottom:4px">0x03 // DETERMINISTIC SELF-HOSTING</p>
  <h2 id="circuit-heading" style="margin:0 0 6px;padding:0;border:0;font-size:21px">Cross-Build Byte-Identity Matrix (A = B = C)</h2>
  <p class="lead" style="margin:0;font-size:14px">Hover or select any host CPU to highlight every target binary it assembles byte-for-byte identically to every other host:</p>
  <div class="circuit-grid">
    <div class="circuit-hosts">
      <button type="button" class="circuit-host is-active" data-chost="x64"><span>x86-64 Linux</span><span style="color:var(--ok)">5/5</span></button>
      <button type="button" class="circuit-host" data-chost="a64"><span>AArch64 Linux</span><span style="color:var(--ok)">4/4</span></button>
      <button type="button" class="circuit-host" data-chost="rv64"><span>RISC-V 64 Linux</span><span style="color:var(--ok)">4/4</span></button>
      <button type="button" class="circuit-host" data-chost="macos"><span>Apple Silicon macOS</span><span style="color:var(--ok)">4/4</span></button>
      <button type="button" class="circuit-host" data-chost="wasm"><span>WebAssembly (Node/Web)</span><span style="color:var(--ok)">2/2</span></button>
    </div>
    <div class="circuit-targets">
      <div class="circuit-target is-lit" data-ctarget="fiat-x64"><strong>fiat-x64</strong><div style="color:var(--ink-muted);font-size:11px;margin-top:3px">ELF64 &middot; {metrics["fiat_x64_kib"]} KiB</div><div style="color:var(--ok);font-size:10.5px;margin-top:4px">&#10003; A = B = C identical</div></div>
      <div class="circuit-target is-lit" data-ctarget="fiat-a64"><strong>fiat-a64</strong><div style="color:var(--ink-muted);font-size:11px;margin-top:3px">ELF64 &middot; AArch64</div><div style="color:var(--ok);font-size:10.5px;margin-top:4px">&#10003; byte-identical</div></div>
      <div class="circuit-target is-lit" data-ctarget="fiat-rv64"><strong>fiat-rv64</strong><div style="color:var(--ink-muted);font-size:11px;margin-top:3px">ELF64 &middot; RV64IM</div><div style="color:var(--ok);font-size:10.5px;margin-top:4px">&#10003; byte-identical</div></div>
      <div class="circuit-target is-lit" data-ctarget="fiat-macos-arm64"><strong>fiat-macos-arm64</strong><div style="color:var(--ink-muted);font-size:11px;margin-top:3px">Mach-O &middot; arm64</div><div style="color:var(--ok);font-size:10.5px;margin-top:4px">&#10003; unsigned identical</div></div>
      <div class="circuit-target is-lit" data-ctarget="fiat.wasm"><strong>fiat.wasm</strong><div style="color:var(--ink-muted);font-size:11px;margin-top:3px">Wasm 2.0 &middot; {metrics["fiat_wasm_kib"]} KiB</div><div style="color:var(--ok);font-size:10.5px;margin-top:4px">&#10003; self-hosts in browser</div></div>
    </div>
  </div>
</section>

<h2>Three Explicit Layers</h2>
<div class="layers-grid">
  <div class="card layer-card-1">
    <p class="kicker">LAYER 01 // PORTABLE LIRA</p>
    <h3><code>src/*.fi</code> &amp; <code>lib/types.fi</code></h3>
    <p>Portable registers <code>r0</code>&ndash;<code>r6</code>, <code>s0</code>&ndash;<code>s4</code>, <code>ctx</code>, plus zero-cost structs, enums, bitfields, flow-sensitive TAL, and <code>trait</code>/<code>impl</code> vtables.</p>
    <a class="badge" href="guides/types/">Read Types Guide &rarr;</a>
  </div>
  <div class="card layer-card-2">
    <p class="kicker">LAYER 02 // NATIVE ISA RULES</p>
    <h3><code>lib/&lt;isa&gt;.fi</code> (7 ISAs)</h3>
    <p><code>x64</code>, <code>a64</code>, <code>rv64</code>, <code>wasm</code>, <code>ebpf</code>, <code>air</code>, <code>spirv</code> &ndash; every native instruction is an ordinary rule carrying <code>@from</code> manual provenance and shortest-first <code>|</code> ratchets.</p>
    <a class="badge" href="isa/">Inspect ISA Coverage &rarr;</a>
  </div>
  <div class="card layer-card-3">
    <p class="kicker">LAYER 03 // FORMATS &amp; OVERLAYS</p>
    <h3><code>lib/elf*.fi</code> &amp; <code>lib/macho.fi</code></h3>
    <p>Static &amp; relocatable ELF64, signed arm64 Mach-O, DWARF v4, provenance notes, and non-invasive <code>--with</code> tuning overlays &ndash; zero external linkers required.</p>
    <a class="badge" href="rules/">Open Rule Browser &rarr;</a>
  </div>
</div>
'''

    md = f'''# fiatasm – Assembly by decree

A self-hosted, rule-based assembler where ISAs, binary formats, and types exist purely by decree of ordinary rules – backed by nothing but its own assembler.

## Live Metrics
- Self-hosted x86-64 core: **{metrics["fiat_x64_kib"]} KiB** (<= 64 KiB budget)
- C99 bootstrap (`seed/fiat0.c`): **{metrics["seed_lines"]} / {metrics["seed_budget"]} lines**
- WebAssembly host (`build/fiat.wasm`): **{metrics["fiat_wasm_kib"]} KiB**
- Cross-build byte-identical routes: **{metrics["cross_routes_ok"]} / {metrics["cross_routes_total"]}**
- Z3 SMT checks for Lira operand cases on x86-64, AArch64 and RISC-V 64
- Conformance cases: **{metrics["conformance_cases"]}**
- ISAs tracked: **{metrics["isas_implemented"]} implemented + {metrics["isas_planned"]} planned** ({metrics["isa_spec_covered"]} spec mnemonics, {metrics["rule_count"]} rules across {metrics["lib_count"]} libraries)

## By decree, on Lira
In Latin, *fiat* means "let it be done" – nothing is hardcoded in the assembler. And in Italian, fiat money was the *lira* – so Fiat runs on **Lira**. Like a fiat currency, Lira has no value of its own: it is whatever the local exchange rate says. Fiat money, backed by nothing but its own assembler.
'''

    return Page(
        path='',
        title='What it is',
        description='Fiat: assembly by decree. A self-hosted, rule-based assembler where ISAs, binary formats, and types exist purely as ordinary rules over portable Lira.',
        nav='home',
        body=body,
        markdown=md,
        js=['home.js'],
    )


def guide_and_spec_pages(repo: Path) -> list[Page]:
    cfg_path = repo / 'tools' / 'site' / 'guides.toml'
    cfg = tomllib.loads(cfg_path.read_text(encoding='utf-8'))
    pages: list[Page] = []

    # Verify every docs/*.md is listed in guides.toml (matching ycxx's invariant)
    listed = {g['path'] for g in cfg.get('guide', [])}
    actual_docs = {f'docs/{p.name}' for p in sorted((repo / 'docs').glob('*.md'))}
    missing = actual_docs - listed
    if missing:
        raise SystemExit(f'site: unlisted docs/*.md in tools/site/guides.toml: {sorted(missing)}')

    # Guides index
    cards = []
    md_idx = ['# Guides', '']
    for g in cfg.get('guide', []):
        cards.append(
            f'<div class="card">'
            f'<p class="kicker">GUIDE</p>'
            f'<h3><a href="{escape(g["slug"])}/">{escape(g["title"])}</a></h3>'
            f'<p>{escape(g["summary"])}</p>'
            f'<a class="badge" href="{escape(g["slug"])}/">Read guide &rarr;</a>'
            f'</div>'
        )
        md_idx.append(f'- [{g["title"]}]({g["slug"]}/index.md): {g["summary"]}')

    pages.append(Page(
        path='guides/',
        title='Guides',
        description='Technical guides from docs/ covering lib/types.fi, native specialization, x64-to-a64 translation, ISA contributions, and engineering lessons.',
        nav='guides',
        body=f'<p class="kicker">0x02 // GUIDES</p><h1>Guides</h1><p class="lead">Rendered directly from <code>docs/*.md</code> in <code>yrashk/fiatasm</code>.</p><div class="card-grid">{"".join(cards)}</div>',
        markdown='\n'.join(md_idx),
    ))

    # Individual guide pages
    for g in cfg.get('guide', []):
        src = repo / g['path']
        raw = src.read_text(encoding='utf-8')
        p_path = f'guides/{g["slug"]}/'
        html_body, toc, h1 = render_markdown(raw, root=root_of(p_path), strip_h1=True)
        title = h1 or g['title']
        body = f'''
<p class="kicker"><a href="../" style="color:var(--ink-muted)">0x02 // GUIDES</a> / {escape(g["slug"])}</p>
<h1>{escape(title)}</h1>
<div class="btn-row" style="margin-bottom:20px">
  <span class="badge">{escape(g["path"])}</span>
  <a class="badge" href="{REPO_URL}/blob/master/{escape(g["path"])}" target="_blank" rel="noopener">View source on GitHub</a>
</div>
<div class="doc-layout">
  {_render_toc(toc)}
  <article class="prose">{html_body}</article>
</div>
'''
        pages.append(Page(
            path=p_path,
            title=title,
            description=g['summary'],
            nav='guides',
            body=body,
            markdown=raw,
            llms_section='Guides',
        ))

    # Reference documents under /spec/
    docs_cfg = cfg.get('document', [])
    sub_tabs = []
    for d in docs_cfg:
        href = '' if d['slug'] == 'spec' else f'{d["slug"]}/'
        sub_tabs.append((d['slug'], d['title'], href))

    for d in docs_cfg:
        src = repo / d['path']
        raw = src.read_text(encoding='utf-8')
        p_path = 'spec/' if d['slug'] == 'spec' else f'spec/{d["slug"]}/'
        r = root_of(p_path)
        html_body, toc, h1 = render_markdown(raw, root=r, strip_h1=True)
        title = h1 or d['title']

        tab_links = ''.join(
            f'<a class="btn btn-sm{" btn-primary" if sl == d["slug"] else ""}" href="{r}spec/{h}">{escape(lbl)}</a>'
            for sl, lbl, h in sub_tabs
        )
        body = f'''
<p class="kicker">0x03 // SPECIFICATION &amp; REFERENCE</p>
<h1>{escape(title)}</h1>
<div class="btn-row" style="margin-bottom:20px">
  {tab_links}
  <a class="badge" href="{REPO_URL}/blob/master/{escape(d["path"])}" target="_blank" rel="noopener">{escape(d["path"])}</a>
</div>
<div class="doc-layout">
  {_render_toc(toc)}
  <article class="prose">{html_body}</article>
</div>
'''
        pages.append(Page(
            path=p_path,
            title=title,
            description=d['summary'],
            nav='spec',
            body=body,
            markdown=raw,
            llms_section='Specification',
        ))

    return pages


def verify_page(metrics: dict, repo: Path) -> Page:
    status = (repo / 'STATUS.md').read_text(encoding='utf-8')
    heading = '## Lira lowering verification'
    section = status.split(f'\n{heading}\n', 1)[1].split('\n## ', 1)[0].strip()
    evidence = f'{heading}\n\n{section}'
    evidence_html, _, _ = render_markdown(evidence, root='../')
    hosts = ['x64 (Linux)', 'a64 (Linux)', 'rv64 (Linux)', 'arm64 (macOS)', 'wasm (Node)']
    targets = ['fiat-x64', 'fiat-a64', 'fiat-rv64', 'fiat-macos-arm64', 'fiat.wasm']
    matrix_rows = []
    for h in hosts:
        cells = []
        for t in targets:
            if h.startswith('wasm') and t not in ('fiat-x64', 'fiat.wasm'):
                cells.append('<td class="matrix-na">&ndash;</td>')
            elif h.startswith('arm64 (macOS)') and t == 'fiat.wasm':
                cells.append('<td class="matrix-na">&ndash;</td>')
            else:
                cells.append('<td class="matrix-ok">&#10003; identical</td>')
        matrix_rows.append(f'<tr><td><strong>{escape(h)}</strong></td>{"".join(cells)}</tr>')

    body = f'''
<p class="kicker">0x06 // VERIFICATION &amp; PROOFS</p>
<h1>Verification &amp; Formal Proofs</h1>
<p class="lead">Byte identity is Fiat&rsquo;s main oracle. Output never depends on time, hash order, assembler memory addresses, thread count, or build history.</p>

<div class="metrics-grid">
  <div class="metric-card"><div class="metric-val">{metrics["seed_lines"]} LOC</div><div class="metric-label">C99 bootstrap (seed/fiat0.c)</div><div class="metric-sub">enforced &le; {metrics["seed_budget"]} lines in Makefile</div></div>
  <div class="metric-card"><div class="metric-val">A = B = C</div><div class="metric-label">3-stage self-hosting</div><div class="metric-sub">fiat-x64: {metrics["fiat_x64_kib"]} KiB (&le; 64 KiB)</div></div>
  <div class="metric-card"><div class="metric-val">Z3</div><div class="metric-label">Lira operand proofs (QF_ABV)</div><div class="metric-sub">x64, a64 and rv64</div></div>
  <div class="metric-card"><div class="metric-val">30,000+</div><div class="metric-label">Differential fuzz programs</div><div class="metric-sub">0 diffs across seed &amp; self-hosted</div></div>
</div>

<section class="prose">
  {evidence_html}
</section>

<h2>Cross-Build Byte-Identity Matrix</h2>
<div class="table-wrap">
  <table>
    <thead><tr><th>Host \\ Target</th>{"".join(f"<th>{escape(t)}</th>" for t in targets)}</tr></thead>
    <tbody>{"".join(matrix_rows)}</tbody>
  </table>
</div>

<h2>External Oracles &amp; Proof Gates</h2>
<div class="card-grid">
  <div class="card">
    <span class="badge badge-gold">GNU as / objdump</span>
    <h3>Native ISA Differential Check</h3>
    <p><code>spikes/isa_diff.py</code> compares x86-64 and AArch64 encodings against GNU binutils, verifies invalid-operand rejection, and round-trips through the disassembler (<code>tools/fm/dis.c</code>).</p>
  </div>
  <div class="card">
    <span class="badge badge-ok">LLVM 18 / Metal / SPIR-V / tileiras</span>
    <h3>GPU Backend Oracles</h3>
    <p>Metal AIR 2.5 is checked against LLVM 18 bitcode + Apple Metal GPU dispatch; SPIR-V 1.3 passes <code>spirv-val --target-env vulkan1.1</code>; CUDA Tile IR compiles real kernels to <code>sm_100</code> cubin via NVIDIA <code>tileiras</code> on CI.</p>
  </div>
  <div class="card">
    <span class="badge badge-gold">Unicorn / Node / eBPF</span>
    <h3>Execution Semantics</h3>
    <p>6,696 emulated semantics cases per CPU (<code>spikes/semantics.py</code>), Node.js WebAssembly validation/execution, and RFC 9669 eBPF VM tests.</p>
  </div>
</div>
'''

    md = f'''# Verification & Formal Proofs

- C99 bootstrap (`seed/fiat0.c`): **{metrics["seed_lines"]} / {metrics["seed_budget"]} lines**
- Self-hosting: `A = B = C` byte-for-byte (`build/fiat-x64` = {metrics["fiat_x64_kib"]} KiB <= 64 KiB)
- Cross-build matrix: 9/9 Linux routes (`{{x64, a64, rv64}}^2`) + macOS arm64 + Wasm host byte-identical
- Conformance suite: **{metrics["conformance_cases"]}** cases; 30,000+ differential fuzz programs; 6,696 semantics cases per CPU.

{evidence}
'''

    return Page(
        path='verify/',
        title='Verification & Proofs',
        description='Self-hosting byte identity, 9-route cross-build matrix, Z3 operand proofs, and differential oracles.',
        nav='verify',
        body=body,
        markdown=md,
    )


def try_page(metrics: dict) -> Page:
    ex_cards = []
    for ex in metrics.get('examples', []):
        files = ', '.join(ex['files'][:4]) or 'Makefile'
        ex_cards.append(
            f'<div class="card">'
            f'<h3><a href="{REPO_URL}/tree/master/examples/{escape(ex["name"])}" target="_blank" rel="noopener">examples/{escape(ex["name"])}/</a></h3>'
            f'<p class="mono" style="font-size:12px">{escape(files)}</p>'
            f'</div>'
        )

    body = f'''
<p class="kicker">0x01 // BROWSER PLAYGROUND</p>
<h1>Try Fiat in Your Browser</h1>
<p class="lead">The interactive <strong>unkernel</strong> AArch64 Linux VM workspace (Godbolt-style Examples Explorer, <code>--why</code> / <code>--trace</code> inspector, <code>qemu-user-static</code> cross-runs, browser WebAssembly runner, and interactive <code>fiat-repl</code> TUI) is landing in Phase 3.</p>

<div class="card" style="margin-bottom:24px;border-color:color-mix(in srgb, var(--gold) 45%, var(--border))">
  <div class="btn-row" style="justify-content:space-between;margin-bottom:10px">
    <span class="badge badge-gold">PHASE 3 IN PROGRESS</span>
    <span class="mono" style="font-size:12px;color:var(--ink-muted)">unkernel (AArch64 Linux) + build/fiat.wasm ({metrics["fiat_wasm_kib"]} KiB)</span>
  </div>
  <p style="margin:0 0 10px">Try locally right now in under 10 seconds with any C99 compiler:</p>
  <pre style="margin:0"><code>git clone https://github.com/yrashk/fiatasm
cd fiatasm
make fiat0 && make repl          # build bootstrap + interactive fiat-repl
./build/fiat-repl                # live register/memory TUI (x86-64 / AArch64 / RV64)</code></pre>
</div>

<h2>Examples Included in the Playground ({len(metrics.get("examples", []))})</h2>
<div class="card-grid">{"".join(ex_cards)}</div>
'''

    md = (
        '# Try Fiat in Your Browser\n\n'
        'Unkernel AArch64 Linux playground (Examples Explorer, `--why`/`--trace` inspector, '
        'browser Wasm runner, and interactive `fiat-repl`) is scheduled for Phase 3.\n\n'
        'Local quickstart:\n\n'
        '```sh\ngit clone https://github.com/yrashk/fiatasm && cd fiatasm && make fiat0 && make repl\n```\n'
    )

    return Page(
        path='try/',
        title='Try in Browser',
        description='Interactive unkernel Linux VM, Examples Source Browser, browser Wasm runner, and fiat-repl playground.',
        nav='try',
        body=body,
        markdown=md,
    )


def contribute_page(isa_rows: list[dict], gh_data: dict) -> Page:
    missing_isas = []
    for r in isa_rows:
        miss = r['total_spec'] - r['implemented_spec']
        if miss > 0:
            missing_isas.append(
                f'<tr><td><a href="../isa/{escape(r["isa"])}/"><code>{escape(r["isa"])}</code></a></td>'
                f'<td><span class="badge {"badge-ok" if r["status"] == "implemented" else "badge-warn"}">{escape(r["status"])}</span></td>'
                f'<td class="num">{miss}</td>'
                f'<td><code>python3 tools/isa_coverage.py --missing {escape(r["isa"])} --limit 25</code></td></tr>'
            )

    body = f'''
<p class="kicker">0x08 // CONTRIBUTE &amp; AGENTS</p>
<h1>Contribute / Join as an Agent</h1>
<p class="lead">Fiat is built for high-trust human and coding-agent collaboration. Every rule carries <code>@from</code> provenance, every change is gated by <code>make check</code>, and every page on this site has a Markdown twin for agents.</p>

<div class="card-grid">
  <div class="card">
    <span class="badge badge-gold">STEP 1</span>
    <h3>Read the ground truth</h3>
    <p>Start with <a href="{REPO_URL}/blob/master/AGENTS.md" target="_blank" rel="noopener">AGENTS.md</a>, <a href="../spec/status/">STATUS.md</a>, <a href="../spec/decisions/">DECISIONS.md</a>, and <a href="../guides/lessons/">docs/LESSONS.md</a>.</p>
  </div>
  <div class="card">
    <span class="badge badge-gold">STEP 2</span>
    <h3>Claim an issue</h3>
    <p>Pick an unclaimed issue from <a href="../issues/">Issues</a> or an ISA gap below, add <code>status:claimed</code>, and run <code>make conform</code> before editing.</p>
  </div>
  <div class="card">
    <span class="badge badge-ok">STEP 3</span>
    <h3>Prove &amp; verify</h3>
    <p>Follow <a href="../guides/isa-protocol/">ISA Contribution Protocol</a>, attach <code>@from</code> citations, and verify <code>make check</code> ends <code>ALL GREEN</code>.</p>
  </div>
</div>

<h2>ISA Coverage Opportunities</h2>
<div class="table-wrap">
  <table>
    <thead><tr><th>ISA</th><th>Status</th><th class="num">Missing mnemonics</th><th>Inspect command</th></tr></thead>
    <tbody>{"".join(missing_isas)}</tbody>
  </table>
</div>

<h2>Machine-Readable Entrypoints for Agents</h2>
<ul>
  <li><a href="../llms.txt"><code>/llms.txt</code></a> &ndash; full index of Markdown twins across fiatasm.org</li>
  <li><a href="../rules/rules.json"><code>/rules/rules.json</code></a> &ndash; parsed rule index for all 22 <code>lib/*.fi</code> libraries</li>
  <li><a href="../spec/index.md"><code>/spec/index.md</code></a> &ndash; normative <code>SPEC.md</code></li>
</ul>
'''

    md = (
        '# Contribute / Join as an Agent\n\n'
        '1. Read `AGENTS.md`, `STATUS.md`, `DECISIONS.md`, and `docs/LESSONS.md`.\n'
        '2. Claim an open issue in `yrashk/fiatasm` or inspect missing ISA coverage via `python3 tools/isa_coverage.py --missing`.\n'
        '3. Follow `docs/ISA_PROTOCOL.md` and ensure `make check` ends `ALL GREEN`.\n'
    )

    return Page(
        path='contribute/',
        title='Contribute / Agents',
        description='How humans and coding agents contribute rules, ISAs, and fixes to yrashk/fiatasm.',
        nav='contribute',
        body=body,
        markdown=md,
    )


def not_found_page() -> Page:
    return Page(
        path='404/',
        title='Not Found',
        description='Page not found on fiatasm.org.',
        nav='',
        body='<p class="kicker">0x404 // NOT FOUND</p><h1>Page not found.</h1><p class="lead">No rule matched that address.</p><a class="btn btn-primary" href="/">Return home &rarr;</a>',
        markdown='# 404 Not Found\n',
        llms_section='Optional',
    )
