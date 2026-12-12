// encoder.ts – encoder generator (docs/ENCODERS.md): a rule database in, one plain TypeScript module out.
//
// Layer: port L4 generator, mirroring ports/python/fiat/encoder.py. It reads the rule database text
// (docs/RULEDB.md, `fiat-ruledb 2`) only: no engine, no library. `fiat-ts --emit-encoder DB OUT` writes
// a module that imports nothing, type-checks under `strict` with no `any`, and runs on Node 22 by type
// stripping (no enums, no namespaces: erasable syntax only). It encodes each learned rule as the engine
// does, for the operands its linear forms cover.
//
// Generated module:
//   CLASS_<cls>       per register class: a const object {register name: value (bigint)} in the
//                     database's order, and a type of the same name (the union of its register names)
//   CLASSES           {class: CLASS_<cls>}, by the database's class names: the lookup from name to value
//   <rule fn>(...)    one function per rule with a linear form that is not plain pc: the statement's
//                     address `at` (bigint) first when a form has a relative operand (TAKES_AT), then
//                     operands in pattern order, registers as CLASS_<cls> (a name) or bigint (a value),
//                     numbers as bigint (signed 64-bit). Returns the bytes (Uint8Array) or null when no
//                     form covers the operands
//   BY_ID             Map rule id -> (at: bigint, args: readonly (string | bigint)[]) => Uint8Array | null,
//                     the uniform entry for tools (a register by name or value, a number as bigint; `at`
//                     unused by a rule not in TAKES_AT)
//   TAKES_AT          the rule ids whose function takes `at`
//   why(id, at, args) why the rule's encoder refuses the operands (docs/ENCODERS.md, "Reasons"), or null
//                     when it gives bytes; byte-identical to encoder.py's why()
// Names as encoder.py, with TypeScript's reserved words suffixed `_`; a name seen before gets `_2`, `_3`, ...
// in rule order (skipping any already taken). The generated module's own names begin with `_fiat_`.
// Encoding: forms in database order; a form takes the operands when every register is in its `regs` and
// every number differs from its base only in learned bits (as 64-bit values) or is negative, >= `neg` and the
// base's in its gaps; a relative operand is its offset `v - at - K` (64-bit) throughout.
// Bytes are the base XOR the columns of the differing operand bits (fields as one shift and mask, as
// runs() finds them; other columns one test and XOR each), XOR `sign` in the negative range. The bytes
// are a bigint accumulator, little-endian, of the form's width (forms reach ~32 bytes). After a form's
// register and number conditions hold, the conditions carried from the model (earlier arms' guards zero, its
// arm's guard and leading asserts nonzero; carried()) are checked in bigint with SPEC 4 semantics; a failing
// one or an evaluation error (_FiatError) refuses the form, and the first such form's reason is kept. A form
// with nothing carried gets no try/reason scaffolding.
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
  readonly rel: bigint | null;   // the bias K of a relative operand
  readonly cols: Map<number, bigint>;
  regs: string[];
  neg: bigint | null;
  sign: bigint;
}

interface Form {
  readonly id: string;
  readonly k: number;
  arm: number;                   // the first arm of its path
  bytes: { v: bigint; n: number };
  pc: boolean;
  readonly ops: Op[];
  linear: boolean;
}

interface Rule { readonly id: string; readonly head: string; readonly pat: readonly string[]; readonly where: string }

/** A model line's tokens, strings kept whole. */
const tokens = (s: string): string[] => s.match(/"(?:\\[^]|[^"\\])*"|\S+/g) ?? [];

/** An arm of a rule: its guard tokens, and its top-level body statements as tokens (an `if` line as ['if']). */
interface Arm { readonly guard: string[]; readonly body: string[][] }

/** A parsed rule database: rules in model order, classes (name -> registers by name, last value wins), the arms of
 * each top-level rule (encoder.py Db.arms) and forms. */
class Db {
  readonly rules: Rule[] = [];
  readonly classes = new Map<string, Map<string, bigint>>();
  readonly arms = new Map<string, Arm[]>();
  readonly forms: Form[] = [];

