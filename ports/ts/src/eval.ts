// eval.ts – expressions (SPEC 3); fiat0's eval(), atom(), expr().
//
// Layer: port L2. Precedence climbing over a token list. Unknown operands make unknown results;
// errors (division by zero, bad shifts, missing closers) are diagnostics, never fatal. 64-bit
// wrapping: `/` truncates toward zero, `>>` is arithmetic, INT64_MIN / -1 wraps. `+` and `-`
// track how many `$` a value holds (Val.rel). Builtins: known(), last(), bytes(), fits(), len(),
// file(), arg(), byteat(); file() reads through the session's reader once per build.
import type { Tok, Toks } from './tokens.ts';
import { isOp } from './tokens.ts';
import { UNKNOWN, bytesVal, intVal, noClass, wrap64 } from './world.ts';
import type { Val, World } from './world.ts';

interface Cursor { readonly toks: Toks; p: number }

/** The value of the whole token list; leftovers are an error. */
export function evaluate(w: World, toks: Toks): Val {
  const x: Cursor = { toks, p: 0 };
  const v = expr(w, x, 1);
  if (x.p !== toks.length) w.err('trailing tokens');
  return v;
}

/** One comma-separated item from index i: the item, and the index past the comma. */
export function commaItem(t: Toks, i: number): [Toks, number] {
  const a = i;
  let d = 0;
  for (; i < t.length; i++) {
    const x = t[i];
    if (x.kind !== 'op') continue;
    if (x.op === '(' || x.op === '[') d++;
    else if (x.op === ')' || x.op === ']') d--;
    else if (x.op === ',' && !d) break;
  }
  return [t.slice(a, i), i + 1];
}

/** Binary operators by precedence, loosest first. */
export const PREC: ReadonlyMap<string, number> = new Map([
  ['==', 1], ['!=', 1], ['<', 1], ['>', 1], ['<=', 1], ['>=', 1],
  ['|', 2], ['^', 3], ['&', 4], ['<<', 5], ['>>', 5],
  ['+', 6], ['-', 6], ['*', 7], ['/', 7], ['%', 7],
]);
const precOf = (t: Tok): number => (t.kind === 'op' ? PREC.get(t.op) ?? 0 : 0);

const peek = (x: Cursor, o: string): boolean => x.p < x.toks.length && isOp(x.toks[x.p], o);
function close(w: World, x: Cursor, o: string): void {
  if (!peek(x, o)) w.err(`missing ${o}`);
  x.p++;
}
const truth = (b: boolean): Val => intVal(b ? 1n : 0n);

function expr(w: World, x: Cursor, level: number): Val {
  let a = atom(w, x);
  const toks = x.toks;
  while (x.p < toks.length) {
    const t = toks[x.p], p = precOf(t);
    if (!p || p < level || t.kind !== 'op') break;
    x.p++;
    a = binary(w, t.op, a, expr(w, x, p + 1));
  }
  return a;
}

function binary(w: World, op: string, a: Val, b: Val): Val {
  if (a.kind !== 'int' || b.kind !== 'int') return UNKNOWN;
  const x = a.v, y = b.v;
  switch (op) {
    case '+': return a.rel + b.rel <= 1n ? intVal(wrap64(x + y), a.rel + b.rel) : intVal(wrap64(x + y));
    case '-': return a.rel >= b.rel ? intVal(wrap64(x - y), a.rel - b.rel) : intVal(wrap64(x - y));
    case '==': return truth(x === y);
    case '!=': return truth(x !== y);
    case '<': return truth(x < y);
    case '<=': return truth(x <= y);
    case '>': return truth(x > y);
    case '>=': return truth(x >= y);
    case '|': return intVal(x | y);
    case '^': return intVal(x ^ y);
    case '&': return intVal(x & y);
    case '<<': case '>>':
      if (y < 0n || y > 63n) { w.err('shift out of range'); return UNKNOWN; }
      return intVal(op === '<<' ? wrap64(x << y) : x >> y);
    case '*': return intVal(wrap64(x * y));
    case '/': case '%':
      if (y === 0n) { w.err('division by zero'); return UNKNOWN; }
      if (y === -1n) return intVal(op === '/' ? wrap64(-x) : 0n);
      return intVal(op === '/' ? x / y : x % y);
    default: return UNKNOWN;
  }
}

