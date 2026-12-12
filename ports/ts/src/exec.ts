// exec.ts – running statements (SPEC 4-6); fiat0's exec(), apply() and the shape driver.
//
// Layer: port L2. run() walks a body: a `NAME...` statement splices in the run its capture holds,
// a fitting shape applies to the window it took, anything else executes. Built-in statements
// (label, let, emit, fill, org, assert, ghost, next) act on the World; any other statement applies
// the first rule (overlay rules above program rules, newest first) whose pattern matches and one
// of whose arms, from the ratchet floor up, has a guard that holds (SPEC 5). Nesting is limited
// to 256 calls; call paths name the `.locals` and ratchet floors of each call.
import { die, unreachable } from './diag.ts';
import { isMany, isOp } from './tokens.ts';
import type { Toks } from './tokens.ts';
import type { Body, Node, Rule } from './nodes.ts';
import { commaItem, evaluate } from './eval.ts';
import { inst, lookup, match } from './patterns.ts';
import type { Caps } from './patterns.ts';
import { item, window } from './shapes.ts';
import type { Item, Win } from './shapes.ts';
import { UNKNOWN, intVal } from './world.ts';
import type { Sym, Val, World } from './world.ts';

const MAX_DEPTH = 256;

/** Run a body with its captures, `$` and call path. */
export function seq(w: World, body: Body, caps: Caps, pos: bigint, path: string, depth: number): void {
  run(w, body.map((n) => item(n, caps, pos, path)), depth);
}

function run(w: World, it: readonly Item[], depth: number): void {
  for (let i = 0; i < it.length;) {
    const cur = it[i], x = cur.node;
    if (x.kind === 'stmt' && x.toks.length === 1) {   // NAME... alone: the statements it captured
      const h = x.toks[0];
      if (h.kind === 'id' && isMany(h.sym)) {
        const c = lookup(cur.caps, h.sym);
        if (c) { it = [...it.slice(0, i), ...(c.items ?? []), ...it.slice(i + 1)]; continue; }
      }
    }
    const win = window(w, it, i);
    if (win) { applyShape(w, win, win.end - i, depth); i = win.end; }
    else { exec(w, x, cur.caps, cur.pos ?? w.pos, cur.path, depth); i++; }
  }
}

/** Run a fitted shape's body at the current position, one call level down. covers: the
 * statements the window took, for an L3 query's trace. */
export function applyShape(w: World, win: Win, covers: number, depth: number): void {
  const tr = w.trace;
  if (tr === null) { shapeBody(w, win, depth); return; }
  tr.shape(w, win.shape, covers);
  try { shapeBody(w, win, depth); } finally { tr.pop(w); }
}

function shapeBody(w: World, win: Win, depth: number): void {
  if (depth > MAX_DEPTH) die(w.at, 'rules nest too deep');
  const was = w.dyn, me = w.sub(w.dyn, w.count++), save = w.count;
  w.count = 0; w.dyn = me;
  seq(w, win.shape.body, win.caps, w.pos, me, depth + 1);
  w.count = save; w.dyn = was;
}

/** The newest rule headed by h this round, overlays first. */
export const first = (w: World, h: Sym): Rule | null => h.over ?? (h.rround === w.round ? h.rules : null);
/** The rule below r: an older one, or past the last overlay rule the newest program rule. */
export const below = (w: World, r: Rule, h: Sym): Rule | null => r.older ?? (r.overlay && h.rround === w.round ? h.rules : null);