  constructor(text: string) {
    const lines = text.split('\n');
    if (lines[0] !== 'fiat-ruledb 2') throw new FiatDie('not a fiat-ruledb 2 file');
    const at = (i: number): string => {
      if (i >= lines.length) throw new FiatDie('rule database ends early');
      return lines[i];
    };
    let i = 1;
    let cls: Map<string, bigint> | null = null;
    let arms: Arm[] | null = null;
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
        if (l.startsWith(' ')) arms = null;
        else {
          arms = this.arms.get(w[1]) ?? null;
          if (arms === null) { arms = []; this.arms.set(w[1], arms); }
        }
      } else if (arms !== null && l.startsWith('  arm') && (l.length === 5 || l[5] === ' ')) arms.push({ guard: tokens(l.slice(5)), body: [] });
      else if (arms !== null && arms.length && l.startsWith('    ') && l[4] !== ' ') {
        arms[arms.length - 1].body.push(l.startsWith('    stmt ') ? tokens(l.slice(9)) : ['if']);
      } else if (!l.startsWith(' ')) arms = null;
    }
    let safe = false;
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
        case 'form': f = { id: w[1], k: Number(w[2]), arm: 0, bytes: { v: 0n, n: 0 }, pc: false, ops: [], linear: false }; this.forms.push(f); break;
        case 'path':
          form().arm = Number(w[2]);
          safe = true;
          for (let j = 4; j < w.length; j += 3) {
            const helper = this.arms.get(w[j]);
            if (!helper || helper.length !== 1 || helper[0].guard.length ||
                helper[0].body.some(st => st[0] === 'assert' || st[0] === 'if')) safe = false;
          }
          break;
        case 'bytes': form().bytes = hx(w[1]); break;
        case 'pc': form().pc = true; break;
        case 'op': {
          const rel = w[2] === 'num' && w[3] === 'rel' ? BigInt(w[4]) : null;
          form().ops.push({ name: w[1], cls: w[2] === 'num' ? null : w[2], base: w[w.length - 1], rel, cols: new Map(), regs: [], neg: null, sign: 0n });
          break;
        }
        case 'regs': op().regs = w.slice(1); break;
        case 'col': op().cols.set(Number(w[1]), hx(w[2]).v); break;
        case 'neg': { const o = op(); o.neg = parseNum(w[1]); o.sign = hx(w[3]).v; break; }
        case 'linear': form().linear = safe && w[1] === '1'; break;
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
  const seen = new Map<string, number>(), taken = new Set<string>(['CLASSES', 'BY_ID', 'TAKES_AT', 'why']);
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

/** The rules whose function takes the statement's address: a usable form has a relative operand. */
function takesAt(db: Db): Set<string> {
  return new Set(db.forms.filter((f) => f.linear && !f.pc && f.ops.some((o) => o.rel !== null)).map((f) => f.id));
}