function atom(w: World, x: Cursor): Val {
  const toks = x.toks;
  if (x.p >= toks.length) { w.err('expression ends early'); return UNKNOWN; }
  const t = toks[x.p++];
  switch (t.kind) {
    case 'num': return intVal(t.v);
    case 'str': return bytesVal(t.s);
    case 'pos': return intVal(t.v, 1n);
    case 'grp': return evaluate(w, t.toks);
    case 'op': {
      if (t.op === '(') { const a = expr(w, x, 1); close(w, x, ')'); return a; }
      if (t.op === '-' || t.op === '~' || t.op === '!') {
        const a = atom(w, x);
        if (a.kind !== 'int') return UNKNOWN;
        return intVal(t.op === '-' ? wrap64(-a.v) : t.op === '~' ? ~a.v : a.v === 0n ? 1n : 0n);
      }
      w.err(`unexpected ${t.op}`);
      return UNKNOWN;
    }
    case 'id': return name(w, x, t);
  }
}

/** A word in an expression: a builtin call, a ghost memory cell, or a name's value. */
function name(w: World, x: Cursor, t: Extract<Tok, { kind: 'id' }>): Val {
  const toks = x.toks, s = t.sym, nm = s.name;
  if (!peek(x, '(') && !peek(x, '[')) return noClass(w.value(s));
  if ((nm === 'known' || nm === 'last') && peek(x, '(')) {
    x.p++;
    const q = x.p < toks.length ? toks[x.p] : t;
    x.p++;
    const known = nm === 'known', none = known ? intVal(0n) : UNKNOWN;
    if (q.kind !== 'id' || !q.sym.ghost) {
      while (x.p < toks.length && !peek(x, ')')) x.p++;
      x.p++;
      return none;
    }
    let a: Val;
    if (peek(x, '[')) {
      x.p++;
      const i = expr(w, x, 1);
      x.p += 2;
      if (i.kind !== 'int') return none;
      a = known ? w.ghostMem(q.sym, i.v) : w.ghostCell(q.sym, i.v).last;
    } else {
      x.p++;
      a = known ? w.ghostReg(q.sym) : q.sym.glast;
    }
    return known ? truth(a.kind !== 'unk') : noClass(a);
  }
  if (nm === 'bytes' && peek(x, '(')) {
    x.p++;
    const q = x.p < toks.length ? toks[x.p] : t;
    x.p++;
    close(w, x, ')');
    if (q.kind !== 'id' || q.sym.ubytes === null) return UNKNOWN;
    return bytesVal(q.sym.ubytes);
  }
  if ((nm === 'fits' || nm === 'len' || nm === 'file' || nm === 'arg' || nm === 'byteat') && peek(x, '(')) {
    x.p++;
    const a = expr(w, x, 1);
    let b = UNKNOWN;
    if (peek(x, ',')) { x.p++; b = expr(w, x, 1); }
    close(w, x, ')');
    switch (nm) {
      case 'fits': {
        if (a.kind !== 'int' || b.kind !== 'int') return UNKNOWN;
        const n = a.v, v = b.v;
        return truth(n >= 64n || (n > 0n && v >= -(1n << (n - 1n)) && v < 1n << (n - 1n)));
      }
      case 'byteat':
        if (a.kind !== 'bytes' || b.kind !== 'int' || b.v < 0n || b.v >= a.v) return UNKNOWN;
        return intVal(BigInt(a.bytes.charCodeAt(Number(b.v))));
      case 'len': return a.kind === 'bytes' ? intVal(a.v) : UNKNOWN;
      case 'arg': {
        if (a.kind !== 'int') return UNKNOWN;
        const args = w.session.args;
        return bytesVal(a.v >= 0n && a.v < BigInt(args.length) ? args[Number(a.v)] : '');
      }
      case 'file': {
        if (a.kind !== 'bytes') return UNKNOWN;
        const fn = a.bytes;
        w.intern(fn);
        if (!w.files.has(fn)) w.files.set(fn, w.session.read(fn));
        const f = w.files.get(fn);
        if (f === null || f === undefined) { w.err(`cannot read ${fn}`); return UNKNOWN; }
        return bytesVal(f);
      }
    }
  }
  let a: Val;
  if (s.ghost && peek(x, '[')) {
    x.p++;
    const i = expr(w, x, 1);
    x.p++;
    a = i.kind === 'int' ? w.ghostMem(s, i.v) : UNKNOWN;
  } else a = w.value(s);
  return noClass(a);
}