/** Apply the rules headed by t's first word; `next` starts below skip. */
function apply(w: World, t: Toks, depth: number, skip: Rule | null): void {
  const t0 = t[0];
  if (t0.kind !== 'id') throw new Error('apply: statement head is not a word');
  const h = t0.sym;
  let r = first(w, h);
  if (skip) {
    while (r && r !== skip) r = below(w, r, h);
    r = r ? below(w, r, h) : first(w, h);
  }
  const me = w.sub(w.dyn, w.count);
  const fl = w.intern(`^${w.cell}${me}`);   // this call's ratchet floor
  const f = fl.floor, here = w.pos;
  let idx = -1, hits = 0;
  for (; r; r = below(w, r, h)) {
    const caps = match(w, r.pat, 0, t, 0, null);
    if (caps === false) continue;
    if (!hits++) w.count++;
    for (const m of r.arms) {
      if (++idx < f) continue;
      if (m.guard.length) {
        const v = evaluate(w, inst(w, m.guard, caps, here, me));
        if (v.kind === 'int') { if (v.v === 0n) continue; }
        else w.err('guard: unknown value');   // true for now; fatal if it never resolves
      }
      if (idx !== fl.floor && idx) { fl.floor = idx; w.changed = w.moved = true; }
      if (w.trace !== null) w.trace.rule(r, r.arms.indexOf(m));   // L3 query (query.ts)
      const was = w.dyn, save = w.count, held = w.under;
      w.count = 0; w.dyn = w.sub(me, idx); w.under = r;
      seq(w, m.body, caps, here, w.dyn, depth + 1);
      w.count = save; w.dyn = was; w.under = held;
      return;
    }
  }
  w.err(`${hits ? 'no arm applies' : 'no rule'}: ${h.name}`);
}

function emit(w: World, v: bigint, width: number): void {
  let u = BigInt.asUintN(64, v);
  for (let i = 0; i < width; i++) { w.out.push(Number(u & 255n)); u >>= 8n; }
  w.pos += BigInt(width);
}

/** `ghost NAME = E`, `ghost NAME[E] = E`, or `= ?` to forget. */
function setGhost(w: World, t: Toks): void {
  let i = 2, mem = false, ix = 0n;
  const n = t.length;
  if (n > 2 && isOp(t[2], '[')) {
    let j = t.findIndex((x) => isOp(x, '='));
    if (j < 0) j = n;
    mem = true;
    const v = evaluate(w, j - 1 > 3 ? t.slice(3, j - 1) : []);
    if (v.kind !== 'int') { w.err('ghost: unknown index'); return; }
    ix = v.v; i = j;
  }
  const s = t[1];
  if (i >= n || s.kind !== 'id' || !isOp(t[i], '=')) { w.err('ghost NAME = E, or ghost NAME[E] = E'); return; }
  if (!s.sym.ghost) { w.err(`ghost: ${s.sym.name} is not a ghost`); return; }
  const e = t.slice(i + 1);
  let v: Val = UNKNOWN;
  if (!(e.length === 1 && isOp(e[0], '?'))) {
    v = evaluate(w, e);
    if (v.kind === 'unk') w.err('ghost: unknown value');
    const e0 = e[0];
    if (v.kind === 'int' && e.length === 1 && e0.kind === 'id') v = intVal(v.v, v.rel, w.value(e0.sym).cls);   // a register keeps its class
  }
  if (mem) { const g = w.ghostCell(s.sym, ix); g.v = v; g.round = w.round; }
  else { s.sym.gval = v; s.sym.ground = w.round; s.sym.gflow = w.flow; }
}

function emitStmt(w: World, r: Toks): void {
  let [e, i] = commaItem(r, 0);
  const x = evaluate(w, e);
  if (x.kind !== 'int' || ![1n, 2n, 4n, 8n].includes(x.v)) { w.err('emit: width is 1, 2, 4 or 8'); return; }
  const width = Number(x.v);
  while (i <= r.length) {
    [e, i] = commaItem(r, i);
    const a = evaluate(w, e);
    switch (a.kind) {
      case 'bytes': for (let j = 0; j < a.bytes.length; j++) emit(w, BigInt(a.bytes.charCodeAt(j)), width); break;
      case 'unk': w.err('emit: unknown value'); emit(w, 0n, width); break;
      case 'int': {
        const v = a.v;
        if (width < 8 && (v < -(1n << BigInt(8 * width - 1)) || v >= 1n << BigInt(8 * width))) w.err(`emit: ${v} does not fit ${width} bytes`);
        emit(w, v, width);
        break;
      }
      default: unreachable(a);
    }
  }
}

