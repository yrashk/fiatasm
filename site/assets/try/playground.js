// fiatasm.org/try/ – CodeMirror 6 (.fi + Makefile syntax highlighting, Normal/Vim),
// real xterm.js + FitAddon terminal emulator, on-demand unkernel AArch64 Linux VM,
// Makefile & @try-* directive detection, instant fiat.wasm assembly, and Browser Wasm runner.

import {
  assembleInBrowser,
  detectFormat,
  runWasmOutputInBrowser,
} from './fiat-wasm-preview.js';
import { renderHexInspector } from './hex-inspector.js';
import {
  makeFiatLanguage,
  makeMakefileLanguage,
  makeObsidianHighlight,
} from './fiat-lang.js';
import {
  Compartment,
  EditorState,
  EditorView,
  HighlightStyle,
  StreamLanguage,
  cpp,
  defaultKeymap,
  drawSelection,
  highlightActiveLine,
  highlightActiveLineGutter,
  history,
  historyKeymap,
  indentWithTab,
  keymap,
  lineNumbers,
  markdown,
  syntaxHighlighting,
  tags,
  vim,
} from '../vendor/codemirror/codemirror.mjs';
import { Terminal } from '../vendor/xterm/xterm.mjs';
import { FitAddon } from '../vendor/xterm/addon-fit.mjs';

