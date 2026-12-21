"""GitHub Issues & PRs dependency graph builder (--fetch) and /issues/ page renderer.

Ported and adapted from yrashk/ycxx's sitegen/issues.py:
- Directed edges: `closes` (Fixes/Closes/Resolves #N), `sub` (sub-issues), `mention` (#N in body/comments).
- Emits build/site/issues/graph.json for site/assets/graph.js (D3 force-directed canvas).
- Caches raw fetch in build/site-data/issues-raw.json so offline rebuilds reuse the last fetch.
"""

from html import escape
import json
from pathlib import Path
import re
import subprocess

from .layout import Page, REPO_URL

REPO = 'yrashk/fiatasm'
REF_RE = re.compile(r'(?:(?<![\w/#])#|\byrashk/fiatasm#|https://github\.com/yrashk/fiatasm/(?:issues|pull)/)(\d{1,5})\b')
CLOSE_RE = re.compile(r'\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+(?:yrashk/fiatasm)?#(\d{1,5})\b', re.I)


def _gh_pages(path: str) -> list[dict]:
    sep = '&' if '?' in path else '?'
    page = 1
    out: list[dict] = []
    while True:
        p = subprocess.run(
            ['gh', 'api', f'{path}{sep}per_page=100&page={page}'],
            capture_output=True,
            text=True,
        )
        if p.returncode != 0:
            raise RuntimeError((p.stderr or p.stdout).strip()[:300])
        batch = json.loads(p.stdout)
        if not batch:
            return out
        out.extend(batch)
        if len(batch) < 100:
            return out
        page += 1


PR_STATS_QUERY = '''
query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(first: 100, after: $cursor, orderBy: {field: CREATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        additions
        deletions
        changedFiles
        commits { totalCount }
      }
    }
  }
}
'''


def _gh_pr_stats() -> dict[int, dict]:
    owner, name = REPO.split('/', 1)
    cursor: str | None = None
    out: dict[int, dict] = {}
    while True:
        cmd = [
            'gh', 'api', 'graphql',
            '-f', f'query={PR_STATS_QUERY}',
            '-f', f'owner={owner}',
            '-f', f'name={name}',
        ]
        if cursor is not None:
            cmd.extend(['-f', f'cursor={cursor}'])
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError((p.stderr or p.stdout).strip()[:300])
        payload = json.loads(p.stdout)
        if payload.get('errors'):
            err = payload['errors'][0]
            msg = err.get('message', err) if isinstance(err, dict) else err
            raise RuntimeError(str(msg)[:300])
        prs = ((payload.get('data') or {}).get('repository') or {}).get('pullRequests') or {}
        for node in prs.get('nodes') or []:
            if not node or node.get('number') is None:
                continue
            out[int(node['number'])] = {
                'additions': int(node.get('additions') or 0),
                'deletions': int(node.get('deletions') or 0),
                'files': int(node.get('changedFiles') or 0),
                'commits': int((node.get('commits') or {}).get('totalCount') or 0),
            }
        page_info = prs.get('pageInfo') or {}
        if not page_info.get('hasNextPage') or not page_info.get('endCursor'):
            return out
        cursor = page_info['endCursor']


def _status_of(it: dict) -> str:
    labels = it.get('labels', [])
    if it.get('pr'):
        if it.get('merged_at'):
            return 'merged'
        return 'closed' if it.get('state') == 'closed' else 'pr-open'
    if it.get('state') == 'closed':
        return 'closed'
    if 'status:claimed' in labels:
        return 'claimed'
    if 'status:needs-decision' in labels:
        return 'needs-decision'
    return 'open'


