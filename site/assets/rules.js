// fiatasm.org/rules/ – Interactive Rule Browser over lib/*.fi
(function () {
  const root = document.getElementById('rules-app');
  if (!root) return;

  const dataUrl = root.dataset.json || 'rules.json';
  const repoUrl = root.dataset.repo || 'https://github.com/yrashk/fiatasm';

  const qInput = document.getElementById('rule-search');
  const layerSel = document.getElementById('rule-layer');
  const libSel = document.getElementById('rule-lib');
  const groupSel = document.getElementById('rule-group-mode');
  const statusEl = document.getElementById('rules-status');
  const listEl = document.getElementById('rules-list');
  const chips = Array.from(document.querySelectorAll('[data-rule-chip]'));

  let state = {
    q: '',
    layer: 'all',
    lib: 'all',
    group: 'head',
    flags: new Set(),
    limit: 120,
  };

  let allRules = [];

  function esc(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function applyUrlParams() {
    const params = new URLSearchParams(window.location.search);
    state.line = Number(params.get('line'));
    if (params.get('q')) state.q = params.get('q');
    if (params.get('isa')) state.lib = 'isa:' + params.get('isa');
    if (params.get('lib')) state.lib = params.get('lib');
    if (params.get('layer')) state.layer = params.get('layer');
    if (window.location.hash && window.location.hash.length > 1) {
      const h = decodeURIComponent(window.location.hash.slice(1));
      const parts = h.split(':');
      if (parts.length === 2) {
        const libCandidate = parts[0].includes('/') ? parts[0] : `isa:${parts[0]}`;
        state.lib = libCandidate;
        state.q = parts[1];
      } else {
        state.q = h;
      }
    }
    if (qInput) qInput.value = state.q;
    if (layerSel) layerSel.value = state.layer;
    if (libSel) libSel.value = state.lib;
  }

  function matches(r) {
    if (state.line && r.line !== state.line) return false;
    if (state.layer !== 'all' && r.layer !== state.layer) return false;
    if (state.lib !== 'all' && r.file !== state.lib && 'isa:' + r.isa !== state.lib) return false;
    if (state.flags.has('from') && !r.from) return false;
    if (state.flags.has('says') && !r.says) return false;
    if (state.flags.has('proven') && !r.proven) return false;
    if (state.flags.has('ratchet') && r.arms < 2) return false;
    if (state.flags.has('ghost') && !r.uses_ghost) return false;
    if (state.flags.has('shape') && !r.is_shape) return false;
    if (state.flags.has('guard') && !r.is_guard) return false;
    if (state.q) {
      const needle = state.q.toLowerCase();
      const hay = `${r.head} ${r.pattern} ${r.file} ${r.layer || ''} ${r.from || ''} ${r.says || ''} ${r.proven || ''} ${r.tested || ''} ${(r.properties || []).join(' ')} ${r.body_text || ''} ${(r.resolved || []).join(' ')}`.toLowerCase();
      if (!hay.includes(needle)) return false;
    }
    return true;
  }

  function renderRuleItem(r, rankIdx, totalInGroup) {
    const badges = [];
    if (totalInGroup > 1) {
      badges.push(`<span class="rule-rank" title="Evaluation precedence per SPEC §3.2 (later rules outrank earlier ones)">#${rankIdx + 1} of ${totalInGroup}</span>`);
    }
    if (r.layer === 'optimize') badges.push('<span class="badge badge-accent">overlay</span>');
    if (r.is_shape) badges.push('<span class="badge badge-accent">shape</span>');
    if (r.arms > 1) badges.push(`<span class="badge">${r.arms} | arms</span>`);
    if (r.uses_ghost) badges.push('<span class="badge badge-gold">ghost</span>');
    if (r.is_guard) badges.push('<span class="badge badge-warn">guard</span>');
    if (r.proven) badges.push(`<span class="badge badge-ok">@proven${typeof r.proven === 'string' ? ' ' + esc(r.proven) : ''}</span>`);
    if (r.tested) badges.push(`<span class="badge">@tested ${esc(r.tested)}</span>`);
    for (const property of r.properties || []) {
      badges.push(`<a class="badge" href="../properties/?p=${encodeURIComponent(r.file.split('/').pop().slice(0,-3) + '.' + property)}">@property ${esc(property)}</a>`);
    }
    if (r.cost) badges.push(`<span class="badge">@cost ${esc(r.cost)}</span>`);
    if (r.resolved) badges.push('<span class="badge badge-ok">resolved meanings</span>');
    if (r.meaning) badges.push('<span class="badge badge-ok">means</span>');
    if (r.from) badges.push(`<span class="badge badge-gold">@from ${esc(r.from)}</span>`);

    const ghLink = `${repoUrl}/blob/master/${r.file}#L${r.line}`;
    const saysHtml = r.says ? `<div class="rule-says">@says ${esc(r.says)}</div>` : '';
    const bodyHtml = r.body_html ? `<pre class="rule-body"><code>${r.body_html}</code></pre>` : '';

    return `
      <div class="rule-item">
        <div class="rule-item-top">
          <div class="rule-sig">${esc(r.head)}${r.pattern ? ' ' + esc(r.pattern) : ''}</div>
          <div class="rule-meta">
            ${badges.join('')}
            <a class="badge" href="${ghLink}" target="_blank" rel="noopener">${esc(r.file)}:${r.line}</a>
          </div>
        </div>
        ${saysHtml}
        ${bodyHtml}
        ${r.resolved ? `<details open><summary>Resolved operands · <a href="../guides/llvm/#resolved-meanings">execution profile</a></summary>${r.resolved.map(m => `<pre class="rule-body"><code>${esc(m)}</code></pre>`).join('')}</details>` : ''}
        ${r.meaning ? `<pre class="rule-body"><code>${esc(r.meaning)}</code></pre>` : ''}
      </div>
    `;
  }

  function render() {
    const filtered = allRules.filter(matches);
    // Keep exact instruction names ahead of references in comments and bodies.
    if (state.q) {
      const needle = state.q.toLowerCase();
      const priority = r => r.head.toLowerCase() === needle ? (r.layer === 'native' ? 2 : 1) : 0;
      filtered.sort((a, b) => priority(b) - priority(a));
    }
    if (statusEl) {
      statusEl.textContent = `${filtered.length} / ${allRules.length} rules`;
    }

    if (!filtered.length) {
      listEl.innerHTML = '<div class="card"><p class="mono">No rules match the current filter.</p></div>';
      return;
    }

    if (state.group === 'flat') {
      const slice = filtered.slice(0, state.limit);
      let html = `<div class="rule-group">${slice.map((r) => renderRuleItem(r, 0, 1)).join('')}</div>`;
      if (filtered.length > state.limit) {
        html += `<button type="button" class="btn btn-sm" id="rules-more">Show more (${filtered.length - state.limit} remaining)</button>`;
      }
      listEl.innerHTML = html;
      bindMore();
      return;
    }

    // Group by (file, head), displaying rules in precedence order (highest priority / latest line first per SPEC §3.2)
    const groups = new Map();
    for (const r of filtered) {
      const key = `${r.file}::${r.head}`;
      if (!groups.has(key)) groups.set(key, { file: r.file, head: r.head, layer: r.layer, isa: r.isa, items: [] });
      groups.get(key).items.push(r);
    }

    const groupList = Array.from(groups.values());
    const slice = groupList.slice(0, state.limit);
    let html = slice.map((g) => {
      // Later rules win (SPEC §3.2) -> sort descending by line number
      const ordered = g.items.slice().sort((a, b) => b.line - a.line);
      const isaLink = g.isa ? `<a class="badge badge-ok" href="../isa/${encodeURIComponent(g.isa)}/">ISA: ${esc(g.isa)}</a>` : '';
      return `
        <section class="rule-group">
          <div class="rule-group-head">
            <div>
              <span class="rule-head-name">${esc(g.head)}</span>
              <span class="badge">${esc(g.file)}</span>
            </div>
            <div class="rule-meta">
              ${isaLink}
              <span class="badge">${ordered.length} ${ordered.length === 1 ? 'form' : 'forms'}</span>
            </div>
          </div>
          ${ordered.map((r, i) => renderRuleItem(r, i, ordered.length)).join('')}
        </section>
      `;
    }).join('');

    if (groupList.length > state.limit) {
      html += `<button type="button" class="btn btn-sm" id="rules-more">Show more (${groupList.length - state.limit} groups remaining)</button>`;
    }
    listEl.innerHTML = html;
    bindMore();
  }

  function bindMore() {
    const btn = document.getElementById('rules-more');
    if (btn) {
      btn.addEventListener('click', function () {
        state.limit += 150;
        render();
      });
    }
  }

  if (qInput) {
    qInput.addEventListener('input', function () {
      state.line = 0;
      state.q = qInput.value.trim();
      state.limit = 120;
      render();
    });
  }
  if (layerSel) {
    layerSel.addEventListener('change', function () {
      state.layer = layerSel.value;
      state.line = 0;
      state.limit = 120;
      render();
    });
  }
  if (libSel) {
    libSel.addEventListener('change', function () {
      state.lib = libSel.value;
      state.line = 0;
      state.limit = 120;
      render();
    });
  }
  if (groupSel) {
    groupSel.addEventListener('change', function () {
      state.group = groupSel.value;
      state.limit = 120;
      render();
    });
  }
  chips.forEach(function (chip) {
    chip.addEventListener('click', function () {
      const f = chip.dataset.ruleChip;
      if (state.flags.has(f)) {
        state.flags.delete(f);
        chip.classList.remove('is-on');
      } else {
        state.flags.add(f);
        chip.classList.add('is-on');
      }
      state.limit = 120;
      render();
    });
  });

  document.getElementById("reset-rules").addEventListener("click", () => {
    qInput.value = state.q = "";
    layerSel.value = state.layer = "all";
    libSel.value = state.lib = "all";
    state.line = 0;
    groupSel.value = state.group = "head";
    chips.forEach(c => c.classList.remove("is-on"));
    state.flags.clear();
    state.limit = 120;
    history.replaceState(null, "", location.pathname);
    render();
  });

  window.addEventListener('hashchange', function () {
    applyUrlParams();
    state.limit = 120;
    render();
  });

  applyUrlParams();
  fetch(dataUrl)
    .then((r) => r.json())
    .then((data) => {
      allRules = data.rules || [];
      render();
    })
    .catch((err) => {
      if (statusEl) statusEl.textContent = `failed to load rules.json: ${err}`;
    });
})();
