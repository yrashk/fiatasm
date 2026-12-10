// In-browser Fiat WebAssembly assembler & Wasm module runner (Wave 4 build/fiat.wasm).
// Implements Fiat's 8-slot device ABI (`env.dev(slot, a0, a1, a2) -> i64`) over an in-memory VFS
// so visitors can assemble any .fi file to real machine bytes instantaneously in the browser.

class ExitSignal extends Error {
  constructor(code) {
    super('exit');
    this.code = code;
  }
}

const enc = new TextEncoder();
const dec = new TextDecoder();

function normPath(p) {
  const parts = [];
  for (const seg of String(p || '').split('/')) {
    if (!seg || seg === '.') continue;
    if (seg === '..') parts.pop();
    else parts.push(seg);
  }
  return parts.join('/');
}

let cachedModule = null;

export async function loadFiatWasm(url = 'fiat.wasm') {
  if (cachedModule) return cachedModule;
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`HTTP ${resp.status} loading ${url}`);
  const bytes = await resp.arrayBuffer();
  cachedModule = await WebAssembly.compile(bytes);
  return cachedModule;
}

export async function assembleInBrowser(vfsFiles, entryPath, wasmUrl = 'fiat.wasm') {
  const mod = await loadFiatWasm(wasmUrl);
  const t0 = performance.now();

  // In-memory file table (normalized relative paths -> Uint8Array)
  const files = new Map();
  for (const [k, v] of Object.entries(vfsFiles)) {
    files.set(normPath(k), typeof v === 'string' ? enc.encode(v) : v);
  }

  const outPath = '__out.bin';
  const guestArgv = ['fiat-wasm', normPath(entryPath), outPath];

  let memory = null;
  let heapPtr = 0x200000;
  let argvPtrs = null;
  let nextFd = 3;
  const openFds = new Map();
  let stdout = '';
  let stderr = '';

  function memU8() { return new Uint8Array(memory.buffer); }
  function readCStr(ptr) {
    const u8 = memU8();
    let end = ptr;
    while (u8[end] !== 0) end++;
    return dec.decode(u8.subarray(ptr, end));
  }
  function ensureArgv() {
    if (argvPtrs) return;
    argvPtrs = [];
    let p = 0x2000;
    const u8 = memU8();
    for (const a of guestArgv) {
      const b = enc.encode(a);
      u8.set(b, p);
      u8[p + b.length] = 0;
      argvPtrs.push(BigInt(p));
      p += b.length + 1;
    }
  }

  const imports = {
    env: {
      dev(slot, a0, a1, a2) {
        switch (slot) {
          case 0: { // DEV_READ(fd, buf, n)
            const fd = openFds.get(Number(a0));
            if (!fd || fd.mode !== 'r') return -1n;
            const n = Math.min(Number(a2), fd.data.length - fd.pos);
            if (n <= 0) return 0n;
            memU8().set(fd.data.subarray(fd.pos, fd.pos + n), Number(a1));
            fd.pos += n;
            return BigInt(n);
          }
          case 1: { // DEV_WRITE(fd, buf, n)
            const h = Number(a0);
            const slice = memU8().slice(Number(a1), Number(a1) + Number(a2));
            if (h === 1) { stdout += dec.decode(slice); return BigInt(slice.length); }
            if (h === 2) { stderr += dec.decode(slice); return BigInt(slice.length); }
            const fd = openFds.get(h);
            if (!fd || fd.mode !== 'w') return -1n;
            fd.chunks.push(slice);
            return BigInt(slice.length);
          }
          case 2: { // DEV_OPEN(path, flags)
            const p = normPath(readCStr(Number(a0)));
            const flags = Number(a1);
            if (flags === 0) {
              // Try exact path, then examples/<path>, then lib/<path>
              const candidates = [p, `examples/${p}`, `lib/${p}`];
              let found = null;
              for (const c of candidates) {
                if (files.has(c)) { found = files.get(c); break; }
              }
              if (!found) return -1n;
              const id = nextFd++;
              openFds.set(id, { mode: 'r', data: found, pos: 0 });
              return BigInt(id);
            }
            const id = nextFd++;
            openFds.set(id, { mode: 'w', path: p, chunks: [] });
            return BigInt(id);
          }
          case 3: { // DEV_CLOSE(fd)
            const h = Number(a0);
            const fd = openFds.get(h);
            if (!fd) return 0n;
            if (fd.mode === 'w') {
              const total = fd.chunks.reduce((s, c) => s + c.length, 0);
              const out = new Uint8Array(total);
              let off = 0;
              for (const c of fd.chunks) { out.set(c, off); off += c.length; }
              files.set(fd.path, out);
            }
            openFds.delete(h);
            return 0n;
          }
          case 4: // DEV_EXIT
            throw new ExitSignal(Number(a0));
          case 5: { // DEV_ARG
            ensureArgv();
            const i = Number(a0);
            return (i >= 0 && i < argvPtrs.length) ? argvPtrs[i] : 0n;
          }
          case 6: { // DEV_MEM
            const aligned = (Number(a0) + 4095) & ~4095;
            const ptr = heapPtr;
            const need = ptr + aligned;
            if (need > memory.buffer.byteLength) {
              const pages = Math.ceil((need - memory.buffer.byteLength) / 65536);
              if (memory.grow(pages) < 0) return -1n;
            }
            heapPtr = need;
            return BigInt(ptr);
          }
          case 7: { // DEV_DIR
            const dir = normPath(readCStr(Number(a0)));
            const prefix = dir ? `${dir}/` : '';
            const names = new Set();
            for (const k of files.keys()) {
              if (k.startsWith(prefix)) {
                const rest = k.slice(prefix.length);
                const seg = rest.split('/')[0];
                if (seg) names.add(seg);
              }
            }
            const out = enc.encode(Array.from(names).sort().map((s) => s + '\0').join(''));
            if (out.length > Number(a2)) return -1n;
            memU8().set(out, Number(a1));
            return BigInt(out.length);
          }
          default:
            return 0n;
        }
      },
    },
  };

  const inst = await WebAssembly.instantiate(mod, imports);
  memory = inst.exports.memory;
  let exitCode = 0;
  try {
    inst.exports._start();
  } catch (e) {
    if (e instanceof ExitSignal) exitCode = e.code;
    else throw e;
  }
  const ms = Math.round((performance.now() - t0) * 10) / 10;
  const output = files.get(outPath) || new Uint8Array(0);
  return { exitCode, stdout, stderr, output, ms };
}

