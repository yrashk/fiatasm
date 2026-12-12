// fiatasm.org/isa/<id>/ – Interactive mnemonic heatmap filtering & claim copy
(function () {
  const input = document.getElementById('isa-search');
  const chips = Array.from(document.querySelectorAll('[data-isa-filter]'));
  const cards = Array.from(document.querySelectorAll('.fam-card'));
  const statusEl = document.getElementById('isa-filter-status');
  if (!cards.length) return;

  let mode = 'all';
  let query = '';

  function update() {
    let shown = 0;
    let total = 0;
    cards.forEach(function (card) {
      const items = Array.from(card.querySelectorAll('.mnem'));
      const family = card.querySelector('summary > div').textContent.toLowerCase();
      let cardShown = 0;
      items.forEach(function (el) {
        total += 1;
        const ok = el.classList.contains('mnem-ok');
        const name = (el.dataset.mnem || el.textContent || '').toLowerCase();
        const matchMode = mode === 'all' || (mode === 'ok' && ok) || (mode === 'miss' && !ok);
        const matchQ = !query || family.includes(query) || name.includes(query);
        const visible = matchMode && matchQ;
        el.hidden = !visible;
        if (visible) {
          cardShown += 1;
          shown += 1;
        }
      });
      card.hidden = cardShown === 0;
      if (query || mode !== 'all') card.open = !card.hidden;
    });
    updateFold();
    if (statusEl) {
      statusEl.textContent = `${shown} / ${total} mnemonics`;
    }
  }

  const fold = document.getElementById('fold-all');
  function updateFold() {
    fold.textContent = cards.some(c => !c.hidden && c.open) ? 'Collapse all' : 'Expand all';
  }
  fold.addEventListener('click', () => {
    const expand = !cards.some(c => !c.hidden && c.open);
    cards.forEach(c => { if (!c.hidden) c.open = expand; });
    updateFold();
  });
  cards.forEach(c => c.addEventListener('toggle', updateFold));

  if (input) {
    input.addEventListener('input', function () {
      query = input.value.trim().toLowerCase();
      update();
    });
  }

  chips.forEach(function (chip) {
    chip.addEventListener('click', function () {
      mode = chip.dataset.isaFilter || 'all';
      chips.forEach((c) => c.classList.toggle('is-on', c === chip));
      update();
    });
  });

  update();
})();
