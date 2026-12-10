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
  });
})();
