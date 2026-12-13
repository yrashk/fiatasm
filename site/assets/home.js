// fiatasm.org Home interactive instruments:
// 1. Live Hero Decree Instrument with real CPU-manual bit-field diagrams & byte-to-rule cross-highlighting
// 2. Interactive --why Byte X-Ray hex ribbon
// 3. Interactive A=B=C 9-Route Cross-Build Circuit Matrix
(function () {
  // ---- 1. Live Hero Decree Instrument ----
  const inst = document.getElementById('decree-instrument');
  if (inst) {
    const REGS_X64 = [['rax', 0], ['rcx', 1], ['rdx', 2], ['rbx', 3], ['rsi', 6], ['rdi', 7], ['r8', 8], ['r9', 9]];
    const REGS_A64 = [['x0', 0], ['x1', 1], ['x2', 2], ['x3', 3], ['x4', 4], ['x8', 8], ['x19', 19]];
    const REGS_RV = [['a0', 10], ['a1', 11], ['a2', 12], ['t0', 5], ['s0', 8]];

    const hex2 = (b) => (b & 0xff).toString(16).padStart(2, '0');
    const bin = (v, w) => (v >>> 0).toString(2).padStart(w, '0');

    const MODES = {
      x64: {
        file: 'lib/x64.fi',
        from: 'Intel SDM Vol. 2A, ADD – Add (REX.W + 01 /r)',
        regs: REGS_X64,
        ruleLines: [
          'rule add d:reg, s:reg => x.rr 0x01, s, d',
          'rule x.rr op, r, b => emit 1, 0x48|((r>>3)<<2)|(b>>3), op, 0xC0|((r&7)<<3)|(b&7)',
        ],
        encode(d, s) {
          const dn = REGS_X64[d][1], sn = REGS_X64[s][1];
          const rex = 0x48 | ((sn >> 3) << 2) | (dn >> 3);
          const modrm = 0xC0 | ((sn & 7) << 3) | (dn & 7);
          return {
            asm: `add ${REGS_X64[d][0]}, ${REGS_X64[s][0]}`,
            bytes: [
              { hx: hex2(rex), line: 1, label: 'REX.W' },
              { hx: '01', line: 0, label: 'OPCODE' },
              { hx: hex2(modrm), line: 1, label: 'ModRM' },
            ],
            fields: [
              { bits: '7..4', name: '0100', val: '0100', line: 1 },
              { bits: '3:W', name: 'W', val: '1', line: 1 },
              { bits: '2:R', name: 'R', val: String(sn >> 3), line: 1 },
              { bits: '0:B', name: 'B', val: String(dn >> 3), line: 1 },
              { bits: '7..0', name: 'OP', val: '0x01', line: 0 },
              { bits: '7..6', name: 'MOD', val: '11', line: 1 },
              { bits: '5..3', name: 'REG', val: bin(sn & 7, 3), line: 1 },
              { bits: '2..0', name: 'R/M', val: bin(dn & 7, 3), line: 1 },
            ],
          };
        },
      },
      a64: {
        file: 'lib/a64.fi',
        from: 'ARM DDI 0487 C6.2.5, ADD (shifted register)',
        regs: REGS_A64,
        ruleLines: [
          'rule add d:reg, n:reg, m:reg =>',
          '    emit 4, 0x8B000000 | (m << 16) | (n << 5) | d',
          'end',
        ],
        encode(d, s) {
          const dn = REGS_A64[d][1], sn = REGS_A64[s][1];
          const w = (0x8B000000 | (sn << 16) | (dn << 5) | dn) >>> 0;
          return {
            asm: `add ${REGS_A64[d][0]}, ${REGS_A64[d][0]}, ${REGS_A64[s][0]}`,
            bytes: [0, 8, 16, 24].map((sh, idx) => ({ hx: hex2(w >>> sh), line: 1, label: `B${idx}` })),
            fields: [
              { bits: '31', name: 'sf', val: '1', line: 1 },
              { bits: '30..24', name: '0001011', val: '0001011', line: 1 },
              { bits: '23..21', name: 'sh', val: '000', line: 1 },
              { bits: '20..16', name: 'Rm', val: bin(sn, 5), line: 1 },
              { bits: '15..10', name: 'imm6', val: '000000', line: 1 },
              { bits: '9..5', name: 'Rn', val: bin(dn, 5), line: 1 },
              { bits: '4..0', name: 'Rd', val: bin(dn, 5), line: 1 },
            ],
          };
        },
      },
      rv64: {
        file: 'lib/rv64.fi',
        from: 'RISC-V Unprivileged ISA, RV64I ADD (R-type)',
        regs: REGS_RV,
        ruleLines: [
          'rule add d:reg, s1:reg, s2:reg =>',
          '    emit 4, 0x33 | (d << 7) | (s1 << 15) | (s2 << 20)',
          'end',
        ],
        encode(d, s) {
          const dn = REGS_RV[d][1], sn = REGS_RV[s][1];
          const w = (0x33 | (dn << 7) | (dn << 15) | (sn << 20)) >>> 0;
          return {
            asm: `add ${REGS_RV[d][0]}, ${REGS_RV[d][0]}, ${REGS_RV[s][0]}`,
            bytes: [0, 8, 16, 24].map((sh, idx) => ({ hx: hex2(w >>> sh), line: 1, label: `B${idx}` })),
            fields: [
              { bits: '31..25', name: 'funct7', val: '0000000', line: 1 },
              { bits: '24..20', name: 'rs2', val: bin(sn, 5), line: 1 },
              { bits: '19..15', name: 'rs1', val: bin(dn, 5), line: 1 },
              { bits: '14..12', name: 'f3', val: '000', line: 1 },
              { bits: '11..7', name: 'rd', val: bin(dn, 5), line: 1 },
              { bits: '6..0', name: 'opcode', val: '0110011', line: 1 },
            ],
          };
        },
      },
    };

    let curMode = 'x64';
    const dSel = document.getElementById('di-dst');
    const sSel = document.getElementById('di-src');
    const fromEl = document.getElementById('di-from');
    const codeEl = document.getElementById('di-code');
    const bfRowEl = document.getElementById('di-bf');
    const asmEl = document.getElementById('di-asm');
    const bytesEl = document.getElementById('di-bytes');

    function populateRegs() {
      const m = MODES[curMode];
      const opts = m.regs.map((r, i) => `<option value="${i}">${r[0]}</option>`).join('');
      dSel.innerHTML = opts;
      sSel.innerHTML = opts;
      // Match the portable add r0, r1 example above.
      dSel.value = curMode === 'x64' ? '5' : '0';
      sSel.value = curMode === 'x64' ? '4' : '1';
    }

    function renderInstrument() {
      const m = MODES[curMode];
      const enc = m.encode(Number(dSel.value) || 0, Number(sSel.value) || 0);
      fromEl.textContent = `@from "${m.from}"  (${m.file})`;
      asmEl.textContent = enc.asm;
      codeEl.innerHTML = m.ruleLines.map((ln, idx) => `<span class="rule-line" data-rline="${idx}">${ln.replace(/&/g, '&amp;').replace(/</g, '&lt;')}</span>`).join('');
      bfRowEl.innerHTML = enc.fields.map((f) =>
        `<div class="bf-cell" data-rline="${f.line}"><span class="bf-bits">${f.bits}</span><span class="bf-name">${f.name}</span><span class="bf-val">${f.val}</span></div>`
      ).join('');
      bytesEl.innerHTML = enc.bytes.map((b) =>
        `<button type="button" class="byte-chip" data-rline="${b.line}" aria-label="${b.label} ${b.hx}">
          <small>${b.label}</small>${b.hx}
          <span class="bits">${[...bin(parseInt(b.hx, 16), 8)].map(bit => `<i class="bit-${bit}">${bit}</i>`).join('')}</span>
        </button>`
      ).join('');

      const light = (ln) => {
        inst.querySelectorAll('[data-rline]').forEach((el) => el.classList.toggle('is-lit', ln !== null && Number(el.dataset.rline) === ln));
      };
      inst.querySelectorAll('.byte-chip, .bf-cell').forEach((el) => {
        el.addEventListener('focus', () => light(Number(el.dataset.rline)));
        el.addEventListener('blur', () => light(null));
        el.addEventListener('mouseenter', () => light(Number(el.dataset.rline)));
        el.addEventListener('mouseleave', () => light(null));
      });
    }

    inst.querySelectorAll('[data-di-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        curMode = btn.dataset.diMode;
        inst.querySelectorAll('[data-di-mode]').forEach((b) => b.setAttribute('aria-pressed', b === btn));
        populateRegs();
        renderInstrument();
      });
    });
    dSel.addEventListener('change', renderInstrument);
    sSel.addEventListener('change', renderInstrument);
    populateRegs();
    renderInstrument();
  }

  // ---- 2. Interactive --why Byte X-Ray ----
  const xray = document.getElementById('xray-panel');
  if (xray) {
    const XRAY_DATA = [
      { off: '0x00', bytes: '48 c7 c0 2a 00 00 00', asm: 'mov rax, 42', native: 'lib/x64.fi :: rule mov d:reg, v (imm32 arm)', lira: 'set r6, 42', from: 'Intel SDM Vol. 2B, MOV – Move (REX.W + C7 /0 id)', evidence: 'Symbolic immediate-move proof', link: 'rules/#x64:mov' },
      { off: '0x07', bytes: '48 01 c8', asm: 'add rax, rcx', native: 'lib/x64.fi :: rule add d:reg, s:reg', lira: 'add r6, r3', from: 'Intel SDM Vol. 2A, ADD – Add (REX.W + 01 /r)', evidence: 'Register-pair proof', link: 'rules/#x64:add' },
      { off: '0x0a', bytes: '48 8b 41 00', asm: 'mov rax, [rcx + 0]', native: 'lib/x64.fi :: rule mov d:reg, [b:reg + disp] (disp8 arm)', lira: 'ld r6, [r3 + 0]', from: 'Intel SDM Vol. 2B, MOV – ModRM disp8', evidence: 'Proof at the displayed offset', link: 'rules/#x64:mov' },
      { off: '0x0e', bytes: 'eb f0', asm: 'jmp .loop', native: 'lib/x64.fi :: rule jmp t (short rel8 ratchet arm)', lira: 'jmp .loop', from: 'Intel SDM Vol. 2A, JMP – Jump (EB cb)', evidence: 'Short branch encoding', link: 'rules/#x64:jmp' },
      { off: '0x10', bytes: 'c3', asm: 'ret', native: 'lib/x64.fi :: rule ret', lira: 'return', from: 'Intel SDM Vol. 2B, RET – Return (C3)', evidence: 'Return equivalence proof', link: 'rules/#x64:ret' },
    ];
    const rib = document.getElementById('xray-ribbon');
    const tr = document.getElementById('xray-trace');

    function showXray(idx) {
      const x = XRAY_DATA[idx];
      rib.querySelectorAll('.xray-grp').forEach((b, i) => b.setAttribute('aria-pressed', i === idx));
      tr.innerHTML = `
        <div class="xray-step"><div class="xray-step-k">Instruction</div><div class="xray-step-v">${x.off}: ${x.asm}</div></div>
        <div class="xray-step"><div class="xray-step-k">Lira → x86-64</div><div class="xray-step-v">${x.lira}<br><a href="${x.link}">${x.native}</a></div></div>
        <div class="xray-step"><div class="xray-step-k">Manual</div><div class="xray-step-v" style="color:var(--gold)">${x.from}</div></div>
        <div class="xray-step"><div class="xray-step-k">Verification</div><div class="xray-step-v"><a href="verification/#lira-lowering-verification">${x.evidence}</a></div></div>
      `;
    }

    rib.innerHTML = XRAY_DATA.map((x, i) =>
      `<button type="button" class="xray-grp" data-xidx="${i}"><span class="xray-off">${x.off}</span><span>${x.bytes}</span><strong>${x.asm}</strong></button>`
    ).join('');
    rib.querySelectorAll('.xray-grp').forEach((btn) => {
      btn.addEventListener('click', () => showXray(Number(btn.dataset.xidx)));
    });
    showXray(0);
  }

  // ---- 3. Interactive Cross-Build Circuit Matrix ----
  const circ = document.getElementById('circuit-panel');
  if (circ) {
    const ROUTES = {
      'x64': ['fiat-x64', 'fiat-a64', 'fiat-rv64', 'fiat-macos-arm64', 'fiat.wasm'],
      'a64': ['fiat-x64', 'fiat-a64', 'fiat-rv64', 'fiat-macos-arm64'],
      'rv64': ['fiat-x64', 'fiat-a64', 'fiat-rv64', 'fiat-macos-arm64'],
      'macos': ['fiat-x64', 'fiat-a64', 'fiat-rv64', 'fiat-macos-arm64'],
      'wasm': ['fiat-x64', 'fiat.wasm'],
    };
    function selectHost(h) {
      const ok = new Set(ROUTES[h] || []);
      const start = 30 + Object.keys(ROUTES).indexOf(h) * 60;
      const routes = circ.querySelector('.routes');
      routes.replaceChildren();
      // Five equal-height rows in the SVG and both lists.
      circ.querySelectorAll('[data-ctarget]').forEach((target, i) => {
        if (!ok.has(target.dataset.ctarget)) return;
        const end = 30 + i * 60;
        const curve = document.createElementNS(routes.namespaceURI, 'path');
        curve.setAttribute('d', `M0 ${start} H44 C165 ${start} 155 ${end} 276 ${end} H320`);
        routes.append(curve);
      });
      circ.querySelectorAll('[data-chost]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.chost === h));
      circ.querySelectorAll('[data-ctarget]').forEach((t) => {
        const hit = ok.has(t.dataset.ctarget);
        t.classList.toggle('is-lit', hit);
        t.classList.toggle('is-dim', !hit);
      });
    }
    circ.querySelectorAll('[data-chost]').forEach((b) => {
      b.addEventListener('click', () => selectHost(b.dataset.chost));
    });
    selectHost('x64');
  }
})();
