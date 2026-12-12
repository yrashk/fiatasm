// world.ts – symbols, values and the state of one build (fiat0's globals).
//
// Layer: port L1/L2. A World is one assembly: the interned symbols, the source lines being loaded,
// and the state settling changes (rounds, position, output, diagnostics). A `use` unit gets a
// World of its own (units.ts); both share a Session (reader, args, overlay bookkeeping).
// Invariants: every value is a BigInt wrapped to signed 64 bits. Map iteration order never
// reaches output or diagnostics (AGENTS rule 5): settle() only ORs `changed` over it, and unit
// exports are sorted. Val objects all have one hidden-class layout (kind, rel, v, bytes, cls);
// the union only tells the type checker which fields mean something.
import type { Where } from './diag.ts';
import { die } from './diag.ts';
import type { Toks } from './tokens.ts';
import type { Rule, Shape, Extra, Meaning } from './nodes.ts';

/** A value (SPEC 3). `rel` counts how many times `$` is in it: 0 absolute, 1 a position. */
export type Val =
  | { readonly kind: 'unk'; readonly rel: 0n; readonly v: 0n; readonly bytes: null; readonly cls: null }
  | { readonly kind: 'int'; readonly rel: bigint; readonly v: bigint; readonly bytes: null; readonly cls: Sym | null }
  | { readonly kind: 'bytes'; readonly rel: 0n; readonly v: bigint; readonly bytes: string; readonly cls: null };

export const UNKNOWN: Val = { kind: 'unk', rel: 0n, v: 0n, bytes: null, cls: null };
export const intVal = (v: bigint, rel = 0n, cls: Sym | null = null): Val => ({ kind: 'int', rel, v, bytes: null, cls });
export const bytesVal = (b: string): Val => ({ kind: 'bytes', rel: 0n, v: BigInt(b.length), bytes: b, cls: null });
/** The value without its class: what reading a name gives an expression. */
export const noClass = (a: Val): Val => (a.cls === null ? a : intVal(a.v, a.rel));
export const sameVal = (a: Val, b: Val): boolean =>
  a.kind === b.kind && a.rel === b.rel && a.v === b.v && a.cls === b.cls && a.bytes === b.bytes;
export const wrap64 = (x: bigint): bigint => BigInt.asIntN(64, x);

/** An interned name and everything the engine keeps per name. */
export class Sym {
  readonly name: string;
  // a decreed name: its value this round, last round's, and the round it was decreed in
  val: Val = UNKNOWN; old: Val = UNKNOWN; round = 0;
  // rules headed by this name: program rules (valid in round `rround`), overlay rules above them
  rules: Rule | null = null; rround = 0; over: Rule | null = null;
  // a ghost register: declared, its value (valid in round `ground`, flow `gflow`) and last round's
  ghost = false; gval: Val = UNKNOWN; ground = 0; gflow = 0; glast: Val = UNKNOWN;
  capd = false;   // a capture of the rule or shape being parsed: `ghost NAME` there declares nothing
  floor = 0;      // the ratchet: as `^CELL.PATH`, the lowest arm that call may take (SPEC 5)
  ubytes: string | null = null;   // as a `use` prefix, the unit's image
  constructor(name: string) { this.name = name; }
}

/** One cell of ghost memory, `NAME[i]`. */
export interface Cell { v: Val; last: Val; round: number }

/** Reads a file as latin-1, or null. Every file read goes through it. */
export type Reader = (path: string) => string | null;

/** What all Worlds of one build share. */
export class Session {
  readonly read: Reader;
  args: readonly string[] = [];
  srcOvers: string[] = [];      // `with "path"` overlays met while parsing the program
  loadingOverlay = false;
  constructor(read: Reader) { this.read = read; }
}

/** What an L3 query (query.ts) records the expansion tree through. A World's trace is null in a
 * normal build, so recording costs one null check per statement, shape and rule application. */
export interface Tracer {
  /** A statement, instantiated as t, starts at w.pos; pop() ends it. */
  stmt(w: World, t: Toks): void;
  /** A shape s took covers statements and its body starts; pop() ends it. */
  shape(w: World, s: Shape, covers: number): void;
  pop(w: World): void;
  /** The running statement took rule r, arm k (its index within r, from 0). */
  rule(r: Rule, k: number): void;
}

/** A loaded, lexed source line. Identity matters: meanings and annotations attach to a line object. */
export interface Line { readonly toks: Toks; readonly at: Where }

export class World {
  readonly session: Session;
  readonly syms = new Map<string, Sym>();

  // loading (loader.ts, parser.ts)
  lines: Line[] = [];
  extras: Extra[] = [];   // state, slice and standalone or unattached meanings, in load order
  readonly meant = new Map<Line, Meaning>();   // rule header line -> its attached meaning
  readonly notes = new Map<Line, Toks[]>();     // line -> the annotations stacked above it (SPEC 13)
  readonly files = new Map<string, string | null>();   // file() reads, cached for the build

  // settling (settle.ts, exec.ts)
  round = 0; changed = false; moved = false; flow = 0;
  ndecreed = 0; lastNdecreed = 0;
  pos = 0n; org = 0n; hasOrg = false;
  out: number[] = [];
  errs: string[] = [];
  at: Where = [null, 0];
  readonly cells = new Map<Sym, Map<bigint, Cell>>();   // ghost memory
  shapes: Shape | null = null; overshapes: Shape | null = null;
  // call paths: top-level cell, calls so far at this level, the current path, the rule being run
  scope: Sym; cell = 0; count = 0; dyn = ''; under: Rule | null = null;
  // the per-window line cache (shapes.ts): generation, and whether a window is fitting
  lineGen = 0; inWindow = false;
  trace: Tracer | null = null;   // an L3 query's recorder (query.ts), else null

  constructor(session: Session) { this.session = session; this.scope = this.intern(''); }

  intern(name: string): Sym {
    let s = this.syms.get(name);
    if (!s) { s = new Sym(name); this.syms.set(name, s); }
    return s;
  }
  readonly internFn = (name: string): Sym => this.intern(name);

  err(m: string): void { this.errs.push(`${this.at[0]}:${this.at[1]}: ${m}`); }

  /** The call path one level below p. */
  sub(p: string, n: number): string {
    const r = `${p}.${n}`;
    if (r.length >= 4096) die(this.at, 'rules nest too deep');
    return r;
  }

  decree(s: Sym, v: bigint, rel: bigint, cls: Sym | null): void {
    const n = intVal(v, rel, cls);
    if (s.round === this.round) { this.err(`${s.name} decreed twice`); s.val = n; return; }
    s.old = s.round === this.round - 1 ? s.val : UNKNOWN;
    s.val = n; s.round = this.round; this.ndecreed++;
  }

  ghostCell(s: Sym, i: bigint): Cell {
    let m = this.cells.get(s);
    if (!m) { m = new Map(); this.cells.set(s, m); }
    let g = m.get(i);
    if (!g) { g = { v: UNKNOWN, last: UNKNOWN, round: 0 }; m.set(i, g); }
    return g;
  }
  /** A ghost register's value in this flow, or unknown. */
  ghostReg(s: Sym): Val { return s.ground === this.round && s.gflow === this.flow ? s.gval : UNKNOWN; }
  ghostMem(s: Sym, i: bigint): Val { const g = this.ghostCell(s, i); return g.round === this.round ? g.v : UNKNOWN; }
  /** What a name means now: a ghost's register, or a decree from this round or the last. */
  value(s: Sym): Val {
    if (s.ghost) return this.ghostReg(s);
    return s.round && s.round >= this.round - 1 ? s.val : UNKNOWN;
  }
}
