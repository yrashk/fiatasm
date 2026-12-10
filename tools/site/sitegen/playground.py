"""fiatasm.org/try/ generator: bundles VFS + build/fiat.wasm, pins unkernel SDK, and renders the ycxx-grade Samples Explorer."""

import base64
import hashlib
from html import escape
import json
from pathlib import Path
import shutil
import tarfile
import tomllib
import urllib.request

from .layout import Page, REPO_URL


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=180) as r, open(dest, 'wb') as f:
        shutil.copyfileobj(r, f)


def _stage_unkernel_sdk(cfg: dict, cache: Path, out: Path) -> str:
    ver = cfg['version']
    tgz = cache / f'unkernel-{ver}.tgz'
    if not tgz.is_file():
        _download(f'https://registry.npmjs.org/unkernel/-/unkernel-{ver}.tgz', tgz)
    algo, _, want = cfg['integrity'].partition('-')
    got = base64.b64encode(hashlib.new(algo, tgz.read_bytes()).digest()).decode()
    if got != want:
        tgz.unlink(missing_ok=True)
        raise SystemExit(f'site: unkernel {ver} integrity mismatch')
    out.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tgz) as t:
        for m in t.getmembers():
            name = m.name.removeprefix('package/')
            if not m.isfile() or not (name.startswith('dist/') or name in ('LICENSE', 'LICENSE-MIT', 'THIRD-PARTY.md')):
                continue
            rel = name.removeprefix('dist/')
            if rel in ('node.mjs', 'node.d.mts', 'cli.mjs', 'cli.d.mts', '_chunks/node.mjs', '_chunks/cli-imports.mjs') or rel.endswith('.d.mts'):
                continue
            dest = out / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(t.extractfile(m).read())
    return f'unkernel/{ver}/web.mjs'


def _bundle_vfs(repo: Path) -> dict[str, str]:
    vfs: dict[str, str] = {}
    for p in sorted((repo / 'lib').glob('*.fi')):
        vfs[f'lib/{p.name}'] = p.read_text(encoding='utf-8')
    ex_dir = repo / 'examples'
    text_exts = {'.fi', '.c', '.h', '.js', '.mjs', '.py', '.md', '.txt', '.include', ''}
    for p in sorted(ex_dir.rglob('*')):
        if not p.is_file() or p.name.startswith('.'):
            continue
        if p.suffix.lower() not in text_exts and p.name != 'Makefile':
            continue
        if p.stat().st_size > 128 * 1024:
            continue
        try:
            vfs[str(p.relative_to(repo)).replace('\\', '/')] = p.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            continue
    return vfs


