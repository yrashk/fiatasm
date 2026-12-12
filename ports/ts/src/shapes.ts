// shapes.ts – fitting shapes to windows of statements (SPEC 6); fiat0's fit() and window().
//
// Layer: port L2. A window is the run of items from the current statement on. Shapes are tried
// newest first (overlay shapes above program shapes); the first that fits wins. Two speed
// deviations from fiat0 (docs/PORTS.md), neither changing a result:
// - per-window line cache: nothing executes while a window fits, so an item's instantiated line
//   cannot change; lineOf() caches it per item, stamped with World.lineGen;
// - first-word skip: a shape whose first line starts with a literal word (Shape.lead) cannot fit
//   a window that starts with another word, so it is skipped before fit().
import { sameTok, sameToks } from './tokens.ts';
import type { Toks } from './tokens.ts';
import type { Node, Pattern, Shape, SLine } from './nodes.ts';
import { bind, inst, lookup, match } from './patterns.ts';
import type { Caps, Matched } from './patterns.ts';
import { evaluate } from './eval.ts';
import type { World } from './world.ts';

/** A statement waiting to run, with the captures, `$` (null: the current position) and call path
 * of the body it came from. line/gen: its instantiated line, cached for window generation gen. */
export interface Item {
  readonly node: Node; readonly caps: Caps; readonly pos: bigint | null; readonly path: string;
  line: Toks | null; gen: number;
}
export const item = (node: Node, caps: Caps, pos: bigint | null, path: string): Item => ({ node, caps, pos, path, line: null, gen: 0 });

/** A fitted window: the shape, its captures, and the index of the first item past it. */
export interface Win { readonly shape: Shape; readonly caps: Caps; readonly end: number }

/** An item's statement as it would run now; null for a non-statement. */
export function lineOf(w: World, it: Item): Toks | null {
  const n = it.node;
  if (n.kind !== 'stmt') return null;
  if (!w.inWindow) return inst(w, n.toks, it.caps, it.pos, it.path);
  if (it.gen !== w.lineGen) { it.line = inst(w, n.toks, it.caps, it.pos, it.path); it.gen = w.lineGen; }
  return it.line;
}

const hit = (w: World, p: Pattern, t: Toks | null): Matched => (t && t.length ? match(w, p, 0, t, 0, null) : false);
const hitLine = (w: World, l: SLine, t: Toks | null): Matched => (l.kind === 'line' ? hit(w, l.pat, t) : false);

/** New captures m agree with caps: every name both bind holds the same tokens. */
function agree(caps: Caps, m: Caps, exclude: string | null): boolean {
  for (; m; m = m.next) {
    const h = lookup(caps, m.name);
    if (h && (h.items !== null || !sameToks(h.toks, m.toks, exclude))) return false;
  }
  return true;
}

/** t holds the tokens of x somewhere, or, for one word, another spelling of the same register. */
function mentions(w: World, t: Toks, x: Toks): boolean {
  const nx = x.length;
  for (let i = 0; i < t.length; i++) {
    const a = t[i];
    if (a.kind === 'grp' && mentions(w, a.toks, x)) return true;
    if (i + nx <= t.length && sameToks(t.slice(i, i + nx), x)) return true;
    const b = x[0];
    if (nx === 1 && a.kind === 'id' && b.kind === 'id') {
      const va = w.value(a.sym), vb = w.value(b.sym);
      if (va.kind === 'int' && vb.kind === 'int' && va.cls !== null && va.cls === vb.cls && va.v === vb.v) return true;
    }
  }
  return false;
}

/** The gaps' exclusions and the guard let the fitted shape apply. */
function allowed(w: World, s: Shape, caps: Caps): boolean {
  for (const l of s.lines) {
    if (l.kind !== 'gap' || !l.nots.length) continue;
    const r = lookup(caps, l.name);
    if (!r || !r.items) continue;
    for (const it of r.items) {
      const t = lineOf(w, it);
      for (const q of l.nots) {
        if (q.kind === 'has') {
          const c = lookup(caps, q.name);
          if (c && c.items === null && t && mentions(w, t, c.toks)) return false;
        } else if (t && t.length) {
          const m = match(w, q.pat, 0, t, 0, null);
          if (m !== false && agree(caps, m, null)) return false;
        }
      }
    }
  }
  if (!s.guard.length) return true;
  const v = evaluate(w, inst(w, s.guard, caps, w.pos, ''));   // a fact: unknown counts as false
  return v.kind === 'int' && v.v !== 0n;
}

/** Fit shape lines k.. to items i..; backtracks over gap and block lengths. */
function fit(w: World, s: Shape, k: number, it: readonly Item[], i: number, caps: Caps): Win | null {
  const n = it.length;
  if (k === s.lines.length) return allowed(w, s, caps) ? { shape: s, caps, end: i } : null;
  const l = s.lines[k];
  switch (l.kind) {
    case 'line': {
      if (i >= n) return null;
      let m = hit(w, l.pat, lineOf(w, it[i]));
      if (m === false || !agree(caps, m, '$')) return null;
      for (; m; m = m.next) if (!lookup(caps, m.name)) caps = bind(caps, m.name, m.toks);
      return fit(w, s, k + 1, it, i + 1, caps);
    }
    case 'gap':   // LO to HI plain statements, shortest first
      for (let j = i; j < n && j <= i + l.hi; j++) {
        if (j > i && it[j - 1].node.kind !== 'stmt') return null;
        if (j - i >= l.lo) { const r = fit(w, s, k + 1, it, j, bind(caps, l.name, [], it.slice(i, j))); if (r) return r; }
      }
      return null;
    case 'block': {   // up to the next line's match; nested openers (the first line) need their own
      let d = 0;
      for (let j = i; j < n; j++) {
        const t = lineOf(w, it[j]);
        if (hitLine(w, s.lines[k + 1], t) !== false) {
          if (d) d--;
          else { const r = fit(w, s, k + 1, it, j, bind(caps, l.name, [], it.slice(i, j))); if (r) return r; }
        } else if (hitLine(w, s.lines[0], t) !== false) d++;
      }
      return null;
    }
  }
}

/** The newest shape that fits the items from index `from` on, or null. Indexes, not a slice:
 * slicing at every statement made each round quadratic. */
export function window(w: World, it: readonly Item[], from: number): Win | null {
  let s = w.overshapes ?? w.shapes;
  if (!s || from >= it.length) return null;
  w.lineGen++; w.inWindow = true;   // a fresh window: every cached line is stale
  try {
    const t = lineOf(w, it[from]);
    if (!t || !t.length) return null;
    for (; s; s = s.older) {
      if (s.lead !== null && !sameTok(t[0], s.lead)) continue;
      const win = fit(w, s, 0, it, from, null);
      if (win) return win;
    }
    return null;
  } finally { w.inWindow = false; }
}
