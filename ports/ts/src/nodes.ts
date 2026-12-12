// nodes.ts – the parsed model (L1): statements, conditionals, rules, shapes, meanings, declarations.
//
// Layer: port L1. What parser.ts builds from source and built.ts builds from generated code; the
// dump (model.ts) renders it. Annotations are kept on rules, arms and shapes as `notes`. After parsing, a node's structure never changes. The only mutable
// fields are the links settling and linking rewire each round: Rule.older/overlay, Shape.older.
import type { Where } from './diag.ts';
import type { Tok, Toks } from './tokens.ts';
import type { Sym } from './world.ts';

/** One pattern item: a literal token, or a capture (optionally of a class, `NAME:CLASS`). */
export type Pat =
  | { readonly lit: true; readonly tok: Tok; readonly cap: null; readonly cls: null }
  | { readonly lit: false; readonly tok: Tok; readonly cap: Sym; readonly cls: Sym | null };
export type Pattern = readonly Pat[];

export const litPat = (tok: Tok): Pat => ({ lit: true, tok, cap: null, cls: null });
export const capPat = (tok: Tok, cap: Sym, cls: Sym | null = null): Pat => ({ lit: false, tok, cap, cls });

/** The name heading a pattern (its first item is a word). */
export function headSym(p: Pattern): Sym {
  const t = p[0].tok;
  if (t.kind !== 'id') throw new Error('pattern head is not a word');
  return t.sym;
}

export interface Stmt { readonly kind: 'stmt'; readonly toks: Toks; readonly at: Where }
export interface If { readonly kind: 'if'; readonly cond: Toks; readonly then: readonly Node[]; readonly else: readonly Node[]; readonly at: Where }
export type Node = Stmt | If | Rule | Shape;
export type Body = readonly Node[];

export const stmt = (toks: Toks, at: Where): Stmt => ({ kind: 'stmt', toks, at });

/** Annotations (SPEC 13): token lists, each starting with `@`. Inert: never part of identity, never run. */
export type Notes = readonly Toks[];
export const NO_NOTES: Notes = [];

/** A rule arm: guard tokens (empty: always), body, and the annotations on its `|` line. */
export interface Arm { readonly guard: Toks; readonly body: Body; readonly notes: Notes }

export class Rule {
  readonly kind = 'rule';
  readonly at: Where;
  readonly pat: Pattern;
  readonly head: Sym;
  readonly arms: readonly Arm[];
  readonly means: Meaning | null;   // its attached meaning, for tools; never runs
  readonly notes: Notes;            // annotations on its header line
  older: Rule | null = null;        // the next rule down with the same head
  overlay = false;
  constructor(at: Where, pat: Pattern, arms: readonly Arm[], means: Meaning | null, notes: Notes = NO_NOTES) {
    this.at = at; this.pat = pat; this.head = headSym(pat); this.arms = arms; this.means = means; this.notes = notes;
  }
}

/** An exclusion on a gap: `! has NAME` or `! PATTERN`. */
export type Not = { readonly kind: 'has'; readonly name: Sym } | { readonly kind: 'pat'; readonly pat: Pattern };

/** A shape line: one statement, a gap of LO to HI plain statements, or an open block. */
export type SLine =
  | { readonly kind: 'line'; readonly pat: Pattern }
  | { readonly kind: 'gap'; readonly name: Sym; readonly lo: number; readonly hi: number; readonly nots: readonly Not[] }
  | { readonly kind: 'block'; readonly name: Sym };

export class Shape {
  readonly kind = 'shape';
  readonly at: Where;
  readonly lines: readonly SLine[];
  readonly guard: Toks;
  readonly body: Body;
  /** The literal token every fitting window starts with, or null (the first-word skip). */
  readonly lead: Tok | null;
  readonly notes: Notes;        // annotations on its `rule` line
  older: Shape | null = null;   // the next shape down
  constructor(at: Where, lines: readonly SLine[], guard: Toks, body: Body, notes: Notes = NO_NOTES) {
    this.at = at; this.lines = lines; this.guard = guard; this.body = body; this.notes = notes;
    const l0 = lines[0];
    this.lead = l0.kind === 'line' && l0.pat.length && l0.pat[0].lit ? l0.pat[0].tok : null;
  }
}

/** A meaning (SPEC 15): what a statement does, for tools; the engine never runs it.
 * pat: the pattern of a standalone meaning, null when attached to its rule.
 * lines: the token lines of its body, nested if/else/end included. */
export class Meaning {
  readonly kind = 'means';
  readonly at: Where;
  readonly pat: Pattern | null;
  readonly lines: Toks[];
  constructor(at: Where, pat: Pattern | null = null, lines: Toks[] = []) { this.at = at; this.pat = pat; this.lines = lines; }
}

/** A `state` or `slice` declaration (SPEC 15): kind, the tokens after it, where. */
export interface Decl { readonly kind: 'state' | 'slice'; readonly toks: Toks; readonly at: Where }

/** What the dump lists after the program: declarations and meanings not attached to a rule. */
export type Extra = Decl | Meaning;
