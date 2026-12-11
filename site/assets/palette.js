// fiatasm.org – Global Cmd+K / '/' Command Palette searching all pages, ISAs, examples, and 1,010 rules.
(function () {
  const trigger = document.getElementById('cmdk-trigger');
  const rootPrefix = (trigger && trigger.dataset.root) || '';

  const backdrop = document.createElement('div');
  backdrop.className = 'cmdk-backdrop';
  backdrop.hidden = true;
  backdrop.innerHTML = `
    <div class="cmdk-dialog" role="dialog" aria-modal="true" aria-label="Command palette">
      <div class="cmdk-input-row">
        <span class="mono" style="color:var(--accent);font-weight:700">&gt;</span>
        <input id="cmdk-input" type="search" placeholder="Search 1,010 rules, 8 ISAs, 13 examples, guides, SPEC..." autocomplete="off">
        <span class="cmdk-kbd">ESC</span>
      </div>
      <div class="cmdk-list" id="cmdk-list"></div>
      <div class="cmdk-foot">
        <span>&uarr;&darr; navigate &middot; &crarr; open</span>
        <span id="cmdk-count">ready</span>
      </div>
    </div>
  `;
  document.body.appendChild(backdrop);

  const input = document.getElementById('cmdk-input');
  const listEl = document.getElementById('cmdk-list');
  const countEl = document.getElementById('cmdk-count');

  let items = null;
  let filtered = [];
  let sel = 0;

  async function loadIndex() {
    if (items) return;
    items = [];
    try {
      const [sRes, rRes] = await Promise.all([
        fetch(`${rootPrefix}search.json`).then((r) => r.ok ? r.json() : []),
        fetch(`${rootPrefix}rules/rules.json`).then((r) => r.ok ? r.json() : { rules: [] }),
      ]);
      for (const s of sRes) {
        items.push({ kind: s.kind, title: s.title, sub: s.sub || '', url: `${rootPrefix}${s.url}` });
      }
      const seenHeads = new Set();
      for (const r of (rRes.rules || [])) {
        const key = `${r.file}:${r.head}`;
        if (seenHeads.has(key)) continue;
        seenHeads.add(key);
        const target = r.isa ? `rules/#${r.isa}:${r.head}` : `rules/?lib=${encodeURIComponent(r.file)}&q=${encodeURIComponent(r.head)}`;
        items.push({
          kind: 'RULE',
          title: `${r.head}${r.pattern ? ' ' + r.pattern : ''}`,
          sub: `${r.file}${r.from ? ' · ' + r.from : ''}`,
          url: `${rootPrefix}${target}`,
        });
      }
    } catch { /* ignore */ }
  }

  function render() {
    const q = input.value.trim().toLowerCase();
    const src = items || [];
    filtered = q
      ? src.filter((x) => `${x.kind} ${x.title} ${x.sub}`.toLowerCase().includes(q)).slice(0, 32)
      : src.slice(0, 18);
    sel = Math.min(sel, Math.max(0, filtered.length - 1));
    countEl.textContent = `${filtered.length} / ${src.length}`;
    listEl.innerHTML = filtered.map((x, i) => `
      <a class="cmdk-item${i === sel ? ' is-sel' : ''}" href="${x.url}" data-ci="${i}">
        <span><span class="badge" style="margin-right:8px">${x.kind}</span>${x.title.replace(/&/g, '&amp;').replace(/</g, '&lt;')}</span>
        <span class="cmdk-sub">${x.sub.replace(/&/g, '&amp;').replace(/</g, '&lt;')}</span>
      </a>
    `).join('') || '<div class="mono" style="padding:14px;color:var(--ink-muted);font-size:12px">No matches.</div>';
  }

  async function open() {
    backdrop.hidden = false;
    input.value = '';
    sel = 0;
    await loadIndex();
    render();
    input.focus();
  }
  function close() { backdrop.hidden = true; }

  if (trigger) trigger.addEventListener('click', open);
  backdrop.addEventListener('click', (e) => { if (e.target === backdrop) close(); });
  input.addEventListener('input', () => { sel = 0; render(); });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { close(); return; }
    if (e.key === 'ArrowDown') { e.preventDefault(); sel = Math.min(filtered.length - 1, sel + 1); render(); }
    if (e.key === 'ArrowUp') { e.preventDefault(); sel = Math.max(0, sel - 1); render(); }
    if (e.key === 'Enter' && filtered[sel]) {
      e.preventDefault();
      const targetUrl = filtered[sel].url;
      close();
      window.location.href = targetUrl;
    }
  });

  document.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (backdrop.hidden) open(); else close();
    } else if (e.key === '/' && backdrop.hidden && !e.metaKey && !e.ctrlKey && !e.altKey) {
      const tag = (document.activeElement && document.activeElement.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || (document.activeElement && document.activeElement.isContentEditable)) return;
      if (document.getElementById('rule-search') || document.getElementById('isa-search')) return;
      e.preventDefault();
      open();
    }
  });
})();
