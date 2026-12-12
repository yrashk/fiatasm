// loader.ts – read source files into lexed lines; fiat0's load().
//
// Layer: port L0/L1. Follows `include` (cycle limit 64) and builds `use` units on the spot
// (units.ts, SPEC 10.2), appending their exports as `let` lines. Annotations (`@word ...`) stack
// onto the next line appended (World.notes); those above means/state/slice/include/use are
// dropped. Meanings and `state`/`slice` declarations (SPEC 15) never run but are kept for tools:
// a meaning attaches to the closest preceding `rule NAME` header line (docs/MODEL.md), else it
// goes to World.extras with the declarations, in load order.
import { die } from './diag.ts';
import type { Where } from './diag.ts';
import { lex } from './lexer.ts';
import { pattern } from './parser.ts';
import { headName, indexOfOp, isOp, isWord } from './tokens.ts';
import type { Toks } from './tokens.ts';
import { Meaning } from './nodes.ts';
import { loadUnit } from './units.ts';
import type { Line, World } from './world.ts';

/** rel against the directory of base, unless rel is absolute or base has no directory. */
export function resolve(base: string | null, rel: string): string {
  const sl = base ? base.lastIndexOf('/') : -1;
  return rel.startsWith('/') || base === null || sl < 0 ? rel : base.slice(0, sl + 1) + rel;
}

const hasArrow = (t: Toks): boolean => t.some((x) => isOp(x, '=>'));

export function load(w: World, path: string, depth: number): void {
  const text = w.session.read(path);
  if (text === null) die(null, `cannot read ${path}`);
  if (depth > 64) die([path, 1], 'include cycle');
  w.intern(path);
  let n = 0;
  // last: the rule header line an attached meaning would follow; rd: the depth of its block.
  let last: Line | null = null, rd = 0;
  // open: a meaning whose body is still being read, and its if/end depth
  let open: { readonly m: Meaning; depth: number } | null = null;
  let pending: Toks[] = [];   // annotations waiting for the line they describe
  for (const raw of text.split('\n')) {
    n++;
    const at: Where = [path, n];
    const t = lex(raw, at, w.internFn);
    if (!t.length) continue;
    const h = headName(t[0]);
    if (open) {
      open.depth += Number(isWord(t[0], 'if')) - Number(isWord(t[0], 'end'));
      if (open.depth) open.m.lines.push(t);
      else open = null;
      continue;
    }
    if ((h === 'means' || h === 'state' || h === 'slice') && !(t.length === 2 && isOp(t[1], ':'))) {
      pending = [];   // the model keeps annotations on rules, arms and shapes only
      if (h !== 'means') { w.extras.push({ kind: h, toks: t.slice(1), at }); continue; }
      const a = indexOfOp(t, '=>');
      // fiat0 skips meanings unread: a malformed standalone pattern is dropped, no error
      const standalone = a > 1 && t[1].kind === 'id';
      const m = new Meaning(at, standalone ? pattern(w, t.slice(1, a), at) : null);
      if (a >= 0) {
        if (a + 1 < t.length) m.lines.push(t.slice(a + 1));
        if (standalone) w.extras.push(m);
      } else {
        if (t.length > 1) m.lines.push(t.slice(1));
        if (last !== null && !w.meant.has(last)) w.meant.set(last, m);
        else w.extras.push(m);   // follows no rule, or a rule that has one
      }
      if (t.length === 1 || isOp(t[t.length - 1], '=>')) open = { m, depth: 1 };
      last = null;
      continue;
    }
    if (isOp(t[0], '@')) { if (t.length < 2 || t[1].kind !== 'id') die(at, 'an annotation is @word ...'); pending.push(t); continue; }
    let line: Line | null = null;
    if (rd) {
      if (h === 'if' || (h === 'rule' && !hasArrow(t))) rd++;
      else if (h === 'end') rd--;
    } else if (h === 'rule' && t.length > 1) {
      last = line = { toks: t, at }; rd = Number(!hasArrow(t));
    } else last = null;
    if (h === 'include' || h === 'use') pending = [];
    if (h === 'include') {
      const a = t[1];
      if (t.length !== 2 || a.kind !== 'str') die(at, 'include "path"');
      load(w, resolve(path, a.s), depth + 1);
      continue;
    }
    const u = t[1];
    if (h === 'use' && t.length >= 2 && u.kind === 'str') {
      const p = t[3];
      if (t.length !== 4 || !isWord(t[2], 'as') || p.kind !== 'id') die(at, 'use "path" as NAME');
      loadUnit(w, resolve(path, u.s), p.sym, depth + 1, at);
      continue;
    }
    const entry = line ?? { toks: t, at };
    if (pending.length) { w.notes.set(entry, pending); pending = []; }
    w.lines.push(entry);
  }
  if (open) die([path, n], 'means without end');
}
