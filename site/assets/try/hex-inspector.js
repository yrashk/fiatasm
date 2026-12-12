// Interactive Graphical Binary Inspector for /try/ (ImHex / Kaitai-style color-coded regions,
// proportional structure map bar, non-wrapping hex/ASCII grid, and live u8/u32le/u64le readout).

function u16(b, o) { return o + 2 <= b.length ? (b[o] | (b[o + 1] << 8)) : 0; }
function u32(b, o) { return o + 4 <= b.length ? ((b[o] | (b[o + 1] << 8) | (b[o + 2] << 16) | (b[o + 3] << 24)) >>> 0) : 0; }
function u64hex(b, o) {
  if (o + 8 > b.length) return null;
  let hi = u32(b, o + 4).toString(16).padStart(8, '0');
  let lo = u32(b, o).toString(16).padStart(8, '0');
  return '0x' + hi + lo;
}

function readUleb(b, pos) {
  let val = 0, shift = 0, p = pos;
  while (p < b.length) {
    const byte = b[p++];
    val |= (byte & 0x7f) << shift;
    if ((byte & 0x80) === 0) break;
    shift += 7;
  }
  return [val, p];
}

// Parse structural regions: [{ start, end, cls, name, detail }]
export function parseBinaryRegions(bytes) {
  const n = bytes.length;
  if (n < 4) return [{ start: 0, end: n, cls: 'reg-code', name: 'Raw bytes', detail: `${n} bytes` }];
  const b0 = bytes[0], b1 = bytes[1], b2 = bytes[2], b3 = bytes[3];

  // ELF64
  if (b0 === 0x7f && b1 === 0x45 && b2 === 0x4c && b3 === 0x46 && n >= 64) {
    const em = u16(bytes, 18);
    const arch = em === 62 ? 'x86-64' : em === 183 ? 'AArch64' : em === 243 ? 'RISC-V 64' : em === 247 ? 'eBPF' : `e_machine=${em}`;
    const entry = u64hex(bytes, 24);
    const phoff = u32(bytes, 32);
    const phent = u16(bytes, 54);
    const phnum = u16(bytes, 56);
    const phEnd = Math.min(n, phoff + phent * phnum);
    const regs = [
      { start: 0, end: 16, cls: 'reg-magic', name: 'ELF e_ident', detail: `\\x7fELF 64-bit LE (${arch})` },
      { start: 16, end: 64, cls: 'reg-hdr', name: 'ELF64 Header', detail: `e_entry=${entry}, phnum=${phnum}` },
    ];
    if (phnum > 0 && phoff >= 64 && phEnd > phoff) {
      regs.push({ start: phoff, end: phEnd, cls: 'reg-phdr', name: `PT_LOAD (${phnum})`, detail: `${phEnd - phoff} B program headers` });
    }
    const codeStart = Math.max(64, phEnd);
    if (codeStart < n) {
      regs.push({ start: codeStart, end: n, cls: 'reg-code', name: '.text / payload', detail: `${n - codeStart} B machine code & data` });
    }
    return regs;
  }

  // WebAssembly 2.0
  if (b0 === 0x00 && b1 === 0x61 && b2 === 0x73 && b3 === 0x6d && n >= 8) {
    const SEC_NAMES = ['Custom', 'Type', 'Import', 'Function', 'Table', 'Memory', 'Global', 'Export', 'Start', 'Element', 'Code', 'Data', 'DataCount'];
    const SEC_CLS = ['reg-hdr', 'reg-hdr', 'reg-phdr', 'reg-phdr', 'reg-phdr', 'reg-phdr', 'reg-hdr', 'reg-magic', 'reg-hdr', 'reg-phdr', 'reg-code', 'reg-str', 'reg-hdr'];
    const regs = [{ start: 0, end: 8, cls: 'reg-magic', name: 'Wasm Header', detail: '\\0asm version 1' }];
    let p = 8;
    while (p < n) {
      const sStart = p;
      const sid = bytes[p++];
      const [slen, nextP] = readUleb(bytes, p);
      const sEnd = Math.min(n, nextP + slen);
      regs.push({
        start: sStart,
        end: sEnd,
        cls: SEC_CLS[sid] || 'reg-code',
        name: `${SEC_NAMES[sid] || 'Sec ' + sid}`,
        detail: `section #${sid} (${sEnd - sStart} B)`,
      });
      if (sEnd <= sStart) break;
      p = sEnd;
    }
    return regs;
  }

  // SPIR-V
  if (b0 === 0x03 && b1 === 0x02 && b2 === 0x23 && b3 === 0x07 && n >= 20) {
    const maj = bytes[6], min = bytes[5];
    const bound = u32(bytes, 12);
    return [
      { start: 0, end: 20, cls: 'reg-magic', name: 'SPIR-V Header', detail: `v${maj}.${min}, id bound=${bound}` },
      { start: 20, end: n, cls: 'reg-code', name: 'SPIR-V Words', detail: `${(n - 20) / 4} instruction words` },
    ];
  }

  // Mach-O 64
  if (b0 === 0xcf && b1 === 0xfa && b2 === 0xed && b3 === 0xfe && n >= 32) {
    const ncmds = u32(bytes, 16);
    const szcmds = u32(bytes, 20);
    const lcEnd = Math.min(n, 32 + szcmds);
    const regs = [
      { start: 0, end: 32, cls: 'reg-magic', name: 'Mach-O Header', detail: `64-bit arm64, ${ncmds} load cmds` },
    ];
    if (lcEnd > 32) regs.push({ start: 32, end: lcEnd, cls: 'reg-phdr', name: 'Load Commands', detail: `${lcEnd - 32} B` });
    if (lcEnd < n) regs.push({ start: lcEnd, end: n, cls: 'reg-code', name: '__TEXT / __DATA', detail: `${n - lcEnd} B` });
    return regs;
  }

  // LLVM Bitcode / Metal AIR
  if (b0 === 0x42 && b1 === 0x43 && b2 === 0xc0 && b3 === 0xde) {
    return [
      { start: 0, end: 4, cls: 'reg-magic', name: 'Bitcode Magic', detail: 'LLVM IR / Metal AIR 2.5' },
      { start: 4, end: n, cls: 'reg-code', name: 'Bitstream', detail: `${n - 4} B` },
    ];
  }

  return [{ start: 0, end: n, cls: 'reg-code', name: 'Payload', detail: `${n} bytes` }];
}

