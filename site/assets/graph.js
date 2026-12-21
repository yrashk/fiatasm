// fiatasm.org/issues/ – Interactive D3 force-directed Issue & PR dependency graph
// Adapted from yrashk/ycxx's graph.js for yrashk/fiatasm and Obsidian Mint tokens.
(function () {
  const wrap = document.getElementById('gwrap');
  if (!wrap || typeof d3 === 'undefined') return;

  const $ = (id) => document.getElementById(id);
  const cv = $('gcanvas');
  const ctx = cv.getContext('2d');
  const hint = $('ghint');
  const tip = $('gtip');
  const pinBox = $('gpin');

  const esc = (s) => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

  const FAM = {
    core: ['core', 'spec', 'resident', 'network'],
    isa: ['isa', 'gpu', 'wasm'],
    lib: ['lib', 'formats'],
    tools: ['tools', 'test'],
  };
  const FAMN = {
    core: 'Core, spec & daemon',
    isa: 'ISAs, GPU & Wasm',
    lib: 'Libraries & formats',
    tools: 'Tools, REPL & tests',
    none: 'No area',
  };
  const FAMC = ['#E05A47', '#3FB984', '#D4AE5E', '#60A5FA'];
  const famOf = (n) => {
    for (const [k, v] of Object.entries(FAM)) {
      if ((n.areas || []).some((a) => v.includes(a))) return k;
    }
    return 'none';
  };
  const css = (k) => getComputedStyle(document.documentElement).getPropertyValue(k).trim();

  fetch(wrap.dataset.src)
    .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then(start)
    .catch((e) => {
      if (hint) hint.textContent = `Graph data unavailable (${e.message}) – run tools/site/build --fetch`;
    });

  function start(G) {
    const nodes = (G.nodes || []).map((n) => ({ ...n, fam: famOf(n), deg: 0 }));
    if (!nodes.length) {
      if (hint) hint.textContent = 'Offline build – run tools/site/build --fetch to populate the live issue/PR graph.';
      return;
    }
    const byN = new Map(nodes.map((n) => [n.n, n]));
    const links = (G.edges || [])
      .map(([a, b, k]) => ({ source: byN.get(a), target: byN.get(b), k }))
      .filter((l) => l.source && l.target);

    links.forEach((l) => { l.source.deg++; l.target.deg++; });
    const nb = new Map(nodes.map((n) => [n, new Set()]));
    links.forEach((l) => { nb.get(l.source).add(l.target); nb.get(l.target).add(l.source); });

    const REL = [
      ['closes', true, 'Closes'],
      ['closes', false, 'Closed by'],
      ['sub', true, 'Sub-issues'],
      ['sub', false, 'Parent'],
      ['mention', true, 'Mentions'],
      ['mention', false, 'Mentioned by'],
    ];
    const rel = new Map(nodes.map((n) => [n, REL.map(() => [])]));
    links.forEach((l) => REL.forEach(([kind, out], i) => {
      if (l.k !== kind) return;
      rel.get(out ? l.source : l.target)[i].push(out ? l.target : l.source);
    }));

    const url = (n) => `https://github.com/yrashk/fiatasm/${n.pr ? 'pull' : 'issues'}/${n.n}`;
    const areas = [...new Set(nodes.flatMap((n) => n.areas || []))].sort();
    $('ga').insertAdjacentHTML('beforeend', areas.map((a) => `<option value="${esc(a)}">${esc(a)}</option>`).join(''));

    let W = 0, H = 0, dpr = 1, k = 1.0, tx = 0, ty = 0;
    let hover = null, pin = null, pal = {}, vis = new Set();

    const linkOn = (l) => $('l-' + l.k).checked;
    function base(n) {
      if (n.pr) { if (!$('g-pr').checked) return false; }
      else if (n.status === 'closed' ? !$('g-closed').checked : !$('g-open').checked) return false;
      const a = $('ga').value;
      return !(a && !(n.areas || []).includes(a));
    }
    function refilter() {
      const b = new Set(nodes.filter(base));
      if ($('g-iso').checked) { vis = b; return; }
      vis = new Set();
      for (const l of links) {
        if (linkOn(l) && b.has(l.source) && b.has(l.target)) { vis.add(l.source); vis.add(l.target); }
      }
    }

    const key = (n) => ({ status: n.status, area: n.fam, kind: n.kind || '' })[pal.mode];
    function palette() {
      const p = {
        ink: css('--ink') || '#ECEEEB',
        muted: css('--ink-dim') || '#666E68',
        border: css('--border') || '#262A27',
        accent: css('--accent') || '#E05A47',
        gold: css('--gold') || '#D4AE5E',
        ok: css('--ok') || '#3FB984',
        warn: css('--warn') || '#E29B3B',
      };
      const mode = $('gc').value;
      const map = {}, names = {};
      if (mode === 'status') {
        Object.assign(map, { open: p.ok, claimed: p.gold, 'needs-decision': p.accent, 'pr-open': '#60A5FA', merged: '#A78BFA', closed: p.muted });
        Object.assign(names, { open: 'open issue', claimed: 'status:claimed', 'needs-decision': 'status:needs-decision', 'pr-open': 'open PR', merged: 'merged PR', closed: 'closed' });
      } else if (mode === 'area') {
        Object.keys(FAM).forEach((f, i) => { map[f] = FAMC[i]; names[f] = FAMN[f]; });
        map.none = p.muted; names.none = FAMN.none;
      } else {
        Object.assign(map, { bug: p.accent, feature: p.ok, epic: p.gold, test: '#60A5FA', '': p.muted });
        Object.assign(names, { bug: 'bug', feature: 'kind:feature', epic: 'kind:epic', test: 'kind:test', '': 'other' });
      }
      return { ...p, map, names, mode };
    }

    function legend() {
      const c = {};
      for (const n of vis) { const x = key(n); c[x] = (c[x] || 0) + 1; }
      $('glegend').innerHTML = Object.keys(pal.map).filter((x) => c[x]).map((x) =>
        `<div><i style="background:${pal.map[x]}"></i>${esc(pal.names[x])}<em>${c[x]}</em></div>`
      ).join('');
      $('gcount').textContent = `${vis.size} / ${nodes.length}`;
    }

    const linkR = (n) => Math.min(18, 4 + Math.sqrt(n.deg) * 2.2 + (n.kind === 'epic' ? 3 : 0));
    const prR = (n) => {
      const lines = n.lines ? (n.lines[0] + n.lines[1]) : 0;
      const commits = n.commits || 0;
      const files = n.files || 0;
      if (!lines && !commits && !files) return 0;
      const score =
        Math.log10(1 + lines) * 0.45 +
        Math.log10(1 + commits) * 0.75 +
        Math.log10(1 + files) * 0.40;
      return Math.min(28, Math.max(4, 3.5 + Math.pow(score, 1.8)));
    };
    const r = (n) => {
      const mode = $('gs').value;
      if (mode === 'links') return linkR(n);
      if (mode === 'size') return n.pr ? Math.max(linkR(n), prR(n)) : linkR(n);
      if (n.pr) {
        const pr = prR(n);
        if (pr) return pr;
      }
      const sz = (n.text || 200) / 15;
      return Math.min(18, Math.max(4, 3.5 + 0.65 * Math.sqrt(sz / 10)));
    };

    const sim = d3.forceSimulation(nodes)
      .force('link', d3.forceLink(links).distance((l) => l.k === 'mention' ? 52 : 34).strength((l) => l.k === 'mention' ? 0.25 : 0.7))
      .force('charge', d3.forceManyBody().strength(-55).distanceMax(320))
      .force('x', d3.forceX().strength(0.06))
      .force('y', d3.forceY().strength(0.06))
      .force('collide', d3.forceCollide((n) => r(n) + 3))
      .alphaDecay(0.03)
      .on('tick', draw)
      .on('end', () => { hint.textContent = 'drag to pan · wheel to zoom · click node to inspect'; });

    function resize() {
      const b = wrap.getBoundingClientRect();
      dpr = window.devicePixelRatio || 1;
      W = b.width; H = b.height;
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
      draw();
    }

    const qStr = () => $('gq').value.trim().replace(/^#/, '').toLowerCase();

    function draw() {
      if (!W) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      ctx.save();
      ctx.translate(W / 2 + tx, H / 2 + ty);
      ctx.scale(k, k);

      const focus = pin || hover;
      const fset = focus ? nb.get(focus) : null;
      const q = qStr();

      for (const l of links) {
        if (!linkOn(l) || !vis.has(l.source) || !vis.has(l.target)) continue;
        const hi = focus && (l.source === focus || l.target === focus);
        ctx.strokeStyle = hi ? pal.ink : (l.k === 'closes' ? pal.gold : l.k === 'sub' ? pal.ok : pal.border);
        ctx.globalAlpha = focus ? (hi ? 0.85 : 0.08) : (l.k === 'mention' ? 0.45 : 0.75);
        ctx.lineWidth = (hi ? 1.8 : (l.k === 'mention' ? 0.8 : 1.3)) / k;
        ctx.beginPath();
        ctx.moveTo(l.source.x, l.source.y);
        ctx.lineTo(l.target.x, l.target.y);
        ctx.stroke();
      }

      for (const n of nodes) {
        if (!vis.has(n)) continue;
        const qHit = q && (String(n.n) === q || (n.title || '').toLowerCase().includes(q));
        const hi = q ? qHit : !focus || n === focus || fset.has(n);
        const rad = r(n);
        ctx.globalAlpha = hi ? 1 : 0.16;
        ctx.fillStyle = pal.map[key(n)] || pal.muted;
        ctx.beginPath();
        if (n.pr) {
          ctx.rect(n.x - rad, n.y - rad, rad * 2, rad * 2);
        } else {
          ctx.arc(n.x, n.y, rad, 0, Math.PI * 2);
        }
        ctx.fill();
        if (n === focus || qHit) {
          ctx.strokeStyle = pal.ink;
          ctx.lineWidth = 2 / k;
          ctx.stroke();
        }
        if (k >= 0.85 || n === focus || qHit || n.kind === 'epic' || rad >= 13) {
          ctx.fillStyle = pal.ink;
          ctx.font = `${Math.max(9, 10.5 / k)}px monospace`;
          ctx.fillText(`#${n.n}`, n.x + rad + 3 / k, n.y + 3 / k);
        }
      }
      ctx.restore();
    }

    function pick(clientX, clientY) {
      const b = cv.getBoundingClientRect();
      const wx = (clientX - b.left - W / 2 - tx) / k;
      const wy = (clientY - b.top - H / 2 - ty) / k;
      let best = null, bestD = Infinity;
      for (const n of vis) {
        const dx = n.x - wx, dy = n.y - wy;
        const d = Math.hypot(dx, dy);
        if (d <= r(n) + 6 / k && d < bestD) { best = n; bestD = d; }
      }
      return best;
    }

    const fmtInt = (v) => Number(v || 0).toLocaleString('en-US');
    const prStatsText = (n) => {
      if (!n.pr || (!n.lines && !n.commits && !n.files)) return '';
      const parts = [];
      if (n.lines) parts.push(`+${fmtInt(n.lines[0])} / -${fmtInt(n.lines[1])}`);
      if (n.commits) parts.push(`${fmtInt(n.commits)} commit${n.commits === 1 ? '' : 's'}`);
      if (n.files) parts.push(`${fmtInt(n.files)} file${n.files === 1 ? '' : 's'}`);
      return parts.join(' \u00b7 ');
    };

    function renderPin(n) {
      if (!n) { pinBox.hidden = true; return; }
      const rels = rel.get(n);
      const groupsHtml = REL.map(([, , label], i) => {
        if (!rels[i].length) return '';
        const btns = rels[i].map((t) =>
          `<button type="button" class="graph-rel-item" data-jump="${t.n}">#${t.n} ${esc(t.title)}</button>`
        ).join('');
        return `<div class="graph-rel-group"><div class="graph-rel-title">${label} (${rels[i].length})</div>${btns}</div>`;
      }).join('');

      const badges = [
        `<span class="badge">${n.pr ? 'PR' : 'Issue'} #${n.n}</span>`,
        `<span class="badge badge-gold">${esc(n.status)}</span>`,
        ...(n.areas || []).map((a) => `<span class="badge">area:${esc(a)}</span>`),
      ].join(' ');
      const stats = prStatsText(n);

      pinBox.innerHTML = `
        <div class="graph-pin-head">
          <div>${badges}</div>
          <button type="button" class="copy-mini" id="gpin-close">&times;</button>
        </div>
        <h3>${esc(n.title)}</h3>
        <div style="margin-bottom:10px">
          <a class="btn btn-primary btn-sm" href="${url(n)}" target="_blank" rel="noopener">Open on GitHub &rarr;</a>
        </div>
        <div class="mono" style="font-size:11px;color:var(--ink-muted)">
          Created: ${esc((n.created || '').slice(0, 10))} &middot; Links: ${n.deg}
          ${stats ? `<div style="margin-top:4px">${esc(stats)}</div>` : ''}
        </div>
        ${groupsHtml || '<p class="mono" style="font-size:11.5px;color:var(--ink-dim);margin-top:12px">No cross-references recorded.</p>'}
      `;
      pinBox.hidden = false;
      $('gpin-close').addEventListener('click', () => { pin = null; renderPin(null); draw(); });
      pinBox.querySelectorAll('[data-jump]').forEach((b) => {
        b.addEventListener('click', () => {
          const t = byN.get(Number(b.dataset.jump));
          if (t) { pin = t; tx = -t.x * k; ty = -t.y * k; renderPin(t); draw(); }
        });
      });
    }

    let dragging = false, moved = false, sx = 0, sy = 0;
    cv.addEventListener('mousedown', (e) => { dragging = true; moved = false; sx = e.clientX; sy = e.clientY; });
    window.addEventListener('mouseup', () => { dragging = false; });
    cv.addEventListener('mousemove', (e) => {
      if (dragging) {
        const dx = e.clientX - sx, dy = e.clientY - sy;
        if (Math.abs(dx) + Math.abs(dy) > 2) moved = true;
        tx += dx; ty += dy; sx = e.clientX; sy = e.clientY;
        draw();
        return;
      }
      const hit = pick(e.clientX, e.clientY);
      if (hit !== hover) { hover = hit; draw(); }
      if (hit) {
        const b = wrap.getBoundingClientRect();
        tip.hidden = false;
        tip.style.left = Math.min(b.width - 280, Math.max(8, e.clientX - b.left + 14)) + 'px';
        tip.style.top = Math.min(b.height - 80, Math.max(8, e.clientY - b.top + 14)) + 'px';
        const stats = prStatsText(hit);
        const meta = [hit.pr ? 'PR' : 'Issue', hit.status, `${hit.deg} link${hit.deg === 1 ? '' : 's'}`];
        if (stats) meta.push(stats);
        tip.innerHTML = `<strong>#${hit.n} ${esc(hit.title)}</strong><div class="graph-tip-meta">${esc(meta.join(' \u00b7 '))}</div>`;
      } else {
        tip.hidden = true;
      }
    });
    cv.addEventListener('click', (e) => {
      if (moved) return;
      pin = pick(e.clientX, e.clientY);
      renderPin(pin);
      draw();
    });
    function zoom(factor) {
      k = Math.min(4, Math.max(0.25, k * factor));
      draw();
    }
    $('g-in').addEventListener('click', () => zoom(1.3));
    $('g-out').addEventListener('click', () => zoom(1 / 1.3));
    cv.addEventListener('wheel', (e) => {
      e.preventDefault();
      zoom(e.deltaY < 0 ? 1.12 : 1 / 1.12);
    }, { passive: false });

    function refresh() {
      pal = palette();
      refilter();
      legend();
      draw();
    }

    ['g-open', 'g-closed', 'g-pr', 'g-iso', 'l-closes', 'l-sub', 'l-mention', 'ga', 'gc', 'gs', 'gq'].forEach((id) => {
      const el = $(id);
      if (el) el.addEventListener(el.tagName === 'INPUT' && el.type === 'search' ? 'input' : 'change', refresh);
    });
    const gsEl = $('gs');
    if (gsEl) {
      gsEl.addEventListener('change', () => {
        sim.force('collide', d3.forceCollide((n) => r(n) + 3));
        sim.alpha(0.35).restart();
      });
    }

    const resetBtn = $('greset');
    if (resetBtn) resetBtn.addEventListener('click', () => { k = 1.0; tx = 0; ty = 0; pin = null; renderPin(null); draw(); });

    window.addEventListener('resize', resize);
    new MutationObserver(refresh).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    pal = palette();
    refilter();
    legend();
    resize();
  }
})();

const issueFilter = document.getElementById('issue-filter');
issueFilter.addEventListener('input', () => {
  const query = issueFilter.value.trim().toLowerCase();
  document.querySelectorAll('main tbody tr').forEach(row => {
    row.hidden = !row.textContent.toLowerCase().includes(query);
  });
});
