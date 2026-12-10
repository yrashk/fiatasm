"""Server-side syntax highlighting for Fiat (.fi), C, shell, assembly, and JSON."""

from html import escape
import re

FIAT_KEYWORDS = {
    'rule', 'let', 'emit', 'if', 'else', 'end', 'begin', 'include', 'with',
    'use', 'as', 'assert', 'ghost', 'last', 'fits', 'defined', 'bytes',
    'file', 'arg', 'return', 'call', 'push', 'pop', 'set', 'mov', 'ld', 'st',
    'add', 'sub', 'mul', 'div', 'rem', 'and', 'or', 'xor', 'shl', 'shr', 'sar',
    'jeq', 'jne', 'jlt', 'jle', 'jgt', 'jge', 'jmp', 'lea', 'getsp',
}

C_KEYWORDS = {
    'auto', 'break', 'case', 'char', 'const', 'continue', 'default', 'do',
    'double', 'else', 'enum', 'extern', 'float', 'for', 'goto', 'if', 'inline',
    'int', 'long', 'register', 'restrict', 'return', 'short', 'signed',
    'sizeof', 'static', 'struct', 'switch', 'typedef', 'union', 'unsigned',
    'void', 'volatile', 'while', 'uint8_t', 'uint16_t', 'uint32_t', 'uint64_t',
    'int64_t', 'size_t', 'bool', 'true', 'false', 'NULL',
}

SH_KEYWORDS = {
    'if', 'then', 'else', 'fi', 'for', 'in', 'do', 'done', 'case', 'esac',
    'while', 'export', 'local', 'set', 'make', 'git', 'python3', 'node',
    'cc', 'gcc', 'cmp', 'test', 'echo', 'cd',
}

_FIAT_RE = re.compile(
    r'(?P<cmt>;[^\n]*)'
    r'|(?P<at>@[A-Za-z_][A-Za-z0-9_.]*)'
    r'|(?P<str>"(?:\\.|[^"\\])*")'
    r'|(?P<cls>:[A-Za-z_][A-Za-z0-9_.]*)'
    r'|(?P<lbl>^\s*[.A-Za-z_][A-Za-z0-9_.]*:(?!:))'
    r'|(?P<num>\b0x[0-9A-Fa-f_]+\b|\b0b[01_]+\b|\b\d+\b)'
    r'|(?P<id>\b[A-Za-z_][A-Za-z0-9_.]*\b)',
    re.MULTILINE,
)

_C_RE = re.compile(
    r'(?P<cmt>//[^\n]*|/\*[\s\S]*?\*/)'
    r'|(?P<at>^\s*#\s*[a-z]+)'
    r'|(?P<str>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')'
    r'|(?P<num>\b0x[0-9A-Fa-f]+\b|\b\d+[uUlL]*\b)'
    r'|(?P<id>\b[A-Za-z_][A-Za-z0-9_]*\b)',
    re.MULTILINE,
)

_SH_RE = re.compile(
    r'(?P<cmt>#[^\n]*)'
    r'|(?P<str>"(?:\\.|[^"\\])*"|\'[^\']*\')'
    r'|(?P<at>\$[A-Za-z0-9_{}?@*#]+)'
    r'|(?P<id>\b[A-Za-z_][A-Za-z0-9_.-]*\b)',
    re.MULTILINE,
)


def _apply_regex(text: str, pattern: re.Pattern, keywords: set[str]) -> str:
    out = []
    pos = 0
    for m in pattern.finditer(text):
        if m.start() > pos:
            out.append(escape(text[pos:m.start()]))
        kind = m.lastgroup
        tok = m.group(0)
        if kind == 'id':
            if tok in keywords:
                out.append(f'<span class="tok-kw">{escape(tok)}</span>')
            else:
                out.append(escape(tok))
        elif kind == 'cmt':
            out.append(f'<span class="tok-cmt">{escape(tok)}</span>')
        elif kind == 'at':
            out.append(f'<span class="tok-at">{escape(tok)}</span>')
        elif kind == 'str':
            out.append(f'<span class="tok-str">{escape(tok)}</span>')
        elif kind == 'cls':
            out.append(f'<span class="tok-cls">{escape(tok)}</span>')
        elif kind == 'lbl':
            out.append(f'<span class="tok-lbl">{escape(tok)}</span>')
        elif kind == 'num':
            out.append(f'<span class="tok-num">{escape(tok)}</span>')
        else:
            out.append(escape(tok))
        pos = m.end()
    if pos < len(text):
        out.append(escape(text[pos:]))
    return ''.join(out)


def highlight_code(text: str, lang: str = '') -> str:
    lang = (lang or '').strip().lower()
    if lang in ('fi', 'fiat', 'fiatasm', 'lira', 'asm'):
        return _apply_regex(text, _FIAT_RE, FIAT_KEYWORDS)
    if lang in ('c', 'h', 'cpp', 'c++'):
        return _apply_regex(text, _C_RE, C_KEYWORDS)
    if lang in ('sh', 'bash', 'shell', 'zsh'):
        return _apply_regex(text, _SH_RE, SH_KEYWORDS)
    return escape(text)
