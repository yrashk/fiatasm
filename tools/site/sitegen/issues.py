"""GitHub Issues & PRs fetcher (--fetch) and /issues/ page renderer."""

from html import escape
import json
import os
from pathlib import Path
import urllib.request

from .layout import Page, REPO_URL


def fetch_github_items(repo: Path, do_fetch: bool) -> dict:
    cache = repo / 'build' / 'site-data' / 'github-issues.json'
    if do_fetch:
        headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'fiatasm-sitegen'}
        token = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
        if token:
            headers['Authorization'] = f'Bearer {token}'
        try:
            req = urllib.request.Request(
                'https://api.github.com/repos/yrashk/fiatasm/issues?state=all&per_page=100',
                headers=headers,
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = json.loads(resp.read().decode('utf-8'))
            issues = [x for x in raw if 'pull_request' not in x]
            prs = [x for x in raw if 'pull_request' in x]
            data = {'fetched': True, 'issues': issues, 'prs': prs}
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(data), encoding='utf-8')
            return data
        except Exception as exc:
            print(f'site: warning: failed to fetch GitHub issues ({exc}); using offline fallback', flush=True)

    if cache.is_file():
        try:
            return json.loads(cache.read_text(encoding='utf-8'))
        except Exception:
            pass
    return {'fetched': False, 'issues': [], 'prs': []}


def build_issues_page(gh_data: dict) -> Page:
    issues = gh_data.get('issues', [])
    prs = gh_data.get('prs', [])
    open_issues = [i for i in issues if i.get('state') == 'open']
    closed_issues = [i for i in issues if i.get('state') == 'closed']
    open_prs = [p for p in prs if p.get('state') == 'open']

    if not gh_data.get('fetched') and not issues:
        body = f'''
<p class="kicker">0x07 // ISSUES &amp; PRS</p>
<h1>Issues &amp; Pull Requests</h1>
<p class="lead">Live issue and PR tracking is populated on deployed builds (<code>tools/site/build --fetch</code>). Offline PR preview builds skip GitHub API calls.</p>
<div class="btn-row">
  <a class="btn btn-primary" href="{REPO_URL}/issues" target="_blank" rel="noopener">Open Issues on GitHub &rarr;</a>
  <a class="btn" href="{REPO_URL}/pulls" target="_blank" rel="noopener">Pull Requests on GitHub &rarr;</a>
</div>
'''
        md = f'# Issues & Pull Requests\n\nBrowse live issues at {REPO_URL}/issues and PRs at {REPO_URL}/pulls.\n'
    else:
        rows = []
        md_lines = ['# Issues & Pull Requests', '', f'- Open issues: **{len(open_issues)}**', f'- Recent closed issues: **{len(closed_issues)}**', f'- Open PRs: **{len(open_prs)}**', '']
        for it in open_issues:
            labels = ' '.join(f'<span class="badge">{escape(lb["name"])}</span>' for lb in it.get('labels', []))
            rows.append(
                f'<tr><td class="num"><a href="{escape(it["html_url"])}" target="_blank" rel="noopener">#{it["number"]}</a></td>'
                f'<td><a href="{escape(it["html_url"])}" target="_blank" rel="noopener">{escape(it["title"])}</a></td>'
                f'<td>{labels}</td>'
                f'<td class="mono" style="font-size:12px;color:var(--ink-muted)">{escape(it.get("updated_at", "")[:10])}</td></tr>'
            )
            md_lines.append(f'- #{it["number"]}: [{it["title"]}]({it["html_url"]})')

        body = f'''
<p class="kicker">0x07 // ISSUES &amp; PRS</p>
<h1>Issues &amp; Pull Requests</h1>
<p class="lead">Issues in <code>yrashk/fiatasm</code> are the coordination bus between human and agent sessions.</p>

<div class="metrics-grid">
  <div class="metric-card"><div class="metric-val">{len(open_issues)}</div><div class="metric-label">Open issues</div><div class="metric-sub">active backlog</div></div>
  <div class="metric-card"><div class="metric-val">{len(open_prs)}</div><div class="metric-label">Open pull requests</div><div class="metric-sub">in review</div></div>
  <div class="metric-card"><div class="metric-val">{len(closed_issues)}</div><div class="metric-label">Closed (recent 100)</div><div class="metric-sub">shipped</div></div>
  <div class="metric-card"><div class="metric-val"><a href="{REPO_URL}/issues/new" target="_blank" rel="noopener">+ New</a></div><div class="metric-label">File an issue</div><div class="metric-sub">GitHub tracker</div></div>
</div>

<h2>Open Issues</h2>
<div class="table-wrap">
  <table>
    <thead><tr><th class="num">#</th><th>Title</th><th>Labels</th><th>Updated</th></tr></thead>
    <tbody>{"".join(rows) or '<tr><td colspan="4" class="mono">No open issues.</td></tr>'}</tbody>
  </table>
</div>
'''
        md = '\n'.join(md_lines)

    return Page(
        path='issues/',
        title='Issues & PRs',
        description='Live GitHub issues and pull requests for yrashk/fiatasm.',
        nav='issues',
        body=body,
        markdown=md,
    )
