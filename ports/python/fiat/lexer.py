"""The lexer: one source line to tokens (SPEC 2). fiat0: lex.

Layer: port L0. Stateless apart from the symbol table it interns names into.
Invariants: literals wrap to signed 64 bits as they are read, so
`-9223372036854775808` is `-` applied to a wrapped literal; a ';' ends the line;
a bad character is fatal, as in fiat0.
"""
from __future__ import annotations

from typing import Callable

from .tokens import (NUM, STR, ID, OP, M64, Tok, Sym, Where, die, w64,
                     TWO_CHAR_OPS, ONE_CHAR_OPS, NAME_CHARS, HEX_DIGITS)


def lex(s: str, where: Where, intern: Callable[[str], Sym]) -> list[Tok]:
    """The tokens of source line s; intern maps a name to its Sym."""
    out, i, e = [], 0, len(s)
    while i < e:
        c = s[i]
        if c in ' \t\r': i += 1; continue
        if c == ';': break
        if '0' <= c <= '9':
            base, d = 10, i
            if c == '0' and i + 2 < e and s[i + 1] in 'xX' and (s[i + 2] in HEX_DIGITS or s[i + 2] == '_'):
                base, d = 16, i + 2
            elif c == '0' and i + 2 < e and s[i + 1] in 'bB' and s[i + 2] in '01_':
                base, d = 2, i + 2
            v = 0
            while d < e and (s[d] == '_' or HEX_DIGITS.get(s[d], 99) < base):
                if s[d] != '_': v = (v * base + HEX_DIGITS[s[d]]) & M64
                d += 1
            out.append(Tok(NUM, value=w64(v))); i = d
        elif c in NAME_CHARS:
            b = i
            while i < e and s[i] in NAME_CHARS: i += 1
            out.append(Tok(ID, intern(s[b:i])))
        elif c == '"':
            j = s.find('"', i + 1)
            if j < 0: die(where, "bad character '\"'")
            out.append(Tok(STR, s[i + 1:j], n=j - i - 1)); i = j + 1
        elif c == "'" and i + 2 < e and s[i + 1] != "'" and s[i + 2] == "'":
            out.append(Tok(NUM, value=ord(s[i + 1]))); i += 3
        else:
            n = 2 if i + 1 < e and s[i:i + 2] in TWO_CHAR_OPS else 1 if c in ONE_CHAR_OPS else 0
            if not n: die(where, 'bad character')
            out.append(Tok(OP, s[i:i + n])); i += n
    return out