def build_playground_page(repo: Path, out_dir: Path, metrics: dict, do_fetch: bool, image_dir: Path | None) -> Page:
    cfg = tomllib.loads((repo / 'tools' / 'site' / 'playground' / 'playground.toml').read_text(encoding='utf-8'))
    try_dir = out_dir / 'try'
    try_dir.mkdir(parents=True, exist_ok=True)

    vfs = _bundle_vfs(repo)
    (try_dir / 'vfs.json').write_text(json.dumps(vfs, separators=(',', ':')), encoding='utf-8')

    fiat_wasm_src = repo / 'build' / 'fiat.wasm'
    has_fiat_wasm = fiat_wasm_src.is_file()
    if has_fiat_wasm:
        shutil.copy2(fiat_wasm_src, try_dir / 'fiat.wasm')

    sdk_url = ''
    image_url = ''
    image_name = ''
    cache = repo / 'build' / 'site-data' / 'cache'

    if do_fetch:
        try:
            sdk_url = _stage_unkernel_sdk(cfg['unkernel'], cache, try_dir / 'unkernel' / cfg['unkernel']['version'])
        except Exception as exc:
            print(f'site: warning: could not fetch unkernel SDK ({exc})', flush=True)

    if image_dir and (image_dir / 'fiat.erofs').is_file():
        img_out = try_dir / 'image'
        img_out.mkdir(parents=True, exist_ok=True)
        shutil.copy2(image_dir / 'fiat.erofs', img_out / 'fiat.erofs')
        if (image_dir / 'image.json').is_file():
            shutil.copy2(image_dir / 'image.json', img_out / 'image.json')
        image_url = 'image/fiat.erofs'
        image_name = 'fiat.erofs (AArch64 Linux)'
    elif do_fetch and sdk_url and 'preview' in cfg:
        prev = cfg['preview']
        img_cache = cache / f'{prev["name"]}-{prev["sha256"][:12]}.erofs'
        try:
            if not img_cache.is_file():
                _download(prev['url'], img_cache)
            if hashlib.sha256(img_cache.read_bytes()).hexdigest() == prev['sha256']:
                img_out = try_dir / 'image'
                img_out.mkdir(parents=True, exist_ok=True)
                shutil.copy2(img_cache, img_out / f'{prev["name"]}.erofs')
                image_url = f'image/{prev["name"]}.erofs'
                image_name = f'{prev["name"]}.erofs (preview)'
        except Exception as exc:
            print(f'site: warning: could not fetch preview image ({exc})', flush=True)

    examples_map = {ex['id']: ex for ex in cfg.get('example', [])}
    client_cfg = {
        'repo_url': REPO_URL,
        'vfs_url': 'vfs.json',
        'fiat_wasm_url': 'fiat.wasm' if has_fiat_wasm else '',
        'fiat_wasm_kib': metrics.get('fiat_wasm_kib', 41.0),
        'unkernel_sdk_url': f'./{sdk_url}' if sdk_url else '',
        'image_url': image_url,
        'image_name': image_name,
        'examples': examples_map,
    }

    walk_cards = []
    for grp in cfg.get('group', []):
        steps_html = []
        for st in grp.get('step', []):
            cmds = ''.join(
                f'<div class="walk-cmd"><code>{escape(c["cmd"])}</code>'
                f'<button type="button" class="copy-mini" data-vm-cmd="{escape(c["cmd"])}">run</button></div>'
                for c in st.get('commands', [])
            )
            steps_html.append(f'<div style="margin-top:10px"><strong>{escape(st["title"])}</strong><p style="margin:3px 0 4px">{escape(st["text"])}</p>{cmds}</div>')
        walk_cards.append(f'<div class="card"><h3>{escape(grp["title"])}</h3><p>{escape(grp["text"])}</p>{"".join(steps_html)}</div>')

    vm_badge = image_name or ('fiat.wasm ready' if has_fiat_wasm else 'offline preview')

    body = f'''
<p class="kicker">0x01 // INTERACTIVE PLAYGROUND</p>
<h1>Try Fiat in Your Browser</h1>
<p class="lead">Browse all {len(examples_map)} example projects with automatic <strong>Makefile</strong> &amp; <code>@try-*</code> directive detection, instant in-browser <code>fiat.wasm</code> assembly, browser WebAssembly execution, and an <strong>unkernel AArch64 Linux VM</strong> with <code>fiat-repl</code> and <code>qemu-user-static</code>.</p>

<div id="try-app" class="try-shell" data-config="{escape(json.dumps(client_cfg))}">
  <div class="sb-root" id="sb-root">
    <div class="sb-winbar">
      <div class="sb-winbar-left">
        <span class="sb-dot" aria-hidden="true"></span>
        <div class="try-modes">
          <button type="button" class="try-mode is-active" data-try-mode="explorer">Examples Explorer</button>
          <button type="button" class="try-mode" data-try-mode="repl">fiat-repl</button>
          <button type="button" class="try-mode" data-try-mode="terminal">Terminal</button>
        </div>
        <div class="sb-bc" id="sb-bc">examples / hello / <strong>hello-a64.fi</strong></div>
      </div>
      <div class="sb-winbar-right">
        <span class="badge badge-ok" id="try-vm-status">{escape(vm_badge)}</span>
        <button type="button" class="copy-mini" id="sb-files-toggle">Files</button>
        <button type="button" class="copy-mini" id="sb-term-toggle">Terminal</button>
        <button type="button" class="copy-mini" id="sb-max-toggle">Maximize</button>
      </div>
    </div>

    <div class="sb-toolbar">
      <div class="sb-toolbar-grp">
        <span class="badge badge-gold" id="sb-mk-badge" hidden>Makefile detected</span>
        <button type="button" class="btn btn-primary btn-sm" id="sb-run-make" hidden>&#9654; make test</button>
        <button type="button" class="btn btn-sm" id="try-assemble-btn">&#9654; Assemble (fiat.wasm)</button>
        <button type="button" class="btn btn-sm" id="try-download-btn" disabled>Download .bin</button>
        <button type="button" class="btn btn-sm" id="try-boot-vm">Boot Linux VM</button>
      </div>
      <div class="sb-toolbar-grp">
        <span class="badge" id="sb-save-state">clean</span>
        <button type="button" class="copy-mini" id="sb-reset-btn">Reset</button>
        <button type="button" class="copy-mini" id="sb-copy-btn">Copy</button>
        <a class="copy-mini" id="sb-gh-link" href="{REPO_URL}/tree/master/examples" target="_blank" rel="noopener">GitHub</a>
      </div>
    </div>

    <div class="sb-desc">
      <span id="sb-desc-text">Select any example or Makefile in the tree.</span>
      <span class="mono" style="font-size:11px;color:var(--ink-dim)">Ctrl+Enter: assemble &middot; Ctrl+Shift+Enter: run Makefile</span>
    </div>

    <div class="sb-work" id="sb-work">
      <aside class="sb-sidebar" id="sb-sidebar">
        <div class="sb-filter-wrap">
          <input id="sb-filter" class="sb-filter" type="search" placeholder="Filter {len(vfs)} files..." aria-label="Filter files">
        </div>
        <div class="tree-scroll" id="try-tree">Loading files...</div>
      </aside>

      <div class="sb-split-panes">
        <div class="sb-editor-pane" id="sb-editor-pane">
          <div class="pane-head"><span id="try-file-label">examples/hello/hello-a64.fi</span><span>Editable buffer</span></div>
          <div class="editor-wrap">
            <pre class="editor-gutter" id="sb-gutter" aria-hidden="true">1</pre>
            <textarea id="try-editor" class="editor-area" spellcheck="false" aria-label="Source editor"></textarea>
          </div>
        </div>

        <div class="sb-splitter" id="sb-splitter" title="Drag to resize editor and inspector"></div>

        <div class="sb-inspect-pane" id="sb-inspect-pane">
          <div class="pane-head">
            <div class="insp-tabs">
              <button type="button" class="insp-tab is-active" data-insp-tab="hex">Hex / Bytes</button>
              <button type="button" class="insp-tab" data-insp-tab="wasm">Browser Wasm</button>
              <button type="button" class="insp-tab" data-insp-tab="listing">Listing</button>
              <button type="button" class="insp-tab" data-insp-tab="why">Why / @from</button>
              <button type="button" class="insp-tab" data-insp-tab="trace">Trace</button>
            </div>
            <span id="try-insp-meta">ready</span>
          </div>
          <div class="insp-body" id="try-insp-body">Select a file to assemble or run its Makefile.</div>
          <div class="wasm-runner-bar" id="try-wasm-bar" hidden>
            <span>Export:</span>
            <input id="wasm-fn-name" type="text" placeholder="fib" aria-label="Wasm export function name">
            <span>Args:</span>
            <input id="wasm-fn-args" type="text" placeholder="20" aria-label="Wasm function arguments">
            <button type="button" class="btn btn-primary btn-sm" id="wasm-run-btn">&#9654; Run in Browser Wasm</button>
          </div>
        </div>
      </div>
    </div>

    <div class="term-pane" id="try-term-pane">
      <div class="pane-head">
        <span>Embedded Terminal &amp; fiat-repl (unkernel AArch64 Linux + qemu-user-static)</span>
        <span>user@fiatasm:~/examples</span>
      </div>
      <div class="repl-snippets" id="try-repl-bar" hidden>
        <span style="color:var(--ink-muted)">fiat-repl:</span>
        <button type="button" class="copy-mini" data-vm-cmd="mov x0, 42">mov x0, 42</button>
        <button type="button" class="copy-mini" data-vm-cmd="add x0, x0, 1">add x0, x0, 1</button>
        <button type="button" class="copy-mini" data-vm-cmd=":rules">:rules</button>
        <button type="button" class="copy-mini" data-vm-cmd=":isa x86-64">:isa x86-64</button>
        <button type="button" class="copy-mini" data-vm-cmd=":isa rv64">:isa rv64</button>
        <button type="button" class="copy-mini" data-vm-cmd=":quit">:quit</button>
      </div>
      <div class="term-screen" id="try-term-screen">fiatasm.org Samples Explorer ready.
- Makefile detection is active: opening any file inside examples/&lt;name&gt;/ enables one-click `make test`.
- Special comment directives supported in .fi or Makefile: `@try-cmd:`, `@try-entry:`, `@try-wasm:`.
- Instant in-browser assembly via build/fiat.wasm ({metrics["fiat_wasm_kib"]} KiB) is active above.
</div>
      <div class="term-input-row">
        <span style="color:var(--accent)">$</span>
        <input id="try-term-input" type="text" placeholder="Type a Linux, make, or fiat-repl command and press Enter..." aria-label="Terminal command input">
      </div>
    </div>
  </div>
</div>

<h2>Guided Walkthroughs</h2>
<div class="walk-grid">{"".join(walk_cards)}</div>
'''

    md = (
        '# Try Fiat in Your Browser\n\n'
        'Samples Explorer with automatic `Makefile` and `@try-*` directive detection, '
        'instant in-browser `fiat.wasm` assembly, browser WebAssembly execution, '
        'and an unkernel AArch64 Linux VM with `fiat`, `fiat-repl`, and `qemu-user-static`.\n'
    )

    return Page(
        path='try/',
        title='Try in Browser',
        description='ycxx-style Examples Explorer with Makefile detection, instant fiat.wasm assembly, browser Wasm runner, and unkernel AArch64 Linux VM with fiat-repl.',
        nav='try',
        body=body,
        markdown=md,
        css=['try/try.css'],
        module_js=['try/playground.js'],
        wide=True,
    )
