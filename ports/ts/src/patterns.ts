// patterns.ts – matching a statement against a pattern, and instantiating a template; fiat0's
// match() and inst().
//
// Layer: port L2. Captures are a persistent linked list (Caps): binding conses, so a failed branch
// of the backtracking matcher costs nothing to undo, and earlier bindings shadow later ones.
// A capture binds either tokens (a rule or shape line capture) or a run of statements (a gap or
// block, `NAME...`). A capture of several tokens is put back as a group, spliced flat where a
// comma or bracket (or the statement's start) bounds it.
import { isEdge, isMany, sameTok } from './tokens.ts';
import type { Tok, Toks } from './tokens.ts';
import type { Pattern } from './nodes.ts';
import type { Item } from './shapes.ts';
import type { Sym, World } from './world.ts';

export interface Cap { readonly name: Sym; readonly toks: Toks; readonly items: readonly Item[] | null; readonly next: Caps }
export type Caps = Cap | null;
/** The captures of a successful match (null: none), or false. */
export type Matched = Caps | false;

export function lookup(c: Caps, s: Sym | null): Cap | null {
  for (; c; c = c.next) if (c.name === s) return c;
  return null;
}
export const bind = (c: Caps, name: Sym, toks: Toks, items: readonly Item[] | null = null): Cap => ({ name, toks, items, next: c });

/** Match p[pi..] against t[ti..], extending caps. A capture takes the shortest balanced run that
 * lets the rest match; it never spans a top-level comma or an unbalanced closer. */
export function match(w: World, p: Pattern, pi: number, t: Toks, ti: number, caps: Caps): Matched {
  const np = p.length - pi, nt = t.length - ti;
  if (!np) return nt ? false : caps;
  if (!nt) return false;
  const q = p[pi];
  if (q.lit) return sameTok(t[ti], q.tok) ? match(w, p, pi + 1, t, ti + 1, caps) : false;
  if (q.cls) {   // NAME:CLASS takes one word whose value has that class
    const x = t[ti];
    if (x.kind !== 'id') return false;
    const v = w.value(x.sym);
    if (v.kind === 'unk' || v.cls !== q.cls) return false;
    return match(w, p, pi + 1, t, ti + 1, bind(caps, q.cap, [x]));
  }
  let d = 0;
  for (let e = ti; e < t.length; e++) {
    const x = t[e];
    if (x.kind === 'op') {
      if (x.op === '(' || x.op === '[') d++;
      else if (x.op === ')' || x.op === ']') { if (!d) return false; d--; }
      else if (x.op === ',' && !d) return false;
    }
    if (!d) {
      const r = match(w, p, pi + 1, t, e + 1, bind(caps, q.cap, t.slice(ti, e + 1)));
      if (r !== false) return r;
    }
  }
  return false;
}

/** A statement with its captures, `$` (when pos is not null) and `.locals` put in. path: the
 * call path of the rule or shape body ('' at top level, where `.x` is relative to the scope). */
export function inst(w: World, t: Toks, caps: Caps, pos: bigint | null, path: string): Toks {
  const o: Tok[] = [];
  let grouped = false;
  for (const x of t) {
    if (x.kind === 'id') {
      const c = caps ? lookup(caps, x.sym) : null;
      if (c && c.items === null && !isMany(x.sym)) {
        if (c.toks.length === 1) o.push(c.toks[0]);
        else { o.push({ kind: 'grp', toks: c.toks }); grouped = true; }
        continue;
      }
      if (x.sym.name.startsWith('.')) {
        const nm = path ? `~${w.cell}${path}${x.sym.name}` : w.scope.name + x.sym.name;
        o.push({ kind: 'id', sym: w.intern(nm), local: true });
        continue;
      }
    } else if (pos !== null && x.kind === 'op' && x.op === '$') { o.push({ kind: 'pos', v: pos }); continue; }
    o.push(x);
  }
  if (!grouped) return o;
  const r: Tok[] = [], n = o.length;
  for (let i = 0; i < n; i++) {
    const x = o[i];
    if (x.kind === 'grp' && (i < 2 || isEdge(o[i - 1])) && (i + 1 === n || isEdge(o[i + 1]))) r.push(...x.toks);
    else r.push(x);
  }
  return r;
}
