// fiatasm.org/try/ – Interactive Examples Explorer, Instant fiat.wasm assembler,
// Browser Wasm runner, Unkernel AArch64 Linux VM loader, and fiat-repl TUI terminal.

import {
  assembleInBrowser,
  detectFormat,
  formatHexDump,
  runWasmOutputInBrowser,
} from './fiat-wasm-preview.js';

const app = document.getElementById('try-app');
if (app) {
  const cfg = JSON.parse(app.dataset.config || '{}');
  const treeEl = document.getElementById('try-tree');
  const editorEl = document.getElementById('try-editor');
  const fileLabelEl = document.getElementById('try-file-label');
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
  const explorerGrid = document.getElementById('try-explorer-grid');
  const termPane = document.getElementById('try-term-pane');
  const replBar = document.getElementById('try-repl-bar');

  let vfs = {};
  let currentPath = 'examples/hello/hello-a64.fi';
  let currentInspTab = 'hex';
  let lastBuild = null;
  let vm = null;
  let vmBooting = false;

  function termPrint(text) {
    if (!termScreen) return;
    termScreen.textContent += text;
    termScreen.scrollTop = termScreen.scrollHeight;
  }

  function renderTree() {
    const groups = new Map();
    for (const path of Object.keys(vfs).sort()) {
      const parts = path.split('/');
      const top = parts[0] === 'examples' ? `examples/${parts[1]}` : parts[0];
      if (!groups.has(top)) groups.set(top, []);
      groups.get(top).push(path);
    }

    treeEl.innerHTML = '';
    for (const [dir, files] of groups.entries()) {
      const det = document.createElement('details');
      det.className = 'tree-dir';
      if (dir === 'examples/hello' || dir === 'examples/wasm') det.open = true;
      const sum = document.createElement('summary');
      sum.textContent = `${dir}/`;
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
    fileLabelEl.textContent = path;
    editorEl.value = vfs[path];
    treeEl.querySelectorAll('.tree-file').forEach((b) => {
      b.classList.toggle('is-active', b.dataset.path === path);
    });
    if (path.endsWith('.fi')) {
      runInstantAssemble();
    } else {
      inspMetaEl.textContent = 'source file';
      inspBodyEl.textContent = `${path} is a non-.fi file. Edit it here or run it inside the unkernel Linux VM terminal below.`;
      wasmBarEl.hidden = true;
    }
  }

  async function runInstantAssemble() {
    if (!currentPath.endsWith('.fi')) return;
    vfs[currentPath] = editorEl.value;
    inspMetaEl.textContent = 'assembling with fiat.wasm...';
    try {
      const res = await assembleInBrowser(vfs, currentPath, cfg.fiat_wasm_url || 'fiat.wasm');
      lastBuild = res;
      const fmt = detectFormat(res.output);
      if (res.exitCode !== 0) {
        inspMetaEl.textContent = `error (exit ${res.exitCode}, ${res.ms} ms)`;
        inspBodyEl.textContent = res.stderr || res.stdout || `Assembly failed with exit code ${res.exitCode}.`;
        wasmBarEl.hidden = true;
        dlBtn.disabled = true;
        return;
      }
      inspMetaEl.textContent = `${fmt} · ${res.output.length} bytes · ${res.ms} ms (fiat.wasm)`;
      dlBtn.disabled = false;
      const isWasm = fmt.startsWith('WebAssembly');
      wasmBarEl.hidden = !isWasm;
      renderInspector();
    } catch (e) {
      inspMetaEl.textContent = 'fiat.wasm unavailable';
      inspBodyEl.textContent = `Instant WebAssembly assembler error: ${e.message}\n\nBoot the unkernel Linux VM below to assemble with native fiat-a64 / fiat.`;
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
    if (!vm) {
      const flag = currentInspTab === 'why' ? '--listing --why'
        : currentInspTab === 'trace' ? '--trace --stats'
        : '--listing';
      inspBodyEl.textContent =
        `[${currentInspTab} requires the unkernel AArch64 Linux VM]\n\n` +
        `Click "Boot Linux VM" in the top bar to run:\n` +
        `  fiat ${flag} ~/${currentPath} /tmp/out\n\n` +
        `Meanwhile, "Hex / Bytes" and "Browser Wasm" run instantaneously in your browser via build/fiat.wasm (${cfg.fiat_wasm_kib || 41} KiB).`;
    }
  }

  async function bootUnkernelVm() {
    if (vm || vmBooting) return;
    vmBooting = true;
    vmStatusEl.textContent = 'booting unkernel...';
    bootVmBtn.disabled = true;
    termPrint('\n[unkernel] Loading AArch64 Linux kernel in WebAssembly...\n');

    if (!cfg.unkernel_sdk_url || !cfg.image_url) {
      termPrint(
        '[unkernel] Local offline build detected (no unkernel SDK / fiat.erofs bundled yet).\n' +
        '[unkernel] Deployed builds on fiatasm.org serve the pinned unkernel SDK + fiat.erofs (AArch64 Linux + fiat + fiat-repl + qemu-user-static).\n' +
        '[unkernel] Instant in-browser assembly via build/fiat.wasm is active above!\n'
      );
      vmStatusEl.textContent = 'offline preview (fiat.wasm active)';
      vmBooting = false;
      bootVmBtn.disabled = false;
      return;
    }

    try {
      const mod = await import(cfg.unkernel_sdk_url);
      const createVm = mod.createVM || mod.Unkernel || mod.default;
      if (typeof createVm !== 'function') {
        throw new Error('unkernel web.mjs did not export createVM');
      }
      vm = await createVm({
        image: cfg.image_url,
        onStdout: (chunk) => termPrint(typeof chunk === 'string' ? chunk : new TextDecoder().decode(chunk)),
      });
      vmStatusEl.textContent = `VM ready (${cfg.image_name || 'fiat.erofs'})`;
      termPrint('[unkernel] Linux VM ready. Type commands below or click "fiat-repl" tab.\n');
    } catch (err) {
      termPrint(`[unkernel] Boot failed: ${err.message}\n`);
      vmStatusEl.textContent = 'VM boot error';
      bootVmBtn.disabled = false;
    } finally {
      vmBooting = false;
    }
  }

  function sendToTerminal(cmd) {
    termPrint(`$ ${cmd}\n`);
    if (vm && typeof vm.write === 'function') {
      vm.write(cmd + '\n');
    } else {
      termPrint('  (VM not booted yet – click "Boot Linux VM" in the top bar)\n');
    }
  }

  // Mode tabs: Examples Explorer | fiat-repl | Free Terminal
  document.querySelectorAll('[data-try-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const mode = btn.dataset.tryMode;
      document.querySelectorAll('[data-try-mode]').forEach((b) => b.classList.toggle('is-active', b === btn));
      if (mode === 'explorer') {
        explorerGrid.hidden = false;
        termPane.classList.remove('is-tall');
        replBar.hidden = true;
      } else if (mode === 'repl') {
        explorerGrid.hidden = true;
        termPane.classList.add('is-tall');
        replBar.hidden = false;
        if (vm) sendToTerminal('fiat-repl');
        else termPrint('[fiat-repl] Click "Boot Linux VM" to launch interactive AArch64 / x86-64 / RV64 fiat-repl.\n');
      } else {
        explorerGrid.hidden = true;
        termPane.classList.add('is-tall');
        replBar.hidden = true;
      }
    });
  });

  // Inspector tabs
  document.querySelectorAll('[data-insp-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      currentInspTab = btn.dataset.inspTab;
      document.querySelectorAll('[data-insp-tab]').forEach((b) => b.classList.toggle('is-active', b === btn));
      renderInspector();
    });
  });

  if (editorEl) {
    editorEl.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        runInstantAssemble();
      }
    });
  }
  if (assembleBtn) assembleBtn.addEventListener('click', runInstantAssemble);
  if (wasmRunBtn) wasmRunBtn.addEventListener('click', () => {
    currentInspTab = 'wasm';
    document.querySelectorAll('[data-insp-tab]').forEach((b) => b.classList.toggle('is-active', b.dataset.inspTab === 'wasm'));
    renderInspector();
  });
  if (dlBtn) {
    dlBtn.addEventListener('click', () => {
      if (!lastBuild || !lastBuild.output.length) return;
      const blob = new Blob([lastBuild.output], { type: 'application/octet-stream' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = currentPath.split('/').pop().replace(/\.fi$/, '') + '.bin';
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

  // Load pre-bundled VFS (lib/*.fi + examples/*)
  fetch(cfg.vfs_url || 'vfs.json')
    .then((r) => r.json())
    .then((data) => {
      vfs = data;
      renderTree();
      const params = new URLSearchParams(window.location.search);
      const want = params.get('file') || params.get('example');
      if (want && vfs[want]) openFile(want);
      else if (want && vfs[`examples/${want}`]) openFile(`examples/${want}`);
      else if (vfs['examples/wasm/fib.fi'] && params.get('mode') === 'wasm') openFile('examples/wasm/fib.fi');
      else openFile(vfs[currentPath] ? currentPath : Object.keys(vfs)[0]);
    })
    .catch((err) => {
      inspBodyEl.textContent = `Failed to load vfs.json: ${err.message}`;
    });
}
