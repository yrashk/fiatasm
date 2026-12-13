"""Shared HTML shell, Obsidian Mint masthead, ?v= asset cache busting, and llms.txt / index.md output."""

from dataclasses import dataclass, field
from functools import cache
import hashlib
from html import escape
from pathlib import Path

from .plates import plate

SITE_URL = 'https://fiatasm.org/'
REPO_URL = 'https://github.com/yrashk/fiatasm'
ASSETS = Path(__file__).resolve().parents[3] / 'site' / 'assets'

NAV = [
    ('try', 'Try', 'try/'),
    ('guides', 'Guides', 'guides/'),
    ('spec', 'Spec', 'spec/'),
    ('isa', 'ISAs', 'isa/'),
    ('rules', 'Rules', 'rules/'),
    ('verify', 'Verification', 'verification/'),
    ('issues', 'Issues', 'issues/'),
    ('contribute', 'Contribute', 'contribute/'),
]

LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="24" height="24" aria-hidden="true">'
    '<circle cx="32" cy="32" r="30" fill="var(--accent)"/>'
    '<circle cx="32" cy="32" r="25" fill="none" stroke="#0D0F0E" stroke-opacity="0.35" stroke-width="2.2" stroke-dasharray="3.3 3.24"/>'
    '<path d="M24 16h19v5.5H29.5V48H24V16zM18 27h22v4.5H18V27zm0 8h18v4.5H18V35z" fill="#0D0F0E"/></svg>'
)

GH_SVG = (
    '<svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true" fill="currentColor">'
    '<path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 '
    '0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15'
    '-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07'
    '-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 '
    '2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 '
    '1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 '
    '0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/></svg>'
)

THEME_INIT_SCRIPT = (
    '<script>try{var t=localStorage.getItem("fiat-theme")||"dark";'
    'if(t==="system")t=matchMedia("(prefers-color-scheme:light)").matches?"light":"dark";'
    'document.documentElement.dataset.theme=t}catch(e){document.documentElement.dataset.theme="dark"}</script>'
)


@dataclass
class Page:
    path: str
    title: str
    description: str
    nav: str
    body: str
    markdown: str
    css: list[str] = field(default_factory=list)
    js: list[str] = field(default_factory=list)
    module_js: list[str] = field(default_factory=list)
    wide: bool = False
    llms_section: str = 'Pages'


def root_of(path: str) -> str:
    depth = path.count('/') if path else 0
    return '../' * depth


@cache
def asset_version(rel: str) -> str:
    f = ASSETS / rel
    if not f.is_file():
        return ''
    return hashlib.sha256(f.read_bytes()).hexdigest()[:10]


def asset_href(root: str, rel: str) -> str:
    v = asset_version(rel)
    return f'{root}assets/{rel}?v={v}' if v else f'{root}assets/{rel}'