def build_graph_data(raw: dict) -> dict:
    items = raw.get('items', [])
    comments = raw.get('comments', [])
    subs = raw.get('subs', {})

    comment_text: dict[int, list[str]] = {}
    for c in comments:
        comment_text.setdefault(c['issue'], []).append(c.get('body') or '')

    known = {i['number'] for i in items}
    nodes = []
    edges_set: set[tuple[int, int, str]] = set()

    for it in items:
        num = it['number']
        labels = it.get('labels', [])
        areas = sorted(lb[5:] for lb in labels if lb.startswith('area:'))
        kinds = [lb[5:] for lb in labels if lb.startswith('kind:')]
        kind = kinds[0] if kinds else ('bug' if 'bug' in labels else '')
        body = it.get('body') or ''
        ctexts = comment_text.get(num, [])
        total_chars = len(body) + sum(len(t) for t in ctexts)

        node = {
            'n': num,
            'title': it.get('title', ''),
            'pr': bool(it.get('pr')),
            'status': _status_of(it),
            'areas': areas,
            'kind': kind,
            'created': it.get('created_at', ''),
            'text': total_chars,
        }
        if node['pr'] and ('additions' in it or 'deletions' in it or 'commits' in it or 'files' in it):
            node['lines'] = [int(it.get('additions') or 0), int(it.get('deletions') or 0)]
            node['commits'] = int(it.get('commits') or 0)
            node['files'] = int(it.get('files') or 0)
        nodes.append(node)

        closed_targets = {int(m.group(1)) for m in CLOSE_RE.finditer(body)}
        for t in closed_targets:
            if t in known and t != num:
                edges_set.add((num, t, 'closes'))

        all_refs = {int(m.group(1)) for m in REF_RE.finditer(body)}
        for ct in ctexts:
            all_refs.update(int(m.group(1)) for m in REF_RE.finditer(ct))
        for t in all_refs:
            if t in known and t != num and t not in closed_targets:
                edges_set.add((num, t, 'mention'))

    for parent_s, children in subs.items():
        p = int(parent_s)
        for ch in children:
            if p in known and ch in known and p != ch:
                edges_set.add((p, ch, 'sub'))

    edges = [[a, b, k] for (a, b, k) in sorted(edges_set)]
    return {'nodes': nodes, 'edges': edges}


def fetch_github_items(repo: Path, do_fetch: bool) -> dict:
    cache = repo / 'build' / 'site-data' / 'issues-raw.json'
    if do_fetch:
        try:
            raw_items = _gh_pages(f'repos/{REPO}/issues?state=all')
            raw_comments = _gh_pages(f'repos/{REPO}/issues/comments?sort=created&direction=asc')
            try:
                pr_stats = _gh_pr_stats()
            except Exception as exc:
                print(f'site: warning: failed to fetch PR diff stats ({exc}); continuing without PR sizes', flush=True)
                pr_stats = {}
            items = []
            for i in raw_items:
                is_pr = 'pull_request' in i
                entry = {
                    'number': i['number'],
                    'title': i.get('title', ''),
                    'state': i.get('state', 'open'),
                    'created_at': i.get('created_at', ''),
                    'updated_at': i.get('updated_at', ''),
                    'html_url': i.get('html_url', ''),
                    'body': i.get('body') or '',
                    'labels': [lb['name'] for lb in i.get('labels', [])],
                    'pr': is_pr,
                    'merged_at': (i.get('pull_request') or {}).get('merged_at'),
                }
                if is_pr and i['number'] in pr_stats:
                    entry.update(pr_stats[i['number']])
                items.append(entry)
            comments = [{
                'issue': int(c['issue_url'].rsplit('/', 1)[1]),
                'body': c.get('body') or '',
            } for c in raw_comments]
            data = {'fetched': True, 'items': items, 'comments': comments, 'subs': {}}
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(data), encoding='utf-8')
            return data
        except Exception as exc:
            print(f'site: warning: failed to fetch GitHub issues ({exc}); using cache/offline fallback', flush=True)

    if cache.is_file():
        try:
            return json.loads(cache.read_text(encoding='utf-8'))
        except Exception:
            pass
    return {'fetched': False, 'items': [], 'comments': [], 'subs': {}}


