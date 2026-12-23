"""Zero-dependency Markdown to HTML renderer with stable anchors and repo link rewriting."""

from html import escape
import re
from .highlight import highlight_code

# Map repository-relative markdown paths to site routes (relative to site root).
REPO_DOC_ROUTES = {
    'SPEC.md': 'spec/',
    'STATUS.md': 'spec/status/',
    'PLAN.md': 'spec/plan/',
    'DECISIONS.md': 'spec/decisions/',
    'docs/TYPES.md': 'guides/types/',
    'docs/LLVM.md': 'guides/llvm/',
    'docs/TILEIR.md': 'guides/tileir/',
    'docs/SPECIALIZATION.md': 'guides/specialization/',
    'docs/OPTIMIZE.md': 'guides/optimize/',
    'docs/TRANSLATE.md': 'guides/translate/',
    'docs/BUG_PRIORITIES.md': 'guides/bug-priorities/',
    'BUG_PRIORITIES.md': 'guides/bug-priorities/',
    'docs/ISA_PROTOCOL.md': 'guides/isa-protocol/',
    'docs/LESSONS.md': 'guides/lessons/',
    'docs/MEANINGS.md': 'guides/meanings/',
    'docs/SIMULATOR.md': 'guides/simulator/',
    'docs/PORTS.md': 'guides/ports/',
    'docs/HOST_API.md': 'guides/host-api/',
    'docs/CODEGEN.md': 'guides/codegen/',
    'docs/ENCODERS.md': 'guides/encoders/',
    'docs/RULEDB.md': 'guides/ruledb/',
    'docs/MODEL.md': 'guides/model/',
    'docs/QUERY.md': 'guides/query/',
    'docs/SIMULATE.md': 'guides/simulate/',
    'docs/MEANING_API.md': 'guides/meaning-api/',
    'docs/FUNCTIONS.md': 'guides/functions/',
    'docs/FLOW.md': 'guides/flow/',
    'docs/SSA.md': 'guides/ssa/',
    'TYPES.md': 'guides/types/',
    'SPECIALIZATION.md': 'guides/specialization/',
    'OPTIMIZE.md': 'guides/optimize/',
    'TRANSLATE.md': 'guides/translate/',
    'ISA_PROTOCOL.md': 'guides/isa-protocol/',
    'LESSONS.md': 'guides/lessons/',
    'MEANINGS.md': 'guides/meanings/',
    'SIMULATOR.md': 'guides/simulator/',
    'PORTS.md': 'guides/ports/',
    'HOST_API.md': 'guides/host-api/',
    'CODEGEN.md': 'guides/codegen/',
    'ENCODERS.md': 'guides/encoders/',
    'RULEDB.md': 'guides/ruledb/',
    'MODEL.md': 'guides/model/',
    'QUERY.md': 'guides/query/',
    'SIMULATE.md': 'guides/simulate/',
    'MEANING_API.md': 'guides/meaning-api/',
    'FUNCTIONS.md': 'guides/functions/',
    'FLOW.md': 'guides/flow/',
    'SSA.md': 'guides/ssa/',
    'AGENTS.md': 'contribute/',
}

REPO_BLOB = 'https://github.com/yrashk/fiatasm/blob/master/'


def slugify(text: str, seen: dict[str, int]) -> str:
    # Support SPEC.md numbered sections like "## 3.2 Precedence" -> "sec-3-2" or standard slug
    clean = re.sub(r'`([^`]*)`', r'\1', text)
    clean = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', clean)
    s = re.sub(r'[^a-z0-9]+', '-', clean.lower()).strip('-') or 'section'
    n = seen.get(s, 0)
    seen[s] = n + 1
    return s if n == 0 else f'{s}-{n}'


def _rewrite_href(href: str, root: str) -> str:
    if not href or href.startswith(('http://', 'https://', 'mailto:', '#')):
        return href
    path, _, frag = href.partition('#')
    norm = path.lstrip('./')
    while norm.startswith('../'):
        norm = norm[3:]
    if norm in REPO_DOC_ROUTES:
        out = root + REPO_DOC_ROUTES[norm]
        return f'{out}#{frag}' if frag else out
    if norm.startswith('docs/isa/') and norm.endswith('.json'):
        isa = norm[len('docs/isa/'):-len('.json')]
        return f'{root}isa/{isa}/'
    if norm.startswith(('lib/', 'src/', 'examples/', 'tools/', 'spikes/', 'tests/', 'seed/', 'include/')):
        return REPO_BLOB + norm + (f'#{frag}' if frag else '')
    return REPO_BLOB + norm + (f'#{frag}' if frag else '')


_INLINE_RE = re.compile(
    r'`(?P<code>[^`]+)`'
    r'|\[(?P<ltxt>[^\]]+)\]\((?P<lhref>[^)]+)\)'
    r'|\*\*(?P<bold>[^*]+)\*\*'
    r'|\*(?P<ital>[^*\n]+)\*'
)


def render_inline(text: str, root: str = '') -> str:
    out = []
    pos = 0
    for m in _INLINE_RE.finditer(text):
        if m.start() > pos:
            out.append(escape(text[pos:m.start()]))
        if m.group('code') is not None:
            out.append(f'<code>{escape(m.group("code"))}</code>')
        elif m.group('ltxt') is not None:
            href = _rewrite_href(m.group('lhref').strip(), root)
            inner = render_inline(m.group('ltxt'), root)
            ext = ' target="_blank" rel="noopener"' if href.startswith(('http://', 'https://')) else ''
            out.append(f'<a href="{escape(href)}"{ext}>{inner}</a>')
        elif m.group('bold') is not None:
            out.append(f'<strong>{render_inline(m.group("bold"), root)}</strong>')
        elif m.group('ital') is not None:
            out.append(f'<em>{render_inline(m.group("ital"), root)}</em>')
        pos = m.end()
    if pos < len(text):
        out.append(escape(text[pos:]))
    return ''.join(out)


