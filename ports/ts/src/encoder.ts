// encoder.ts – encoder generator (docs/ENCODERS.md): a rule database in, one plain TypeScript module out.
//
// Layer: port L4 generator, mirroring ports/python/fiat/encoder.py. It reads the rule database text
// (docs/RULEDB.md, `fiat-ruledb 1`) only: no engine, no library. `fiat-ts --emit-encoder DB OUT` writes
// a module that imports nothing, type-checks under `strict` with no `any`, and runs on Node 22 by type
// stripping (no enums, no namespaces: erasable syntax only). It encodes each learned rule as the engine
// does, for the operands its linear forms cover.
//
// Generated module:
//   CLASS_<cls>       per register class: a const object {register name: value (bigint)} in the
//                     database's order, and a type of the same name (the union of its register names)
//   CLASSES           {class: CLASS_<cls>}, by the database's class names: the lookup from name to value
//   <rule fn>(...)    one function per rule with a linear, non-pc form: operands in pattern order,
//                     registers as CLASS_<cls> (a name) or bigint (a value), numbers as bigint (signed
//                     64-bit). Returns the bytes (Uint8Array) or null when no form covers the operands
//   BY_ID             Map rule id -> (args: readonly (string | bigint)[]) => Uint8Array | null, the
//                     uniform entry for tools (a register by name or value, a number as bigint)
// Names as encoder.py, with TypeScript's reserved words suffixed `_`; a name seen before gets `_2`, `_3`, ...
// in rule order (skipping any already taken). The generated module's own names begin with `_fiat_`.
// Encoding: forms in database order; a form takes the operands when every register is in its `regs` and
// every number differs from its base only in learned bits (as 64-bit values) or is negative and >= `neg`.
// Bytes are the base XOR the columns of the differing operand bits (fields as one shift and mask, as
// runs() finds them; other columns one test and XOR each), XOR `sign` in the negative range. The bytes
// are a bigint accumulator, little-endian, of the form's width (forms reach ~32 bytes).
// Invariants: the output is pure ASCII and depends only on the database text and the source name given.
import { FiatDie } from './diag.ts';

const M64 = (1n << 64n) - 1n;

/** A database number (0xHEX or -0xHEX) as a signed 64-bit value. */
function parseNum(s: string): bigint {
  const v = BigInt.asUintN(64, s.startsWith('-') ? -BigInt(s.slice(1)) : BigInt(s));
  return BigInt.asIntN(64, v);
}

/** Database bytes (hex, `-` for none) as a little-endian integer and its length. */
function hx(s: string): { v: bigint; n: number } {
  if (s === '-') return { v: 0n, n: 0 };
  let v = 0n;
  for (let i = s.length - 2; i >= 0; i -= 2) v = (v << 8n) | BigInt(parseInt(s.slice(i, i + 2), 16));
  return { v, n: s.length / 2 };
}

interface Op {
  readonly name: string;
  readonly cls: string | null;   // null: a number
  readonly base: string;
  readonly cols: Map<number, bigint>;
  regs: string[];
  neg: bigint | null;
  sign: bigint;
}

interface Form {
  readonly id: string;
  readonly k: number;
  bytes: { v: bigint; n: number };
  pc: boolean;
  readonly ops: Op[];
  linear: boolean;
}

interface Rule { readonly id: string; readonly head: string; readonly pat: readonly string[]; readonly where: string }

/** A parsed rule database: rules in model order, classes (name -> registers by name, last value wins) and forms. */
class Db {
  readonly rules: Rule[] = [];
  readonly classes = new Map<string, Map<string, bigint>>();
  readonly forms: Form[] = [];

