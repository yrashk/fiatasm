// meanings.ts – meanings (SPEC 15): read a library's state, rules and meanings, find the meaning of a
// statement as written, and bind it to a closed IR (docs/SIMULATE.md section 3).
//
// Layer: port L5. Mirrors ports/python/fiat/meanings.py (itself a mirror of tools/fm/means.c), function for
// function: the same IR text (irRepr) and the same error messages. The reader is its own flat line reader,
// not the L1 parser: it reads only `include`, `let`, `state`, `slice`, `rule` heads and `means` blocks.
//
//   new Lib(paths, read)        read libraries (includes followed); throws MeansError
//   lib.find(stmt, portable)    the meaning that applies and the captures, or null
//   lib.bind(m, found, labels)  the bound IR, a list of statements; throws MeansError
//   irRepr(body)                the IR in Python literal notation, as fiatm prints it
//   unop, binop, call           concrete 64-bit operations (null: undefined; MeansError: an error)
//
// Values are bigints in [0, 2^64). The IR is tuples tagged as in docs/SIMULATE.md 3.5; unbound bodies also
// hold ['v', name], ['file', name, e], ['set', name, e] and ['setf', file, i, e].
import * as ieee from './ieee754.ts';
import { M, MeansError, bitLength } from './ieee754.ts';

export { M, MeansError };

// ------------------------------------------------------------------ SPEC 2 tokens (means.c lex)

export type Tok = readonly ['n', bigint] | readonly ['w', string] | readonly ['s', string] | readonly ['o', string];

const TWO = new Set(['=>', '<<', '>>', '==', '!=', '<=', '>=']);
const ONE = '-+*/%&|^~!<>=()[],:$@#{}?';
const HEX = '0123456789abcdefABCDEF';
const SPACE = ' \t\r\n\f\v';