def fetch_ci_status(repo: Path, do_fetch: bool) -> dict:
    """Fetch latest CI workflow run status on master for the masthead status pill."""
    default = {
        'state': 'unknown',
        'label': 'CI STATUS',
        'title': 'Latest CI workflow status on master',
        'url': '',
    }
    cache = repo / 'build' / 'site-data' / 'ci-status.json'
    if do_fetch:
        try:
            p = subprocess.run(
                ['gh', 'api', f'repos/{REPO}/actions/workflows/ci.yml/runs?branch=master&per_page=1'],
                capture_output=True,
                text=True,
            )
            if p.returncode != 0:
                raise RuntimeError((p.stderr or p.stdout).strip()[:300])
            runs = (json.loads(p.stdout) or {}).get('workflow_runs') or []
            if runs:
                run = runs[0]
                status = run.get('status') or ''
                conclusion = run.get('conclusion') or ''
                sha = (run.get('head_sha') or '')[:7]
                url = run.get('html_url') or ''
                if status != 'completed':
                    data = {
                        'state': 'pending',
                        'label': 'CI RUNNING',
                        'title': f'CI {status} on master ({sha})',
                        'url': url,
                    }
                elif conclusion == 'success':
                    data = {
                        'state': 'ok',
                        'label': 'ALL GREEN',
                        'title': f'CI passing on master ({sha})',
                        'url': '',
                    }
                else:
                    data = {
                        'state': 'fail',
                        'label': 'CI RED',
                        'title': f'CI {conclusion or "failed"} on master ({sha})',
                        'url': url,
                    }
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(data), encoding='utf-8')
                return data
        except Exception as exc:
            print(f'site: warning: failed to fetch CI status ({exc}); using fallback', flush=True)

    if cache.is_file():
        try:
            return json.loads(cache.read_text(encoding='utf-8'))
        except Exception:
            pass
    return default


