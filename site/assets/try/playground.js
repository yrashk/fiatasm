// fiatasm.org/try/ – ycxx-grade Samples Explorer with Makefile & special comment (@try-cmd / @try-entry / @try-wasm)
// detection, draggable splitter, maximize/toggle panes, instant fiat.wasm assembly, browser Wasm runner,
// unkernel AArch64 Linux VM, and interactive fiat-repl TUI.

import {
  assembleInBrowser,
  detectFormat,
  formatHexDump,
  runWasmOutputInBrowser,
} from './fiat-wasm-preview.js';

const app = document.getElementById('try-app');
if (app) {
  const cfg = JSON.parse(app.dataset.config || '{}');
  const sbRoot = document.getElementById('sb-root');
  const sbSidebar = document.getElementById('sb-sidebar');
  const sbFilter = document.getElementById('sb-filter');
  const treeEl = document.getElementById('try-tree');
  const bcEl = document.getElementById('sb-bc');
  const descEl = document.getElementById('sb-desc-text');
  const mkBadgeEl = document.getElementById('sb-mk-badge');
  const runMakeBtn = document.getElementById('sb-run-make');
  const editorEl = document.getElementById('try-editor');
  const gutterEl = document.getElementById('sb-gutter');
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
  const termScreen = document.getElementById('try-term-screen');
  const termInput = document.getElementById('try-term-input');
  const workEl = document.getElementById('sb-work');
  const termPane = document.getElementById('try-term-pane');
  const replBar = document.getElementById('try-repl-bar');

  const origVfs = {};
  let vfs = {};
  let currentPath = 'examples/hello/hello-a64.fi';
  let currentInspTab = 'hex';
  let lastBuild = null;
  let vm = null;
  let vmBooting = false;

  const EXAMPLE_META = cfg.examples || {};
  const REPO_URL = cfg.repo_url || 'https://github.com/yrashk/fiatasm';

  function termPrint(text) {
    if (!termScreen) return;
    termScreen.textContent += text;
    termScreen.scrollTop = termScreen.scrollHeight;
  }

  function updateGutter() {
    if (!gutterEl || !editorEl) return;
    const count = Math.max(1, editorEl.value.split('\n').length);
    const nums = [];
    for (let i = 1; i <= count; i++) nums.push(i);
    gutterEl.textContent = nums.join('\n');
    gutterEl.scrollTop = editorEl.scrollTop;
  }

  // Parse special comments in a file or its sibling Makefile:
  //   ; @try-cmd: <shell command>   or   # @try-cmd: <shell command>
  //   ; @try-entry: <relative .fi>
  //   ; @try-wasm: <fn>(<args>)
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

  function dirOf(path) {
    const i = path.lastIndexOf('/');
    return i >= 0 ? path.slice(0, i) : '';
  }

  function detectProject(path) {
    const dir = dirOf(path);
    const exId = path.startsWith('examples/') ? path.split('/')[1] : '';
    const mkPath = dir ? `${dir}/Makefile` : '';
    const hasMakefile = Boolean(mkPath && vfs[mkPath]);
    const fileDir = parseTryDirectives(vfs[path] || '');
    const mkDir = hasMakefile ? parseTryDirectives(vfs[mkPath]) : {};
    const meta = EXAMPLE_META[exId] || {};

    // Determine VM run command (priority: file @try-cmd > Makefile @try-cmd > Makefile `make test` > direct fiat-a64)
    let runCmd = fileDir.cmd || mkDir.cmd || '';
    let runLabel = 'Run in VM';
    if (!runCmd && hasMakefile) {
      const mkText = vfs[mkPath];
      const hasTest = /^test\s*:/m.test(mkText);
      const target = hasTest ? 'test' : 'all';
      runCmd = `cd ~/${dir} && make ${target}`;
      runLabel = `make ${target}`;
    } else if (!runCmd && path.endsWith('.fi')) {
      runCmd = `fiat-a64 ~/${path} /tmp/out && ls -lh /tmp/out`;
      runLabel = 'fiat-a64';
    }

    // Determine .fi entry file for Instant fiat.wasm assembly
    let asmEntry = path.endsWith('.fi') ? path : '';
    if (fileDir.entry) {
      asmEntry = `${dir}/${fileDir.entry}`;
    } else if (asmEntry && !/^\s*include\s+"/m.test(vfs[asmEntry] || '') && meta.entry && vfs[`examples/${meta.entry}`]) {
      // Editing a shared/included file like hello.fi or shapes.fi -> assemble the example's entrypoint!
      asmEntry = `examples/${meta.entry}`;
    } else if (!asmEntry && meta.entry && vfs[`examples/${meta.entry}`]) {
      asmEntry = `examples/${meta.entry}`;
    }

    return {
      dir,
      exId,
      mkPath,
      hasMakefile,
      runCmd,
      runLabel,
      asmEntry,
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
      const top = parts[0] === 'examples' ? `examples/${parts[1]}` : parts[0];
      if (!groups.has(top)) groups.set(top, []);
      groups.get(top).push(path);
    }

    treeEl.innerHTML = '';
    for (const [dir, files] of groups.entries()) {
      const det = document.createElement('details');
      det.className = 'tree-dir';
      if (needle || dir === dirOf(currentPath) || dir === 'examples/hello' || dir === 'examples/wasm') det.open = true;
      const hasMk = Boolean(vfs[`${dir}/Makefile`]);
      const sum = document.createElement('summary');
      sum.innerHTML = `<span>${dir}/</span>${hasMk ? '<span class="tree-mk">Makefile</span>' : ''}`;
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
    editorEl.value = vfs[path];
    updateGutter();
    saveStateEl.textContent = vfs[path] === origVfs[path] ? 'clean' : 'modified';
    if (ghLinkEl) ghLinkEl.href = `${REPO_URL}/blob/master/${path}`;
    if (descEl) descEl.textContent = proj.desc || `${path} – edit directly or run via Makefile in the VM terminal.`;

    if (mkBadgeEl) {
      mkBadgeEl.hidden = !proj.hasMakefile;
      mkBadgeEl.textContent = proj.hasMakefile ? 'Makefile detected' : '';
    }
    if (runMakeBtn) {
      runMakeBtn.textContent = `\u25B6 ${proj.runLabel}`;
      runMakeBtn.title = proj.runCmd;
      runMakeBtn.dataset.runCmd = proj.runCmd;
      runMakeBtn.hidden = !proj.runCmd;
    }

    if (wasmFnInput && proj.wasmFn) wasmFnInput.value = proj.wasmFn;
    if (wasmArgInput && proj.wasmArgs) wasmArgInput.value = proj.wasmArgs;

    treeEl.querySelectorAll('.tree-file').forEach((b) => {
      b.classList.toggle('is-active', b.dataset.path === path);
    });

    if (proj.asmEntry) {
      runInstantAssemble(proj.asmEntry);
    } else {
      inspMetaEl.textContent = proj.hasMakefile ? 'Makefile project' : 'source file';
      inspBodyEl.textContent = proj.hasMakefile
        ? `Detected ${proj.mkPath}.\n\nClick "${proj.runLabel}" above to run:\n  ${proj.runCmd}`
        : `${path} – edit here or run in the unkernel Linux VM terminal below.`;
      wasmBarEl.hidden = true;
    }
  }

  async function runInstantAssemble(entryOverride = '') {
    vfs[currentPath] = editorEl.value;
    saveStateEl.textContent = vfs[currentPath] === origVfs[currentPath] ? 'clean' : 'modified';
    const proj = detectProject(currentPath);
    const entry = entryOverride || proj.asmEntry;
    if (!entry) return;

    inspMetaEl.textContent = `assembling ${entry.split('/').pop()}...`;
    try {
      const res = await assembleInBrowser(vfs, entry, cfg.fiat_wasm_url || 'fiat.wasm');
      lastBuild = { ...res, entry };
      const fmt = detectFormat(res.output);
      if (res.exitCode !== 0) {
        inspMetaEl.textContent = `error (exit ${res.exitCode}, ${res.ms} ms)`;
        inspBodyEl.textContent = res.stderr || res.stdout || `Assembly failed with exit code ${res.exitCode}.`;
        wasmBarEl.hidden = true;
        dlBtn.disabled = true;
        return;
      }
      inspMetaEl.textContent = `${fmt} · ${res.output.length} B · ${res.ms} ms`;
      dlBtn.disabled = false;
      wasmBarEl.hidden = !fmt.startsWith('WebAssembly');
      renderInspector();
    } catch (e) {
      inspMetaEl.textContent = 'fiat.wasm unavailable';
      inspBodyEl.textContent = `Instant WebAssembly assembler error: ${e.message}`;
    }
  }

  async function renderInspector() {
    if (!lastBuild) return;
    if (currentInspTab === 'hex') {
      inspBodyEl.textContent = formatHexDump(lastBuild.output);
      return;
    }
    if (currentInspTab === 'wasm') {
      const fn = (wasmFnInput && wasmFnInput.value.trim()) || '';
      const rawArgs = (wasmArgInput && wasmArgInput.value.trim()) || '';
      const args = rawArgs ? rawArgs.split(/[\s,]+/).map((x) => Number(x)) : [];
      const res = await runWasmOutputInBrowser(lastBuild.output, fn, args);
      if (res.exports && res.exports.length && wasmFnInput && !wasmFnInput.value) {
        wasmFnInput.placeholder = res.exports[0];
      }
      inspBodyEl.textContent = res.log;
      return;
    }
    const proj = detectProject(currentPath);
    if (!vm) {
      const flag = currentInspTab === 'why' ? '--listing --why'
        : currentInspTab === 'trace' ? '--trace --stats'
        : '--listing';
      inspBodyEl.textContent =
        `[${currentInspTab} runs inside the unkernel AArch64 Linux VM]\n\n` +
        `Click "Boot Linux VM" in the toolbar to run:\n` +
        `  fiat ${flag} ~/${lastBuild.entry} /tmp/out\n` +
        (proj.hasMakefile ? `\nOr run the example's Makefile directly:\n  ${proj.runCmd}\n` : '') +
        `\nMeanwhile, "Hex / Bytes" and "Browser Wasm" run instantaneously in your browser via build/fiat.wasm.`;
    }
  }

  let pty = null;

  function stripAnsi(s) {
    return s.replace(/\x1b\[[0-9;?]*[A-Za-z]/g, '').replace(/\r/g, '');
  }

  async function bootUnkernelVm() {
    if (vm || vmBooting) return;
    vmBooting = true;
    vmStatusEl.textContent = 'loading unkernel...';
    bootVmBtn.disabled = true;
    termPane.classList.remove('is-hidden');
    termPrint('\n[unkernel] Loading AArch64 Linux kernel in WebAssembly...\n');

    if (!cfg.unkernel_sdk_url || !cfg.image_url) {
      termPrint(
        '[unkernel] Local offline build (run `python3 tools/site/build --fetch` to bundle unkernel SDK + image).\n' +
        '[unkernel] Instant in-browser assembly via build/fiat.wasm is active above!\n'
      );
      vmStatusEl.textContent = 'fiat.wasm ready';
      vmBooting = false;
      bootVmBtn.disabled = false;
      return;
    }

    try {
      const sdkHref = new URL(cfg.unkernel_sdk_url, window.location.href).href;
      const distroHref = new URL(cfg.image_url, window.location.href).href;
      const sdk = await import(sdkHref);
      if (typeof sdk.checkSupport === 'function') {
        const sup = await sdk.checkSupport();
        if (!sup.ok) {
          throw new Error(`Browser lacks required WebAssembly JSPI support (${(sup.problems || []).join(', ') || 'use Chrome/Edge 137+ or Firefox 153+'})`);
        }
      }
      const dec = new TextDecoder();
      const instance = await sdk.createKernel({
        distro: distroHref,
        disks: [{ kind: 'data', template: 'bundled', mode: 'snapshot', snapshotLimit: -1 }],
        memoryMiB: 512,
        onProgress: (p) => {
          if (p && p.stage) vmStatusEl.textContent = `VM: ${p.stage}...`;
        },
        onOutput: (bytes) => {
          if (bytes) termPrint(stripAnsi(dec.decode(bytes)));
        },
      });
      vm = instance;
      pty = await instance.spawn(undefined, undefined, { cols: 100, rows: 28 });
      if (pty && typeof pty.onData === 'function') {
        pty.onData((chunk) => termPrint(stripAnsi(typeof chunk === 'string' ? chunk : dec.decode(chunk))));
      } else if (pty && pty.stdout && typeof pty.stdout.getReader === 'function') {
        (async () => {
          const reader = pty.stdout.getReader();
          while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            if (value) termPrint(stripAnsi(typeof value === 'string' ? value : dec.decode(value)));
          }
        })().catch(() => {});
      }
      vmStatusEl.textContent = `VM ready (${cfg.image_name || 'Linux'})`;
      termPrint('\n[unkernel] AArch64 Linux VM ready.\n');
    } catch (err) {
      termPrint(`[unkernel] Boot failed: ${err && err.message ? err.message : err}\n`);
      vmStatusEl.textContent = 'VM boot error';
      bootVmBtn.disabled = false;
    } finally {
      vmBooting = false;
    }
  }

  function sendToTerminal(cmd) {
    termPane.classList.remove('is-hidden');
    if (pty && typeof pty.write === 'function') {
      pty.write(cmd + '\n');
    } else if (vm && typeof vm.exec === 'function') {
      termPrint(`$ ${cmd}\n`);
      vm.exec('/bin/sh', ['-c', cmd]).then((res) => {
        const dec = new TextDecoder();
        if (res && res.stdout) termPrint(typeof res.stdout === 'string' ? res.stdout : dec.decode(res.stdout));
        if (res && res.stderr) termPrint(typeof res.stderr === 'string' ? res.stderr : dec.decode(res.stderr));
      }).catch((e) => termPrint(`[exec error] ${e.message}\n`));
    } else {
      termPrint(`$ ${cmd}\n  (VM not booted yet – click "Boot Linux VM" in the toolbar)\n`);
    }
  }

  // Mode tabs: Examples Explorer | fiat-repl | Free Terminal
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
        if (vm) sendToTerminal('fiat-repl');
        else termPrint('[fiat-repl] Click "Boot Linux VM" to launch interactive AArch64 / x86-64 / RV64 fiat-repl.\n');
      } else {
        workEl.hidden = true;
        termPane.classList.remove('is-hidden');
        termPane.classList.add('is-tall');
        replBar.hidden = true;
      }
    });
  });

  // Draggable vertical splitter between Editor and Inspector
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

  // Sidebar / Terminal / Maximize toggles
  if (filesToggleBtn) filesToggleBtn.addEventListener('click', () => sbSidebar.classList.toggle('is-hidden'));
  if (termToggleBtn) termToggleBtn.addEventListener('click', () => termPane.classList.toggle('is-hidden'));
  if (maxToggleBtn) {
    maxToggleBtn.addEventListener('click', () => {
      const m = sbRoot.classList.toggle('sb-max');
      maxToggleBtn.textContent = m ? 'Restore' : 'Maximize';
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

  if (editorEl) {
    editorEl.addEventListener('input', () => {
      vfs[currentPath] = editorEl.value;
      saveStateEl.textContent = vfs[currentPath] === origVfs[currentPath] ? 'clean' : 'modified';
      updateGutter();
    });
    editorEl.addEventListener('scroll', () => {
      if (gutterEl) gutterEl.scrollTop = editorEl.scrollTop;
    });
    editorEl.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key === 'Enter') {
        e.preventDefault();
        if (runMakeBtn && runMakeBtn.dataset.runCmd) sendToTerminal(runMakeBtn.dataset.runCmd);
      } else if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        runInstantAssemble();
      }
    });
  }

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
      navigator.clipboard && navigator.clipboard.writeText(editorEl.value);
    });
  }
  if (runMakeBtn) {
    runMakeBtn.addEventListener('click', () => {
      if (runMakeBtn.dataset.runCmd) sendToTerminal(runMakeBtn.dataset.runCmd);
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
  if (bootVmBtn) bootVmBtn.addEventListener('click', bootUnkernelVm);

  if (termInput) {
    termInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        const v = termInput.value;
        termInput.value = '';
        sendToTerminal(v);
      }
    });
  }
  document.querySelectorAll('[data-vm-cmd]').forEach((btn) => {
    btn.addEventListener('click', () => sendToTerminal(btn.dataset.vmCmd));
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