const app = document.getElementById('try-app');
if (app) {
  const cfg = JSON.parse(app.dataset.config || '{}');
  const sbRoot = document.getElementById('sb-root');
  const sbSidebar = document.getElementById('sb-sidebar');
  const sbFilter = document.getElementById('sb-filter');
  const treeEl = document.getElementById('try-tree');
  const bcEl = document.getElementById('sb-bc');
  const descEl = document.getElementById('sb-desc-text');
  let buildVersion = 0;
  const runMakeBtn = document.getElementById('sb-run-make');
  const editorHost = document.getElementById('sb-editor-host');
  const fileLabelEl = document.getElementById('try-file-label');
  const saveStateEl = document.getElementById('sb-save-state');
  const resetBtn = document.getElementById('sb-reset-btn');
  const copyFileBtn = document.getElementById('sb-copy-btn');
  const ghLinkEl = document.getElementById('sb-gh-link');
  const filesToggleBtn = document.getElementById('sb-files-toggle');
  const termToggleBtn = document.getElementById('sb-term-toggle');
  const maxToggleBtn = document.getElementById('sb-max-toggle');
  const splitterEl = document.getElementById('sb-splitter');
  const editorPane = document.getElementById('sb-editor-pane');
  const inspectPane = document.getElementById('sb-inspect-pane');
  const inspBodyEl = document.getElementById('try-insp-body');
  const inspMetaEl = document.getElementById('try-insp-meta');
  const wasmBarEl = document.getElementById('try-wasm-bar');
  const wasmFnInput = document.getElementById('wasm-fn-name');
  const wasmArgInput = document.getElementById('wasm-fn-args');
  const wasmRunBtn = document.getElementById('wasm-run-btn');
  const assembleBtn = document.getElementById('try-assemble-btn');
  const dlBtn = document.getElementById('try-download-btn');
  const vmStatusEl = document.getElementById('try-vm-status');
  const bootVmBtn = document.getElementById('try-boot-vm');
  const vmIdleBanner = document.getElementById('vm-idle-banner');
  const termHost = document.getElementById('sb-term-host');
  const workEl = document.getElementById('sb-work');
  const termPane = document.getElementById('try-term-pane');
  const replBar = document.getElementById('try-repl-bar');

  const origVfs = {};
  let vfs = {};
  let currentPath = 'examples/hello/hello-a64.fi';
  let currentInspTab = 'hex';
  let lastBuild = null;
  let vm = null;
  let pty = null;
  let vmBootPromise = null;
  let suppressDocChange = false;

  const EXAMPLE_META = cfg.examples || {};
  const REPO_URL = cfg.repo_url || 'https://github.com/yrashk/fiatasm';

  // ---- CodeMirror 6 Editor ----
  const fiatLang = makeFiatLanguage(StreamLanguage);
  const makeLang = makeMakefileLanguage(StreamLanguage);
  const langComp = new Compartment();
  const keymapComp = new Compartment();
  const obsidianHL = makeObsidianHighlight(HighlightStyle, tags);

  function langFor(path) {
    if (path.endsWith('.fi')) return fiatLang;
    if (path.endsWith('Makefile') || path.endsWith('.include')) return makeLang;
    if (path.endsWith('.c') || path.endsWith('.h')) return cpp();
    if (path.endsWith('.md')) return [markdown(), EditorView.lineWrapping];
    return [];
  }

  const cmView = new EditorView({
    parent: editorHost,
    state: EditorState.create({
      doc: '',
      extensions: [
        lineNumbers(),
        highlightActiveLine(),
        highlightActiveLineGutter(),
        drawSelection(),
        history(),
        syntaxHighlighting(obsidianHL),
        langComp.of(fiatLang),
        keymapComp.of([]),
        keymap.of([
          {
            key: 'Mod-Enter',
            run: () => { runInstantAssemble(); return true; },
          },
          {
            key: 'Mod-Shift-Enter',
            run: () => {
              if (runMakeBtn && runMakeBtn.dataset.runCmd) runInVm(runMakeBtn.dataset.runCmd);
              return true;
            },
          },
          indentWithTab,
          ...defaultKeymap,
          ...historyKeymap,
        ]),
        EditorView.updateListener.of((u) => {
          if (u.docChanged && !suppressDocChange) {
            vfs[currentPath] = u.state.doc.toString();
            saveStateEl.textContent = vfs[currentPath] === origVfs[currentPath] ? 'clean' : 'modified';
          }
        }),
      ],
    }),
  });

  function setEditorDoc(path, content) {
    suppressDocChange = true;
    cmView.dispatch({
      changes: { from: 0, to: cmView.state.doc.length, insert: content },
      effects: langComp.reconfigure(langFor(path)),
    });
    suppressDocChange = false;
  }

  document.querySelectorAll('[data-cm-keymap]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const mode = btn.dataset.cmKeymap;
      document.querySelectorAll('[data-cm-keymap]').forEach((b) => b.classList.toggle('is-on', b === btn));
      cmView.dispatch({ effects: keymapComp.reconfigure(mode === 'vim' ? vim({ status: true }) : []) });
    });
  });

  // ---- Real xterm.js Terminal Emulator ----
  const term = new Terminal({
    cursorBlink: true,
    fontFamily: '"JetBrains Mono", "IBM Plex Mono", ui-monospace, monospace',
    fontSize: 12.5,
    lineHeight: 1.35,
    theme: {
      background: '#090b0a',
      foreground: '#eceeeb',
      cursor: '#e05a47',
      selectionBackground: 'rgba(224, 90, 71, 0.28)',
      black: '#151816',
      red: '#e05a47',
      green: '#3fb984',
      yellow: '#d4ae5e',
      blue: '#60a5fa',
      magenta: '#c698f5',
      cyan: '#56c2c6',
      white: '#eceeeb',
    },
  });
  const fitAddon = new FitAddon();
  term.loadAddon(fitAddon);
  term.open(termHost);
  fitAddon.fit();

  term.write('\x1b[90muser@fiatasm:~/examples$\x1b[0m ');

  const enc = new TextEncoder();
  let pendingInput = '';
  let ptyReadyResolve = null;
  let ptyReady = new Promise((r) => { ptyReadyResolve = r; });

  function writePty(str) {
    if (!pty || typeof pty.write !== 'function') return;
    pty.write(enc.encode(str));
  }

  term.onData((data) => {
    if (pty && typeof pty.write === 'function') {
      writePty(data);
    } else {
      pendingInput += data;
      ensureVmBooted();
    }
  });

  function fitTerm() {
    if (termPane.classList.contains('is-hidden')) return;
    try {
      fitAddon.fit();
      if (pty && typeof pty.resize === 'function') pty.resize(term.cols, term.rows);
    } catch { /* ignore when detached */ }
  }
  new ResizeObserver(fitTerm).observe(termHost);

  // ---- Silent On-Demand Unkernel VM Boot ----
  async function ensureVmBooted() {
    termPane.classList.remove('is-hidden');
    requestAnimationFrame(fitTerm);
    if (vm && pty) return vm;
    if (vmBootPromise) return vmBootPromise;

    vmStatusEl.textContent = 'booting VM...';

    vmBootPromise = (async () => {
      if (!cfg.unkernel_sdk_url || !cfg.image_url) {
        term.writeln('\r\n\x1b[33m[unkernel]\x1b[0m Offline build – run `python3 tools/site/build --fetch` to bundle unkernel SDK + image.');
        vmStatusEl.textContent = 'offline';
        vmBootPromise = null;
        return null;
      }

      term.writeln('\r\n\x1b[33m[unkernel]\x1b[0m Booting AArch64 Linux...');
      try {
        const sdkHref = new URL(cfg.unkernel_sdk_url, window.location.href).href;
        const distroHref = new URL(cfg.image_url, window.location.href).href;
        const sdk = await import(sdkHref);
        if (typeof sdk.checkSupport === 'function') {
          const sup = await sdk.checkSupport();
          if (!sup.ok) {
            throw new Error(`Requires WebAssembly JSPI (${(sup.problems || []).join(', ') || 'Chrome/Edge 137+ or Firefox 153+'})`);
          }
        }
        const dec = new TextDecoder();
        const bootWithUrl = (urlHref) => sdk.createKernel({
          distro: urlHref,
          disks: [{ kind: 'data', template: 'bundled', mode: 'snapshot', snapshotLimit: -1 }],
          memoryMiB: 512,
          onProgress: (p) => {
            if (p && p.stage) vmStatusEl.textContent = `VM: ${p.stage}...`;
          },
          onOutput: (bytes) => {
            if (bytes && !pty) term.write(dec.decode(bytes));
          },
        });
        let instance;
        try {
          instance = await bootWithUrl(distroHref);
        } catch (rangeErr) {
          if (!/range/i.test(String(rangeErr && rangeErr.message))) throw rangeErr;
          const freshUrl = new URL(distroHref);
          freshUrl.searchParams.set('fresh', String(Date.now()));
          instance = await bootWithUrl(freshUrl.href);
        }
        vm = instance;
        fitTerm();
        pty = await instance.spawn(undefined, undefined, { cols: term.cols || 100, rows: term.rows || 24 });
        // unkernel 0.3.0 PTY exposes pty.output (ReadableStream<Uint8Array>) and pty.write(Uint8Array).
        const stream = pty.output || pty.stdout;
        if (stream && typeof stream.getReader === 'function') {
          const reader = stream.getReader();
          (async () => {
            try {
              while (true) {
                const { value, done } = await reader.read();
                if (done) break;
                if (value) {
                  term.write(typeof value === 'string' ? value : new Uint8Array(value));
                  if (ptyReadyResolve) { ptyReadyResolve(); ptyReadyResolve = null; }
                }
              }
            } catch { /* stream closed */ }
          })();
        } else if (typeof pty.onData === 'function') {
          pty.onData((chunk) => {
            term.write(typeof chunk === 'string' ? chunk : new Uint8Array(chunk));
            if (ptyReadyResolve) { ptyReadyResolve(); ptyReadyResolve = null; }
          });
        }
        setTimeout(() => { if (ptyReadyResolve) { ptyReadyResolve(); ptyReadyResolve = null; } }, 1200);
        vmStatusEl.textContent = cfg.image_name || 'VM ready';
        vmStatusEl.classList.remove('badge-gold');
        vmStatusEl.classList.add('badge-ok');
        await ptyReady;
        if (pendingInput) {
          writePty(pendingInput);
          pendingInput = '';
        }
        term.focus();
        return instance;
      } catch (err) {
        term.writeln(`\r\n\x1b[31m[unkernel] Boot failed:\x1b[0m ${err && err.message ? err.message : err}`);
        vmStatusEl.textContent = 'VM error';
        pendingInput = '';
        vmBootPromise = null;
        return null;
      }
    })();

    return vmBootPromise;
  }

  if (vmStatusEl) vmStatusEl.addEventListener('click', () => ensureVmBooted());

  async function runInVm(cmd) {
    const instance = await ensureVmBooted();
    if (!instance) return;
    await ptyReady;
    if (pty && typeof pty.write === 'function') {
      writePty(cmd + '\r');
      term.focus();
    }
  }

  // ---- Makefile & @try-* Directive Detection ----
  function parseTryDirectives(text) {
    const out = { cmd: '', entry: '', wasmFn: '', wasmArgs: '' };
    if (!text) return out;
    for (const line of text.split('\n').slice(0, 40)) {
      let m = line.match(/^\s*[;#]\s*@try-cmd\s*:\s*(.+)$/);
      if (m) out.cmd = m[1].trim();
      m = line.match(/^\s*[;#]\s*@try-entry\s*:\s*(.+)$/);
      if (m) out.entry = m[1].trim();
      m = line.match(/^\s*[;#]\s*@try-wasm\s*:\s*([A-Za-z0-9_]+)(?:\(([^)]*)\))?/);
      if (m) { out.wasmFn = m[1].trim(); out.wasmArgs = (m[2] || '').trim(); }
    }
    return out;
  }

  const dirOf = (p) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '');

  function detectProject(path) {
    const dir = dirOf(path);
    const exId = path.startsWith('examples/') ? path.split('/')[1] : '';
    const mkPath = dir ? `${dir}/Makefile` : '';
    const hasMakefile = Boolean(mkPath && vfs[mkPath]);
    const fileDir = parseTryDirectives(vfs[path] || '');
    const mkDir = hasMakefile ? parseTryDirectives(vfs[mkPath]) : {};
    const meta = EXAMPLE_META[exId] || {};

    let runCmd = fileDir.cmd || mkDir.cmd || '';
    let runLabel = 'Run in VM';
    if (!runCmd && hasMakefile) {
      const target = /^test\s*:/m.test(vfs[mkPath]) ? 'test' : 'all';
      runCmd = `cd ~/${dir} && make ${target}`;
      runLabel = `make ${target}`;
    } else if (!runCmd && path.endsWith('.fi')) {
      runCmd = `fiat-a64 ~/${path} /tmp/out && ls -lh /tmp/out`;
      runLabel = 'fiat-a64';
    }

    let asmEntry = path.endsWith('.fi') ? path : '';
    if (fileDir.entry) {
      asmEntry = `${dir}/${fileDir.entry}`;
    } else if (asmEntry && !/^\s*include\s+"/m.test(vfs[asmEntry] || '') && meta.entry && vfs[`examples/${meta.entry}`]) {
      asmEntry = `examples/${meta.entry}`;
    } else if (!asmEntry && meta.entry && vfs[`examples/${meta.entry}`]) {
      asmEntry = `examples/${meta.entry}`;
    }

    return {
      dir, exId, mkPath, hasMakefile, runCmd, runLabel, asmEntry,
      desc: meta.shows || '',
      wasmFn: fileDir.wasmFn || mkDir.wasmFn || '',
      wasmArgs: fileDir.wasmArgs || mkDir.wasmArgs || '',
    };
  }

  function renderTree(filter = '') {
    const needle = filter.trim().toLowerCase();
    const groups = new Map();
    for (const path of Object.keys(vfs).sort()) {
      if (needle && !path.toLowerCase().includes(needle)) continue;
      const parts = path.split('/');
      const top = parts[0] === 'examples' && parts.length > 2 ? `examples/${parts[1]}` : parts[0];
      if (!groups.has(top)) groups.set(top, []);
      groups.get(top).push(path);
    }

    treeEl.innerHTML = '';
    if (!groups.size) treeEl.textContent = 'No matching files.';
    for (const [dir, files] of groups.entries()) {
      const det = document.createElement('details');
      det.className = 'tree-dir';
      if (needle || dir === dirOf(currentPath)) det.open = true;
      const sum = document.createElement('summary');
      const folder = document.createElement('span');
      folder.textContent = dir.replace(/^examples\//, '');
      const count = document.createElement('small');
      count.textContent = files.length;
      sum.append(folder, count);
      det.appendChild(sum);
      for (const f of files) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'tree-file' + (f === currentPath ? ' is-active' : '');
        btn.dataset.path = f;
        btn.textContent = f.slice(dir.length + 1);
        btn.addEventListener('click', () => openFile(f));
        det.appendChild(btn);
      }
      treeEl.appendChild(det);
    }
  }

  function showProject(proj) {
    inspMetaEl.textContent = proj.hasMakefile ? 'Makefile' : '';
    const panel = document.createElement('div');
    panel.className = 'project-overview';
    function add(tag, text) {
      const el = document.createElement(tag);
      el.textContent = text;
      panel.append(el);
      return el;
    }
    add('h3', proj.dir.split('/').pop());
    if (proj.runCmd) {
      add('p', 'Run this command in the Linux VM. The VM starts on demand.');
      add('code', proj.runCmd);
      const run = add('button', proj.runLabel);
      run.className = 'btn project-run';
      run.onclick = () => runMakeBtn.click();
    } else {
      add('p', 'Edit this file here or open the terminal to work with the project.');
    }
    const sources = Object.keys(vfs).filter(f => dirOf(f) === proj.dir && f.endsWith('.fi'));
    if (sources.length) {
      add('h4', 'Fiat sources');
      for (const f of sources) {
        const link = add('button', f.split('/').pop());
        link.className = 'project-source';
        link.onclick = () => {
          if (sbFilter.value && !f.toLowerCase().includes(sbFilter.value.trim().toLowerCase())) {
            sbFilter.value = '';
            renderTree();
          }
          openFile(f);
        };
      }
    }
    inspBodyEl.replaceChildren(panel);
    inspBodyEl.scrollTop = 0;
  }

  function openFile(path) {
    if (!(path in vfs)) return;
    currentPath = path;
    const proj = detectProject(path);

    const parts = path.split('/');
    bcEl.innerHTML = parts.map((p, idx) =>
      idx === parts.length - 1 ? `<strong>${p}</strong>` : `<span>${p}</span><span>/</span>`
    ).join('');
    fileLabelEl.textContent = proj.asmEntry && proj.asmEntry !== path
      ? `${path} (entry: ${proj.asmEntry.split('/').pop()})`
      : path;
    setEditorDoc(path, vfs[path]);
    saveStateEl.textContent = vfs[path] === origVfs[path] ? 'clean' : 'modified';
    if (ghLinkEl) ghLinkEl.href = `${REPO_URL}/blob/master/${path}`;
    if (descEl) descEl.textContent = proj.desc || `${path} – edit with syntax highlighting or run via Makefile.`;

    const canBuild = Boolean(proj.asmEntry);
    assembleBtn.hidden = dlBtn.hidden = !canBuild;
    runMakeBtn.classList.toggle('btn-primary', !canBuild);
    document.querySelector('.insp-tabs').hidden = !canBuild;
    document.querySelector('.project-label').hidden = canBuild;
    document.getElementById('source-type').textContent = path.endsWith('.md') ? 'Markdown' : 'Source';
    document.getElementById('sb-shortcuts').textContent = [
      canBuild && 'Ctrl+Enter  Assemble', proj.runCmd && 'Ctrl+Shift+Enter  Run'
    ].filter(Boolean).join('  ·  ');
    if (runMakeBtn) {
      runMakeBtn.textContent = proj.runLabel;
      runMakeBtn.title = proj.runCmd;
      runMakeBtn.dataset.runCmd = proj.runCmd;
      runMakeBtn.hidden = !proj.runCmd;
    }

    if (wasmFnInput && proj.wasmFn) wasmFnInput.value = proj.wasmFn;
    if (wasmArgInput && proj.wasmArgs) wasmArgInput.value = proj.wasmArgs;

    treeEl.querySelectorAll('.tree-file').forEach((b) => {
      b.classList.toggle('is-active', b.dataset.path === path);
      if (b.dataset.path === path) b.parentElement.open = true;
    });

    if (proj.asmEntry) {
      runInstantAssemble(proj.asmEntry);
    } else {
      clearBuild();
      showProject(proj);
    }
  }

  function clearBuild() {
    buildVersion++;
    lastBuild = null;
    dlBtn.disabled = true;
    wasmBarEl.hidden = true;
    inspBodyEl.classList.remove('is-hex');
    inspBodyEl.replaceChildren();
  }

  async function runInstantAssemble(entryOverride = '') {
    const proj = detectProject(currentPath);
    const entry = entryOverride || proj.asmEntry;
    if (!entry) return;
    clearBuild();
    const version = buildVersion;

    inspMetaEl.textContent = `assembling ${entry.split('/').pop()}...`;
    try {
      const res = await assembleInBrowser(vfs, entry, cfg.fiat_wasm_url || 'fiat.wasm');
      if (version !== buildVersion) return;
      const fmt = detectFormat(res.output);
      if (res.exitCode !== 0) {
        inspMetaEl.textContent = `error (exit ${res.exitCode}, ${res.ms} ms)`;
        inspBodyEl.textContent = res.stderr || res.stdout || `Assembly failed with exit code ${res.exitCode}.`;
        wasmBarEl.hidden = true;
        dlBtn.disabled = true;
        return;
      }
      inspMetaEl.textContent = `${fmt} · ${res.output.length} B · ${res.ms} ms`;
      lastBuild = { ...res, entry };
      dlBtn.disabled = false;
      wasmBarEl.hidden = !fmt.startsWith('WebAssembly');
      renderInspector();
    } catch (e) {
      if (version !== buildVersion) return;
      inspMetaEl.textContent = 'fiat.wasm unavailable';
      inspBodyEl.textContent = `Instant WebAssembly assembler error: ${e.message}`;
    }
  }

  async function renderInspector() {
    if (!lastBuild) return;
    const build = lastBuild;
    const tab = currentInspTab;
    const stale = () => build !== lastBuild || tab !== currentInspTab;
    if (currentInspTab === 'hex') {
      inspBodyEl.classList.add('is-hex');
      renderHexInspector(inspBodyEl, lastBuild.output);
      return;
    }
    inspBodyEl.classList.remove('is-hex');
    if (currentInspTab === 'wasm') {
      const fn = (wasmFnInput && wasmFnInput.value.trim()) || '';
      const rawArgs = (wasmArgInput && wasmArgInput.value.trim()) || '';
      const args = rawArgs ? rawArgs.split(/[\s,]+/).map((x) => Number(x)) : [];
      const res = await runWasmOutputInBrowser(lastBuild.output, fn, args);
      if (stale()) return;
      if (res.exports && res.exports.length && wasmFnInput && !wasmFnInput.value) {
        wasmFnInput.placeholder = res.exports[0];
      }
      inspBodyEl.textContent = res.log;
      return;
    }
    const flag = currentInspTab === 'why' ? '--listing --why'
      : currentInspTab === 'trace' ? '--trace --stats'
      : '--listing';
    if (!vm) {
      inspBodyEl.textContent =
        `[${currentInspTab} uses native \`fiat ${flag}\` inside the on-demand unkernel Linux VM]\n\n` +
        `Click "Boot Linux VM" (or run in terminal) to execute:\n` +
        `  fiat ${flag} ~/${lastBuild.entry} /tmp/out\n\n` +
        `"Hex / Bytes" and "Browser Wasm" run instantaneously with zero VM boot.`;
      return;
    }
    if (typeof vm.exec === 'function') {
      inspBodyEl.textContent = `Running fiat ${flag} in VM...`;
      try {
        const out = await vm.exec('/bin/sh', ['-c', `fiat ${flag} ~/${lastBuild.entry} /tmp/out 2>&1`]);
        if (stale()) return;
        const dec = new TextDecoder();
        inspBodyEl.textContent = (out && out.stdout ? dec.decode(out.stdout) : '') || '(no output)';
      } catch (e) {
        if (stale()) return;
        inspBodyEl.textContent = `VM exec error: ${e.message}`;
      }
    }
  }

  // Mode tabs: Examples Explorer | fiat-repl | Terminal
  document.querySelectorAll('[data-try-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const mode = btn.dataset.tryMode;
      document.querySelectorAll('[data-try-mode]').forEach((b) => b.classList.toggle('is-active', b === btn));
      if (mode === 'explorer') {
        workEl.hidden = false;
        termPane.classList.remove('is-tall');
        replBar.hidden = true;
      } else if (mode === 'repl') {
        workEl.hidden = true;
        termPane.classList.remove('is-hidden');
        termPane.classList.add('is-tall');
        replBar.hidden = false;
        runInVm('fiat-repl');
      } else {
        workEl.hidden = true;
        termPane.classList.remove('is-hidden');
        termPane.classList.add('is-tall');
        replBar.hidden = true;
        ensureVmBooted();
      }
      requestAnimationFrame(fitTerm);
    });
  });

  // Draggable vertical splitter
  if (splitterEl && editorPane && inspectPane) {
    splitterEl.addEventListener('pointerdown', (e) => {
      e.preventDefault();
      splitterEl.classList.add('is-drag');
      splitterEl.setPointerCapture(e.pointerId);
      const parent = splitterEl.parentElement;
      const onMove = (ev) => {
        const rect = parent.getBoundingClientRect();
        const ratio = Math.min(0.8, Math.max(0.2, (ev.clientX - rect.left) / rect.width));
        editorPane.style.flex = String(ratio);
        inspectPane.style.flex = String(1 - ratio);
      };
      const onUp = () => {
        splitterEl.classList.remove('is-drag');
        splitterEl.removeEventListener('pointermove', onMove);
        splitterEl.removeEventListener('pointerup', onUp);
      };
      splitterEl.addEventListener('pointermove', onMove);
      splitterEl.addEventListener('pointerup', onUp);
    });
  }

  if (filesToggleBtn) {
    const narrow = matchMedia('(max-width: 720px)');
    function showFiles(show) {
      sbSidebar.classList.toggle('is-hidden', !show);
      filesToggleBtn.setAttribute('aria-expanded', String(show));
    }
    showFiles(!narrow.matches);
    narrow.addEventListener('change', () => showFiles(!narrow.matches));
    filesToggleBtn.addEventListener('click', () => showFiles(sbSidebar.classList.contains('is-hidden')));
    treeEl.addEventListener('click', e => {
      if (narrow.matches && e.target.closest('.tree-file')) showFiles(false);
    });
  }
  if (termToggleBtn) {
    termToggleBtn.addEventListener('click', () => {
      termPane.classList.toggle('is-hidden');
      requestAnimationFrame(fitTerm);
    });
  }
  if (maxToggleBtn) {
    maxToggleBtn.addEventListener('click', () => {
      const m = sbRoot.classList.toggle('sb-max');
      maxToggleBtn.textContent = m ? 'Restore' : 'Maximize';
      requestAnimationFrame(fitTerm);
    });
  }
  if (sbFilter) sbFilter.addEventListener('input', () => renderTree(sbFilter.value));

  document.querySelectorAll('[data-insp-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      currentInspTab = btn.dataset.inspTab;
      document.querySelectorAll('[data-insp-tab]').forEach((b) => b.classList.toggle('is-active', b === btn));
      renderInspector();
    });
  });

  if (resetBtn) {
    resetBtn.addEventListener('click', () => {
      if (currentPath in origVfs) {
        vfs[currentPath] = origVfs[currentPath];
        openFile(currentPath);
      }
    });
  }
  if (copyFileBtn) {
    copyFileBtn.addEventListener('click', () => {
      navigator.clipboard && navigator.clipboard.writeText(cmView.state.doc.toString());
    });
  }
  if (runMakeBtn) {
    runMakeBtn.addEventListener('click', () => {
      if (runMakeBtn.dataset.runCmd) runInVm(runMakeBtn.dataset.runCmd);
    });
  }
  if (assembleBtn) assembleBtn.addEventListener('click', () => runInstantAssemble());
  if (wasmRunBtn) {
    wasmRunBtn.addEventListener('click', () => {
      currentInspTab = 'wasm';
      document.querySelectorAll('[data-insp-tab]').forEach((b) => b.classList.toggle('is-active', b.dataset.inspTab === 'wasm'));
      renderInspector();
    });
  }
  if (dlBtn) {
    dlBtn.addEventListener('click', () => {
      if (!lastBuild || !lastBuild.output.length) return;
      const blob = new Blob([lastBuild.output], { type: 'application/octet-stream' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = lastBuild.entry.split('/').pop().replace(/\.fi$/, '') + '.bin';
      a.click();
    });
  }
  if (bootVmBtn) bootVmBtn.addEventListener('click', () => ensureVmBooted());
  document.querySelectorAll('[data-vm-cmd]').forEach((btn) => {
    btn.addEventListener('click', () => runInVm(btn.dataset.vmCmd));
  });

  fetch(cfg.vfs_url || 'vfs.json')
    .then((r) => r.json())
    .then((data) => {
      vfs = { ...data };
      Object.assign(origVfs, data);
      renderTree();
      const params = new URLSearchParams(window.location.search);
      const want = params.get('file') || params.get('example');
      if (want && vfs[want]) openFile(want);
      else if (want && vfs[`examples/${want}`]) openFile(`examples/${want}`);
      else openFile(vfs[currentPath] ? currentPath : Object.keys(vfs)[0]);
    })
    .catch((err) => {
      inspBodyEl.textContent = `Failed to load vfs.json: ${err.message}`;
    });
}
