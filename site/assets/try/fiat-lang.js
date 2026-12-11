// CodeMirror 6 StreamLanguage modes for Fiat (.fi) and Makefile + Obsidian Mint HighlightStyle.

const FIAT_KW = new Set([
  'rule', 'let', 'emit', 'if', 'else', 'end', 'begin', 'include', 'with',
  'use', 'as', 'assert', 'ghost', 'last', 'fits', 'defined', 'bytes',
  'file', 'arg', 'return', 'call', 'push', 'pop', 'set', 'mov', 'ld', 'st',
  'add', 'sub', 'mul', 'div', 'rem', 'and', 'or', 'xor', 'shl', 'shr', 'sar',
  'jeq', 'jne', 'jlt', 'jle', 'jgt', 'jge', 'jmp', 'lea', 'getsp',
]);

const MAKE_KW = new Set([
  'include', 'ifeq', 'ifneq', 'ifdef', 'ifndef', 'else', 'endif', 'define', 'endef', 'export',
]);

export function makeFiatLanguage(StreamLanguage) {
  return StreamLanguage.define({
    token(stream) {
      if (stream.eatSpace()) return null;
      if (stream.match(/^;.*/)) return 'comment';
      if (stream.match(/^@[A-Za-z_][A-Za-z0-9_.-]*/)) return 'meta';
      if (stream.match(/^"(?:\\.|[^"\\])*"/)) return 'string';
      if (stream.match(/^:[A-Za-z_][A-Za-z0-9_.]*/)) return 'typeName';
      if (stream.sol() && stream.match(/^[.A-Za-z_][A-Za-z0-9_.]*:(?!:)/)) return 'labelName';
      if (stream.match(/^=>|^\|/)) return 'operator';
      if (stream.match(/^0x[0-9A-Fa-f_]+\b|^0b[01_]+\b|^\d+\b/)) return 'number';
      if (stream.match(/^[A-Za-z_][A-Za-z0-9_.]*/)) {
        return FIAT_KW.has(stream.current()) ? 'keyword' : 'variableName';
      }
      stream.next();
      return null;
    },
  });
}

export function makeMakefileLanguage(StreamLanguage) {
  return StreamLanguage.define({
    token(stream) {
      if (stream.eatSpace()) return null;
      if (stream.match(/^#.*/)) return 'comment';
      if (stream.match(/^\$\([^)]+\)|\$\{[^}]+\}|\$[@<^?*]/)) return 'meta';
      if (stream.sol() && stream.match(/^[A-Za-z0-9_./%-]+\s*(?=:)/)) return 'labelName';
      if (stream.match(/^"(?:\\.|[^"\\])*"|^'[^']*'/)) return 'string';
      if (stream.match(/^[A-Za-z_][A-Za-z0-9_-]*/)) {
        return MAKE_KW.has(stream.current()) ? 'keyword' : 'variableName';
      }
      stream.next();
      return null;
    },
  });
}

export function makeObsidianHighlight(HighlightStyle, tags) {
  return HighlightStyle.define([
    { tag: tags.keyword, color: 'var(--tok-kw)', fontWeight: '600' },
    { tag: tags.meta, color: 'var(--tok-at)', fontWeight: '600' },
    { tag: tags.string, color: 'var(--tok-str)' },
    { tag: tags.number, color: 'var(--tok-num)' },
    { tag: tags.typeName, color: 'var(--tok-cls)' },
    { tag: tags.labelName, color: 'var(--tok-lbl)', fontWeight: '600' },
    { tag: tags.comment, color: 'var(--tok-cmt)', fontStyle: 'italic' },
    { tag: tags.operator, color: 'var(--accent)', fontWeight: '600' },
    { tag: tags.variableName, color: 'var(--ink)' },
  ]);
}
