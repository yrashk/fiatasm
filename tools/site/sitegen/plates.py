"""Isometric motifs for section headers, drawn on a shared 12-by-6 grid."""

from functools import cache


@cache
def plate(section: str) -> str:
    blocks = []
    for i in range(12):
        for j in range(6):
            x, y = 130 + 18*(i-j), 81 + 8*(i+j)
            height, hot = {
                'guides': (6 + 10 * (i//3), j == 1),
                'spec': (10 + 4 * i, i in (2, 6, 10)),
                'isa': (6 + (i*17 % 57), i in (3, 6, 9)),
                'rules': (8 + 32*((i+j) % 3 == 0), (i+j) % 3 == 0),
                'issues': (6 + 32*((i*j+1) % 7 == 0), (i*j+1) % 7 == 0),
                'verify': (6 + 28*(i in (2, 5, 8)), i in (2, 5, 8)),
                'contribute': (5 + 12*(i//3), j == 2),
            }.get(section, (5, False))
            color = 'var(--accent)' if hot else 'var(--surface-hover)'
            blocks.append(
                f'<g transform="translate({x} {y-height})">'
                f'<path fill="var(--surface)" d="M-16 0v{height}l16 7 16-7v-{height}Z"/>'
                f'<path fill="var(--code-bg)" d="M0 7v{height}l16-7v-{height}Z"/>'
                f'<path fill="{color}" d="M-16 0 0-7 16 0 0 7Z"/></g>'
            )
    return ('<svg class="plate" viewBox="0 0 370 232" aria-hidden="true" '
            'stroke="var(--ink-dim)" stroke-width=".65">' + ''.join(blocks) + '</svg>')
