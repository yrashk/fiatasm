// parser.ts – loaded lines to the model (L1); fiat0's parse().
//
// Layer: port L1. Builds statements, `if` blocks, rules (one-line, block, or `|` arms with
// guards) and shapes (lines, gaps with `!` exclusions, blocks, `=> if` guard, body) from
// World.lines. Source `with "path"` overlays are noted in the session. While a rule's or shape's
// body is parsed its captures are marked (Sym.capd), so `ghost NAME` there declares no ghost.
import { die } from './diag.ts';
import type { Where } from './diag.ts';
import { isMany, isOp, isWord, indexOfOp, word } from './tokens.ts';
import type { Toks } from './tokens.ts';
import { NO_NOTES, Rule, Shape, capPat, litPat, stmt } from './nodes.ts';
import type { Arm, Node, Not, Pat, Pattern, SLine } from './nodes.ts';
import { resolve } from './loader.ts';
import type { World } from './world.ts';

/** A rule pattern: the head word, then captures (`NAME`, `NAME:CLASS`) and literals. */
export function pattern(w: World, t: Toks, at: Where): Pat[] {
  const t0 = t[0];
  if (!t.length || t0.kind !== 'id') die(at, 'a rule begins with a word');
  const p: Pat[] = [litPat(t0)];
  for (let i = 1; i < t.length; i++) {
    const x = t[i];
    if (x.kind === 'id') {
      const c = t[i + 2];
      if (i + 2 < t.length && isOp(t[i + 1], ':') && c.kind === 'id') { p.push(capPat(x, x.sym, c.sym)); i += 2; }
      else p.push(capPat(x, x.sym));
    } else if (x.kind === 'str') p.push(litPat(word(w.intern(x.s))));
    else p.push(litPat(x));
  }
  return p;
}

/** `NAME :` as a pattern: a capture, then the colon. */
const labelPat = (t: Toks): Pat[] | null => {
  const x0 = t[0];
  return t.length === 2 && x0.kind === 'id' && isOp(t[1], ':') ? [capPat(x0, x0.sym), litPat(t[1])] : null;
};

function markCaps(p: Pattern, on: boolean): void {
  for (const q of p) if (!q.lit) q.cap.capd = on;
}
function markLine(l: SLine, on: boolean): void {
  if (l.kind === 'line') markCaps(l.pat, on);
  else l.name.capd = on;
}

/** Append n; a top-level `ghost NAME` statement declares NAME a ghost unless it is a capture. */
function add(out: Node[], n: Node): void {
  if (n.kind === 'stmt' && n.toks.length > 1 && isWord(n.toks[0], 'ghost')) {
    const g = n.toks[1];
    if (g.kind === 'id' && !g.sym.capd) g.sym.ghost = true;
  }
  out.push(n);
}

const atEnd = (w: World, p: number): boolean => p < w.lines.length && w.lines[p].toks.length === 1 && isWord(w.lines[p].toks[0], 'end');
const beginsWord = (w: World, p: number, s: string): boolean => p < w.lines.length && isWord(w.lines[p].toks[0], s);
const beginsOp = (w: World, p: number, o: string): boolean => p < w.lines.length && isOp(w.lines[p].toks[0], o);

