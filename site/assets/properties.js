// Query parameters identify the declaration, expanded operand variant and case.
(async function () {
  const $ = id => document.getElementById(id);
  const list = $('plist'), panel = $('pdetail'), count = $('pmatches');
  const search = $('pq'), isa = $('pisa'), target = $('ptarget');
  const node = (tag, text) => {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
  };
  const link = (label, url) => Object.assign(node('a', label), {href: url});
  const read = async path => {
    const response = await fetch(path);
    if (!response.ok) throw new Error(path);
    return response.json();
  };
  let index;
  try { index = await read($('explorer').dataset.index || 'index.json'); }
  catch { count.textContent = 'Could not load the index. Reload to retry.'; return; }
  for (const [menu, column] of [[isa, 1], [target, 3]]) {
    for (const value of [...new Set(index.map(r => r[column]))].sort()) {
      menu.add(new Option(value === 'invalid' ? 'Invalid operands' : value, value));
    }
  }

  let active, batch, data, request = 0;
  function detail(entry, variants, variant, number) {
    const [key, arch, head, kind] = entry;
    const test = variants[variant] || variants[0];
    const invalid = kind === 'invalid';
    const row = test.cases[number - 1] || test.cases[0];
    const position = test.cases.indexOf(row) + 1;
    const params = new URLSearchParams({p: key, v: variants.indexOf(test), case: position});
    history.replaceState(null, '', '?' + params);
    panel.replaceChildren(node('small', arch + '  /  ' + kind), node('h2', key));
    const links = node('div', '');
    links.className = 'property-links';
    if (test.file) {
      links.append(link('View rule · ' + head + ' →', '../rules/?' +
        new URLSearchParams({lib: test.file, line: test.line})));
    }
    if (test.result) {
      const {run, commit} = test.result;
      links.append(run === 'local' ? node('span', 'Passed · Local run') :
        link('CI passed · ' + commit.slice(0, 8) + ' →',
          'https://github.com/yrashk/fiatasm/actions/runs/' + run));
    } else {
      links.append(node('span', 'Preview · No verified CI results'));
    }
    panel.append(links);
    if (variants.length > 1) {
      const menu = node('select', '');
      menu.setAttribute('aria-label', 'Operand variant');
      variants.forEach(v => menu.add(new Option(v.key.slice(key.length + 2), v.key)));
      menu.value = test.key;
      menu.onchange = () => detail(entry, variants, menu.selectedIndex, 1);
      panel.append(node('h3', 'Operand variant'), menu);
    }
    if (test.steps) panel.append(node('pre', test.steps.join('\n')));
    if (test.explanation?.length) {
      const explanation = node('div', '');
      explanation.className = 'contract-summary';
      const header = node('div', '');
      header.className = 'explanation-header';
      header.append(node('h3', 'What this checks'));
      if (!invalid && navigator.clipboard) {
        const copy = node('button', 'Copy explanation');
        copy.onclick = async () => {
          try {
            await navigator.clipboard.writeText(test.explanation.join('\n'));
            copy.textContent = 'Copied';
          } catch {
            copy.textContent = 'Select text to copy';
          }
        };
        header.append(copy);
      }
      explanation.append(header);
      let sequence;
      for (const sentence of test.explanation) {
        if (!sentence.startsWith('Run ')) {
          sequence = null;
          explanation.append(node('p', sentence));
          continue;
        }
        if (!sequence) {
          sequence = node('div', '');
          sequence.className = 'instruction-sequence';
          explanation.append(sequence);
        }
        const line = node('p', '');
        line.append(node('strong', 'Run'), ' ', node('code', sentence.slice(4)));
        sequence.append(line);
      }
      panel.append(explanation);
    }
    if (test.text) {
      const code = node('details', '');
      code.append(node('summary', invalid ? 'Extension' : 'Exact contract'), node('pre', test.text));
      panel.append(code);
    }
    const picker = node('div', '');
    picker.className = 'case-picker';
    picker.append(node('h3', invalid ? 'Operand pair' : 'Generated inputs'));
    if (test.cases.length > 1) {
      const menu = node('select', '');
      menu.setAttribute('aria-label', 'Generated case');
      test.cases.forEach((_, i) => menu.add(new Option('Case ' + (i+1) + ' of ' + test.cases.length)));
      menu.selectedIndex = position - 1;
      const move = n => detail(entry, variants, variants.indexOf(test), n);
      menu.onchange = () => move(menu.selectedIndex + 1);
      const prev = node('button', '←'), next = node('button', '→');
      prev.disabled = position === 1;
      next.disabled = position === test.cases.length;
      prev.setAttribute('aria-label', 'Previous case');
      next.setAttribute('aria-label', 'Next case');
      prev.onclick = () => move(position - 1);
      next.onclick = () => move(position + 1);
      picker.append(prev, menu, next);
    }
    panel.append(picker);
    function fields(entries) {
      const dl = node('dl', '');
      for (const [name, value] of entries) dl.append(node('dt', name), node('dd', value));
      panel.append(dl);
    }
    if (row.length) fields(test.names.map((name, i) => [name, row[i]]));
    else panel.append(node('p', 'Fixed instruction · no generated inputs'));
    if (test.instructions) {
      const [fiat, llvm] = test.instructions[position - 1];
      panel.append(node('pre', 'Fiat    ' + fiat + '\nLLVM    ' + llvm));
    }
    if (test.result) {
      const {mode, outcomes} = test.result;
      panel.append(node('h3', 'Case ' + position + ' passed'), node('small', mode));
      const outputs = Object.entries(outcomes[position - 1])
        .filter(([name]) => name !== 'uleb' || test.text.includes('uleb'))
        .map(([name, value]) => [name === '_data' ? 'Bytes' : name, value]);
      if (outputs.length) {
        panel.append(node('h4', invalid ? 'Observed decisions' : 'Outputs and changed values'));
        fields(outputs);
      } else panel.append(node('p', 'Observed values unchanged.'));
    }
    const command = invalid ? 'property_invalid.py --seed 144 --case ' + key.slice(8)
      : 'property_check.py --property ' + test.key + (row.length ? ' --replay ' + row.join(',') : '');
    panel.append(node('h3', 'Replay locally'), node('pre', 'python3 tools/' + command));
  }

  async function select(entry, variant = 0, number = 1) {
    const id = ++request;
    active = entry[0];
    for (const a of list.querySelectorAll('a')) a.setAttribute('aria-current', String(a.dataset.key === active));
    panel.textContent = 'Loading cases…';
    if (batch !== entry[4]) {
      try {
        const part = await read(entry[4] + '.json');
        if (id !== request) return;
        if (!part[active]?.length) throw new Error('Catalog changed');
        batch = entry[4];
        data = part;
      } catch {
        if (id === request) panel.textContent = 'Could not load this version of the cases. Reload the page to get the latest catalog.';
        return;
      }
    }
    detail(entry, data[active], variant, number);
  }

  function filter(params = new URLSearchParams()) {
    const terms = search.value.toLowerCase().trim().split(/\s+/);
    const hits = index.filter(([key, arch, head, kind]) =>
      (!isa.value || isa.value === arch) && (!target.value || target.value === kind) &&
      terms.every(term => (key + ' ' + head).toLowerCase().includes(term)));
    count.textContent = hits.length.toLocaleString() + ' matches';
    list.replaceChildren();
    let start = 0;
    const chosen = hits.find(r => r[0] === params.get('p'));
    if (chosen) hits.unshift(...hits.splice(hits.indexOf(chosen), 1));
    function more() {
      for (const entry of hits.slice(start, start + 80)) {
        const [key, arch, head] = entry;
        const a = link('', '?p=' + encodeURIComponent(key));
        a.dataset.key = key;
        a.append(node('strong', head), node('small', arch + ' · ' + key));
        a.onclick = e => {
          if (e.metaKey || e.ctrlKey || e.shiftKey) return;
          e.preventDefault();
          history.pushState(null, '', a.href);
          select(entry);
        };
        list.append(a);
      }
      start += 80;
      if (start < hits.length) {
        const button = node('button', 'Show more');
        button.onclick = () => { button.remove(); more(); };
        list.append(button);
      }
    }
    more();
    if (!hits.length || (params.has('p') && !chosen)) {
      request++;
      panel.textContent = 'No matching property. Try a different name or target.';
      if (!hits.length) history.replaceState(null, '', location.pathname);
    } else select(hits[0], Number(params.get('v')), Number(params.get('case')));
  }
  function restore() {
    search.value = isa.value = target.value = '';
    const params = new URLSearchParams(location.search);
    if (!params.has('p')) params.set('p', 'opt-x64.quotient');
    filter(params);
  }
  for (const control of [search, isa, target]) control.oninput = () => filter();
  window.addEventListener('popstate', restore);
  restore();
})();
