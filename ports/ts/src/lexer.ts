// lexer.ts – one source line to tokens (SPEC 2); fiat0's lex().
//
// Layer: port L0. Pure apart from `intern`, which maps a word to its Sym. Literals wrap to
// signed 64 bits as they are read: `-9223372036854775808` lexes as `-` and a wrapped literal.
// A `;` ends the line. Bad characters and unterminated strings are fatal, as in fiat0.
import { die } from './diag.ts';
import type { Where } from './diag.ts';
import type { Tok } from './tokens.ts';
import type { Sym } from './world.ts';

const TWO: ReadonlySet<string> = new Set(['=>', '<<', '>>', '==', '!=', '<=', '>=']);
const ONE: ReadonlySet<string> = new Set('-+*/%&|^~!<>=()[],:$@#{}?\0');
// Character classes by code, not by regex: lexing is most of loading a library (ruledb.ts loads it per probe).
const ID_CHAR = new Uint8Array(256), DIGIT = new Uint8Array(256).fill(99);
for (let c = 0; c < 256; c++) {
  const x = String.fromCharCode(c);
  ID_CHAR[c] = Number((x >= 'A' && x <= 'Z') || (x >= 'a' && x <= 'z') || (x >= '0' && x <= '9') || x === '_' || x === '.');
  if (x >= '0' && x <= '9') DIGIT[c] = c - 48;
  else if (x >= 'a' && x <= 'f') DIGIT[c] = c - 87;
  else if (x >= 'A' && x <= 'F') DIGIT[c] = c - 55;
}
const isIdChar = (c: string): boolean => ID_CHAR[c.charCodeAt(0) & 0xff] === 1 && c.charCodeAt(0) < 256;
/** A digit's value in any base up to 16, or 99. */
const digit = (c: string): number => { const k = c.charCodeAt(0); return k < 256 ? DIGIT[k] : 99; };

export function lex(s: string, at: Where, intern: (name: string) => Sym): Tok[] {
  const out: Tok[] = [];
  const e = s.length;
  let i = 0;
  while (i < e) {
    const c = s[i];
    if (c === ' ' || c === '\t' || c === '\r') { i++; continue; }
    if (c === ';') break;
    if (c >= '0' && c <= '9') {
      let base = 10, d = i;
      if (c === '0' && i + 2 < e && (s[i + 1] === 'x' || s[i + 1] === 'X') && (digit(s[i + 2]) < 16 || s[i + 2] === '_')) { base = 16; d = i + 2; }
      else if (c === '0' && i + 2 < e && (s[i + 1] === 'b' || s[i + 1] === 'B') && '01_'.includes(s[i + 2])) { base = 2; d = i + 2; }
      let v = 0n;
      const bb = BigInt(base);
      for (; d < e && (s[d] === '_' || digit(s[d]) < base); d++) if (s[d] !== '_') v = BigInt.asUintN(64, v * bb + BigInt(digit(s[d])));
      out.push({ kind: 'num', v: BigInt.asIntN(64, v) });
      i = d;
    } else if (isIdChar(c)) {
      const b = i;
      while (i < e && isIdChar(s[i])) i++;
      out.push({ kind: 'id', sym: intern(s.slice(b, i)), local: false });
    } else if (c === '"') {
      const j = s.indexOf('"', i + 1);
      if (j < 0) die(at, "bad character '\"'");
      out.push({ kind: 'str', s: s.slice(i + 1, j) });
      i = j + 1;
    } else if (c === "'" && i + 2 < e && s[i + 1] !== "'" && s[i + 2] === "'") {
      out.push({ kind: 'num', v: BigInt(s.charCodeAt(i + 1)) });
      i += 3;
    } else {
      const l = i + 1 < e && TWO.has(s.slice(i, i + 2)) ? 2 : ONE.has(c) ? 1 : 0;
      if (!l) die(at, 'bad character');
      out.push({ kind: 'op', op: s.slice(i, i + l) });
      i += l;
    }
  }
  return out;
}