def _split_table_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith('|'):
        s = s[1:]
    if s.endswith('|'):
        s = s[:-1]
    return [c.strip() for c in s.split('|')]


def _is_table_sep(line: str) -> bool:
    cells = _split_table_row(line)
    return bool(cells) and all(re.match(r'^:?-{2,}:?$', c) for c in cells)


_FENCE = re.compile(r'^```([A-Za-z0-9_+-]*)\s*$')


def _render_fence(lines: list[str], start: int, lang: str) -> tuple[str, int]:
    indent = len(lines[start]) - len(lines[start].lstrip())
    code_lines = []
    i = start + 1
    while i < len(lines) and not lines[i].strip().startswith('```'):
        code_lines.append(lines[i].removeprefix(' ' * indent))
        i += 1
    highlighted = highlight_code('\n'.join(code_lines), lang)
    cls = f' class="lang-{escape(lang)}"' if lang else ''
    return f'<pre><code{cls}>{highlighted}</code></pre>', min(i + 1, len(lines))


def render_markdown(md_text: str, root: str = '', strip_h1: bool = False) -> tuple[str, list[tuple[int, str, str]], str]:
    """Render Markdown to (html, toc_entries, first_h1_title).
    toc_entries is [(level, slug, plain_title)] for h2/h3 headings.
    """
    lines = md_text.splitlines()
    out = []
    toc: list[tuple[int, str, str]] = []
    seen_slugs: dict[str, int] = {}
    first_h1 = ''
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Fenced code block
        fm = _FENCE.match(stripped)
        if fm:
            block, i = _render_fence(lines, i, fm.group(1))
            out.append(block)
            continue

        # Horizontal rule
        if re.match(r'^(-{3,}|\*{3,}|_{3,})$', stripped):
            out.append('<hr>')
            i += 1
            continue

        # Heading
        hm = re.match(r'^(#{1,4})\s+(.*)$', stripped)
        if hm:
            lvl = len(hm.group(1))
            raw_title = hm.group(2).strip()
            plain = re.sub(r'`([^`]*)`', r'\1', re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', raw_title))
            if lvl == 1 and not first_h1:
                first_h1 = plain
                if strip_h1:
                    i += 1
                    continue
            slug = slugify(raw_title, seen_slugs)
            if lvl in (2, 3):
                toc.append((lvl, slug, plain))
            anchor = f'<a class="h-anchor" href="#{slug}" aria-label="Link to {escape(plain)}">#</a>' if lvl >= 2 else ''
            out.append(f'<h{lvl} id="{slug}">{render_inline(raw_title, root)}{anchor}</h{lvl}>')
            i += 1
            continue

        # Table
        if '|' in stripped and i + 1 < n and _is_table_sep(lines[i + 1]):
            headers = _split_table_row(line)
            i += 2
            rows = []
            while i < n and '|' in lines[i] and lines[i].strip():
                rows.append(_split_table_row(lines[i]))
                i += 1
            th_html = ''.join(f'<th>{render_inline(h, root)}</th>' for h in headers)
            tr_html = []
            for r in rows:
                tds = ''.join(f'<td>{render_inline(c, root)}</td>' for c in r)
                tr_html.append(f'<tr>{tds}</tr>')
            out.append(f'<div class="table-wrap"><table><thead><tr>{th_html}</tr></thead><tbody>{"".join(tr_html)}</tbody></table></div>')
            continue

        # Blockquote
        if stripped.startswith('>'):
            bq_lines = []
            while i < n and lines[i].strip().startswith('>'):
                bq_lines.append(lines[i].strip()[1:].lstrip())
                i += 1
            out.append(f'<blockquote><p>{render_inline(" ".join(bq_lines), root)}</p></blockquote>')
            continue

        # Unordered or ordered list
        if re.match(r'^(\s*)([-*+]|\d+\.)\s+', line):
            ordered = bool(re.match(r'^\s*\d+\.\s+', line))
            tag = 'ol' if ordered else 'ul'
            items = []
            while i < n and re.match(r'^(\s*)([-*+]|\d+\.)\s+', lines[i]):
                item_txt = re.sub(r'^(\s*)([-*+]|\d+\.)\s+', '', lines[i]).strip()
                i += 1
                parts = []
                while i < n and lines[i].startswith('  ') and lines[i].strip() and not re.match(r'^(\s*)([-*+]|\d+\.)\s+', lines[i]):
                    fm = _FENCE.match(lines[i].strip())
                    if fm:
                        parts.append(render_inline(item_txt, root))
                        block, i = _render_fence(lines, i, fm.group(1))
                        parts.append(block)
                        item_txt = ''
                    else:
                        item_txt += ' ' + lines[i].strip()
                        i += 1
                parts.append(render_inline(item_txt.strip(), root))
                items.append('<li>' + ''.join(parts) + '</li>')
            out.append(f'<{tag}>{"".join(items)}</{tag}>')
            continue

        # Paragraph
        para_lines = []
        while i < n and lines[i].strip():
            s = lines[i].strip()
            if s.startswith(('#', '```', '>')) or re.match(r'^([-*+]|\d+\.)\s+', s) or re.match(r'^(-{3,}|\*{3,})$', s):
                break
            if '|' in s and i + 1 < n and _is_table_sep(lines[i + 1]):
                break
            para_lines.append(s)
            i += 1
        out.append(f'<p>{render_inline(" ".join(para_lines), root)}</p>')

    return '\n'.join(out), toc, first_h1