function fill(w: World, r: Toks): void {
  const [e, i] = commaItem(r, 0);
  const v = evaluate(w, e);
  let cnt = 0;
  if (v.kind !== 'int' || v.v < 0n || v.v > 1n << 26n) w.err('fill: bad count');
  else cnt = Number(v.v);
  let x = 0n;
  if (i <= r.length) {
    const b = evaluate(w, commaItem(r, i)[0]);
    if (b.kind !== 'int') w.err('fill: unknown byte');
    else x = b.v;
  }
  w.pos += BigInt(cnt);
  const byte = Number(BigInt.asUintN(8, x));
  for (let j = 0; j < cnt; j++) w.out.push(byte);
}

/** Execute one node at position pos (`$`) with its captures and call path. */
export function exec(w: World, n: Node, caps: Caps, pos: bigint, path: string, depth: number): void {
  if (depth > MAX_DEPTH) die(w.at, 'rules nest too deep');
  switch (n.kind) {
    case 'if': {
      const v = evaluate(w, inst(w, n.cond, caps, pos, path));
      if (v.kind !== 'int') w.err('if: condition is unknown');
      seq(w, v.kind === 'int' && v.v !== 0n ? n.then : n.else, caps, pos, path, depth);
      return;
    }
    case 'rule': case 'shape': return die(n.at, 'rule inside a block');
    case 'stmt': break;
    default: unreachable(n);
  }
  const t = inst(w, n.toks, caps, pos, path);
  const tr = w.trace;
  if (tr === null) { stmt(w, t, path, depth); return; }
  tr.stmt(w, t);
  try { stmt(w, t, path, depth); } finally { tr.pop(w); }
}

/** Execute an instantiated statement t: a built-in, or the rules its head names. */
function stmt(w: World, t: Toks, path: string, depth: number): void {
  const t0 = t[0];
  if (!t.length || t0.kind !== 'id') { w.err('statement begins with a word'); return; }
  const h = t0.sym, r = t.slice(1);
  if (t.length === 2 && isOp(t[1], ':')) {   // LABEL:
    w.decree(h, w.pos, 1n, null); w.flow++;
    if (!path && !t0.local) w.scope = h;
    return;
  }
  switch (h.name) {
    case 'let': {
      let cls: Sym | null = null, i = 2;
      const t1 = t[1], t3 = t[3];
      if (t.length > 3 && isOp(t[2], ':')) { cls = t3.kind === 'id' ? t3.sym : null; i = 4; }
      if (i >= t.length || !isOp(t[i], '=') || t1.kind !== 'id') { w.err('let NAME [: CLASS] = EXPR'); return; }
      const a = evaluate(w, t.slice(i + 1));
      if (a.kind === 'bytes') w.err('a name holds a number');
      else if (a.kind === 'unk') w.err('let: unknown value');
      else w.decree(t1.sym, a.v, a.rel, cls);
      return;
    }
    case 'emit': emitStmt(w, r); return;
    case 'fill': fill(w, r); return;
    case 'org': {
      const v = evaluate(w, r);
      if (v.kind === 'int') { w.org = v.v; w.hasOrg = true; } else w.err('org: unknown');
      return;
    }
    case 'assert': {
      const [e, i] = commaItem(r, 0);
      const v = evaluate(w, e);
      const y = r[i];
      if (v.kind !== 'int') w.err('assert: unknown');
      // a why that is one string token after the comma joins the message
      else if (v.v === 0n) w.err(i === r.length - 1 && y?.kind === 'str' ? `assert failed: ${y.s}` : 'assert failed');
      return;
    }
    case 'ghost': setGhost(w, t); return;
    case 'next':
      if (t.length > 1 && w.under && t[1].kind === 'id') { apply(w, r, depth, w.under); return; }
      break;
  }
  apply(w, t, depth, null);
}