/** The bits below the highest learned bit that are not learned: a negative value must keep the base's. */
function gaps(cols: ReadonlyMap<number, bigint>): bigint {
  if (!cols.size) return 0n;
  let m = 0n;
  for (const i of cols.keys()) m |= 1n << BigInt(i);
  return ((1n << BigInt(Math.max(...cols.keys()))) - 1n) & ~m;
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

// Carried conditions (docs/ENCODERS.md): guards and asserts of the model, compiled to TypeScript bigint
// expressions with Fiat's 64-bit semantics (SPEC 4) over the generated helpers. An expression is carried only
// when it uses nothing but the form's operands, numbers, the operators of SPEC 4, parentheses and fits.
const LEVEL: ReadonlyMap<string, number> = new Map([['==', 1], ['!=', 1], ['<', 1], ['<=', 1], ['>', 1], ['>=', 1],
  ['|', 2], ['^', 3], ['&', 4], ['<<', 5], ['>>', 5], ['+', 6], ['-', 6], ['*', 7], ['/', 7], ['%', 7]]);
/** An operand of === or !==: a bare literal widened to bigint, else TypeScript rejects comparing two literals. */
const eq = (a: string): string => (/^\(?-?[0-9]+n\)?$/.test(a) ? `(${a} as bigint)` : a);
const BIN: ReadonlyMap<string, (a: string, b: string) => string> = new Map([
  ['+', (a: string, b: string) => `_fiat_w(${a} + ${b})`], ['-', (a: string, b: string) => `_fiat_w(${a} - ${b})`],
  ['*', (a: string, b: string) => `_fiat_w(${a} * ${b})`], ['/', (a: string, b: string) => `_fiat_div(${a}, ${b})`],
  ['%', (a: string, b: string) => `_fiat_mod(${a}, ${b})`], ['<<', (a: string, b: string) => `_fiat_shl(${a}, ${b})`],
  ['>>', (a: string, b: string) => `_fiat_sar(${a}, ${b})`], ['&', (a: string, b: string) => `(${a} & ${b})`],
  ['|', (a: string, b: string) => `(${a} | ${b})`], ['^', (a: string, b: string) => `(${a} ^ ${b})`],
  ['==', (a: string, b: string) => `_fiat_b(${eq(a)} === ${eq(b)})`], ['!=', (a: string, b: string) => `_fiat_b(${eq(a)} !== ${eq(b)})`],
  ['<', (a: string, b: string) => `_fiat_b(${a} < ${b})`], ['<=', (a: string, b: string) => `_fiat_b(${a} <= ${b})`],
  ['>', (a: string, b: string) => `_fiat_b(${a} > ${b})`], ['>=', (a: string, b: string) => `_fiat_b(${a} >= ${b})`]]);
const UN: ReadonlyMap<string, (a: string) => string> = new Map([
  ['-', (a: string) => `_fiat_w(-${a})`], ['~', (a: string) => `(~${a})`], ['!', (a: string) => `_fiat_b(${eq(a)} === 0n)`]]);

/** Not carried: the expression uses something outside SPEC 4, or does not parse. */
class NotCarried extends Error {}

/** Precedence climbing over model tokens, as fiat0 parses (binary left-associative, unary on an atom). */
class Expr {
  p = 0;
  readonly t: readonly string[];
  readonly vars: ReadonlyMap<string, string>;
  constructor(t: readonly string[], vars: ReadonlyMap<string, string>) { this.t = t; this.vars = vars; }
  peek(): string | undefined { return this.t[this.p]; }
  take(want?: string): string {
    const t = this.peek();
    if (t === undefined || (want !== undefined && t !== want)) throw new NotCarried();
    this.p++;
    return t;
  }
  atom(): string {
    const t = this.take();
    if (/^-?[0-9]+$/.test(t)) { const v = BigInt(t); return v < 0n ? `(${v}n)` : `${v}n`; }
    const v = this.vars.get(t);
    if (v !== undefined) return v;
    if (t === '(') { const e = this.expr(1); this.take(')'); return e; }
    const u = UN.get(t);
    if (u !== undefined) return u(this.atom());
    if (t === 'fits') {
      this.take('('); const n = this.expr(1); this.take(','); const x = this.expr(1); this.take(')');
      return `_fiat_fits(${n}, ${x})`;
    }
    throw new NotCarried();
  }
  expr(lv: number): string {
    let a = this.atom();
    for (;;) {
      const t = this.peek(), l = t === undefined ? undefined : LEVEL.get(t), f = t === undefined ? undefined : BIN.get(t);
      if (l === undefined || f === undefined || l < lv) return a;
      this.p++;
      a = f(a, this.expr(l + 1));
    }
  }
}

/** A TypeScript bigint expression for a model expression, or null when it is not carried. */
function compileExpr(toks: readonly string[], vars: ReadonlyMap<string, string>): string | null {
  const x = new Expr(toks, vars);
  try {
    const e = x.expr(1);
    return x.p === toks.length ? e : null;
  } catch (e) {
    if (e instanceof NotCarried) return null;
    throw e;
  }
}

/** A model string token's text (bytes as latin-1): `\xHH` is the byte, `\c` is c. */
const unquote = (t: string): string =>
  t.slice(1, -1).replace(/\\(x[0-9a-fA-F]{2}|[^\n])/g, (_m, g: string) => (g.length === 3 ? String.fromCharCode(parseInt(g.slice(1), 16)) : g));

/** [test that the condition fails, reason then] carried into form f, in checking order (encoder.py carried()). */
function carried(db: Db, f: Form, vars: ReadonlyMap<string, string>): [string, string][] {
  const arms = db.arms.get(f.id) ?? [], k = f.arm, out: [string, string][] = [];
  for (const { guard: g } of arms.slice(0, k)) {
    const e = g.length ? compileExpr(g, vars) : null;
    if (e !== null) out.push([`${eq(e)} !== 0n`, `condition fails: ! ( ${g.join(' ')} )`]);
  }
  if (k < arms.length) {
    const { guard: g, body } = arms[k];
    const e = g.length ? compileExpr(g, vars) : null;
    if (e !== null) out.push([`${eq(e)} === 0n`, `condition fails: ${g.join(' ')}`]);
    for (const st of body) {
      if (st[0] === 'if' || st[0] === 'let') break;
      if (st[0] !== 'assert') continue;
      let x = st.slice(1), why: string | null = null;
      if (x.length > 2 && x[x.length - 2] === ',' && x[x.length - 1].startsWith('"')) { why = unquote(x[x.length - 1]); x = x.slice(0, -2); }
      const c = compileExpr(x, vars);
      if (c !== null) out.push([`${eq(c)} === 0n`, why ?? `condition fails: ${x.join(' ')}`]);
    }
  }
  return out;
}

/** A latin-1 string as an ASCII TypeScript string literal. */
function lit(s: string): string {
  return JSON.stringify(s).replace(/[\x7f-￿]/g, (c) => '\\x' + c.charCodeAt(0).toString(16).padStart(2, '0'));
}

/** A latin-1 string as ASCII text for a comment (no comment end in it). */
const note = (s: string): string => s.replace(/[^\x20-\x7e]/g, (c) => '\\x' + c.charCodeAt(0).toString(16).padStart(2, '0')).replace(/\*\//g, '*\\/');

/** Helpers of carried conditions, by name: emitted only when used. */
const HELPERS: readonly [string, readonly string[]][] = [
  ['_FiatError', ['class _FiatError extends Error {}']],
  ['_fiat_w(', ['const _fiat_w = (x: bigint): bigint => BigInt.asIntN(64, x);']],
  ['_fiat_b(', ['const _fiat_b = (c: boolean): bigint => (c ? 1n : 0n);']],
  ['_fiat_shl(', ['function _fiat_shl(a: bigint, b: bigint): bigint {',
    "  if (b < 0n || b > 63n) throw new _FiatError('shift out of range');", '  return BigInt.asIntN(64, a << b);', '}']],
  ['_fiat_sar(', ['function _fiat_sar(a: bigint, b: bigint): bigint {',
    "  if (b < 0n || b > 63n) throw new _FiatError('shift out of range');", '  return a >> b;', '}']],
  ['_fiat_div(', ['function _fiat_div(a: bigint, b: bigint): bigint {',
    "  if (b === 0n) throw new _FiatError('division by zero');", '  return BigInt.asIntN(64, a / b);', '}']],
  ['_fiat_mod(', ['function _fiat_mod(a: bigint, b: bigint): bigint {',
    "  if (b === 0n) throw new _FiatError('division by zero');", '  return a % b;', '}']],
  ['_fiat_fits(', ['function _fiat_fits(n: bigint, v: bigint): bigint {',
    '  return _fiat_b(n >= 64n || (n > 0n && -(1n << (n - 1n)) <= v && v < 1n << (n - 1n)));', '}']],
];

/** The TypeScript encoder module for a rule database's text. */
export function emit(text: string, source = ''): string {
  const db = new Db(text);
  const fn = names(db), rel = takesAt(db);
  const by = new Map<string, Form[]>();
  for (const f of db.forms) if (f.linear && !f.pc) { const l = by.get(f.id); if (l) l.push(f); else by.set(f.id, [f]); }
  const o: string[] = [
    `// Encoders generated by fiat-ts --emit-encoder from a rule database (docs/ENCODERS.md).`,
    `// Source: ${note(source || '(text)')}. Do not edit: generate again.`,
    `// Registers are given by name (CLASS_<cls>) or value; numbers are bigint (signed 64-bit); a rule in TAKES_AT`,
    `// takes the statement's address first. A function returns the bytes, or null when no form covers the operands`,
    `// (assemble with the engine then).`,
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
    '}', '',
    '/** The bytes of an encoding, or null for a reason. */',
    "const _fiat_ok = (r: Uint8Array | string): Uint8Array | null => (typeof r === 'string' ? null : r);",
    '',
    "const _FIAT_NONE = 'no form takes the operands';",
    '');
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
  const bodies: string[] = [], byId: string[] = [], takesIds: string[] = [];
  const done = new Set<string>();
  let ix = 0;
  for (const r of db.rules) {
    const name = fn.get(r.id), forms = by.get(r.id);
    if (name === undefined || forms === undefined || done.has(r.id)) continue;
    done.add(r.id);
    const inner = `_fiat_e${ix++}`;
    const ops = forms[0].ops;
    const takes = rel.has(r.id);
    const used = new Set<string>();
    const params = ops.map((op) => {
      const x = ident(op.name), base = takes && x === 'at' ? 'at_' : x;
      let name = base;
      for (let k = 2; used.has(name); k++) name = base + '_' + k;
      used.add(name);
      return name;
    });
    const types = ops.map((op) => (op.cls !== null ? `${clsName.get(op.cls) ?? '_fiat_Arg'} | bigint` : 'bigint'));
    const decl = params.map((p, j) => `${p}: ${types[j]}`);
    const b: string[] = [];
    b.push(`/** ${note(r.pat.join(' '))}  (${note(r.id)}, ${note(r.where)}). The bytes, or null. */`);
    b.push(`export function ${name}(${(takes ? ['at: bigint', ...decl] : decl).join(', ')}): Uint8Array | null {`);
    b.push(`  return _fiat_ok(${inner}(${takes ? 'at' : '0n'}, [${params.join(', ')}]));`);
    b.push('}', '');
    b.push(`/** ${note(r.id)}: the bytes, or why not. */`);
    b.push(`function ${inner}(${takes ? '_fiat_at' : '_at'}: bigint, _fiat_a: readonly _fiat_Arg[]): Uint8Array | string {`);
    b.push(`  if (_fiat_a.length !== ${ops.length}) return _FIAT_NONE;`);
    const at = b.length;
    let no = false;
    for (const f of forms) {
      const vars = new Map<string, string>(takes ? [['$', '_fiat_at']] : []);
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
          vars.set(op.name, v);
          if (op.cols.size) body.push(`    _fiat_d = ${v} ^ ${dec(base)};`, `    _fiat_acc ^= ${spread('_fiat_d', op.cols)};`);
        } else {
          const base = parseNum(op.base);
          let mask = 0n;
          for (const i of op.cols.keys()) mask |= 1n << BigInt(i);
          const x = `_fiat_n${j}`;
          // a relative operand: its offset (x is a bigint wherever u is evaluated)
          const v = op.rel === null ? x : `BigInt.asIntN(64, ${x} - _fiat_at${op.rel === 0n ? '' : ` - ${dec(op.rel)}`})`;
          const within = `((${v} ^ ${dec(base)}) & ${big(~mask & M64)}) === 0n`;
          pre.push(`  const ${x} = _fiat_a[${j}];`);
          vars.set(op.name, x);
          if (op.cols.size) body.push(`    _fiat_d = (${v} ^ ${dec(base)}) & ${big(mask)};`, `    _fiat_acc ^= ${spread('_fiat_d', op.cols)};`);
          if (op.neg !== null) {
            const g = gaps(op.cols);
            const other = `${dec(op.neg)} <= ${v} && ${v} < 0n` + (g ? ` && ((${v} ^ ${dec(base)}) & ${big(g)}) === 0n` : '');
            conds.push(`typeof ${x} === 'bigint' && (${within} || (${other}))`);
            body.push(`    if (!(${within})) _fiat_acc ^= ${big(op.sign)};`);
          } else conds.push(`typeof ${x} === 'bigint' && ${within}`);
        }
      });
      if (f.ops.some((op) => op.cols.size)) body.splice(1, 0, '    let _fiat_d: bigint;');
      b.push(`  { // form ${f.k}`);
      b.push(...pre.map((l) => '  ' + l));
      b.push(`    if (${conds.length ? conds.join(' && ') : 'true'}) {`);
      const carry = carried(db, f, vars);
      if (carry.length) {
        // the first failing condition, or an evaluation error, is the form's reason; the first form's reason is kept
        no = true;
        b.push('      let _fiat_why: string | null;',
          '      try {',
          `        _fiat_why = ${carry.map(([c, why]) => `${c} ? ${lit(why)} : `).join('')}null;`,
          '      } catch (_fiat_e) {',
          '        if (!(_fiat_e instanceof _FiatError)) throw _fiat_e;',
          '        _fiat_why = _fiat_e.message;',
          '      }',
          '      if (_fiat_why !== null) _fiat_no ||= _fiat_why;',
          '      else {');
        b.push(...body.map((l) => '    ' + l));
        b.push(`        return _fiat_bytes(_fiat_acc, ${f.bytes.n});`, '      }');
      } else {
        b.push(...body.map((l) => '  ' + l));
        b.push(`      return _fiat_bytes(_fiat_acc, ${f.bytes.n});`);
      }
      b.push('    }', '  }');
    }
    if (no) b.splice(at, 0, "  let _fiat_no = '';");
    b.push(no ? '  return _fiat_no || _FIAT_NONE;' : '  return _FIAT_NONE;', '}', '');
    bodies.push(...b);
    byId.push(`  [${lit(r.id)}, ${inner}],`);
    if (takes) takesIds.push(r.id);
  }
  // the helpers of carried conditions the bodies use (a helper uses only those listed before it)
  const used = (h: string): boolean => bodies.some((l) => l.includes(h)) || HELPERS.some(([n, d]) => n !== h && d.some((l) => l.includes(h)) && used(n));
  const helpers = HELPERS.filter(([n]) => used(n));
  if (helpers.length) o.push("// Carried conditions (docs/ENCODERS.md) in Fiat's 64-bit arithmetic (SPEC 4); an evaluation error is a reason.", ...helpers.flatMap(([, d]) => d), '');
  o.push(...setDefs, '', ...bodies,
    '/** Rule identity -> its encoder, giving the bytes or why not. */',
    'const _FIAT_E: ReadonlyMap<string, (at: bigint, args: readonly _fiat_Arg[]) => Uint8Array | string> = new Map<string, (at: bigint, args: readonly _fiat_Arg[]) => Uint8Array | string>([',
    ...byId, ']);', '',
    '/** Rule identity -> its encoder over the statement\'s address and operands given as names, values or numbers. */',
    'export const BY_ID: ReadonlyMap<string, (at: bigint, args: readonly _fiat_Arg[]) => Uint8Array | null> = new Map<string, (at: bigint, args: readonly _fiat_Arg[]) => Uint8Array | null>(',
    '  [..._FIAT_E].map(([id, f]): [string, (at: bigint, args: readonly _fiat_Arg[]) => Uint8Array | null] => [id, (at, a) => _fiat_ok(f(at, a))]));', '',
    '/** The rules whose function takes the statement\'s address first. */',
    `export const TAKES_AT: ReadonlySet<string> = new Set<string>([${takesIds.map(lit).join(', ')}]);`, '',
    '/** Why the rule\'s encoder refuses the operands (docs/ENCODERS.md, "Reasons"), or null when it gives bytes or the rule has no encoder. */',
    'export function why(id: string, at: bigint, args: readonly _fiat_Arg[]): string | null {',
    '  const r = _FIAT_E.get(id)?.(at, args);',
    "  return typeof r === 'string' ? r : null;",
    '}');
  return o.map((l) => l + '\n').join('');
}