  constructor(text: string) {
    const lines = text.split('\n');
    if (lines[0] !== 'fiat-ruledb 1') throw new FiatDie('not a fiat-ruledb 1 file');
    const at = (i: number): string => {
      if (i >= lines.length) throw new FiatDie('rule database ends early');
      return lines[i];
    };
    let i = 1;
    let cls: Map<string, bigint> | null = null;
    for (; at(i) !== 'forms'; i++) {
      const l = lines[i], s = l.trim();
      if (l.startsWith('class ')) { cls = new Map(); this.classes.set(l.slice(6), cls); }
      else if (l.startsWith('  reg ') && cls !== null) {
        const [, v, n] = s.split(' ');
        cls.set(n, parseNum(v));
      } else if (s.startsWith('rule ') && at(i + 1).trim().startsWith('pat ')) {
        const w = s.split(' ');
        const pat = lines[i + 1].trim().slice(4).split(' ');
        this.rules.push({ id: w[1], head: pat[0], pat, where: w.length > 2 ? w[2] : '' });
      }
    }
    let f: Form | null = null;
    const form = (): Form => { if (f === null) throw new FiatDie('rule database: a form line before any form'); return f; };
    const op = (): Op => {
      const ops = form().ops;
      if (!ops.length) throw new FiatDie('rule database: an operand line before any op');
      return ops[ops.length - 1];
    };
    for (i++; at(i) !== 'end'; i++) {
      const w = lines[i].split(/\s+/).filter((x) => x !== '');
      switch (w[0]) {
        case 'form': f = { id: w[1], k: Number(w[2]), bytes: { v: 0n, n: 0 }, pc: false, ops: [], linear: false }; this.forms.push(f); break;
        case 'bytes': form().bytes = hx(w[1]); break;
        case 'pc': form().pc = true; break;
        case 'op': form().ops.push({ name: w[1], cls: w[2] === 'num' ? null : w[2], base: w[4], cols: new Map(), regs: [], neg: null, sign: 0n }); break;
        case 'regs': op().regs = w.slice(1); break;
        case 'col': op().cols.set(Number(w[1]), hx(w[2]).v); break;
        case 'neg': { const o = op(); o.neg = parseNum(w[1]); o.sign = hx(w[3]).v; break; }
        case 'linear': form().linear = w[1] === '1'; break;
        default: break;
      }
    }
  }
}

/** Words a TypeScript module may not bind (reserved, strict-mode and module-reserved, and the undefinable globals). */
const RESERVED = new Set(('break case catch class const continue debugger default delete do else enum export extends false ' +
  'finally for function if import in instanceof new null return super switch this throw true try typeof var void ' +
  'while with implements interface let package private protected public static yield await arguments eval ' +
  'undefined NaN Infinity').split(' '));

function ident(s: string): string {
  s = s.replace(/[^A-Za-z0-9_]/g, '_');
  if (!s || /^[0-9]/.test(s)) s = '_' + s;
  return RESERVED.has(s) ? s + '_' : s;
}

/** Function name per rule id, for the rules with a usable form, in rule order. */
function names(db: Db): Map<string, string> {
  const usable = new Set(db.forms.filter((f) => f.linear && !f.pc).map((f) => f.id));
  const first = new Map<string, Form>();
  for (const f of db.forms) if (!first.has(f.id)) first.set(f.id, f);
  const seen = new Map<string, number>(), taken = new Set<string>(['CLASSES', 'BY_ID']);
  const out = new Map<string, string>();
  for (const r of db.rules) {
    const f = first.get(r.id);
    if (!usable.has(r.id) || out.has(r.id) || f === undefined) continue;
    const n = ident(r.head) + f.ops.map((o) => '_' + (o.cls !== null ? ident(o.cls) : 'n')).join('');
    let c = (seen.get(n) ?? 0) + 1, name = c === 1 ? n : `${n}_${c}`;
    while (taken.has(name)) name = `${n}_${++c}`;
    seen.set(n, c);
    taken.add(name);
    out.set(r.id, name);
  }
  return out;
}

/** Columns as fields: runs [first operand bit, length, first output bit] of single-bit columns whose operand bits
 * and output bits both count up by one, and the operand bits of the other columns (encoder.py runs()). */
export function runs(cols: ReadonlyMap<number, bigint>): { fields: [number, number, number][]; rest: number[] } {
  const fields: [number, number, number][] = [], rest: number[] = [];
  for (const i of [...cols.keys()].sort((a, b) => a - b)) {
    const c = cols.get(i) ?? 0n;
    if (c !== 0n && (c & (c - 1n)) === 0n) {
      const p = c.toString(2).length - 1;
      const last = fields[fields.length - 1];
      if (last !== undefined && last[0] + last[1] === i && last[2] + last[1] === p) { last[1]++; continue; }
      fields.push([i, 1, p]);
    } else rest.push(i);
  }
  return { fields, rest };
}

const big = (v: bigint): string => (v < 0n ? `-0x${(-v).toString(16)}n` : `0x${v.toString(16)}n`);
const dec = (v: bigint): string => `${v}n`;

