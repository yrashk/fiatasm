// Theme switcher (dark default | light | system) and global '/' rule search shortcut.
(function () {
  const root = document.documentElement;
  const media = window.matchMedia && window.matchMedia('(prefers-color-scheme: light)');

  function resolve(pref) {
    if (pref === 'light' || pref === 'dark') return pref;
    if (pref === 'system') return media && media.matches ? 'light' : 'dark';
    return 'dark';
  }

  function apply(pref) {
    const mode = resolve(pref);
    root.dataset.theme = mode;
    root.dataset.themePref = pref;
    const btn = document.getElementById('theme-toggle');
    if (btn) {
      btn.setAttribute('aria-label', `Theme: ${mode} (click to switch)`);
      btn.setAttribute('title', `Theme: ${mode} (click to toggle)`);
      btn.dataset.mode = mode;
    }
  }

  const saved = (function () {
    try { return localStorage.getItem('fiat-theme') || 'dark'; } catch { return 'dark'; }
  })();
  apply(saved);

  document.addEventListener('DOMContentLoaded', function () {
    apply((function () {
      try { return localStorage.getItem('fiat-theme') || 'dark'; } catch { return 'dark'; }
    })());

    const btn = document.getElementById('theme-toggle');
    if (btn) {
      btn.addEventListener('click', function () {
        const cur = root.dataset.theme === 'light' ? 'dark' : 'light';
        try { localStorage.setItem('fiat-theme', cur); } catch {}
        apply(cur);
      });
    }

    if (window.matchMedia('(max-width: 980px)').matches) {
      document.querySelectorAll('.doc-toc details').forEach(el => { el.open = false; });
    }

    // Mobile nav toggle
    const navBtn = document.getElementById('nav-toggle');
    const navMenu = document.getElementById('nav-links');
    if (navBtn && navMenu) {
      navBtn.addEventListener('click', function () {
        const open = navMenu.classList.toggle('is-open');
        navBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      });
    }

    // Global '/' shortcut focuses the header rule search or page search input
    const headerSearch = document.getElementById('header-rule-search');
    document.addEventListener('keydown', function (e) {
      if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return;
      const tag = (document.activeElement && document.activeElement.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || (document.activeElement && document.activeElement.isContentEditable)) return;
      const target = document.getElementById('rule-search') || document.getElementById('isa-search') || headerSearch;
      if (target) {
        e.preventDefault();
        target.focus();
        target.select();
      }
    });

    if (headerSearch) {
      headerSearch.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') {
          const q = headerSearch.value.trim();
          const base = headerSearch.dataset.rulesUrl || 'rules/';
          window.location.href = q ? `${base}?q=${encodeURIComponent(q)}` : base;
        }
      });
    }

    // Copy buttons (for install/build snippets & ISA claim prompts)
    document.addEventListener('click', function (e) {
      const btn = e.target.closest('[data-copy]');
      if (!btn) return;
      const text = btn.getAttribute('data-copy');
      if (!text) return;
      navigator.clipboard && navigator.clipboard.writeText(text).then(function () {
        const orig = btn.textContent;
        btn.textContent = 'copied';
        btn.classList.add('is-copied');
        setTimeout(function () {
          btn.textContent = orig;
          btn.classList.remove('is-copied');
        }, 1200);
      });
    });

    // Interactive Lira Exchange Rate selector on Home
    const exTabs = document.querySelectorAll('[data-lira-sample]');
    if (exTabs.length) {
      exTabs.forEach(function (tab) {
        tab.addEventListener('click', function () {
          const id = tab.getAttribute('data-lira-sample');
          exTabs.forEach(function (t) {
            t.classList.toggle('is-active', t === tab);
            t.setAttribute('aria-pressed', t === tab ? 'true' : 'false');
          });
          document.querySelectorAll('[data-lira-panel]').forEach(function (p) {
            p.hidden = p.getAttribute('data-lira-panel') !== id;
          });
        });
      });
    }

    // Live CI status pill refresh (cached 60s in sessionStorage to respect GitHub API rate limits)
    const ciPill = document.getElementById('ci-status-pill');
    if (ciPill && typeof fetch === 'function') {
      const CACHE_KEY = 'fiat-ci-status-v1';
      const applyCi = function (info) {
        if (!info || !info.state) return;
        ciPill.classList.remove('is-ok', 'is-fail', 'is-pending', 'is-unknown');
        ciPill.classList.add('is-' + info.state);
        const lbl = ciPill.querySelector('.status-label');
        if (lbl && info.label) lbl.textContent = info.label;
        if (info.title) ciPill.setAttribute('title', info.title);
        if (info.url) {
          ciPill.setAttribute('href', info.url);
          ciPill.setAttribute('target', '_blank');
          ciPill.setAttribute('rel', 'noopener');
        } else if (ciPill.dataset.verifyHref) {
          ciPill.setAttribute('href', ciPill.dataset.verifyHref);
          ciPill.removeAttribute('target');
          ciPill.removeAttribute('rel');
        }
      };
      let cached = null;
      try {
        const raw = sessionStorage.getItem(CACHE_KEY);
        if (raw) {
          const parsed = JSON.parse(raw);
          if (parsed && parsed.ts && (Date.now() - parsed.ts) < 60000) cached = parsed.data;
        }
      } catch {}
      if (cached) {
        applyCi(cached);
      } else {
        fetch('https://api.github.com/repos/yrashk/fiatasm/actions/workflows/ci.yml/runs?branch=master&per_page=1', {
          headers: { Accept: 'application/vnd.github+json' },
        })
          .then(function (r) { return r.ok ? r.json() : null; })
          .then(function (body) {
            const run = body && body.workflow_runs && body.workflow_runs[0];
            if (!run) return;
            const sha = (run.head_sha || '').slice(0, 7);
            let info;
            if (run.status !== 'completed') {
              info = { state: 'pending', label: 'CI RUNNING', title: 'CI ' + run.status + ' on master (' + sha + ')', url: run.html_url || '' };
            } else if (run.conclusion === 'success') {
              info = { state: 'ok', label: 'ALL GREEN', title: 'CI passing on master (' + sha + ')', url: '' };
            } else {
              info = { state: 'fail', label: 'CI RED', title: 'CI ' + (run.conclusion || 'failed') + ' on master (' + sha + ')', url: run.html_url || '' };
            }
            applyCi(info);
            try { sessionStorage.setItem(CACHE_KEY, JSON.stringify({ ts: Date.now(), data: info })); } catch {}
          })
          .catch(function () {});
      }
    }
  });
})();

