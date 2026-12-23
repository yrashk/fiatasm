"""Core pages for fiatasm.org: Home, Guides, Spec, Verification, Contribute, Try (Phase 1/2 scaffold), and 404."""

from html import escape
from pathlib import Path
import tomllib

from .layout import ASSETS, Page, REPO_URL, root_of
from .plates import plate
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
    return f'<aside class="doc-toc"><details open><summary class="doc-toc-title">{escape(title)}</summary><ul>{items}</ul></details></aside>'


def home_page(metrics: dict, isa_rows: list[dict]) -> Page:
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

    intro = ('Fiat assembles its own source, written in Lira, a portable assembly language. '
             'Rules define Lira, instruction sets, binary formats and types.')
    clone_cmd = 'git clone https://github.com/yrashk/fiatasm && cd fiatasm && make'

    body = f'''
<section class="hero">
  <div>
    <p class="kicker">Self-hosting macro assembler</p>
    <h1>Fiat Assembler<span class="hero-dot">.</span></h1>
    <p class="lead">{intro}</p>
    <div class="btn-row">
      <a class="btn btn-primary" href="try/">Try in browser <span aria-hidden="true">→</span></a>
      <a class="btn" href="guides/"><svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M10 5Q6 2 1 4V16Q6 14 10 17Q14 14 19 16V4Q14 2 10 5V17"/></svg>Read the guides</a>
    </div>
  </div>
  <figure class="processor">
    {(ASSETS / "processor.svg").read_text()}
    <figcaption aria-hidden="true">
      <span>Lira<code>{LIRA_EXCHANGE_SAMPLES[0]["lira"]}</code></span>
      <span>x86-64<code>{LIRA_EXCHANGE_SAMPLES[0]["targets"][0][2]}</code></span>
      <span>Bytes<code>{LIRA_EXCHANGE_SAMPLES[0]["targets"][0][1]}</code></span>
    </figcaption>
  </figure>
  <section class="build">
    <h2>Build from source</h2>
    <div class="cmd-strip">
      <span>$</span><code>{escape(clone_cmd)}</code>
      <button type="button" class="copy-mini" data-copy="{escape(clone_cmd)}">Copy</button>
    </div>
  </section>
</section>

<section class="telemetry-ribbon ds-panel" aria-label="Fiat in numbers">
  <a class="tel-cell" href="rules/">
    <span class="tel-k">Rules</span>
    <span class="tel-v">{metrics["rule_count"]:,}</span>
    <span class="tel-s">{metrics["lib_count"]} libraries · {metrics["from_count"]:,} citations</span>
  </a>
  <a class="tel-cell" href="isa/">
    <span class="tel-k">Implemented ISAs</span>
    <span class="tel-v">{metrics["isas_implemented"]}</span>
    <span class="tel-s">{escape(", ".join(r["isa"] for r in isa_rows if r["status"] == "implemented"))}</span>
  </a>
  <a class="tel-cell" href="isa/#coverage">
    <span class="tel-k">Covered mnemonics</span>
    <span class="tel-v">{metrics["isa_spec_covered"]:,}</span>
    <span class="tel-s">of {metrics["isa_spec_total"]:,} in the ISA catalogs</span>
  </a>
  <a class="tel-cell" href="rules/?layer=optimize">
    <span class="tel-k">Optimization</span>
    <span class="tel-v">{metrics["optimization_count"]:,}</span>
    <span class="tel-s">{metrics["optimization_count"] - metrics["optimization_shapes"]:,} rules · {metrics["optimization_shapes"]:,} shapes</span>
  </a>
  <a class="tel-cell" href="guides/ports/">
    <span class="tel-k">Language ports</span>
    <span class="tel-v">{len(metrics["ports"])}</span>
    <span class="tel-s">{escape(", ".join(metrics["ports"]))}</span>
  </a>
  <a class="tel-cell" href="try/">
    <span class="tel-k">Example projects</span>
    <span class="tel-v">{metrics["example_projects"]}</span>
    <span class="tel-s">Open in the playground →</span>
  </a>
</section>

<section class="encoding" id="decree-instrument">
  <div>
    <p class="kicker">01 / Encoding</p>
    <h2>From rule to bytes</h2>
    <p>Choose a target and two registers. Fiat’s <code>add</code> rule shows how each register fits into the instruction.</p>
    <div class="decree-tabs">
      <button type="button" class="d-tab" aria-pressed="true" data-di-mode="x64">x86-64</button>
      <button type="button" class="d-tab" aria-pressed="false" data-di-mode="a64">AArch64</button>
      <button type="button" class="d-tab" aria-pressed="false" data-di-mode="rv64">RV64</button>
    </div>
    <div class="decree-controls">
      <label>Destination<select id="di-dst"></select></label>
      <label>Source<select id="di-src"></select></label>
    </div>
    <a href="rules/">Browse {metrics["rule_count"]:,} rules →</a>
  </div>
  <div class="decree-card">
    <div class="asm-line"><code id="di-asm">add rdi, rsi</code><a href="verification/#lira-lowering-verification">Proof coverage →</a></div>
    <div id="di-bytes" aria-live="polite"></div>
    <div class="bf-row" id="di-bf"></div>
    <pre class="decree-code"><code id="di-code"></code></pre>
    <div class="decree-from" id="di-from"></div>
  </div>
</section>

<section class="xray-panel ds-panel" id="xray-panel" aria-labelledby="xray-heading">
  <p class="kicker" style="margin-bottom:4px">02 / --why</p>
  <h2 id="xray-heading">Byte provenance</h2>
  <p class="lead">Select an instruction to trace its bytes to the rule and the CPU manual.</p>
  <div class="listing">
    <div class="xray-ribbon" id="xray-ribbon"></div>
    <div class="xray-trace" id="xray-trace" aria-live="polite"></div>
  </div>
</section>

<section class="lira-panel ds-panel" aria-labelledby="lira-heading">
  <div>
    <p class="kicker">03 / Portable assembly</p>
    <h2 id="lira-heading">Lira across targets</h2>
    <p>Target libraries translate the same Lira instruction into native instructions or, on the Wasm host, Lira bytecode.</p>
    <div class="exchange-tabs">{"".join(ex_tabs)}</div>
    <a href="isa/">Explore instruction sets →</a>
  </div>
  <div class="exchange-box">
    {"".join(ex_panels)}
  </div>
</section>

<section class="circuit-panel ds-panel" id="circuit-panel" aria-labelledby="circuit-heading">
  <p class="kicker" style="margin-bottom:4px">04 / Self-hosting</p>
  <h2 id="circuit-heading">Byte identity across hosts</h2>
  <p class="lead">Select a host to see which target binaries Fiat compares byte for byte across hosts.</p>
  <div class="circuit-grid">
    <div class="circuit-hosts">
      <button type="button" class="circuit-host is-active" data-chost="x64"><span>x86-64 Linux</span><span style="color:var(--ok)">5/5</span></button>
      <button type="button" class="circuit-host" data-chost="a64"><span>AArch64 Linux</span><span style="color:var(--ok)">4/4</span></button>
      <button type="button" class="circuit-host" data-chost="rv64"><span>RISC-V 64 Linux</span><span style="color:var(--ok)">4/4</span></button>
      <button type="button" class="circuit-host" data-chost="macos"><span>Apple Silicon macOS</span><span style="color:var(--ok)">4/4</span></button>
      <button type="button" class="circuit-host" data-chost="wasm"><span>WebAssembly (Node/Web)</span><span style="color:var(--ok)">2/2</span></button>
    </div>
    <svg class="routes" viewBox="0 0 320 300" preserveAspectRatio="none" aria-hidden="true"></svg>
    <div class="circuit-targets">
      <div class="circuit-target is-lit" data-ctarget="fiat-x64"><strong>fiat-x64</strong><div style="color:var(--ink-muted);font-size:11px;margin-top:3px">ELF64 &middot; {metrics["fiat_x64_kib"]} KiB</div><div style="color:var(--ok);font-size:10.5px;margin-top:4px">&#10003; A = B = C identical</div></div>
      <div class="circuit-target is-lit" data-ctarget="fiat-a64"><strong>fiat-a64</strong><div style="color:var(--ink-muted);font-size:11px;margin-top:3px">ELF64 &middot; AArch64</div><div style="color:var(--ok);font-size:10.5px;margin-top:4px">&#10003; byte-identical</div></div>
      <div class="circuit-target is-lit" data-ctarget="fiat-rv64"><strong>fiat-rv64</strong><div style="color:var(--ink-muted);font-size:11px;margin-top:3px">ELF64 &middot; RV64IM</div><div style="color:var(--ok);font-size:10.5px;margin-top:4px">&#10003; byte-identical</div></div>
      <div class="circuit-target is-lit" data-ctarget="fiat-macos-arm64"><strong>fiat-macos-arm64</strong><div style="color:var(--ink-muted);font-size:11px;margin-top:3px">Mach-O &middot; arm64</div><div style="color:var(--ok);font-size:10.5px;margin-top:4px">&#10003; unsigned identical</div></div>
      <div class="circuit-target is-lit" data-ctarget="fiat.wasm"><strong>fiat.wasm</strong><div style="color:var(--ink-muted);font-size:11px;margin-top:3px">Wasm 2.0 &middot; {metrics["fiat_wasm_kib"]} KiB</div><div style="color:var(--ok);font-size:10.5px;margin-top:4px">&#10003; self-hosts in browser</div></div>
    </div>
  </div>
</section>

<h2 class="inside">Inside Fiat</h2>
<div class="layers-grid">
  <div class="card layer-card-1">
    <p class="kicker">LAYER 01 // PORTABLE LIRA</p>
    <h3><code>src/*.fi</code> &amp; <code>lib/types.fi</code></h3>
    <p>Portable registers <code>r0</code>&ndash;<code>r6</code>, <code>s0</code>&ndash;<code>s4</code>, <code>ctx</code>, plus zero-cost structs, enums, bitfields, flow-sensitive TAL, and <code>trait</code>/<code>impl</code> vtables.</p>
    <a class="badge" href="guides/types/">Read Types Guide &rarr;</a>
  </div>
  <div class="card layer-card-2">
    <p class="kicker">LAYER 02 // NATIVE ISA RULES</p>
    <h3><code>lib/&lt;isa&gt;.fi</code></h3>
    <p><code>x64</code>, <code>a64</code>, <code>rv64</code>, <code>wasm</code>, <code>ebpf</code>, <code>air</code>, <code>llvm</code>, <code>spirv</code> and <code>tileir</code>. Native encoding rules cite the manual with <code>@from</code>. Where encodings vary in length, <code>|</code> ratchets let shorter forms try first.</p>
    <a class="badge" href="isa/">Inspect ISA Coverage &rarr;</a>
  </div>
  <div class="card layer-card-3">
    <p class="kicker">LAYER 03 // FORMATS &amp; OVERLAYS</p>
    <h3><code>lib/elf*.fi</code> &amp; <code>lib/macho.fi</code></h3>
    <p>Fiat writes static and relocatable ELF64, arm64 Mach-O, DWARF v4 and provenance notes. The macOS build signs Mach-O executables. Use <code>--with</code> to try tuning rules without editing the input. Static binaries need no external linker.</p>
    <a class="badge" href="rules/">Open Rule Browser &rarr;</a>
  </div>
</div>
'''

    md = f'''# Fiat Assembler

Fiat is a self-hosting macro assembler. {intro}

## Build from source

```sh
{clone_cmd}
```

## Live Metrics
- Optimization: **{metrics["optimization_count"]}** entries including {metrics["optimization_shapes"]} shapes
- Language ports: **{len(metrics["ports"])}** ({", ".join(metrics["ports"])})
- Example projects with Makefiles: **{metrics["example_projects"]}**
- Self-hosted x86-64 core: **{metrics["fiat_x64_kib"]} KiB** (<= 64 KiB budget)
- C99 bootstrap (`seed/fiat0.c`): **{metrics["seed_lines"]} / {metrics["seed_budget"]} lines**
- WebAssembly host (`build/fiat.wasm`): **{metrics["fiat_wasm_kib"]} KiB**
- Cross-build byte-identical routes: **{metrics["cross_routes_ok"]} / {metrics["cross_routes_total"]}**
- Z3 SMT checks for Lira operand cases on x86-64, AArch64 and RISC-V 64
- Conformance cases: **{metrics["conformance_cases"]}**
- ISAs tracked: **{metrics["isas_implemented"]} implemented + {metrics["isas_planned"]} planned** ({metrics["isa_spec_covered"]} spec mnemonics, {metrics["rule_count"]} rules across {metrics["lib_count"]} libraries)

## Lira across targets

Target libraries translate the same Lira instruction into native instructions or, on the Wasm host, Lira bytecode.

In Latin, *fiat* means "let it be done". Lira is named for Italy’s former currency. Together the names are a nod to fiat money.
'''

    return Page(
        path='',
        title='Fiat Assembler',
        description="Fiat is a self-hosting macro assembler. " + intro,
        nav='home',
        body=body,
        markdown=md,
        css=['home.css'],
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

    topics = {
        'Language': {'types', 'flow', 'ssa', 'specialization', 'optimize', 'translate'},
        'Verification': {'meanings', 'simulator', 'simulate', 'encoders'},
        'Engine': {'ports', 'host-api', 'model', 'query', 'codegen', 'ruledb'},
    }
    paths = [
        ('Write portable assembly', 'guides', ['types', 'flow', 'ssa', 'specialization']),
        ('Trace an instruction', 'rules', ['meanings', 'query', 'simulator']),
        ('Build an encoder', 'isa', ['model', 'ruledb', 'encoders', 'host-api']),
    ]
    guides = {g['slug']: g for g in cfg['guide']}
    tracks = []
    for title, art, steps in paths:
        links = ''.join(
            f'<li><a href="{slug}/">{escape(guides[slug]["title"])}</a></li>'
            for slug in steps
        )
        tracks.append(f'<section>{plate(art)}<h2>{title}</h2><ol>{links}</ol></section>')
    filters = ''.join(f'<button type="button" aria-pressed="{str(k == "All").lower()}">{k}</button>'
                      for k in ['All', *topics, 'Project'])
    cards = []
    md_idx = ['# Guides', '']
    for g in cfg.get('guide', []):
        topic = next((k for k, slugs in topics.items() if g["slug"] in slugs), 'Project')
        cards.append(
            f'<a class="guide-row" data-topic="{topic}" href="{escape(g["slug"])}/">'
            f'<code>{escape(g["path"])}</code>'
            f'<div><h2>{escape(g["title"])}</h2><span>{escape(g["summary"])}</span></div>'
            f'<span aria-hidden="true">→</span></a>'
        )
        md_idx.append(f'- [{g["title"]}]({g["slug"]}/index.md): {g["summary"]}')

    pages.append(Page(
        path='guides/',
        title='Guides',
        description='Use types, mix Lira with native assembly, trace optimizations, or add an instruction to Fiat.',
        nav='guides',
        body=f"""
<p class="kicker">Learning paths</p>
<h1>Guides</h1>
<p class="lead">Follow a reading path or <a href="#library">browse all {len(guides)} guides ↓</a></p>
<div class="tracks">{"".join(tracks)}</div>
<h2 id="library">Guide library</h2>
<div class="guide-tools" hidden>
  <input type="search" placeholder="Find a guide or file…" aria-label="Search guides">
  {filters}<output></output>
</div>
<div class="guide-list">{"".join(cards)}</div>""",
        css=['guides.css'],
        markdown='\n'.join(md_idx),
    ))

    # Individual guide pages
    for g in cfg.get('guide', []):
        src = repo / g['path']
        raw = src.read_text(encoding='utf-8')
        p_path = f'guides/{g["slug"]}/'
        html_body, toc, h1 = render_markdown(raw, root=root_of(p_path), strip_h1=True)
        title = h1 or g['title']
        onward = '<a href="../#library">Browse all guides →</a>'
        for path_title, _, steps in paths:
            if g["slug"] in steps[:-1]:
                next_slug = steps[steps.index(g["slug"]) + 1]
                onward = (f'<span>Next in {escape(path_title)}</span>'
                          f'<a href="../{next_slug}/">{escape(guides[next_slug]["title"])} →</a>')
        body = f'''
<p class="kicker"><a href="../" style="color:var(--ink-muted)">0x02 // GUIDES</a> / {escape(g["slug"])}</p>
<h1>{escape(title)}</h1>
<div class="btn-row" style="margin-bottom:20px">
  <span class="badge">{escape(g["path"])}</span>
  <a class="badge" href="{REPO_URL}/blob/master/{escape(g["path"])}" target="_blank" rel="noopener">View source on GitHub</a>
</div>
<div class="doc-layout">
  {_render_toc(toc)}
  <article class="prose">{html_body}<nav class="onward">{onward}</nav></article>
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
    evidence_html, _, _ = render_markdown(section, root='../')
    sample = LIRA_EXCHANGE_SAMPLES[0]
    _, add_bytes, add_native, _ = sample['targets'][0]
    generations = ''.join(
        f'<div class="v-gen"><small>{name}</small><strong>{stage}</strong>'
        f'<span class="v-bars" aria-hidden="true"></span></div>'
        for name, stage in [('Seed build', 'A'), ('A builds', 'B'), ('B builds', 'C')]
    )
    # Source and inventory come from the same checkout as the guide.
    rules = (repo / 'lib/opt-x64.fi').read_text().splitlines()
    start = rules.index('@property quotient')
    contract = rules[start:rules.index('rule div s:reg', start)]
    source = '\n'.join(f'<b>{escape(line.split()[0])}</b> {escape(line.split(" ",1)[1])}' for line in contract)
    guide = (repo / 'docs/PROPERTIES.md').read_text()
    table = guide.split('## Require a property on each encoding',1)[1].split('| --- | ---: | ---: |',1)[1].strip().split('\n\n',1)[0]
    snapshot = guide.split('## Reading the verification totals',1)[1].split('| --- | ---: |',1)[1].strip().split('\n\n',1)[0]
    totals = dict(row.strip('| ').split(' | ') for row in snapshot.splitlines())
    rows = [[cell.strip() for cell in row.strip('|').split('|')] for row in table.splitlines()]
    _, total, executed = rows[-1]
    def number(cell):
        return int(cell.replace(',', ''))
    assert all(sum(number(r[k]) for r in rows[:-1]) == number(rows[-1][k]) for k in (1,2))
    remaining = number(total)-number(executed)
    proofs = number(totals['Z3 checks of rule meanings']) + number(totals['Z3 checks of vector models'])
    coverage = ''.join(
        f'<tr><th scope="row">{escape(name)}</th><td>{count}</td><td>{run}</td>'
        f'<td><meter min="0" max="{number(count)}" value="{number(run)}">{run} / {count}</meter></td></tr>'
        for name,count,run in rows
    )
    body = f'''
<div class="verify">
  <header class="v-intro">
    <div>
      <p class="kicker">Inside the test suite</p>
      <h1>Verification<span aria-hidden="true">.</span></h1>
      <p>Fiat runs the bytes it emits and asks Z3 to find inputs that break the rules. Each catches mistakes the other can miss.</p>
      <p>Try a <a href="{REPO_URL}/issues/185">real optimizer bug</a>. The CPU divided correctly, but the optimizer dropped the copy that returned the answer. Which input hides it?</p>
      <nav aria-label="Verification sections"><a class="btn btn-primary" href="../properties/">Browse properties →</a><a href="#properties">The property ↓</a><a href="#proofs">Z3 proofs ↓</a><a href="#coverage">Coverage ↓</a></nav>
    </div>
    <figure class="v-demo v-quotient" id="optimizer-tests">
      <figcaption>Did the quotient survive? <span>QEMU · recorded runs</span></figcaption>
      <div class="v-switch" role="group" aria-label="Division inputs">
        <button type="button" data-case="example" aria-pressed="true">10 ÷ 3</button>
        <button type="button" data-case="hidden" aria-pressed="false">0 ÷ 1</button>
        <button type="button" data-case="small" aria-pressed="false">1 ÷ 2</button>
        <button type="button" data-case="skip" aria-pressed="false">1 ÷ 0</button>
      </div>
      <div class="v-outcomes" aria-live="polite">
        <div>Plain build <b>3</b></div>
        <div>Original optimizer <b>10</b></div>
        <div>Fixed optimizer <b>3</b></div>
        <div class="v-verdict">The old code leaves the dividend in r0.</div>
      </div>
    </figure>
  </header>
  <dl class="v-totals" aria-label="Linux verification run">
    <div><dt>Public forms across {len(rows)-1} targets</dt><dd>{total}</dd></div>
    <div><dt>Cases run by the property suite</dt><dd>{totals['Generated and fixed cases']}</dd></div>
    <div><dt>Property variants checked by Z3</dt><dd>{proofs:,}</dd></div>
    <div><dt>Lira → machine code proofs</dt><dd>{totals['Lira lowering cases proved']}</dd></div>
  </dl>
  <section class="v-step" id="properties">
    <div>
      <p class="kicker">01 / The property</p>
      <h2>What must always hold?</h2>
      <p>For every nonzero divisor, <code>r0</code> must receive the unsigned quotient and <code>r1</code> must keep its value. Checking both catches code that returns the right answer while destroying an input.</p>
      <p><code>old</code> reads a register before the instruction. <code>@assume</code> limits both the generated inputs and the symbolic proof.</p>
      <a href="{REPO_URL}/blob/master/lib/opt-x64.fi#L{start+1}">Read the rule on GitHub ↗</a>
    </div>
    <figure class="v-demo v-source">
      <figcaption>Inline property <span>lib/opt-x64.fi</span></figcaption>
      <pre><code>{source}</code></pre>
      <div class="v-result">The assembly trace must show that this rule ran.</div>
    </figure>
  </section>
  <section class="v-more" id="checking">
    <p class="kicker">02 / The checks</p>
    <h2>One property, three ways to check it</h2>
    <div class="v-paths">
      <article><code>01 · QEMU</code><h3>Run the bytes</h3><p>The generator mixes edge cases with random bits. QEMU runs plain and optimized code on each valid input. Both must agree and satisfy the property.</p></article>
      <article><code>02 · means</code><h3>Evaluate the source</h3><p>Fiat’s C interpreter reads the instruction’s declared meaning. It computes the result from the same inputs, independently of the emitted bytes.</p></article>
      <article><code>03 · Z3</code><h3>Look for a counterexample</h3><p>Could any two 64-bit inputs with a nonzero divisor violate the assertions? Z3 checks the meaning over that entire domain, including inputs QEMU never tried.</p></article>
    </div>
  </section>
  <section class="v-step" id="proofs">
    <div>
      <p class="kicker">03 / Proof scope</p>
      <h2>How far does a proof reach?</h2>
      <p>A proof can cover every starting value for one register assignment. Change the registers, the instruction or the assumptions and the question changes.</p>
      <p>Fiat checks register overlap, address limits and both paths through a branch. For vectors, it checks which lanes change and which must keep their values.</p>
      <details class="v-expand"><summary>What if Z3 finds a difference?</summary>
        <p>The runner replays the counterexample. A timeout, an unknown answer or assumptions that exclude every input fail the check.</p>
      </details>
    </div>
    <figure class="v-demo v-proofs">
      <figcaption>What Z3 compares <span>Linux suite</span></figcaption>
      <div><b>{totals['Z3 checks of rule meanings']}</b><span>Rule meanings against inline assertions</span></div>
      <div><b>{totals['Z3 checks of vector models']}</b><span>Whole vectors against individual lanes</span></div>
      <div><b>{totals['Lira lowering cases proved']}</b><span>Portable Lira operations against a CPU model of the emitted bytes</span></div>
      <a href="#lira-lowering-verification">Explore the separate Lira proofs ↓</a>
    </figure>
  </section>
  <section class="v-step" id="replay">
    <div>
      <p class="kicker">04 / Shrinking and replay</p>
      <h2>How small can the failure get?</h2>
      <p>The runner shortens the input bitstream and tries smaller values. It keeps only valid inputs that still fail the same checks. With the old bug restored, it found <strong>1 ÷ 2</strong>.</p>
      <p>Replay that pair on the fixed rule and both builds return zero.</p>
      <a href="../guides/properties/">Write and replay a property →</a>
    </div>
    <figure class="v-demo v-source">
      <figcaption>Reduced failure <span>Choice bytes · 05 09</span></figcaption>
      <div class="v-answer"><b>Inputs</b><code>r0 = 1, r1 = 2</code></div>
      <div class="v-answer"><b>Plain</b><code>r0 = 0, r1 = 2</code></div>
      <div class="v-answer v-wrong"><b>Faulty</b><code>r0 = 1, r1 = 2</code></div>
      <code class="v-cmd">python3 tools/property_check.py --property opt-x64.quotient --replay 1,2</code>
    </figure>
  </section>
  <section class="v-step" id="coverage">
    <div>
      <p class="kicker">05 / Coverage</p>
      <h2>What actually runs?</h2>
      <p>Every public encoding form has a property. <strong>{executed}</strong> also have execution checks. The other {remaining:,} have only byte or format checks.</p>
      <p>One form can have several variants, such as a different destination register or vector width. The suite runs <strong>{totals['Property variants']}</strong> variants, including {totals['Optimizer variants']} that compare plain and optimized builds.</p>
      <details class="v-expand"><summary>What do the counts exclude?</summary>
        <p>Internal helpers, listed pseudo-instructions and explicit rejections fall outside the inventory. Separate kernel tests, including AIR execution on the CPU, don’t count as inline properties.</p>
      </details>
    </div>
    <figure class="v-demo v-coverage">
      <figcaption>Public forms <span>Execution coverage</span></figcaption>
      <table><thead><tr><th>Target</th><th>All</th><th>Run</th><th>Share</th></tr></thead><tbody>{coverage}</tbody></table>
    </figure>
  </section>
  <section class="v-step" id="audit">
    <div>
      <p class="kicker">06 / Negative controls</p>
      <h2>Would the test catch a mistake?</h2>
      <p>The audit flips bits, reverses branches and drops expected traps. The assertions caught all <strong>{totals['Detected output mutations']}</strong> output mutations in this run.</p>
      <p>Fiat also plants faults in temporary copies of the rules. The runner must catch each one and replay the failure.</p>
      <details class="v-expand"><summary>How are assumptions tested?</summary><p>The audit tries to break one condition while keeping the others. For division it tries a zero divisor and checks that the input guard rejects it.</p></details>
      <code class="v-cmd">make propertycheck</code>
    </div>
    <figure class="v-demo">
      <figcaption>Planted fault <span>AArch64 · XTN2</span></figcaption>
      <div class="v-halves">
        <small>Op</small><small>Low 64 bits</small><small>High 64 bits</small>
        <b>XTN2</b><span>Keep old bytes</span><span>Write result</span>
        <b>XTN</b><span>Write result</span><span>Clear to zero</span>
      </div>
      <div class="v-result">Replacing XTN2 with XTN changes both halves of the register.</div>
    </figure>
  </section>
  <section class="v-more v-other">
    <p class="kicker">Further checks</p>
    <h2>Beyond the property suite</h2>
  <details class="v-expand" id="rebuild"><summary>Reproducible builds</summary>
  <div class="v-step">
    <div>
      <h2>Can Fiat rebuild itself?</h2>
      <p>A small C program builds the first x86-64 assembler. That assembler builds the next one, which builds a third. A single changed byte fails the check.</p>
      <p>Fiat also builds the same target on different hosts. An AArch64 host and an x86-64 host must produce identical RISC-V binaries.</p>
      <code class="v-cmd">make selfhost cross</code>
    </div>
    <figure class="v-demo">
      <figcaption>Three builds <span>Linux / x86-64</span></figcaption>
      <div class="v-gens">{generations}</div>
      <div class="v-result"><strong>A = B = C</strong> Same bytes at every stage</div>
    </figure>
  </div>
  </details>

  <details class="v-expand" id="encoding"><summary>Instruction encoding</summary>
  <div class="v-step">
    <div>
      <h2>Do the bytes say “add”?</h2>
      <p>In Lira, Fiat’s portable assembly language, <code>{sample['lira']}</code> adds the second register to the first. On x86-64 those registers are <code>rdi</code> and <code>rsi</code>.</p>
      <p>Fiat and GNU as assemble native instructions independently. The test compares what <code>objdump</code> reads back and checks that Fiat rejects invalid operands.</p>
      <code class="v-cmd">make isa</code>
    </div>
    <figure class="v-demo">
      <figcaption>From source to bytes <span>x86-64</span></figcaption>
      <div class="v-trace">
        <div><small>Lira</small><code>{sample['lira']}</code></div>
        <div><small>Native</small><code>{add_native}</code></div>
        <div><small>Bytes</small><code>{''.join(f'<b>{byte}</b>' for byte in add_bytes.split())}</code></div>
      </div>
      <div class="v-result"><strong>↳ objdump</strong><code>{add_native}</code></div>
    </figure>
  </div>
  </details>

  <details class="v-expand" id="execution"><summary>Register execution in Unicorn</summary>
  <div class="v-step">
    <div>
      <h2>Did the right register change?</h2>
      <p>Fiat runs the bytes in Unicorn, a CPU emulator. A separate Python model computes the expected result from the same inputs. The test compares the registers on x86-64, AArch64 and RISC-V.</p>
      <p>Try changing the destination in this example. The sum is still 12, but the program reads the wrong value from <code>rdi</code>.</p>
      <code class="v-cmd">make semantics</code>
    </div>
    <figure class="v-demo">
      <figcaption>Register example <span>7 + 5</span></figcaption>
      <div class="v-switch" role="group" aria-label="Example destination register">
        <button type="button" data-dest="rdi" aria-pressed="true">Write rdi</button>
        <button type="button" data-dest="rsi" aria-pressed="false">Write rsi</button>
      </div>
      <div class="v-regs">
        <small>Register</small><small>Before</small><small>Expected</small><small>After</small>
        <code>rdi</code><span>7</span><span>12</span><b id="v-rdi">12</b>
        <code>rsi</code><span>5</span><span>5</span><b id="v-rsi">5</b>
      </div>
      <div class="v-result" aria-live="polite"><code id="v-insn">{add_native}</code><strong id="v-match">Both match</strong></div>
    </figure>
  </div>
  </details>

  <details class="v-expand" id="lira-lowering-verification"><summary>Lira lowering proofs</summary>
  <div class="v-step">
    <div>
      <h2>What if the test missed an input?</h2>
      <p>Lira is Fiat’s portable assembly language. Z3 looks for any starting register or memory values that make the emitted machine code disagree with Lira in a CPU model.</p>
      <p>Separate proofs cover every 64-bit constant for <code>set</code>, <code>add</code>, <code>sub</code>, <code>and</code>, <code>or</code>, <code>xor</code> and <code>mul</code> on x86-64, AArch64 and RISC-V 64.</p>
      <p>A proof covers the modeled behavior of that case. Fiat separately checks which rule branches were exercised and tests the CPU model against Unicorn.</p>
      <code class="v-cmd">make check-proof ARCH=x64 RULE=add</code>
    </div>
    <figure class="v-demo">
      <figcaption>Question for Z3 <span>64-bit addition</span></figcaption>
      <div class="v-formula"><small>Can these results differ?</small>
        <div><span>Lira</span><b>≠</b><span>CPU model</span></div>
      </div>
      <div class="v-answer"><b>sat</b> Yes. Z3 gives a counterexample.</div>
      <div class="v-answer"><b>unsat</b> No difference for this case in the model.</div>
    </figure>
  </div>
  </details>

  <details class="v-expand" id="targets"><summary>Wasm, eBPF and GPU tools</summary>
  <div class="v-more">
    <h2>Other targets have their own checks</h2>
    <dl>
      <div><dt>WebAssembly</dt><dd>Node.js loads and runs the generated modules. The tests compare program output with expected results.</dd><dd><code>make wasm</code></dd></div>
      <div><dt>eBPF</dt><dd>A virtual machine runs the instructions from Fiat’s ELF object and checks the result.</dd><dd><code>make wave3</code></dd></div>
      <div><dt>LLVM bitcode</dt><dd>LLVM checks the typed modules. Fiat compares their meanings with compiled functions and round-trips Clang bitcode.</dd><dd><code>make llvmcheck</code></dd></div>
      <div><dt>Metal AIR</dt><dd>LLVM 18 runs integer kernel operations on the host CPU. On a Mac with Metal, <code>make air-gpu</code> also runs kernels on the GPU.</dd><dd><code>make aircheck</code></dd></div>
      <div><dt>SPIR-V</dt><dd><code>spirv-val</code> validates the module. A Vulkan CPU driver then runs the shader and returns the result for comparison.</dd><dd><code>make propertycheck</code></dd></div>
      <div><dt>Tile IR</dt><dd>NVIDIA’s <code>tileiras</code> compiles the generated kernels into GPU binaries in CI.</dd><dd><code>make tileircheck</code></dd></div>
    </dl>
  </div>
  </details>

  </section>
  <section class="v-more">
    <p class="kicker">Technical reference</p>
    <h2>Reproduce the checks</h2>
    <p>Run <code>make check</code> on Linux for the full suite. The final line should read <code>ALL GREEN</code>.</p>
    <nav aria-label="Verification resources"><a href="../guides/optimizer-tests/">Optimizer tests →</a><a href="../guides/properties/">Property guide →</a><a href="{REPO_URL}/blob/master/Makefile">Build requirements ↗</a>
    <a href="{REPO_URL}/actions/workflows/ci.yml">CI runs ↗</a><a href="index.md">Agent reference (.md) ↗</a></nav>
    <details class="v-details"><summary>Proof coverage, assumptions and test cases</summary>
      <div class="prose">{evidence_html}</div>
    </details>
  </section>
</div>
'''

    md = f'''# Verification & Formal Proofs

Fiat compares builds byte for byte. Time, hash order, assembler memory addresses, thread count and build history must have no effect on the output.

- C99 bootstrap (`seed/fiat0.c`): **{metrics["seed_lines"]} / {metrics["seed_budget"]} lines**
- Self-hosting: `A = B = C` byte-for-byte (`build/fiat-x64` = {metrics["fiat_x64_kib"]} KiB <= 64 KiB)
- Cross-build matrix: 9/9 Linux routes (`{{x64, a64, rv64}}^2`) + macOS arm64 + Wasm host byte-identical
- Conformance suite: **{metrics["conformance_cases"]}** cases.

## Rule properties

A Linux run checked {totals['Generated and fixed cases']} cases across {totals['Property variants']} variants. Z3 checked {totals['Z3 checks of rule meanings']} rule meanings and {totals['Z3 checks of vector models']} vector models against their properties. Lira lowering has a separate proof suite.

{total} public forms have properties. {executed} have execution checks. The rest have encoding checks only.

```fi
{chr(10).join(contract)}
```

The runner checks the trace, both QEMU builds and the interpreted meaning. Z3 searches the meaning under the same assumptions. Restore the old optimizer fault and the reduced input 1,2 returns 1 instead of 0. Replay the fixed rule with `python3 tools/property_check.py --property opt-x64.quotient --replay 1,2`. See the [property guide](../guides/properties/) for assumptions, shrinking and mutation checks.

## Reproduce on Linux

- `make selfhost cross` compares successive builds and host/target routes.
- `make isa` compares native encodings using GNU binutils.
- `make semantics` compares Unicorn execution with the Python model.
- `make check-proof ARCH=x64 RULE=add` checks the addition example with Z3.
- `make prove-models` compares the proof models with Unicorn.
- `make propertycheck` checks [rule properties](../guides/properties/) against generated inputs and symbolic meanings.
- `make optcheck` runs [inline examples](../guides/optimizer-tests/) and proofs before and after optimization.
- `make check` runs the full gate. See the [Makefile]({REPO_URL}/blob/master/Makefile) for dependencies.

{evidence}
'''

    return Page(
        path='verification/',
        title='Verification',
        description='Follow an optimizer bug through generated inputs, QEMU, Z3 and a replay. See execution coverage by target.',
        nav='verify',
        css=['verify.css'],
        js=['verify.js'],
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
<p class="lead">Claim an issue so other contributors can see who is working on it. For new encodings, cite the source manual with <code>@from</code>.</p>

<div class="card-grid contribution-steps">
  <div class="card">
    <span class="badge badge-gold">STEP 1</span>
    <h3>Read the project rules</h3>
    <p>Start with <a href="{REPO_URL}/blob/master/AGENTS.md" target="_blank" rel="noopener">AGENTS.md</a>, <a href="../spec/status/">STATUS.md</a>, <a href="../spec/decisions/">DECISIONS.md</a>, and <a href="../guides/lessons/">docs/LESSONS.md</a>.</p>
  </div>
  <div class="card">
    <span class="badge badge-gold">STEP 2</span>
    <h3>Claim an issue</h3>
    <p><a href="../guides/bug-priorities/">Check bug priorities</a> before choosing work. Pick an unclaimed issue from <a href="../issues/">Issues</a> or an ISA gap below, add <code>status:claimed</code>, and run <code>make conform</code> before editing.</p>
  </div>
  <div class="card">
    <span class="badge badge-ok">STEP 3</span>
    <h3>Check your change</h3>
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
  <li><a href="../rules/rules.json"><code>/rules/rules.json</code></a> &ndash; parsed rule index for the <code>lib/*.fi</code> libraries</li>
  <li><a href="../spec/index.md"><code>/spec/index.md</code></a> &ndash; normative <code>SPEC.md</code></li>
</ul>
'''

    md = (
        '# Contribute / Join as an Agent\n\n'
        '1. Read `AGENTS.md`, `STATUS.md`, `DECISIONS.md`, and `docs/LESSONS.md`.\n'
        '2. [Check bug priorities](../guides/bug-priorities/index.md). Claim an open issue in `yrashk/fiatasm` or inspect missing ISA coverage via `python3 tools/isa_coverage.py --missing`.\n'
        '3. Follow `docs/ISA_PROTOCOL.md` for ISA work. Cite the source manual with `@from` on native encodings. Run `make check` and look for `ALL GREEN`.\n'
    )

    return Page(
        path='contribute/',
        title='Contribute / Agents',
        description='Claim an issue, find missing instruction coverage, and check your change before submitting it.',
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
        body='<p class="kicker">0x404 // NOT FOUND</p><h1>Page not found.</h1><p class="lead">Check the URL for typos.</p><a class="btn btn-primary" href="/">Return home &rarr;</a>',
        markdown='# 404 Not Found\n',
        llms_section='Optional',
    )