def render_page(page: Page, ci_status: dict | None = None) -> str:
    root = root_of(page.path)
    full_title = page.title if not page.path else f'{page.title} – fiatasm'

    nav_items = []
    for key, label, href in NAV:
        cur = ' aria-current="page"' if page.path == href else (' class="on"' if page.nav == key else '')
        nav_items.append(f'<li><a href="{root}{href}"{cur}>{escape(label)}</a></li>')

    css_links = [
        f'<link rel="stylesheet" href="{asset_href(root, "tokens.css")}">',
        f'<link rel="stylesheet" href="{asset_href(root, "site.css")}">',
    ]
    for c in page.css:
        css_links.append(f'<link rel="stylesheet" href="{asset_href(root, c)}">')

    js_tags = [
        f'<script defer src="{asset_href(root, "theme.js")}"></script>',
        f'<script defer src="{asset_href(root, "palette.js")}"></script>',
    ]
    for j in page.js:
        js_tags.append(f'<script defer src="{asset_href(root, j)}"></script>')
    for mj in page.module_js:
        js_tags.append(f'<script type="module" src="{asset_href(root, mj)}"></script>')

    illustration = plate(page.nav) if page.path != 'guides/' and page.nav and page.nav not in ('home', 'try', 'verify') else ''
    main_cls = ' class="wide"' if page.wide else ''
    canonical = SITE_URL + page.path

    ci = ci_status or {}
    ci_state = ci.get('state') or 'unknown'
    ci_label = ci.get('label') or 'CI STATUS'
    ci_title = ci.get('title') or 'Latest CI workflow status on master'
    ci_href = ci.get('url') or f'{root}verification/'
    ci_ext = ' target="_blank" rel="noopener"' if ci.get('url') else ''

    return f'''<!doctype html>
<html lang="en" data-theme="dark">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(full_title)}</title>
  <meta name="description" content="{escape(page.description)}">
  <link rel="canonical" href="{escape(canonical)}">
  <link rel="icon" type="image/svg+xml" href="{asset_href(root, 'favicon.svg')}">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&family=JetBrains+Mono:wght@400;500;600;700&family=Space+Grotesk:wght@500;600;700&display=swap">
  {THEME_INIT_SCRIPT}
  {"".join(css_links)}
</head>
<body>
  <header class="masthead">
    <div class="masthead-inner">
      <a class="brand" href="{root or './'}">{LOGO_SVG}<span>fiatasm</span></a>
      <ul class="nav-links" id="nav-links">{"".join(nav_items)}</ul>
      <div class="masthead-right">
        <button type="button" class="cmdk-trigger" id="cmdk-trigger" data-root="{root}" aria-label="Open command palette">
          <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="8" cy="8" r="6"/><path d="M12.5 12.5L18 18"/></svg>
          <span>Search</span>
          <span class="cmdk-kbd">&#8984;K</span>
        </button>
        <button type="button" class="icon-btn" id="theme-toggle" aria-label="Toggle color theme" title="Toggle dark/light theme"><svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="10" cy="10" r="8"/><path d="M10 2a8 8 0 0 1 0 16Z" fill="currentColor"/></svg></button>
        <a class="icon-btn" href="{REPO_URL}" target="_blank" rel="noopener" aria-label="GitHub repository">{GH_SVG}</a>
        <a class="status-pill is-{escape(ci_state)}" id="ci-status-pill" href="{escape(ci_href)}"{ci_ext} data-verify-href="{root}verification/" title="{escape(ci_title)}"><span class="status-dot"></span><span class="status-label">{escape(ci_label)}</span></a>
        <button type="button" class="icon-btn nav-toggle" id="nav-toggle" aria-expanded="false" aria-controls="nav-links" aria-label="Toggle navigation">&#9776;</button>
      </div>
    </div>
  </header>
  <main{main_cls} data-section="{page.nav}">
{illustration}
{page.body}
  </main>
  <footer>
    <div class="footer-inner">
      <div>fiatasm.org &middot; Apache-2.0</div>
      <div class="footer-links">
        <a href="{root}llms.txt">llms.txt</a>
        <a href="{root}{page.path}index.md">this page (.md)</a>
        <a href="{root}spec/">SPEC.md</a>
        <a href="{REPO_URL}" target="_blank" rel="noopener">GitHub</a>
      </div>
    </div>
  </footer>
  {"".join(js_tags)}
</body>
</html>
'''


def write_pages(out_dir: Path, pages: list[Page], ci_status: dict | None = None) -> None:
    for p in pages:
        target = out_dir / p.path if p.path else out_dir
        target.mkdir(parents=True, exist_ok=True)
        (target / 'index.html').write_text(render_page(p, ci_status), encoding='utf-8')
        (target / 'index.md').write_text(p.markdown.rstrip() + '\n', encoding='utf-8')


def write_llms_txt(out_dir: Path, pages: list[Page]) -> None:
    sections: dict[str, list[Page]] = {}
    for p in pages:
        sections.setdefault(p.llms_section, []).append(p)
    lines = [
        '# fiatasm.org',
        '',
        'Every page on fiatasm.org has a Markdown twin at `<url>index.md`.',
        '',
    ]
    for sec, plist in sections.items():
        lines.append(f'## {sec}')
        lines.append('')
        for p in plist:
            url = f'{SITE_URL}{p.path}index.md'
            lines.append(f'- [{p.title}]({url}): {p.description}')
        lines.append('')
    (out_dir / 'llms.txt').write_text('\n'.join(lines), encoding='utf-8')


def write_meta_files(out_dir: Path, pages: list[Page]) -> None:
    (out_dir / 'robots.txt').write_text(
        f'User-agent: *\nAllow: /\nSitemap: {SITE_URL}sitemap.xml\n',
        encoding='utf-8',
    )
    urls = '\n'.join(f'  <url><loc>{escape(SITE_URL + p.path)}</loc></url>' for p in pages)
    (out_dir / 'sitemap.xml').write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}\n</urlset>\n',
        encoding='utf-8',
    )