export function detectFormat(bytes) {
  if (!bytes || bytes.length < 4) return 'Raw binary';
  const b0 = bytes[0], b1 = bytes[1], b2 = bytes[2], b3 = bytes[3];
  if (b0 === 0x7f && b1 === 0x45 && b2 === 0x4c && b3 === 0x46) {
    const em = bytes.length >= 20 ? (bytes[18] | (bytes[19] << 8)) : 0;
    const arch = em === 62 ? 'x86-64' : em === 183 ? 'AArch64' : em === 243 ? 'RISC-V 64' : em === 247 ? 'eBPF' : `e_machine=${em}`;
    return `ELF64 (${arch})`;
  }
  if (b0 === 0x00 && b1 === 0x61 && b2 === 0x73 && b3 === 0x6d) return 'WebAssembly 2.0 (.wasm)';
  if (b0 === 0xcf && b1 === 0xfa && b2 === 0xed && b3 === 0xfe) return 'Mach-O 64-bit (arm64)';
  if (b0 === 0x03 && b1 === 0x02 && b2 === 0x23 && b3 === 0x07) return 'SPIR-V 1.3 (.spv)';
  if (b0 === 0x42 && b1 === 0x43 && b2 === 0xc0 && b3 === 0xde) return 'LLVM Bitcode / Metal AIR 2.5';
  return 'Raw bytes';
}

export function formatHexDump(bytes, maxBytes = 2048) {
  const n = Math.min(bytes.length, maxBytes);
  const lines = [];
  for (let off = 0; off < n; off += 16) {
    const hex = [];
    let ascii = '';
    for (let i = 0; i < 16; i++) {
      if (off + i < n) {
        const b = bytes[off + i];
        hex.push(b.toString(16).padStart(2, '0'));
        ascii += (b >= 32 && b < 127) ? String.fromCharCode(b) : '.';
      } else {
        hex.push('  ');
        ascii += ' ';
      }
      if (i === 7) hex.push('');
    }
    lines.push(`${off.toString(16).padStart(6, '0')}  ${hex.join(' ')}  |${ascii}|`);
  }
  if (bytes.length > maxBytes) {
    lines.push(`\n... (${bytes.length - maxBytes} more bytes; click Download to save full binary)`);
  }
  return lines.join('\n');
}

export async function runWasmOutputInBrowser(bytes, fnName = '', argVals = []) {
  if (!WebAssembly.validate(bytes)) {
    return { ok: false, log: 'WebAssembly.validate() returned false.' };
  }
  let stdout = '';
  let memory = null;
  const imports = {
    env: {
      dev(slot, a0, a1, a2) {
        if (slot === 1 && (Number(a0) === 1 || Number(a0) === 2) && memory) {
          const u8 = new Uint8Array(memory.buffer, Number(a1), Number(a2));
          stdout += dec.decode(u8);
          return a2;
        }
        if (slot === 4) throw new ExitSignal(Number(a0));
        return 0n;
      },
      print_i32(x) { stdout += `${x}\n`; },
      log(x) { stdout += `${x}\n`; },
    },
  };
  let inst;
  try {
    const res = await WebAssembly.instantiate(bytes, imports);
    inst = res.instance;
  } catch (e) {
    return { ok: false, log: `Instantiate error: ${e.message}` };
  }
  memory = inst.exports.memory || null;
  const exports = Object.entries(inst.exports)
    .filter(([, v]) => typeof v === 'function')
    .map(([k]) => k);

  if (!fnName) {
    if (exports.includes('_start')) fnName = '_start';
    else if (exports.length) fnName = exports[0];
  }
  let ret = undefined;
  let exitCode = 0;
  if (fnName && typeof inst.exports[fnName] === 'function') {
    try {
      ret = inst.exports[fnName](...argVals);
    } catch (e) {
      if (e instanceof ExitSignal) exitCode = e.code;
      else return { ok: false, exports, log: `Runtime trap in ${fnName}(): ${e.message}` };
    }
  }
  const lines = [
    `WebAssembly.validate() -> OK (${bytes.length} bytes)`,
    `Exports: ${exports.join(', ') || '(none)'}`,
  ];
  if (fnName) lines.push(`Called: ${fnName}(${argVals.join(', ')}) -> ${ret !== undefined ? ret : `exit(${exitCode})`}`);
  if (stdout) lines.push(`\nstdout:\n${stdout}`);
  return { ok: true, exports, log: lines.join('\n') };
}