const alpha = (c: string): boolean => (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c === '_';
const digit = (c: string): boolean => c >= '0' && c <= '9';
const has = (set: string, c: string | undefined): boolean => c !== undefined && c.length === 1 && set.includes(c);

/** Tokens of one line, the comment removed. */
export function lex(line: string, where: string): Tok[] {
  const out: Tok[] = [];
  const n = line.length;
  let i = 0;
  while (i < n) {
    const c = line[i];
    if (c === ';') break;
    if (has(SPACE, c)) {
      while (i < n && has(SPACE, line[i])) i++;
      continue;
    }
    if (c === '0' && i + 2 < n && has('xX', line[i + 1]) && (has(HEX, line[i + 2]) || line[i + 2] === '_')) {
      let j = i + 2, v = 0n;
      while (j < n && (has(HEX, line[j]) || line[j] === '_')) {
        if (line[j] !== '_') v = (v * 16n + BigInt(parseInt(line[j], 16))) & M;
        j++;
      }
      out.push(['n', v]); i = j;
    } else if (c === '0' && i + 2 < n && has('bB', line[i + 1]) && has('01_', line[i + 2])) {
      let j = i + 2, v = 0n;
      while (j < n && has('01_', line[j])) {
        if (line[j] !== '_') v = (v * 2n + BigInt(line[j])) & M;
        j++;
      }
      out.push(['n', v]); i = j;
    } else if (digit(c)) {
      let j = i, v = 0n;
      while (j < n && (digit(line[j]) || line[j] === '_')) {
        if (line[j] !== '_') v = (v * 10n + BigInt(line[j])) & M;
        j++;
      }
      out.push(['n', v]); i = j;
    } else if (c === "'" && i + 2 < n && line[i + 1] !== '\n' && line[i + 2] === "'") {
      out.push(['n', BigInt(line.charCodeAt(i + 1) & 0xFF)]); i += 3;
    } else if (alpha(c) || c === '.') {
      let j = i;
      while (j < n && (alpha(line[j]) || digit(line[j]) || line[j] === '.')) j++;
      out.push(['w', line.slice(i, j)]); i = j;
    } else if (c === '"' && line.indexOf('"', i + 1) >= 0) {
      const e = line.indexOf('"', i + 1);
      out.push(['s', line.slice(i + 1, e)]); i = e + 1;
    } else {
      const two = line.slice(i, i + 2);
      if (two.length === 2 && TWO.has(two)) { out.push(['o', two]); i += 2; }
      else if (has(ONE, c)) { out.push(['o', c]); i += 1; }
      else throw new MeansError(`${where}: bad character '${c}'`);
    }
  }
  return out;
}

/** Tokens joined by spaces (fm_toks_text). */
export const text = (toks: readonly Tok[]): string =>
  toks.map((t) => (t[0] === 'n' ? String(t[1]) : t[0] === 's' ? `"${t[1]}"` : t[1])).join(' ');

const isOp = (t: Tok | undefined, o: string): boolean => t !== undefined && t[0] === 'o' && t[1] === o;
const isWord = (t: Tok | undefined, w: string): boolean => t !== undefined && t[0] === 'w' && t[1] === w;
const tokEq = (a: Tok, b: Tok): boolean => a[0] === b[0] && a[1] === b[1];

// ------------------------------------------------------------------ the IR

export type Ex =
  | readonly ['k', bigint] | readonly ['reg', string, bigint, bigint, bigint, string] | readonly ['st', string]
  | readonly ['tmp', string] | readonly ['v', string] | readonly ['pc'] | readonly ['pcn'] | readonly ['undef']
  | readonly ['file', string, Ex] | readonly ['un', string, Ex] | readonly ['bin', string, Ex, Ex]
  | readonly ['call', string, readonly Ex[]];
export type Reg = Extract<Ex, readonly ['reg', ...unknown[]]>;
export type St =
  | readonly ['trap', string] | readonly ['store', Ex, Ex, Ex] | readonly ['wreg', string, bigint, bigint, bigint, string, Ex]
  | readonly ['wst', string, Ex] | readonly ['wtmp', string, Ex] | readonly ['wpc', Ex]
  | readonly ['if', Ex, readonly St[], readonly St[]] | readonly ['set', string, Ex] | readonly ['setf', string, Ex, Ex];

// ------------------------------------------------------------------ expressions and statements

const PREC: ReadonlyMap<string, number> = new Map([['==', 1], ['!=', 1], ['<', 1], ['<=', 1], ['>', 1], ['>=', 1],
  ['|', 2], ['^', 3], ['&', 4], ['<<', 5], ['>>', 5], ['+', 6], ['-', 6], ['*', 7], ['/', 7], ['%', 7]]);
const FUNCS: ReadonlyMap<string, number> = new Map([
  ['sext', 2], ['zext', 2], ['ult', 2], ['ule', 2], ['lshr', 2], ['udiv', 2], ['urem', 2], ['mulh', 2], ['mulhu', 2],
  ['mulhsu', 2], ['load', 2], ['clz', 1], ['ctz', 1], ['cpop', 1], ['clmul', 2], ['clmulh', 2], ['clmulr', 2],
  ['undefined', 0], ['fexc', 1], ['idx', 1], ['fits', 2], ['decodebitmasks', 3], ['crc32', 4],
  ['udiv128', 3], ['urem128', 3], ['sdiv128', 3], ['srem128', 3]]);

export const funcArity = (f: string): number => FUNCS.get(f) ?? ieee.arity(f);
const prec = (t: Tok): number => (t[0] === 'o' ? PREC.get(t[1]) ?? 0 : 0);

class Bad extends Error {}

/** The expression parser of means.c: the first error wins, as fiatm reports it. */
class Px {
  p = 0;
  msg: string | null = null;
  readonly n: number;
  readonly t: readonly Tok[];
  readonly where: string;
  constructor(t: readonly Tok[], where: string) { this.t = t; this.where = where; this.n = t.length; }

  fail(what: string): never {
    if (this.msg === null) this.msg = `${this.where}: ${what} in ${text(this.t)}`;
    throw new Bad();
  }

  expect(o: string): void {
    if (this.p >= this.n || !isOp(this.t[this.p], o)) this.fail(`expected '${o}'`);
    this.p++;
  }

  atom(): Ex {
    if (this.p >= this.n) this.fail('expression ends early:');
    const t = this.t[this.p++];
    if (t[0] === 'n') return ['k', t[1]];
    if (isOp(t, '(')) { const e = this.ex(1); this.expect(')'); return e; }
    if (t[0] === 'o' && (t[1] === '-' || t[1] === '~' || t[1] === '!')) return ['un', t[1], this.atom()];
    if (isOp(t, '$')) return ['v', '$'];
    if (t[0] === 'w') {
      if (this.p < this.n && isOp(this.t[this.p], '(')) {
        this.p++;
        const args: Ex[] = [];
        if (this.p < this.n && !isOp(this.t[this.p], ')')) {
          for (;;) {
            args.push(this.ex(1));
            if (this.p < this.n && isOp(this.t[this.p], ',')) { this.p++; continue; }
            break;
          }
        } else if (this.p >= this.n) this.fail('expression ends early:');
        this.expect(')');
        if (funcArity(t[1]) !== args.length) {
          if (this.msg === null) this.msg = `${this.where}: unknown function ${t[1]}/${args.length}`;
          throw new Bad();
        }
        return ['call', t[1], args];
      }
      if (t[1] === 'undefined') return ['call', 'undefined', []];
      if (this.p < this.n && isOp(this.t[this.p], '[')) {
        this.p++;
        const e = this.ex(1); this.expect(']');
        return ['file', t[1], e];
      }
      return ['v', t[1]];
    }
    return this.fail(`unexpected '${t[1]}'`);
  }

  ex(level: number): Ex {
    let a = this.atom();
    while (this.p < this.n && this.t[this.p][0] === 'o' && prec(this.t[this.p]) >= level) {
      const o = this.t[this.p][1] as string, pl = prec(this.t[this.p]);
      this.p++;
      a = ['bin', o, a, this.ex(pl + 1)];
    }
    return a;
  }
}

export function parseExpr(t: readonly Tok[], where: string): Ex {
  const P = new Px(t, where);
  try {
    const e = P.ex(1);
    if (P.p !== P.n) P.fail('trailing tokens');
    return e;
  } catch (e) {
    if (e instanceof Bad) throw new MeansError(P.msg ?? '');
    throw e;
  }
}

/** Top-level comma split. */
function splitArgs(t: readonly Tok[]): Tok[][] {
  const parts: Tok[][] = [];
  let d = 0, start = 0;
  t.forEach((x, i) => {
    if (x[0] === 'o' && (x[1] === '(' || x[1] === '[')) d++;
    if (x[0] === 'o' && (x[1] === ')' || x[1] === ']')) d--;
    if (isOp(x, ',') && d === 0) { parts.push(t.slice(start, i)); start = i + 1; }
  });
  parts.push(t.slice(start));
  return parts;
}

function parseStmt(t: readonly Tok[], where: string): St {
  const n = t.length;
  if (n && isWord(t[0], 'trap')) {
    if (n !== 2 || t[1][0] !== 's') throw new MeansError(`${where}: trap "why"`);
    return ['trap', t[1][1]];
  }
  if (n > 2 && isWord(t[0], 'store') && isOp(t[1], '(') && isOp(t[n - 1], ')')) {
    const a = splitArgs(t.slice(2, n - 1));
    if (a.length !== 3) throw new MeansError(`${where}: store(n, address, value)`);
    return ['store', parseExpr(a[0], where), parseExpr(a[1], where), parseExpr(a[2], where)];
  }
  if (n >= 3 && t[0][0] === 'w' && isOp(t[1], '=')) return ['set', t[0][1], parseExpr(t.slice(2), where)];
  if (n >= 5 && t[0][0] === 'w' && isOp(t[1], '[')) {
    const j = t.findIndex((x) => isOp(x, '='));
    if (j >= 0 && isOp(t[j - 1], ']')) return ['setf', t[0][1], parseExpr(t.slice(2, j - 1), where), parseExpr(t.slice(j + 1), where)];
  }
  throw new MeansError(`${where}: not a meaning statement: ${text(t)}`);
}

type Line = readonly [readonly Tok[], string];
const lineIs = (l: Line, w: string): boolean => l[0].length === 1 && isWord(l[0][0], w);

/** Statements from line i up to `else` or `end` into body; returns that line's index. */
function parseBlock(lines: readonly Line[], i: number, whereEnd: string, body: St[]): number {
  for (;;) {
    if (i >= lines.length) throw new MeansError(`${whereEnd}: means without end`);
    const [t, where] = lines[i];
    if (lineIs(lines[i], 'end') || lineIs(lines[i], 'else')) return i;
    if (isWord(t[0], 'if')) {
      const c = parseExpr(t.slice(1), where);
      const th: St[] = [], el: St[] = [];
      i = parseBlock(lines, i + 1, whereEnd, th);
      if (lineIs(lines[i], 'else')) i = parseBlock(lines, i + 1, whereEnd, el);
      body.push(['if', c, th, el]);
      i++;
    } else {
      body.push(parseStmt(t, where));
      i++;
    }
  }
}

// ------------------------------------------------------------------ SPEC 5 patterns

export type Item = readonly ['lit', Tok] | readonly ['cap', string, string | null];

/** The first token is always a literal. */
function pattern(t: readonly Tok[]): Item[] {
  const p: Item[] = [['lit', t[0]]];
  let i = 1;
  while (i < t.length) {
    const x = t[i];
    if (x[0] === 'w') {
      if (i + 2 < t.length && isOp(t[i + 1], ':') && t[i + 2][0] === 'w') { p.push(['cap', x[1], t[i + 2][1] as string]); i += 3; continue; }
      p.push(['cap', x[1], null]);
    } else if (x[0] === 's') p.push(['lit', ['w', x[1]]]);
    else p.push(['lit', x]);
    i++;
  }
  return p;
}

const headKey = (tok: Tok): string => (tok[0] === 'n' ? String(tok[1]) : tok[1]);

// ------------------------------------------------------------------ libraries

export class Meaning {
  readonly pat: Item[];
  readonly body: St[];
  readonly where: string;
  readonly rule: Rule | null;
  constructor(pat: Item[], body: St[], where: string, rule: Rule | null = null) {
    this.pat = pat; this.body = body; this.where = where; this.rule = rule;
  }
}

export class Rule {
  readonly pat: Item[];
  meaning: Meaning | null = null;
  readonly toks: readonly Tok[];
  readonly where: string;
  readonly file: string;
  readonly head: string;
  constructor(toks: readonly Tok[], where: string, file: string, head: string) {
    this.toks = toks; this.where = where; this.file = file; this.head = head;
    this.pat = pattern(toks);
  }
}

/** What a pattern matched: the statement's tokens and the captures [name, lo, hi] in pattern order. */
export class Found {
  readonly t: readonly Tok[];
  readonly caps: [string, number, number][];
  constructor(t: readonly Tok[], caps: [string, number, number][]) { this.t = t; this.caps = caps; }
}

/** From a block opener at i, the index of its matching `end` (if/rule nesting). */
function skip(lines: readonly Line[], i: number): number {
  let d = 1;
  while (d) {
    i++;
    if (i >= lines.length) return lines.length - 1;
    const t = lines[i][0];
    const arrow = t.some((x) => isOp(x, '=>'));
    if (isWord(t[0], 'if') || (isWord(t[0], 'rule') && !arrow)) d++;
    else if (lineIs(lines[i], 'end')) d--;
  }
  return i;
}

/** os.path.normpath, as means.c spells it. */
export function normpath(p: string): string {
  const parts: string[] = [];
  const ab = p.startsWith('/');
  for (const x of p.split('/')) {
    if (x === '' || x === '.') continue;
    if (x === '..') {
      if (parts.length && parts[parts.length - 1] !== '..') parts.pop();
      else if (!ab) parts.push(x);
    } else parts.push(x);
  }
  const s = (ab ? '/' : '') + parts.join('/');
  return s || '.';
}

const basename = (p: string): string => p.slice(p.lastIndexOf('/') + 1);

/** Register names, constants, state declarations, rules and meanings of a set of libraries. */
export class Lib {
  readonly regs = new Map<string, [string, bigint]>();     // name -> [class, value], definition order
  readonly lets = new Map<string, bigint>();
  readonly rules: Rule[] = [];
  readonly standalone: Meaning[] = [];
  readonly files = new Map<string, [bigint, bigint | null]>();   // name -> [count, zero register or null]
  readonly scalars = new Map<string, bigint>();              // name -> bits
  readonly slices = new Map<string, [string, bigint, bigint, string]>();   // class -> [file, lo, bits, mode]
  private readonly seen = new Set<string>();
  private readonly byHead = new Map<string, number[]>();
  private readonly standHead = new Map<string, number[]>();

  private readonly read: (p: string) => string;

  constructor(paths: readonly string[], read: (p: string) => string) {
    this.read = read;
    for (const p of paths) this.load(p);
    this.rules.forEach((r, i) => push(this.byHead, r.head, i));
    this.standalone.forEach((m, i) => push(this.standHead, headKey((m.pat[0] as readonly ['lit', Tok])[1]), i));
  }

  // ---- reading

  private constOf(e: Ex): bigint | null {
    switch (e[0]) {
      case 'k': return e[1];
      case 'v': return this.regs.has(e[1]) ? this.regs.get(e[1])![1] : this.lets.get(e[1]) ?? null;
      case 'un': { const a = this.constOf(e[2]); return a === null ? null : unop(e[1], a); }
      case 'bin': {
        const a = this.constOf(e[2]), b = this.constOf(e[3]);
        return a === null || b === null ? null : binop(e[1], a, b);
      }
      default: return null;
    }
  }

  private let_(t: readonly Tok[], where: string): void {
    const n = t.length;
    try {
      if (n >= 6 && isOp(t[2], ':') && t[3][0] === 'w' && isOp(t[4], '=')) {
        const v = this.constOf(parseExpr(t.slice(5), where));
        if (v !== null) this.regs.set(t[1][1] as string, [t[3][1], v]);
      } else if (n >= 4 && isOp(t[2], '=')) {
        const v = this.constOf(parseExpr(t.slice(3), where));
        if (v !== null) this.lets.set(t[1][1] as string, v);
      }
    } catch (e) {
      if (!(e instanceof MeansError)) throw e;
    }
  }

  private state(t0: readonly Tok[], where: string): void {
    const t = t0.slice(1), n = t.length;
    if (isWord(t0[0], 'slice')) {
      if (n === 10 && isOp(t[1], '=') && isOp(t[3], '[') && t[4][0] === 'n' && isOp(t[5], ':') &&
          t[6][0] === 'n' && isOp(t[7], ']') && isWord(t[8], 'write') && t[9][0] === 'w' &&
          ['zext', 'merge', 'sext'].includes(t[9][1]) && t[0][0] === 'w' && t[2][0] === 'w') {
        this.slices.set(t[0][1], [t[2][1], t[4][1], t[6][1] - t[4][1], t[9][1]]);
        return;
      }
      throw new MeansError(`${where}: slice CLASS = FILE[LO:HI] write zext|merge|sext`);
    }
    if ((n === 4 || n === 6) && t[0][0] === 'w' && isOp(t[1], '[') && t[2][0] === 'n' && isOp(t[3], ']') &&
        (n === 4 || (isWord(t[4], 'zero') && t[5][0] === 'n'))) {
      this.files.set(t[0][1], [t[2][1], n === 6 ? t[5][1] as bigint : null]);
      return;
    }
    let ok = n >= 3 && t[n - 1][0] === 'n' && isOp(t[n - 2], ':');
    for (let i = 0; i < n - 2 && ok; i++) ok = i % 2 === 0 ? t[i][0] === 'w' : isOp(t[i], ',');
    if (ok && (n - 2) % 2 === 1) {
      for (let i = 0; i < n - 2; i += 2) this.scalars.set(t[i][1] as string, t[n - 1][1] as bigint);
      return;
    }
    throw new MeansError(`${where}: state FILE[N] [zero K]  or  state NAME, ... : BITS`);
  }

  private means(lines: readonly Line[], i: number, last: Rule | null): number {
    const [t, where] = lines[i];
    const k = t.findIndex((x) => isOp(x, '=>'));
    if (k >= 0) {
      const pat = pattern(k > 1 ? t.slice(1, k) : t.slice(k, k + 1));
      const body: St[] = [];
      if (k === t.length - 1) i = parseBlock(lines, i + 1, where, body);
      else body.push(parseStmt(t.slice(k + 1), where));
      this.standalone.push(new Meaning(pat, body, where));
      return i;
    }
    if (last === null) throw new MeansError(`${where}: an attached meaning must follow its rule (or write means PATTERN => ...)`);
    const body: St[] = [];
    if (t.length === 1) i = parseBlock(lines, i + 1, where, body);
    else body.push(parseStmt(t.slice(1), where));
    if (last.meaning !== null) throw new MeansError(`${where}: rule ${last.where} already has a meaning`);
    last.meaning = new Meaning(last.pat, body, where, last);
    return i;
  }

  private load(path0: string): void {
    const ip = normpath(path0);
    if (this.seen.has(ip)) return;
    this.seen.add(ip);
    let src: string;
    try { src = this.read(ip); } catch { throw new MeansError(`${ip}: cannot open`); }
    const lines: Line[] = [];
    src.split('\n').forEach((line, no) => {
      const where = `${ip}:${no + 1}`;
      const t = lex(line, where);
      if (t.length) lines.push([t, where]);
    });
    let last: Rule | null = null;
    for (let i = 0; i < lines.length; i++) {
      const [t, where] = lines[i];
      const h = t[0];
      if (isOp(h, '@')) continue;
      const label = t.length === 2 && isOp(t[1], ':');
      const arrow = t.findIndex((x) => isOp(x, '=>'));
      if (isWord(h, 'include') && t.length === 2 && t[1][0] === 's') {
        let inc = t[1][1];
        if (!inc.startsWith('/')) {
          const d = ip.lastIndexOf('/');
          inc = d > 0 ? ip.slice(0, d) + '/' + inc : inc;
        }
        this.load(inc);
        last = null;
      } else if (isWord(h, 'let') && t.length >= 4) {
        this.let_(t, where); last = null;
      } else if (h[0] === 'w' && (h[1] === 'state' || h[1] === 'slice') && !label) {
        this.state(t, where);
      } else if (isWord(h, 'means') && !label) {
        i = this.means(lines, i, last); last = null;
      } else if (isWord(h, 'rule')) {
        if (t.length === 1) { i = skip(lines, i); last = null; }
        else {
          const a = arrow >= 0 ? arrow : t.length;
          const r = new Rule(t.slice(1, a), where, ip, headKey(t[1]));
          this.rules.push(r);
          last = r;
          if (arrow < 0) i = skip(lines, i);
        }
      } else last = null;
    }
  }

  // ---- finding

  private match(pat: readonly Item[], t: readonly Tok[]): Found | null {
    if (pat.length > 32) return null;
    const caps: [string, number, number][] = [];
    const nt = t.length;
    const go = (pi: number, ti: number): boolean => {
      if (pi === pat.length) return ti === nt;
      const k = pat[pi];
      if (k[0] === 'lit') return ti < nt && tokEq(t[ti], k[1]) && go(pi + 1, ti + 1);
      if (k[2] !== null) {
        if (ti < nt && t[ti][0] === 'w') {
          const r = this.regs.get(t[ti][1] as string);
          if (r && r[0] === k[2]) {
            caps.push([k[1], ti, ti + 1]);
            if (go(pi + 1, ti + 1)) return true;
            caps.pop();
          }
        }
        return false;
      }
      let d = 0;
      for (let e = ti; e < nt; e++) {
        const x = t[e];
        if (x[0] === 'o' && (x[1] === '(' || x[1] === '[')) d++;
        if (x[0] === 'o' && (x[1] === ')' || x[1] === ']')) d--;
        if (d < 0 || (isOp(x, ',') && d === 0)) return false;
        if (d === 0) {
          caps.push([k[1], ti, e + 1]);
          if (go(pi + 1, e + 1)) return true;
          caps.pop();
        }
      }
      return false;
    };
    return go(0, 0) ? new Found(t, caps) : null;
  }

  /** The meaning of a statement as written and what it matched, or null (fm_find). */
  find(stmt: string, portable = false): [Meaning, Found] | null {
    let t: Tok[];
    try { t = lex(stmt, '?'); } catch (e) { if (e instanceof MeansError) return null; throw e; }
    if (!t.length || t[0][0] !== 'w') return null;
    const h = t[0][1];
    const bs = this.standHead.get(h) ?? [], br = this.byHead.get(h) ?? [];
    if (portable) {
      for (let j = bs.length - 1; j >= 0; j--) {
        const f = this.match(this.standalone[bs[j]].pat, t);
        if (f) return [this.standalone[bs[j]], f];
      }
      for (let j = br.length - 1; j >= 0; j--) {
        const r = this.rules[br[j]];
        const f = this.match(r.pat, t);
        if (f && r.meaning && basename(r.file).startsWith('lira-')) return [r.meaning, f];
      }
      return null;
    }
    for (let j = br.length - 1; j >= 0; j--) {
      const r = this.rules[br[j]];
      const f = this.match(r.pat, t);
      if (f) {
        if (r.meaning) return [r.meaning, f];
        break;
      }
    }
    for (let j = bs.length - 1; j >= 0; j--) {
      const f = this.match(this.standalone[bs[j]].pat, t);
      if (f) return [this.standalone[bs[j]], f];
    }
    return null;
  }

  // ---- binding

  /** The meaning with captures and names resolved and constants folded (fm_bind). labels: [name, value] in
   * order, the first of a name counting; '$' is the statement's address. */
  bind(m: Meaning, f: Found, labels: [string, bigint][] = []): St[] {
    return new Binder(this, m, f, labels).run();
  }
}

function push<K, V>(m: Map<K, V[]>, k: K, v: V): void {
  const a = m.get(k);
  if (a) a.push(v); else m.set(k, [v]);
}

export const ones = (bits: bigint): bigint => (bits >= 64n ? M : (1n << bits) - 1n);

class Binder {
  private readonly temps: string[] = [];
  private readonly capx = new Map<number, Ex>();
  private readonly L: Lib;
  private readonly m: Meaning;
  private readonly f: Found;
  private readonly labels: [string, bigint][];
  constructor(L: Lib, m: Meaning, f: Found, labels: [string, bigint][]) { this.L = L; this.m = m; this.f = f; this.labels = labels; }

  label(n: string): bigint | null {
    for (const [k, v] of this.labels) if (k === n) return v & M;
    return null;
  }

  capIndex(n: string): number {
    for (let i = this.f.caps.length - 1; i >= 0; i--) if (this.f.caps[i][0] === n) return i;
    return -1;
  }

  regOf(name: string): Reg {
    const [cls, v] = this.L.regs.get(name)!;
    const sl = this.L.slices.get(cls);
    if (sl) return ['reg', sl[0], v, sl[1], sl[2], sl[3]];
    if (!this.L.files.has(cls)) throw new MeansError(`no state for register class ${cls} (write \`state ${cls}[N]\`)`);
    return ['reg', cls, v, 0n, 64n, 'zext'];
  }

  nameFree(e: Ex): Ex {
    switch (e[0]) {
      case 'v': {
        if (this.L.regs.has(e[1])) return this.regOf(e[1]);
        const v = this.label(e[1]);
        if (v !== null) return ['k', v];
        if (this.L.lets.has(e[1])) return ['k', this.L.lets.get(e[1])!];
        throw new MeansError(`${this.m.where}: unknown name ${e[1]} in operand`);
      }
      case 'un': return ['un', e[1], this.nameFree(e[2])];
      case 'bin': return ['bin', e[1], this.nameFree(e[2]), this.nameFree(e[3])];
      case 'call': return ['call', e[1], e[2].map((a) => this.nameFree(a))];
      default: return e;
    }
  }

  capture(ci: number): Ex {
    const c = this.capx.get(ci);
    if (c) return c;
    const [, lo, hi] = this.f.caps[ci];
    const t = this.f.t;
    let x: Ex;
    if (hi - lo === 1 && t[lo][0] === 'w' && this.L.regs.has(t[lo][1] as string)) x = this.regOf(t[lo][1] as string);
    else x = this.nameFree(parseExpr(t.slice(lo, hi), this.m.where));
    this.capx.set(ci, x);
    return x;
  }

  zeroReg(r: Reg): boolean {
    const f = this.L.files.get(r[1]);
    return f !== undefined && f[1] !== null && r[2] === f[1];
  }

  fold(e: Ex): Ex {
    if (e[0] === 'reg' && this.zeroReg(e)) return ['k', 0n];
    if (e[0] === 'un' && e[2][0] === 'k') return ['k', unop(e[1], e[2][1])];
    if (e[0] === 'bin' && e[2][0] === 'k' && e[3][0] === 'k') {
      if ((e[1] === '/' || e[1] === '%') && e[3][1] === 0n) return ['undef'];
      return ['k', binop(e[1], e[2][1], e[3][1])!];
    }
    if (e[0] === 'call' && e[1] !== 'load' && e[2].every((a) => a[0] === 'k')) {
      const v = call(e[1], e[2].map((a) => (a as readonly ['k', bigint])[1]));
      return v === null ? ['undef'] : ['k', v];
    }
    return e;
  }

  fix(e: Ex): Ex {
    switch (e[0]) {
      case 'reg': return this.fold(e);
      case 'un': return this.fold(['un', e[1], this.fix(e[2])]);
      case 'bin': { const a = this.fix(e[2]); return this.fold(['bin', e[1], a, this.fix(e[3])]); }
      case 'call': return this.fold(['call', e[1], e[2].map((a) => this.fix(a))]);
      default: return e;
    }
  }

  expr(e: Ex): Ex {
    switch (e[0]) {
      case 'k': return e;
      case 'v': {
        const n = e[1];
        if (this.temps.includes(n)) return ['tmp', n];
        const ci = this.capIndex(n);
        if (ci >= 0) return this.capture(ci);
        if (n === 'pc') return ['pc'];
        if (n === 'pc.next') return ['pcn'];
        if (this.L.scalars.has(n)) return ['st', n];
        if (this.L.regs.has(n)) return this.regOf(n);
        const v = this.label(n);
        if (v !== null) return ['k', v];
        if (this.L.lets.has(n)) return ['k', this.L.lets.get(n)!];
        throw new MeansError(`${this.m.where}: unknown name ${n}`);
      }
      case 'file': return this.fold(this.filereg(e[1], e[2]));
      case 'un': return this.fold(['un', e[1], this.expr(e[2])]);
      case 'bin': { const a = this.expr(e[2]); return this.fold(['bin', e[1], a, this.expr(e[3])]); }
      case 'call': {
        const f = e[1], a = e[2];
        if (f === 'undefined') return ['undef'];
        if (f === 'idx') {
          const a0 = a[0];
          const ci = a.length === 1 && a0[0] === 'v' ? this.capIndex(a0[1]) : -1;
          if (ci < 0) throw new MeansError(`${this.m.where}: idx takes a register operand`);
          const r = this.capture(ci);
          if (r[0] !== 'reg') throw new MeansError(`${this.m.where}: idx(${(a0 as readonly ['v', string])[1]}): not a register`);
          return ['k', r[2]];
        }
        if (f === 'fexc') {
          const a0 = a[0];
          if (a.length !== 1 || a0[0] !== 'call' || ieee.arity(a0[1]) < 0) throw new MeansError(`${this.m.where}: fexc takes one floating-point operation`);
          return this.fold(['call', 'fexc.' + a0[1], a0[2].map((x) => this.expr(x))]);
        }
        return this.fold(['call', f, a.map((x) => this.expr(x))]);
      }
      default: throw new MeansError('bad expression');
    }
  }

  filereg(f: string, ie: Ex): Reg {
    const F = this.L.files.get(f);
    if (!F) throw new MeansError(`${this.m.where}: ${f}[...]: no state file ${f}`);
    const i = this.fix(this.expr(ie));
    if (i[0] !== 'k' || i[1] >= F[0]) throw new MeansError(`${this.m.where}: ${f}[...]: the index must be a constant register number`);
    return ['reg', f, i[1], 0n, 64n, 'zext'];
  }

  wreg(r: Reg, v: Ex): St {
    if (this.zeroReg(r)) return ['wtmp', '.discard', v];
    return ['wreg', r[1], r[2], r[3], r[4], r[5], v];
  }

  stmts(body: readonly St[], out: St[]): void {
    for (const st of body) {
      switch (st[0]) {
        case 'trap': out.push(st); break;
        case 'store': out.push(['store', this.fix(this.expr(st[1])), this.fix(this.expr(st[2])), this.fix(this.expr(st[3]))]); break;
        case 'setf': {
          const r = this.filereg(st[1], st[2]);
          out.push(this.wreg(r, this.fix(this.expr(st[3]))));
          break;
        }
        case 'if': {
          const c = this.fix(this.expr(st[1]));
          if (c[0] === 'k') this.stmts(c[1] ? st[2] : st[3], out);
          else {
            const th: St[] = [], el: St[] = [];
            this.stmts(st[2], th);
            this.stmts(st[3], el);
            out.push(['if', c, th, el]);
          }
          break;
        }
        case 'set': {
          const n = st[1];
          const v = this.fix(this.expr(st[2]));
          const ci = this.capIndex(n);
          if (n === 'pc') out.push(['wpc', v]);
          else if (ci >= 0) {
            const r = this.capture(ci);
            if (r[0] !== 'reg') throw new MeansError(`${this.m.where}: cannot write operand ${n}: it is not a register`);
            out.push(this.wreg(r, v));
          } else if (this.L.scalars.has(n)) out.push(['wst', n, v]);
          else if (this.L.regs.has(n)) out.push(this.wreg(this.regOf(n), v));
          else {
            if (!this.temps.includes(n)) {
              if (this.temps.length === 256) throw new MeansError('too many temporaries');
              this.temps.push(n);
            }
            out.push(['wtmp', n, v]);
          }
          break;
        }
        default: throw new MeansError('bad statement');
      }
    }
  }

  run(): St[] {
    const out: St[] = [];
    this.stmts(this.m.body, out);
    return endsAtTrap(out);
  }
}

const traps = (body: readonly St[]): boolean => body.some((x) => x[0] === 'trap' || (x[0] === 'if' && (traps(x[2]) || traps(x[3]))));

/** Nothing runs after a trap: statements after an `if` that traps move into both arms. */
function endsAtTrap(b: readonly St[]): St[] {
  const out: St[] = [];
  for (let j = 0; j < b.length; j++) {
    const x = b[j];
    if (x[0] === 'trap') { out.push(x); return out; }
    if (x[0] === 'if' && j + 1 < b.length && traps([x])) {
      const rest = b.slice(j + 1);
      out.push(['if', x[1], endsAtTrap([...x[2], ...rest]), endsAtTrap([...x[3], ...rest])]);
      return out;
    }
    out.push(x);
  }
  return out;
}

// ------------------------------------------------------------------ Python notation (fm_ir_repr)

function rstr(v: string): string {
  const q = v.includes("'") && !v.includes('"') ? '"' : "'";
  let s = q;
  for (const c of v) s += c === '\\' ? '\\\\' : c === q ? '\\' + c : c;
  return s + q;
}

function rx(x: Ex): string {
  switch (x[0]) {
    case 'k': return `('k', ${x[1]})`;
    case 'reg': return `('reg', ${rstr(x[1])}, ${x[2]}, ${x[3]}, ${x[4]}, ${rstr(x[5])})`;
    case 'st': case 'tmp': case 'v': return `('${x[0]}', ${rstr(x[1])})`;
    case 'pc': case 'pcn': case 'undef': return `('${x[0]}',)`;
    case 'file': return `('file', ${rstr(x[1])}, ${rx(x[2])})`;
    case 'un': return `('un', ${rstr(x[1])}, ${rx(x[2])})`;
    case 'bin': return `('bin', ${rstr(x[1])}, ${rx(x[2])}, ${rx(x[3])})`;
    case 'call': return `('call', ${rstr(x[1])}, [${x[2].map(rx).join(', ')}])`;
  }
}

function rs(s: St): string {
  switch (s[0]) {
    case 'trap': return `('trap', ${rstr(s[1])})`;
    case 'store': return `('store', ${rx(s[1])}, ${rx(s[2])}, ${rx(s[3])})`;
    case 'wreg': return `('wreg', ${rstr(s[1])}, ${s[2]}, ${s[3]}, ${s[4]}, ${rstr(s[5])}, ${rx(s[6])})`;
    case 'wst': case 'wtmp': case 'set': return `('${s[0]}', ${rstr(s[1])}, ${rx(s[2])})`;
    case 'wpc': return `('wpc', ${rx(s[1])})`;
    case 'setf': return `('setf', ${rstr(s[1])}, ${rx(s[2])}, ${rx(s[3])})`;
    case 'if': return `('if', ${rx(s[1])}, ${irRepr(s[2])}, ${irRepr(s[3])})`;
  }
}

export const irRepr = (body: readonly St[]): string => '[' + body.map(rs).join(', ') + ']';

// ------------------------------------------------------------------ concrete operations (means.c)

export const sg = (v: bigint): bigint => (v >> 63n ? v - (1n << 64n) : v);
const B = (x: boolean): bigint => (x ? 1n : 0n);
const abs = (x: bigint): bigint => (x < 0n ? -x : x);

export function unop(o: string, a: bigint): bigint {
  if (o === '-') return -a & M;
  if (o === '~') return ~a & M;
  return B(a === 0n);
}

/** null: undefined (a zero divisor). */
export function binop(o: string, a: bigint, b: bigint): bigint | null {
  switch (o) {
    case '+': return (a + b) & M;
    case '-': return (a - b) & M;
    case '*': return (a * b) & M;
    case '&': return a & b;
    case '|': return a | b;
    case '^': return a ^ b;
    case '/': case '%': {
      if (!b) return null;
      const x = sg(a), y = sg(b);
      let q = abs(x) / abs(y);
      if ((x < 0n) !== (y < 0n)) q = -q;
      return o === '/' ? q & M : (a - q * b) & M;
    }
    case '<<': return b < 64n ? (a << b) & M : 0n;
    case '>>': return (sg(a) >> (b < 63n ? b : 63n)) & M;
    case '<': return B(sg(a) < sg(b));
    case '<=': return B(sg(a) <= sg(b));
    case '>': return B(sg(a) > sg(b));
    case '>=': return B(sg(a) >= sg(b));
    case '==': return B(a === b);
    case '!=': return B(a !== b);
  }
  throw new MeansError(`bad operator ${o}`);
}

function decodeBitMasks(N: bigint, immr: bigint, imms: bigint): bigint | null {
  const combined = (N << 6n) | (~imms & 0x3Fn);
  if (combined === 0n) return null;
  const length = bitLength(combined) - 1;
  if (length < 1) return null;
  if (length > 6) throw new MeansError(`decodebitmasks: N ${N}`);
  const levels = (1n << BigInt(length)) - 1n;
  const S = imms & levels, R = immr & levels;
  if (S === levels) return null;
  const esize = 1n << BigInt(length);
  const emask = ones(esize);
  let welem = S + 1n >= 64n ? M : (1n << (S + 1n)) - 1n;
  if (R) welem = ((welem >> R) | (welem << (esize - R))) & emask;
  let o = 0n;
  for (let k = 0n; k < 64n; k += esize) o |= welem << k;
  return o & M;
}

/** A builtin on constants (fm_call): the value, null for undefined; MeansError on a bad width or name. */
export function call(f: string, a: readonly bigint[]): bigint | null {
  switch (f) {
    case 'sext': {
      const w = a[0];
      let x = a[1];
      if (w < 1n || w > 64n) throw new MeansError(`sext width ${w}`);
      if (w < 64n) {
        x &= (1n << w) - 1n;
        if (x >> (w - 1n)) x = (x - (1n << w)) & M;
      }
      return x;
    }
    case 'zext': {
      const w = a[0];
      if (w > 64n) throw new MeansError(`zext width ${w}`);
      return w === 64n ? a[1] : a[1] & ((1n << w) - 1n);
    }
    case 'ult': return B(a[0] < a[1]);
    case 'ule': return B(a[0] <= a[1]);
    case 'lshr': return a[1] < 64n ? a[0] >> a[1] : 0n;
    case 'udiv': case 'urem':
      if (!a[1]) return null;
      return f === 'udiv' ? a[0] / a[1] : a[0] % a[1];
    case 'mulhu': return (a[0] * a[1]) >> 64n;
    case 'mulh': return ((sg(a[0]) * sg(a[1])) >> 64n) & M;
    case 'mulhsu': return ((sg(a[0]) * a[1]) >> 64n) & M;
    case 'udiv128': case 'urem128': case 'sdiv128': case 'srem128': {
      const num = (a[0] << 64n) | a[1], d = a[2];
      if (!d) return null;
      if (f[0] === 's') {
        const n = a[0] >> 63n ? num - (1n << 128n) : num;
        const sd = sg(d);
        let q = abs(n) / abs(sd), r = abs(n) % abs(sd);
        if ((n < 0n) !== (sd < 0n)) q = -q;
        if (n < 0n) r = -r;
        return (f[1] === 'd' ? q : r) & M;
      }
      return (f[1] === 'd' ? num / d : num % d) & M;
    }
    case 'clz': return BigInt(64 - bitLength(a[0]));
    case 'ctz': return a[0] ? BigInt(bitLength(a[0] & -a[0]) - 1) : 64n;
    case 'cpop': { let c = 0n; for (const ch of a[0].toString(2)) if (ch === '1') c++; return c; }
    case 'crc32': {
      const poly = a[0], v = a[2], nb = a[3];
      let acc = a[1] & 0xFFFFFFFFn;
      if (nb > 1n << 20n) throw new MeansError(`crc32: ${nb} bytes`);
      const n = 8 * Number(nb);
      for (let k = 0; k < n; k++) {
        acc ^= k < 64 ? (v >> BigInt(k)) & 1n : 0n;
        acc = (acc >> 1n) ^ (acc & 1n ? poly : 0n);
      }
      return acc;
    }
    case 'fits': {
      const w = a[0], v = sg(a[1]);
      if (w === 0n) throw new MeansError('fits width 0');
      if (w >= 64n) return 1n;
      const lim = 1n << (w - 1n);
      return B(-lim <= v && v < lim);
    }
    case 'decodebitmasks': return decodeBitMasks(a[0], a[1], a[2]);
    case 'clmul': case 'clmulh': case 'clmulr': {
      let x = 0n;
      for (let i = 0n; i < 64n; i++) if ((a[1] >> i) & 1n) x ^= a[0] << i;
      return (f === 'clmul' ? x : f === 'clmulh' ? x >> 64n : x >> 63n) & M;
    }
  }
  if (f.startsWith('fexc.')) return ieee.call(f.slice(5), true, [...a]);
  if (ieee.arity(f) >= 0) return ieee.call(f, false, [...a]);
  throw new MeansError(f);
}