/** An expression for the XOR of the columns of the set bits of d (d has no bits outside cols). */
function spread(d: string, cols: ReadonlyMap<number, bigint>): string {
  const { fields, rest } = runs(cols);
  const terms: string[] = [];
  for (const [i, n, p] of fields) {
    let x = i === 0 ? d : `(${d} >> ${i}n)`;
    if (!(i === 0 && n === 64)) x = `(${x} & ${big((1n << BigInt(n)) - 1n)})`;
    terms.push(p === 0 ? x : `(${x} << ${p}n)`);
  }
  for (const i of rest) terms.push(`((${d} >> ${i}n) & 1n ? ${big(cols.get(i) ?? 0n)} : 0n)`);
  return terms.length ? terms.join(' ^ ') : '0n';
}

/** A latin-1 string as an ASCII TypeScript string literal. */
function lit(s: string): string {
  return JSON.stringify(s).replace(/[\x7f-￿]/g, (c) => '\\x' + c.charCodeAt(0).toString(16).padStart(2, '0'));
}

/** A latin-1 string as ASCII text for a comment (no comment end in it). */
const note = (s: string): string => s.replace(/[^\x20-\x7e]/g, (c) => '\\x' + c.charCodeAt(0).toString(16).padStart(2, '0')).replace(/\*\//g, '*\\/');

/** The TypeScript encoder module for a rule database's text. */
export function emit(text: string, source = ''): string {
  const db = new Db(text);
  const fn = names(db);
  const by = new Map<string, Form[]>();
  for (const f of db.forms) if (f.linear && !f.pc) { const l = by.get(f.id); if (l) l.push(f); else by.set(f.id, [f]); }
  const o: string[] = [
    `// Encoders generated by fiat-ts --emit-encoder from a rule database (docs/ENCODERS.md).`,
    `// Source: ${note(source || '(text)')}. Do not edit: generate again.`,
    `// Registers are given by name (CLASS_<cls>) or value; numbers are bigint (signed 64-bit). A function returns`,
    `// the bytes, or null when no form covers the operands (assemble with the engine then).`,
    '',
    '/** An operand for BY_ID: a register by name or value, a number. */',
    'export type _fiat_Arg = string | bigint;',
    '',
  ];
  // classes: one const object and type each, names sanitised and made unique
  const clsName = new Map<string, string>(), clsTaken = new Set<string>();
  for (const [c, regs] of db.classes) {
    const b = 'CLASS_' + ident(c);
    let n = b;
    for (let k = 2; clsTaken.has(n); k++) n = `${b}_${k}`;
    clsTaken.add(n);
    clsName.set(c, n);
    o.push(`/** Register class ${note(c)}: name -> value. */`);
    o.push(`export const ${n} = {${[...regs].map(([r, v]) => ` ${lit(r)}: ${dec(v)}`).join(',')}${regs.size ? ' ' : ''}} as const;`);
    o.push(`export type ${n} = keyof typeof ${n};`);
  }
  o.push('', '/** Every register class by its database name. */',
    'export const CLASSES: ReadonlyMap<string, Readonly<Record<string, bigint>>> = new Map<string, Readonly<Record<string, bigint>>>([');
  for (const [c, n] of clsName) o.push(`  [${lit(c)}, ${n}],`);
  o.push(']);', '',
    '/** A register operand as its value: a name of class c, or a value as it is (forms check membership). */',
    'function _fiat_reg(c: Readonly<Record<string, bigint>>, v: _fiat_Arg | undefined): bigint | null {',
    "  if (typeof v === 'bigint') return v;",
    '  return v !== undefined && Object.hasOwn(c, v) ? c[v] ?? null : null;',
    '}', '',
    '/** The low n bytes of v, little-endian. */',
    'function _fiat_bytes(v: bigint, n: number): Uint8Array {',
    '  const b = new Uint8Array(n);',
    '  for (let i = 0; i < n; i++) { b[i] = Number(v & 0xffn); v >>= 8n; }',
    '  return b;',
    '}', '');
  // register sets a form takes, shared by content
  const sets = new Map<string, string>(), setDefs: string[] = [];
  const setOf = (vals: readonly bigint[]): string => {
    const k = vals.join(',');
    let s = sets.get(k);
    if (s === undefined) {
      s = `_fiat_S${sets.size}`;
      sets.set(k, s);
      setDefs.push(`const ${s}: ReadonlySet<bigint> = new Set<bigint>([${vals.map(dec).join(', ')}]);`);
    }
    return s;
  };
  const bodies: string[] = [], byId: string[] = [];
  const done = new Set<string>();
  let ix = 0;
  for (const r of db.rules) {
    const name = fn.get(r.id), forms = by.get(r.id);
    if (name === undefined || forms === undefined || done.has(r.id)) continue;
    done.add(r.id);
    const inner = `_fiat_e${ix++}`;
    const ops = forms[0].ops;
    const params = ops.map((op) => ident(op.name));
    const types = ops.map((op) => (op.cls !== null ? `${clsName.get(op.cls) ?? '_fiat_Arg'} | bigint` : 'bigint'));
    const b: string[] = [];
    b.push(`/** ${note(r.pat.join(' '))}  (${note(r.id)}, ${note(r.where)}). The bytes, or null. */`);
    b.push(`export function ${name}(${params.map((p, j) => `${p}: ${types[j]}`).join(', ')}): Uint8Array | null {`);
    b.push(`  return ${inner}([${params.join(', ')}]);`);
    b.push('}', '');
    b.push(`function ${inner}(_fiat_a: readonly _fiat_Arg[]): Uint8Array | null {`);
    b.push(`  if (_fiat_a.length !== ${ops.length}) return null;`);
    for (const f of forms) {
      const pre: string[] = [], conds: string[] = [], body: string[] = [`    let _fiat_acc = ${big(f.bytes.v)};`];
      f.ops.forEach((op, j) => {
        if (op.cls !== null) {
          const regs = db.classes.get(op.cls);
          const base = regs?.get(op.base);
          if (regs === undefined || base === undefined) throw new FiatDie(`rule database: ${f.id}: register ${op.base} not in class ${op.cls}`);
          const allowed = [...new Set(op.regs.map((n) => regs.get(n)).filter((v): v is bigint => v !== undefined))].sort((x, y) => (x < y ? -1 : x > y ? 1 : 0));
          const v = `_fiat_r${j}`;
          pre.push(`  const ${v} = _fiat_reg(${clsName.get(op.cls)}, _fiat_a[${j}]);`);
          conds.push(`${v} !== null && ${setOf(allowed)}.has(${v})`);
          if (op.cols.size) body.push(`    _fiat_d = ${v} ^ ${dec(base)};`, `    _fiat_acc ^= ${spread('_fiat_d', op.cols)};`);
        } else {
          const base = parseNum(op.base);
          let mask = 0n;
          for (const i of op.cols.keys()) mask |= 1n << BigInt(i);
          const v = `_fiat_n${j}`;
          const within = `((${v} ^ ${dec(base)}) & ${big(~mask & M64)}) === 0n`;
          pre.push(`  const ${v} = _fiat_a[${j}];`);
          if (op.cols.size) body.push(`    _fiat_d = (${v} ^ ${dec(base)}) & ${big(mask)};`, `    _fiat_acc ^= ${spread('_fiat_d', op.cols)};`);
          if (op.neg !== null) {
            conds.push(`typeof ${v} === 'bigint' && (${within} || (${dec(op.neg)} <= ${v} && ${v} < 0n))`);
            body.push(`    if (!(${within})) _fiat_acc ^= ${big(op.sign)};`);
          } else conds.push(`typeof ${v} === 'bigint' && ${within}`);
        }
      });
      if (f.ops.some((op) => op.cols.size)) body.splice(1, 0, '    let _fiat_d: bigint;');
      b.push(`  { // form ${f.k}`);
      b.push(...pre.map((l) => '  ' + l));
      b.push(`    if (${conds.length ? conds.join(' && ') : 'true'}) {`);
      b.push(...body.map((l) => '  ' + l));
      b.push(`      return _fiat_bytes(_fiat_acc, ${f.bytes.n});`);
      b.push('    }', '  }');
    }
    b.push('  return null;', '}', '');
    bodies.push(...b);
    byId.push(`  [${lit(r.id)}, ${inner}],`);
  }
  o.push(...setDefs, '', ...bodies,
    '/** Rule identity -> its encoder over operands given as names, values or numbers. */',
    'export const BY_ID: ReadonlyMap<string, (args: readonly _fiat_Arg[]) => Uint8Array | null> = new Map<string, (args: readonly _fiat_Arg[]) => Uint8Array | null>([',
    ...byId, ']);');
  return o.map((l) => l + '\n').join('');
}