// Local guide filters and reading position.
(() => {
  const tools = document.querySelector('.guide-tools');
  if (tools) {
    const rows = [...document.querySelectorAll('.guide-row')];
    const search = tools.querySelector('input');
    const buttons = tools.querySelectorAll('button');
    let topic = 'All';
    function filter() {
      const query = search.value.trim().toLowerCase();
      let count = 0;
      for (const row of rows) {
        row.hidden = (topic !== 'All' && row.dataset.topic !== topic) ||
          !row.textContent.toLowerCase().includes(query);
        if (!row.hidden) count++;
      }
      tools.querySelector('output').textContent = count ? count + (count === 1 ? ' guide' : ' guides') : 'No matches';
    }
    buttons.forEach(btn => btn.addEventListener('click', () => {
      buttons.forEach(b => b.setAttribute('aria-pressed', b === btn));
      topic = btn.textContent;
      filter();
    }));
    search.addEventListener('input', filter);
    tools.hidden = false;
    filter();
  }
  document.querySelectorAll('.prose pre > code').forEach(code => {
    const bar = document.createElement('div');
    bar.className = 'code-label';
    bar.textContent = code.className.replace(/^lang-/, '') || 'Code';
    if (navigator.clipboard) {
      const copy = document.createElement('button');
      copy.type = 'button';
      copy.className = 'copy-mini';
      copy.dataset.copy = code.textContent;
      copy.textContent = 'Copy';
      bar.append(copy);
    }
    code.parentElement.before(bar);
  });
  const links = [...document.querySelectorAll('.doc-toc a')];
  if (!links.length) return;
  const headings = links.map(link => document.getElementById(link.hash.slice(1)));
  let current;
  function highlight() {
    const link = links[headings.findLastIndex(h => h && h.getBoundingClientRect().top < 155)];
    if (link === current) return;
    current?.removeAttribute('aria-current');
    current = link;
    current?.setAttribute('aria-current', 'location');
  }
  window.addEventListener('scroll', highlight, {passive:true});
  highlight();
})();
