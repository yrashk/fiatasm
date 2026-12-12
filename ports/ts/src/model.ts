// model.ts – canonical model dump and rule identity (docs/MODEL.md), mirroring ports/python/fiat/model.py.
//
// Layer: port L1. The dump renders what the engine parsed, the same in every port (make portcheck).
// Rule identity is `head@hash`: the first 8 hex digits of SHA-256 over the canonical lines of the
// rule's pattern, guards and bodies, without locations or annotations (SPEC 11); annotations dump as `note` lines after it. Strings are latin-1,
// one char per byte. Meanings and state declarations (SPEC 15) are dumped too, outside identity.
// No dependencies: SHA-256 is written out below.
import { unreachable } from './diag.ts';
import type { Where } from './diag.ts';
import { headName } from './tokens.ts';
import type { Tok, Toks } from './tokens.ts';
import { headSym } from './nodes.ts';
import type { Arm, Body, Extra, Meaning, Node, Notes, Pattern, Rule, Shape } from './nodes.ts';
import { parseProgram } from './engine.ts';
import type { Program } from './engine.ts';
import type { Reader } from './world.ts';

export const VERSION = 'fiat-model 2';

/** One token, canonically (also how L3 queries print tokens). Numbers print as signed 64-bit decimals. */
function tok(x: Tok): string {
  switch (x.kind) {
    case 'num': return BigInt.asIntN(64, x.v).toString();
    case 'id': return x.sym.name;
    case 'op': return x.op !== '\0' ? x.op : '\\x00';
    case 'str': return quote(x.s);
    case 'pos': return '$' + BigInt.asIntN(64, x.v).toString();
    case 'grp': return x.toks.length ? '( ' + toks(x.toks) + ' )' : '( )';
    default: return unreachable(x);
  }
}

export function quote(s: string): string {
  let o = '"';
  for (const c of s) {
    const b = c.charCodeAt(0);
    if (c === '"' || c === '\\') o += '\\' + c;
    else if (b >= 0x20 && b < 0x7f) o += c;
    else o += '\\x' + b.toString(16).padStart(2, '0');
  }
  return o + '"';
}

export const toks = (t: Toks): string => t.map(tok).join(' ');

/** A pattern: the head bare, captures as NAME or NAME:CLASS, literal non-head words quoted. */
export function pattern(p: Pattern): string {
  return p.map((q, i) => {
    if (!q.lit) return q.cap.name + (q.cls !== null ? ':' + q.cls.name : '');
    if (q.tok.kind === 'id' && i) return quote(q.tok.sym.name);
    return tok(q.tok);
  }).join(' ');
}

// Python renders a missing file as None.
export const where = (w: Where): string => `${w[0] === null ? 'None' : w[0]}:${w[1]}`;
const rstrip = (s: string): string => s.replace(/\s+$/, '');

function body(nodes: Body, ind: number, out: string[]): void {
  for (const n of nodes) node(n, ind, out);
}

export function node(n: Node, ind: number, out: string[]): void {
  const sp = '  '.repeat(ind);
  switch (n.kind) {
    case 'stmt': out.push(rstrip(`${sp}stmt ${toks(n.toks)}`)); break;
    case 'if':
      out.push(rstrip(`${sp}if ${toks(n.cond)}`));
      body(n.then, ind + 1, out);
      if (n.else.length) { out.push(`${sp}else`); body(n.else, ind + 1, out); }
      out.push(`${sp}end`);
      break;
    case 'rule': {
      const text = ruleText(n);
      out.push(`${sp}rule ${n.head.name}@${digest(text)} ${where(n.at)}`);
      for (const l of text) out.push(sp + l);
      noteLines(n.notes, n.arms, ind + 1, out);
      if (n.means !== null) {   // outside identity: the meaning is not the rule
        out.push(`${sp}  means ${where(n.means.at)}`);
        meaningLines(n.means, ind + 2, out);
      }
      out.push(`${sp}end`);
      break;
    }
    case 'shape': {
      const text = shapeText(n);
      out.push(`${sp}shape ${shapeId(n, text)} ${where(n.at)}`);
      for (const l of text) out.push(sp + l);
      noteLines(n.notes, [], ind + 1, out);
      out.push(`${sp}end`);
      break;
    }
    default: unreachable(n);
  }
}

/** Annotations (SPEC 13), outside identity: the header's, then each arm's, in source order. */
export function noteLines(notes: Notes, arms: readonly Arm[], ind: number, out: string[]): void {
  const sp = '  '.repeat(ind);
  for (const t of notes) out.push(rstrip(`${sp}note @${toks(t.slice(1))}`));
  arms.forEach((m, k) => {
    for (const t of m.notes) out.push(rstrip(`${sp}note arm ${k} @${toks(t.slice(1))}`));
  });
}

