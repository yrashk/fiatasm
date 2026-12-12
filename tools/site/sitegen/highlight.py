"""Server-side syntax highlighting for Fiat (.fi), C, shell, assembly, and JSON."""

from html import escape
import keyword
import re

FIAT_KEYWORDS = {
    'rule', 'let', 'emit', 'if', 'else', 'end', 'begin', 'include', 'with',
    'use', 'as', 'assert', 'ghost', 'last', 'fits', 'defined', 'bytes',
    'file', 'arg', 'return', 'call', 'push', 'pop', 'set', 'mov', 'ld', 'st',
    'ld1', 'ld4', 'st1', 'st4', 'add', 'sub', 'mul', 'div', 'rem', 'and', 'or',
    'xor', 'shl', 'shr', 'sar', 'jeq', 'jne', 'jlt', 'jle', 'jgt', 'jge', 'jmp',
    'lea', 'getsp',
    # lib/types.fi high-level assembly
    'struct', 'struct.end', 'field', 'init', 'init.set', 'init.end',
    'enum', 'tag', 'enum.end', 'enum.set', 'enum.set_unit', 'enum.tag', 'enum.get',
    'bitfield', 'bitfield.end', 'bf', 'pack.start', 'pack.set', 'pack.end',
    'sig', 'fn', 'fn.end', 'call.t', 'callr.t', 'get', 'lea.f', 'idx.ptr',
    'trait', 'trait.end', 'method', 'impl', 'impl.end', 'vcall', 'vcall.fat',
    'apply', 'reduce', 'forget',
}

FIAT_TYPES = {
    't.void', 't.bool', 't.u8', 't.u16', 't.u32', 't.u64',
    't.i8', 't.i16', 't.i32', 't.i64', 't.ptr',
}

FIAT_REGS = {
    'r0', 'r1', 'r2', 'r3', 'r4', 'r5', 'r6',
    's0', 's1', 's2', 's3', 's4', 'ctx',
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

SSA_KEYWORDS = FIAT_KEYWORDS | {
    'func', 'block', 'def', 'endf', 'br', 'brif', 'ret', 'const', 'copy', 'addr',
    'udiv', 'urem', 'sdiv', 'srem', 'eq', 'ne', 'slt', 'sle', 'sgt', 'sge',
    'ult', 'ule', 'ugt', 'uge', 'select', 'zext', 'sext', 'trunc',
    *(f'{op}{bits}' for op in ('load', 'store', 'sload', 'zext', 'sext') for bits in (8, 16, 32, 64)),
}
SSA_TYPES = {'void', 'i8', 'i16', 'i32', 'i64', 'ptr'}
ASM_KEYWORDS = FIAT_KEYWORDS | {'test', 'je', 'bsr', 'ret', 'clz', 'addi', 'beq', 'srli', 'jal', 'jalr'}
ASM_REGS = FIAT_REGS | {'rax', 'rdi', *(f'x{i}' for i in range(32))}

_FIAT_RE = re.compile(
    r'(?P<cmt>;[^\n]*)'
    r'|(?P<at>@[A-Za-z_][A-Za-z0-9_.-]*)'
    r'|(?P<str>"(?:\\.|[^"\\])*")'
    r'|(?P<op>::|=>)'
    r'|(?P<cls>:[A-Za-z_][A-Za-z0-9_.]*)'
    r'|(?P<lbl>^\s*[.A-Za-z_][A-Za-z0-9_.]*:(?!:))'
    r'|(?P<local>(?<![\w.])\.[A-Za-z_]\w*)'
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
    r'(?P<kw>^[ \t]*(?:\$ )?[\w./-]+)'
    r'|(?P<cls>(?<!\S)--?[A-Za-z][\w-]*)'
    r'|(?P<num>\b(?:0x[\da-fA-F]+|\d+)\b)'
    r'|(?P<cmt>#[^\n]*)'
    r'|(?P<str>"(?:\\.|[^"\\])*"|\'[^\']*\')'
    r'|(?P<at>\$[A-Za-z0-9_{}?@*#]+)'
    r'|(?P<id>\b[A-Za-z_][A-Za-z0-9_.-]*\b)',
    re.MULTILINE,
)


_PY_RE = re.compile(
    r'(?P<cmt>#[^\n]*)'
    r'''|(?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')'''
    r'|(?P<num>\b\d+\b)'
    r'|(?P<lbl>\b[A-Za-z_]\w*(?=\())'
    r'|(?P<id>\b[A-Za-z_]\w*)'
)

_JSON_RE = re.compile(
    r'(?P<cls>"(?:\\.|[^"\\])*"(?=\s*:))'
    r'|(?P<str>"(?:\\.|[^"\\])*")'
    r'|(?P<num>-?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?)'
    r'|(?P<kw>true|false|null)'
)


def _apply_regex(text: str, pattern: re.Pattern, keywords: set[str], types: set[str] | None = None, regs: set[str] | None = None) -> str:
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
            elif types and tok in types:
                out.append(f'<span class="tok-cls">{escape(tok)}</span>')
            elif regs and tok in regs:
                out.append(f'<span class="tok-lbl">{escape(tok)}</span>')
            else:
                out.append(escape(tok))
        else:
            style = {'op': 'kw', 'local': 'lbl'}.get(kind, kind)
            out.append(f'<span class="tok-{style}">{escape(tok)}</span>')
        pos = m.end()
    if pos < len(text):
        out.append(escape(text[pos:]))
    return ''.join(out)


def highlight_code(text: str, lang: str = '') -> str:
    lang = (lang or '').strip().lower()
    if lang == 'ssa':
        return _apply_regex(text, _FIAT_RE, SSA_KEYWORDS, SSA_TYPES, FIAT_REGS)
    if lang in ('asm', 'listing'):
        return _apply_regex(text, _FIAT_RE, ASM_KEYWORDS, FIAT_TYPES, ASM_REGS)
    if lang in ('py', 'python'):
        return _apply_regex(text, _PY_RE, set(keyword.kwlist))
    if lang == 'json':
        return _apply_regex(text, _JSON_RE, set())
    if lang in ('fi', 'fiat', 'fiatasm', 'lira'):
        return _apply_regex(text, _FIAT_RE, FIAT_KEYWORDS, FIAT_TYPES, FIAT_REGS)
    if lang in ('c', 'h', 'cpp', 'c++'):
        return _apply_regex(text, _C_RE, C_KEYWORDS)
    if lang in ('sh', 'bash', 'shell', 'zsh'):
        return _apply_regex(text, _SH_RE, SH_KEYWORDS)
    return escape(text)