export function renderHexInspector(container, bytes, maxBytes = 2048) {
  const total = bytes.length;
  const shown = Math.min(total, maxBytes);
  const regions = parseBinaryRegions(bytes);

  const regionAt = (off) => {
    for (const r of regions) {
      if (off >= r.start && off < r.end) return r;
    }
    return { cls: 'reg-code', name: 'Data', detail: '' };
  };

  // 1. Proportional Structure Map Bar
  const mapHtml = regions.map((r, i) => {
    const pct = Math.max(4, (100 * (r.end - r.start)) / Math.max(1, total));
    return `<button type="button" class="hx-seg ${r.cls}" style="flex:${pct.toFixed(2)}" data-jump-off="${r.start}" title="${r.name}: 0x${r.start.toString(16)}..0x${r.end.toString(16)} (${r.detail})"><span>${r.name}</span></button>`;
  }).join('');

  // Leave room for offsets and the matching ASCII column.
  const columns = container.clientWidth >= 620 ? 16 : container.clientWidth >= 355 ? 8 : 4;
  const rows = [];
  for (let off = 0; off < shown; off += columns) {
    const bCells = [];
    const aCells = [];
    for (let i = 0; i < columns; i++) {
      const p = off + i;
      if (p < shown) {
        const val = bytes[p];
        const reg = regionAt(p);
        const zeroCls = val === 0 ? ' is-zero' : '';
        const gapCls = i === 7 ? ' hx-mid' : '';
        bCells.push(`<span class="hx-b ${reg.cls}${zeroCls}${gapCls}" data-off="${p}">${val.toString(16).padStart(2, '0')}</span>`);
        const ch = (val >= 32 && val < 127) ? String.fromCharCode(val) : '·';
        const escCh = ch === '&' ? '&amp;' : ch === '<' ? '&lt;' : ch === '>' ? '&gt;' : ch;
        aCells.push(`<span class="hx-a ${reg.cls}${val >= 32 && val < 127 ? '' : ' is-zero'}" data-off="${p}">${escCh}</span>`);
      } else {
        bCells.push(`<span class="hx-b is-pad${i === 7 ? ' hx-mid' : ''}">  </span>`);
        aCells.push('<span class="hx-a is-pad"> </span>');
      }
    }
    rows.push(
      `<div class="hx-row" data-row-off="${off}">` +
      `<span class="hx-off">${off.toString(16).padStart(6, '0')}</span>` +
      `<span class="hx-bytes">${bCells.join('')}</span>` +
      `<span class="hx-ascii">${aCells.join('')}</span>` +
      `</div>`
    );
  }

  const truncNote = total > shown
    ? `<div class="hx-trunc">Showing first ${shown} of ${total} bytes &middot; click Download .bin for full binary</div>`
    : '';

  container.innerHTML = `
    <div class="hx-root">
      <div class="hx-map">${mapHtml}</div>
      <div class="hx-legend">${regions.map((r) => `<span class="hx-leg"><i class="${r.cls}"></i>${r.name} <em>${r.end - r.start}B</em></span>`).join('')}</div>
      <div class="hx-grid" id="hx-grid">${rows.join('')}${truncNote}</div>
      <div class="hx-status" id="hx-status">Hover any byte to inspect offset, region, u8, u32le, u64le</div>
    </div>
  `;

  const grid = container.querySelector('#hx-grid');
  const statusEl = container.querySelector('#hx-status');
  let activeOff = -1;

  function highlightOff(off) {
    if (activeOff === off) return;
    if (activeOff >= 0) {
      grid.querySelectorAll(`[data-off="${activeOff}"]`).forEach((el) => el.classList.remove('is-hi'));
    }
    activeOff = off;
    if (off < 0 || off >= total) return;
    grid.querySelectorAll(`[data-off="${off}"]`).forEach((el) => el.classList.add('is-hi'));
    const reg = regionAt(off);
    const v8 = bytes[off];
    const v32 = off + 4 <= total ? '0x' + u32(bytes, off).toString(16).padStart(8, '0') : '–';
    const v64 = u64hex(bytes, off) || '–';
    statusEl.innerHTML =
      `<strong>0x${off.toString(16).padStart(6, '0')}</strong>` +
      ` &middot; <span class="${reg.cls}" style="padding:0 4px">${reg.name}</span>` +
      ` &middot; u8: <code>0x${v8.toString(16).padStart(2, '0')}</code> (${v8})` +
      ` &middot; u32le: <code>${v32}</code>` +
      ` &middot; u64le: <code>${v64}</code>`;
  }

  grid.addEventListener('mouseover', (e) => {
    const cell = e.target.closest('[data-off]');
    if (cell) highlightOff(Number(cell.dataset.off));
  });

  container.querySelectorAll('[data-jump-off]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const off = Number(btn.dataset.jumpOff);
      const rowOff = off - off % columns;
      const row = grid.querySelector(`[data-row-off="${rowOff}"]`);
      if (row) row.scrollIntoView({ block: 'center', behavior: 'smooth' });
      highlightOff(off);
    });
  });
}