/** A meaning's body, one line per statement, nested by if/else/end. */
function meaningLines(m: Meaning, ind: number, out: string[]): void {
  let d = ind;
  for (const t of m.lines) {
    const h = headName(t[0]);
    if (h === 'end') d--;
    out.push('  '.repeat(d - Number(h === 'else')) + toks(t));
    if (h === 'if') d++;
  }
}

/** A state or slice declaration, or a meaning not attached to a rule. */
function extra(e: Extra, out: string[]): void {
  if (e.kind !== 'means') { out.push(rstrip(`${e.kind} ${where(e.at)} ${toks(e.toks)}`)); return; }
  out.push(`means ${where(e.at)}` + (e.pat !== null ? ' ' + pattern(e.pat) : ''));
  meaningLines(e, 1, out);
  out.push('end');
}

/** The lines identity hashes: pattern, then each arm's guard and body. */
function ruleText(r: Rule): string[] {
  const out = ['  pat ' + pattern(r.pat)];
  for (const m of r.arms) {
    out.push(rstrip(`  arm ${toks(m.guard)}`));
    body(m.body, 2, out);
  }
  return out;
}

function shapeText(s: Shape): string[] {
  const out: string[] = [];
  for (const l of s.lines) {
    switch (l.kind) {
      case 'line': out.push('  line ' + pattern(l.pat)); break;
      case 'block': out.push(`  block ${l.name.name}`); break;
      case 'gap':
        out.push(`  gap ${l.name.name} ${l.lo} ${l.hi}`);
        for (const q of l.nots) out.push(q.kind === 'has' ? `    not has ${q.name.name}` : '    not ' + pattern(q.pat));
        break;
      default: unreachable(l);
    }
  }
  if (s.guard.length) out.push('  guard ' + toks(s.guard));
  out.push('  body');
  body(s.body, 2, out);
  return out;
}

export const digest = (lines: readonly string[]): string => sha256(lines.map((l) => l + '\n').join('')).slice(0, 8);

/** head@hash for a parsed Rule (SPEC 11). */
export function ruleId(r: Rule): string {
  return `${r.head.name}@${digest(ruleText(r))}`;
}

/** head@hash for a Shape: its first line's head and the hash of its canonical lines. */
export function shapeId(s: Shape, text: readonly string[] = shapeText(s)): string {
  const l0 = s.lines[0];
  return `${l0.kind === 'line' ? headSym(l0.pat).name : ''}@${digest(text)}`;
}

/** The canonical model of the program at path and its overlays, as latin-1 text. */
export function dumpModel(path: string, overlays: readonly string[], read: Reader): string {
  return render(parseProgram(path, [], overlays, read));
}

/** The canonical model of a loaded program: its world, top-level and overlay nodes. */
export function render({ world, top, over }: Program): string {
  const out = [VERSION];
  body(top, 0, out);
  if (over.length) { out.push('overlays'); body(over, 1, out); out.push('end'); }
  for (const e of world.extras) extra(e, out);
  return out.map((l) => l + '\n').join('');
}

// ------------------------------------------------------------------ SHA-256 (FIPS 180-4)
const K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

/** Lowercase hex SHA-256 of a latin-1 string (one byte per char). */
export function sha256(s: string): string {
  const n = s.length, len = ((n + 9 + 63) >> 6) << 6;
  const m = new Uint8Array(len);
  for (let i = 0; i < n; i++) m[i] = s.charCodeAt(i) & 0xff;
  m[n] = 0x80;
  const bits = n * 8, dv = new DataView(m.buffer);
  dv.setUint32(len - 8, Math.floor(bits / 0x100000000));
  dv.setUint32(len - 4, bits >>> 0);
  const h = new Uint32Array([0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19]);
  const w = new Uint32Array(64);
  const ror = (x: number, r: number): number => (x >>> r) | (x << (32 - r));
  for (let o = 0; o < len; o += 64) {
    for (let i = 0; i < 16; i++) w[i] = dv.getUint32(o + i * 4);
    for (let i = 16; i < 64; i++) {
      const a = w[i - 15], b = w[i - 2];
      const s0 = ror(a, 7) ^ ror(a, 18) ^ (a >>> 3), s1 = ror(b, 17) ^ ror(b, 19) ^ (b >>> 10);
      w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    let a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], hh = h[7];
    for (let i = 0; i < 64; i++) {
      const t1 = (hh + (ror(e, 6) ^ ror(e, 11) ^ ror(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i]) >>> 0;
      const t2 = ((ror(a, 2) ^ ror(a, 13) ^ ror(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) >>> 0;
      hh = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
    }
    h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
  }
  return Array.from(h, (x) => x.toString(16).padStart(8, '0')).join('');
}