def build_issues_page(gh_data: dict, out_dir: Path) -> Page:
    issues_dir = out_dir / 'issues'
    issues_dir.mkdir(parents=True, exist_ok=True)
    graph = build_graph_data(gh_data)
    (issues_dir / 'graph.json').write_text(json.dumps(graph, separators=(',', ':')), encoding='utf-8')

    items = gh_data.get('items', [])
    open_issues = [i for i in items if not i.get('pr') and i.get('state') == 'open']
    closed_issues = [i for i in items if not i.get('pr') and i.get('state') == 'closed']
    prs = [i for i in items if i.get('pr')]
    open_prs = [p for p in prs if p.get('state') == 'open']

    rows = []
    md_lines = [
        '# Issues & Pull Requests',
        '',
        f'- Open issues: **{len(open_issues)}**',
        f'- Closed issues: **{len(closed_issues)}**',
        f'- Pull requests: **{len(prs)}** ({len(open_prs)} open)',
        f'- Graph nodes / edges: **{len(graph["nodes"])}** / **{len(graph["edges"])}**',
        '',
    ]
    for it in open_issues:
        labels = ' '.join(f'<span class="badge">{escape(lb)}</span>' for lb in it.get('labels', []))
        rows.append(
            f'<tr><td class="num"><a href="{escape(it["html_url"])}" target="_blank" rel="noopener">#{it["number"]}</a></td>'
            f'<td><a href="{escape(it["html_url"])}" target="_blank" rel="noopener">{escape(it["title"])}</a></td>'
            f'<td>{labels}</td>'
            f'<td class="mono" style="font-size:12px;color:var(--ink-muted)">{escape(it.get("updated_at", "")[:10])}</td></tr>'
        )
        md_lines.append(f'- #{it["number"]}: [{it["title"]}]({it["html_url"]})')

    body = f'''
<p class="kicker">0x07 // ISSUES &amp; PRS GRAPH</p>
<h1>Issues &amp; Pull Requests</h1>
<p class="lead">Follow which pull requests close issues, how issues link to their sub-issues, and which items mention one another. Circles are issues. Squares are pull requests, sized by diff, commits and files.</p>

<div class="metrics-grid">
  <div class="metric-card"><div class="metric-val">{len(open_issues)}</div><div class="metric-label">Open issues</div><div class="metric-sub">active backlog</div></div>
  <div class="metric-card"><div class="metric-val">{len(prs)}</div><div class="metric-label">Pull requests</div><div class="metric-sub">{len(open_prs)} open &middot; {len(prs) - len(open_prs)} closed/merged</div></div>
  <div class="metric-card"><div class="metric-val">{len(graph["edges"])}</div><div class="metric-label">Cross-reference links</div><div class="metric-sub">closes, sub-issues &amp; mentions</div></div>
  <div class="metric-card"><div class="metric-val"><a href="{REPO_URL}/issues/new" target="_blank" rel="noopener">+ New</a></div><div class="metric-label">File an issue</div><div class="metric-sub">GitHub tracker</div></div>
</div>

<div class="graph-board">
<div class="graph-controls">
  <strong>Explore connections</strong>
  <input id="gq" type="search" placeholder="Find #N or title..." aria-label="Search graph">
  <span>Items</span>
  <label><input type="checkbox" id="g-open" checked> open</label>
  <label><input type="checkbox" id="g-closed" checked> closed</label>
  <label><input type="checkbox" id="g-pr" checked> PRs</label>
  <label><input type="checkbox" id="g-iso" checked> isolated</label>
  <span>Relationships</span>
  <label><input type="checkbox" id="l-closes" checked> closes</label>
  <label><input type="checkbox" id="l-sub" checked> sub</label>
  <label><input type="checkbox" id="l-mention" checked> mention</label>
  <span>Display</span>
  <select id="ga" aria-label="Filter by area"><option value="">All areas</option></select>
  <select id="gc" aria-label="Color by">
    <option value="status">Color: status</option>
    <option value="area">Color: area</option>
    <option value="kind">Color: kind</option>
  </select>
  <select id="gs" aria-label="Size by">
    <option value="size">Size: size</option>
    <option value="links">Size: links</option>
    <option value="content">Size: content</option>
  </select>
  <button type="button" class="copy-mini" id="greset">reset view</button>
  <span id="gcount" style="margin-left:auto"></span>
</div>

<div class="graph-stage" id="gwrap" data-src="graph.json">
  <canvas id="gcanvas"></canvas>
  <div class="zoom-tools">
    <button type="button" aria-label="Zoom in" id="g-in">+</button>
    <button type="button" aria-label="Zoom out" id="g-out">−</button>
  </div>
  <div class="graph-legend" id="glegend"></div>
  <div class="graph-hint" id="ghint">laying out graph...</div>
  <div class="graph-tip" id="gtip" hidden></div>
  <aside class="graph-pin" id="gpin" hidden></aside>
</div>

</div>
<div class="issue-heading"><h2>Open issues</h2><input type="search" id="issue-filter" placeholder="Filter by title, label or #…" aria-label="Filter open issues"></div>
<div class="table-wrap">
  <table>
    <thead><tr><th class="num">#</th><th>Title</th><th>Labels</th><th>Updated</th></tr></thead>
    <tbody>{"".join(rows) or '<tr><td colspan="4" class="mono">No open issues cached – run <code>tools/site/build --fetch</code>.</td></tr>'}</tbody>
  </table>
</div>
'''

    return Page(
        path='issues/',
        title='Issues & PRs',
        description='Browse Fiat issues and pull requests by status, area or the links between them.',
        nav='issues',
        body=body,
        markdown='\n'.join(md_lines),
        css=['graph.css'],
        js=[
            'vendor/d3-dispatch.min.js',
            'vendor/d3-quadtree.min.js',
            'vendor/d3-timer.min.js',
            'vendor/d3-force.min.js',
            'graph.js',
        ],
        wide=True,
    )
