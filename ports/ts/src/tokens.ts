// tokens.ts – the token model (SPEC 2) and token comparisons.
//
// Layer: port L0. Tokens are immutable and shared freely: inst() and generated code reuse them.
// Numbers and positions are BigInts already wrapped to signed 64 bits. Strings are latin-1, one
// char per byte. A word carries its interned Sym; `local` marks a `.name` already resolved by inst().
import type { Sym } from './world.ts';

export type Tok =
  | { readonly kind: 'num'; readonly v: bigint }                       // 42, 0x2a, 'c'
  | { readonly kind: 'str'; readonly s: string }                       // "bytes"
  | { readonly kind: 'id'; readonly sym: Sym; readonly local: boolean } // a word
  | { readonly kind: 'op'; readonly op: string }                       // + << ( , ...
  | { readonly kind: 'pos'; readonly v: bigint }                       // $ resolved to a position
  | { readonly kind: 'grp'; readonly toks: Toks };                     // a multi-token capture, put in by inst()

export type Toks = readonly Tok[];
export type TokKind = Tok['kind'];

export const word = (sym: Sym, local = false): Tok => ({ kind: 'id', sym, local });
export const op = (o: string): Tok => ({ kind: 'op', op: o });
export const num = (v: bigint): Tok => ({ kind: 'num', v });

export const isOp = (t: Tok, o: string): boolean => t.kind === 'op' && t.op === o;
export const isWord = (t: Tok, name: string): boolean => t.kind === 'id' && t.sym.name === name;
/** The word's name, or '' for any other token. */
export const headName = (t: Tok): string => (t.kind === 'id' ? t.sym.name : '');
/** A comma or bracket: where a group put in by inst() may be spliced flat. */
export const isEdge = (t: Tok): boolean => t.kind === 'op' && (t.op === ',' || t.op === '[' || t.op === ']');
export const indexOfOp = (t: Toks, o: string): number => t.findIndex((x) => isOp(x, o));

/** Two tokens are the same; an operator equal to `exclude` never is (fit's `$`). */
export function sameTok(x: Tok, y: Tok, exclude: string | null = null): boolean {
  switch (x.kind) {
    case 'num': return y.kind === 'num' && x.v === y.v;
    case 'pos': return y.kind === 'pos' && x.v === y.v;
    case 'id': return y.kind === 'id' && x.sym === y.sym;
    case 'op': return y.kind === 'op' && x.op === y.op && x.op !== exclude;
    case 'str': return y.kind === 'str' && x.s === y.s;
    case 'grp': return y.kind === 'grp' && sameToks(x.toks, y.toks, exclude);
  }
}

export function sameToks(a: Toks, b: Toks, exclude: string | null = null): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (!sameTok(a[i], b[i], exclude)) return false;
  return true;
}

/** `NAME...`: a name for a run of statements (shape gaps and blocks). */
export const isMany = (s: Sym): boolean => s.name.length > 3 && s.name.endsWith('...');
