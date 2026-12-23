// Standalone meaning interpreter. See docs/FUNCTIONS.md.
const mask = (1n << 64n) - 1n;
function check(ok: unknown): asserts ok {
  if (!ok) throw new Error('invalid meaning program');
}
function number(s: string): bigint {
  check(s.length <= 63 && /^(0x[0-9a-fA-F]+|[0-9]+)$/.test(s));
  const n = BigInt(s);
  check(n <= mask);
  return n;
}
function name(s: string) {
  check(/^[a-zA-Z_][a-zA-Z_0-9]*$/.test(s) && !'meaning if else while end return u64'.split(' ').includes(s));
}
type Value = number | bigint;
type Inst = { op: string; d: number; a: Value; b: Value; target?: number; ids?: number[] };
type Block = { kind: string; start: number; patch: number; count: number };
type Unit = { label: string; argc: number; code: Inst[]; buffer: boolean; mapped: boolean; transform: string };
export function parseProgram(src: string): Unit[] {
  check(src.length <= 65536);
  const units: Unit[] = [];
  if (src.startsWith('module\n')) {
    for (const text of src.slice(7).split('\n---\n')) {
      check(units.length < 16);
      units.push(parse(text, units, true));
    }
  } else units.push(parse(src, units, false));
  return units;
}
export function evaluate(src: string, args: string[]): bigint | string {
  const units = parseProgram(src);
  const entry = units[units.length - 1];
  check(entry.argc === args.length);
  return execute(entry.code, args, units);
}
function parse(src: string, units: Unit[], module: boolean) {
  let label = '',
    argc = 0,
    slots = 0,
    calls = false;
  let mapped = false,
    transform = '=';
  check(src.length <= 65536 && !/[^\x01-\x7f]/.test(src));
  const code: Inst[] = [],
    names: string[] = [],
    blocks: Block[] = [];
  let buffer = false,
    available = 0n;
  let done = false,
    returned = false,
    header = false;
  function value(s: string): Value {
    const i = names.indexOf(s);
    return i < 0 ? number(s) : i;
  }
  for (const line of src.split('\n')) {
    check(line.length <= 1024);
    const t = line.split(';')[0].match(/[a-zA-Z0-9_]+|->|[!<>=]=|<<|>>|[^ \t\r]/g);
    if (!t) continue;
    check(!done && t.length <= 32 && t.every((x) => x.length <= 63));
    const h = t[0];
    if (!header) {
      mapped = t[t.length - 1] === 'bytes';
      check(!mapped || t.length === 17);
      check(
        t.length >= 6 &&
          h === 'meaning' &&
          t[2] === '(' &&
          t.slice(-3).join(' ') === (mapped ? ') -> bytes' : ') -> u64'),
      );
      name(t[1]);
      label = t[1];
      const p = t.slice(3, -3);
      check(!p.length || p.length % 4 === 3);
      buffer = p[2] === 'bytes';
      for (let i = 0; i < p.length; i += 4) {
        name(p[i]);
        check(
          !names.includes(p[i]) &&
            p[i + 1] === ':' &&
            p[i + 2] === ((buffer && !i) || (mapped && i < 8) ? 'bytes' : 'u64') &&
            (!i || p[i - 1] === ','),
        );
        names.push(p[i]);
      }
      check((!buffer || names.length >= 2) && names.length <= 6);
      argc = names.length;
      header = true;
      continue;
    }
    if (t.length === 1 && h === 'end' && !blocks.length) {
      check(returned);
      done = true;
      continue;
    }
    check(!returned);
    if (mapped) {
      if ((t.length === 5 || t.length === 7) && t[t.length - 1] === 'disjoint') t.pop();
      check(h === 'map' && t[1] === names[0] && t[2] === '=' && t[t.length - 1] === names[1]);
      check(t.length === 4 || (t.length === 6 && t[3] === names[0] && ['&', '|', '^'].includes(t[4])));
      if (t.length === 6) transform = t[4];
      returned = true;
      continue;
    }
    if (t.length === 1 && (h === 'end' || h === 'else')) {
      available = 0n;
      const block = blocks.pop();
      check(block);
      names.length = block.count;
      if (h === 'else') {
        check(block.kind === 'if');
        blocks.push({ ...block, kind: h, patch: code.length });
        code.push({ op: 'jump', d: 0, a: 0n, b: 0n });
      } else if (block.kind === 'while') code.push({ op: 'jump', d: block.start, a: 0n, b: 0n });
      code[block.patch].d = code.length;
      continue;
    }
    const ctrl = ['if', 'while', 'return'].includes(h);
    if (buffer) {
      if (t.length === 3 && h === 'advance' && t[1] === names[0]) {
        const a = number(t[2]);
        check(a > 0n && a <= 32n && a <= available);
        available -= a;
        code.push({ op: 'advance', d: 0, a, b: 0n });
        continue;
      }
      const load = t.length === 5 && t[1] === '=',
        u = load ? t.slice(2) : t;
      if ((load || t.length === 4) && u[1] === names[0]) {
        const w = [1, 4, 8][(load ? ['load8', 'load32', 'load64'] : ['store8', 'store32', 'store64']).indexOf(u[0])],
          off = number(u[2]);
        check(w && off <= 24n && off % 8n === 0n && off + BigInt(w) <= available);
        if (load) {
          name(h);
          check(!names.slice(0, 2).includes(h));
          if (!names.includes(h)) names.push(h);
          check(names.length <= 32);
        } else check(u[3] !== names[0]);
        code.push({
          op: (load ? 'load' : 'store') + w,
          d: load ? names.indexOf(h) : 0,
          a: off,
          b: load ? 0n : value(u[3]),
        });
        continue;
      }
      check(!t.includes(names[0]) && h !== names[1]);
      if (ctrl)
        available = t.length === 4 && t[1] === names[1] && t[2] === '>=' && !names.includes(t[3]) ? number(t[3]) : 0n;
    }
    const expr = t.slice(ctrl ? 1 : 2);
    if (!ctrl && expr.length >= 4 && expr[0] === 'call') {
      name(h);
      const target = units.findIndex((u) => u.label === expr[1]);
      check(t[1] === '=' && target >= 0 && expr[2] === '(' && expr[expr.length - 1] === ')');
      const n = units[target].argc;
      check(expr.length === 4 + Math.max(0, 2 * n - 1));
      const ids: number[] = [];
      for (let j = 0; j < n; j++) {
        const id = names.indexOf(expr[3 + 2 * j]);
        check(id >= 0 && (!j || expr[2 + 2 * j] === ','));
        ids.push(id);
      }
      if (!names.includes(h)) names.push(h);
      calls = true;
      slots = Math.max(slots, names.length);
      code.push({ op: 'call', d: names.indexOf(h), target, ids, a: 0n, b: 0n });
      continue;
    }
    check(expr.length === 1 || expr.length === 3);
    let a = value(expr[0]);
    const start = code.length;
    const op = expr[1] ?? 'copy',
      b = expr.length === 3 ? value(expr[2]) : 0n;
    if (expr.length === 3) check('+ - * & | ^ / % << >> == != < <= > >='.split(' ').includes(op));
    if (op === '<<' || op === '>>') check(typeof b === 'bigint');
    if (ctrl) {
      if (op !== 'copy') {
        code.push({ op, a, b, d: 32 });
        a = 32;
      }
      if (h === 'return') {
        returned = !blocks.length;
        code.push({ op: h, d: 0, a, b: 0n });
      } else {
        check(blocks.length < 32);
        blocks.push({ kind: h, start, patch: code.length, count: names.length });
        code.push({ op: 'test', d: 0, a, b: 0n });
      }
    } else {
      name(h);
      check(t[1] === '=');
      if (!names.includes(h)) names.push(h);
      check(names.length <= 32);
      slots = Math.max(slots, names.length);
      code.push({ op, d: names.indexOf(h), a, b });
    }
  }
  check(done && code.length <= 256 && (!calls || slots <= 12));
  check(!module || (!buffer && !mapped && !units.some((u) => u.label === label)));
  return { label, argc, code, buffer, mapped, transform };
}
function execute(code: Inst[], args: string[], units: Unit[]) {
  const { buffer, mapped, transform } = units[units.length - 1];
  const frames: { r: bigint[]; code: Inst[]; pc: number; d: number }[] = [];
  if (mapped) {
    const n = number(args[2]);
    for (const h of args.slice(0, 2))
      check(n <= 32768n && BigInt(h.length) === 2n + 2n * n && /^0x[a-fA-F0-9]*$/.test(h));
    let result = '0x';
    for (let j = 2; j < args[0].length; j += 2) {
      const a = parseInt(args[0].slice(j, j + 2), 16),
        b = parseInt(args[1].slice(j, j + 2), 16);
      const value = transform === '^' ? a ^ b : transform === '&' ? a & b : transform === '|' ? a | b : b;
      result += value.toString(16).padStart(2, '0');
    }
    return result;
  }
  let pos = 0;
  const data: number[] = [];
  if (buffer) {
    const hex = args[0];
    check(hex.length <= 65538 && /^0x([a-fA-F0-9]{2})*$/.test(hex) && BigInt(hex.length - 2) === number(args[1]) * 2n);
    for (let j = 2; j < hex.length; j += 2) data.push(parseInt(hex.slice(j, j + 2), 16));
    args = ['0', ...args.slice(1)];
  }
  let r = args.map(number);
  function get(v: Value) {
    return typeof v === 'number' ? r[v] : v;
  }
  let pc = 0;
  for (let fuel = 100000; fuel; fuel--) {
    const i = code[pc++],
      a = get(i.a),
      b = get(i.b);
    if (i.op === 'advance') {
      pos += Number(a);
      r[1] -= a;
      continue;
    }
    if (i.op.startsWith('load') || i.op.startsWith('store')) {
      const w = Number(i.op.slice(-1));
      check(a + BigInt(w) <= r[1]);
      let x = 0n;
      for (let j = 0; j < w; j++) {
        const k = pos + Number(a) + j;
        if (i.op.startsWith('load')) x |= BigInt(data[k]) << BigInt(8 * j);
        else data[k] = Number((b >> BigInt(8 * j)) & 255n);
      }
      if (i.op.startsWith('load')) r[i.d] = x;
      continue;
    }
    if (i.op === 'jump') {
      pc = i.d;
      continue;
    }
    if (i.op === 'test') {
      if (!a) pc = i.d;
      continue;
    }
    if (i.op === 'call') {
      frames.push({ r, code, pc, d: i.d });
      code = units[i.target!].code;
      r = i.ids!.map((id) => r[id]);
      pc = 0;
      continue;
    }
    if (i.op === 'return') {
      const frame = frames.pop();
      if (!frame) return a;
      ({ r, code, pc } = frame);
      r[frame.d] = a;
      continue;
    }
    r[i.d] = alu(i.op, a, b) & mask;
  }
  throw new Error('execution limit');
}
function alu(op: string, a: bigint, b: bigint): bigint {
  switch (op) {
    case 'copy':
      return a;
    case '+':
      return a + b;
    case '-':
      return a - b;
    case '*':
      return a * b;
    case '&':
      return a & b;
    case '|':
      return a | b;
    case '^':
      return a ^ b;
    case '/':
      return b ? a / b : mask;
    case '%':
      return b ? a % b : a;
    case '<<':
      return b < 64n ? a << b : 0n;
    case '>>':
      return b < 64n ? a >> b : 0n;
    case '==':
      return BigInt(a === b);
    case '!=':
      return BigInt(a !== b);
    case '<':
      return BigInt(a < b);
    case '<=':
      return BigInt(a <= b);
    case '>':
      return BigInt(a > b);
    case '>=':
      return BigInt(a >= b);
    default:
      throw new Error('invalid operator');
  }
}