/** Parse lines from p into out until the end (or, inner, a block's `end`, `else` or `|`). The next line. */
export function parse(w: World, out: Node[], p: number, inner: boolean): number {
  const L = w.lines;
  while (p < L.length) {
    const line = L[p], { toks: t, at } = line;
    const h = t[0];
    if (inner && (isWord(h, 'end') || isWord(h, 'else') || isOp(h, '|'))) return p;
    if (!inner && !w.session.loadingOverlay && isWord(h, 'with')) {
      const a = t[1];
      if (t.length !== 2 || a.kind !== 'str') die(at, 'with "path"');
      w.session.srcOvers.push(resolve(at[0], a.s));
      p++;
      continue;
    }
    if (isWord(h, 'if')) {
      const then: Node[] = [], els: Node[] = [];
      p = parse(w, then, p + 1, true);
      if (beginsWord(w, p, 'else')) p = parse(w, els, p + 1, true);
      if (!atEnd(w, p)) die(at, 'block has no end');
      p++;
      add(out, { kind: 'if', cond: t.slice(1), then, else: els, at });
    } else if (isWord(h, 'rule')) {
      if (t.length === 1) { p = parseShape(w, out, p, at); continue; }
      const means = w.meant.get(line) ?? null;
      const notes = w.notes.get(line) ?? NO_NOTES;
      const a = indexOfOp(t, '=>');
      const arms: Arm[] = [];
      let pat: Pat[];
      if (a >= 0) {   // rule PATTERN => STATEMENT
        pat = pattern(w, t.slice(1, a), at);
        markCaps(pat, true);
        const body: Node[] = [];
        add(body, stmt(t.slice(a + 1), at));
        arms.push({ guard: [], body, notes: NO_NOTES });
        p++;
      } else {
        pat = pattern(w, t.slice(1), at);
        p++;
        markCaps(pat, true);
        if (!beginsOp(w, p, '|')) {
          const body: Node[] = [];
          p = parse(w, body, p, true);
          arms.push({ guard: [], body, notes: NO_NOTES });
        } else while (beginsOp(w, p, '|')) {   // | GUARD => STATEMENT, or | GUARD and a block
          const { toks: x, at: xw } = L[p];
          const an = w.notes.get(L[p]) ?? NO_NOTES;
          const b = indexOfOp(x, '=>');
          const body: Node[] = [];
          if (b >= 0) { add(body, stmt(x.slice(b + 1), xw)); arms.push({ guard: x.slice(1, b), body, notes: an }); p++; }
          else { p = parse(w, body, p + 1, true); arms.push({ guard: x.slice(1), body, notes: an }); }
        }
        if (!atEnd(w, p)) die(at, 'block has no end');
        p++;
      }
      markCaps(pat, false);
      add(out, new Rule(at, pat, arms, means, notes));
    } else if (isWord(h, 'end') || isWord(h, 'else')) die(at, isWord(h, 'end') ? 'stray end' : 'stray else');
    else { add(out, stmt(t, at)); p++; }
  }
  return p;
}

/** `rule` alone: shape lines up to `=> [if GUARD]`, then the body up to `end`. The next line. */
function parseShape(w: World, out: Node[], p: number, at: Where): number {
  const L = w.lines, p0 = p;
  let q = p + 1;
  while (q < L.length && !beginsOp(w, q, '=>')) q++;
  if (q === L.length) die(at, 'shape has no =>');
  const lines: SLine[] = [];
  let gapNots: Not[] | null = null;   // the exclusions of the line above, if it is a gap
  for (let i = p + 1; i < q; i++) {
    const { toks: x, at: xw } = L[i];
    const x0 = x[0], x1 = x[1], x2 = x[2], x3 = x[3];
    let l: SLine;
    if (x0.kind === 'id' && isMany(x0.sym)) {
      if (x.length === 4 && x1.kind === 'num' && isOp(x2, ',') && x3.kind === 'num' && x1.v >= 0n && x1.v <= x3.v) {
        const nots: Not[] = [];
        l = { kind: 'gap', name: x0.sym, lo: Number(x1.v), hi: Number(x3.v > 1n << 24n ? 1n << 24n : x3.v), nots };
        gapNots = nots;
      } else if (x.length !== 1) die(xw, 'a gap is NAME... MIN, MAX');
      else { l = { kind: 'block', name: x0.sym }; gapNots = null; }
    } else if (isOp(x0, '!')) {
      if (!gapNots) die(xw, '! follows a gap');
      let nq: Not;
      if (x.length === 3 && isWord(x1, 'has') && x2.kind === 'id') nq = { kind: 'has', name: x2.sym };
      else nq = { kind: 'pat', pat: labelPat(x.slice(1)) ?? pattern(w, x.slice(1), xw) };
      gapNots.unshift(nq);   // model order is the reverse of source order
      continue;
    } else {
      l = { kind: 'line', pat: labelPat(x) ?? pattern(w, x, xw) };
      gapNots = null;
    }
    const prev = lines.length ? lines[lines.length - 1] : null;
    if (prev && l.kind !== 'line' && prev.kind !== 'line') die(xw, 'two open runs in a row');
    lines.push(l);
  }
  if (!lines.length || lines[0].kind !== 'line' || lines[lines.length - 1].kind !== 'line') die(at, 'a shape begins and ends with a statement');
  const g = L[q].toks;
  let guard: Toks = [];
  if (g.length > 1) {
    if (!isWord(g[1], 'if')) die(at, 'expected => or => if E');
    guard = g.slice(2);
  }
  for (const l of lines) markLine(l, true);
  const body: Node[] = [];
  p = parse(w, body, q + 1, true);
  if (!atEnd(w, p)) die(at, 'block has no end');
  for (const l of lines) markLine(l, false);
  add(out, new Shape(at, lines, guard, body, w.notes.get(L[p0]) ?? NO_NOTES));
  return p + 1;
}
