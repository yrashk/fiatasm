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
type Inst = { op: string; d: number; a: Value; b: Value };
type Block = { kind: string; start: number; patch: number; count: number };
export function evaluate(src: string, args: string[]): bigint {
  check(src.length <= 65536 && !/[^\x01-\x7f]/.test(src));
  const code: Inst[] = [],
    names: string[] = [],
    blocks: Block[] = [];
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
      check(t.length >= 6 && h === 'meaning' && t[2] === '(' && t.slice(-3).join(' ') === ') -> u64');
      name(t[1]);
      const p = t.slice(3, -3);
      check(!p.length || p.length % 4 === 3);
      for (let i = 0; i < p.length; i += 4) {
        name(p[i]);
        check(!names.includes(p[i]) && p[i + 1] === ':' && p[i + 2] === 'u64' && (!i || p[i - 1] === ','));
        names.push(p[i]);
      }
      check(names.length <= 6 && names.length === args.length);
      header = true;
      continue;
    }
    if (t.length === 1 && h === 'end' && !blocks.length) {
      check(returned);
      done = true;
      continue;
    }
    check(!returned);
    if (t.length === 1 && (h === 'end' || h === 'else')) {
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
    const expr = t.slice(ctrl ? 1 : 2);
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
      code.push({ op, d: names.indexOf(h), a, b });
    }
  }
  check(done && code.length <= 256);
  const r = args.map(number);
  function get(v: Value) {
    return typeof v === 'number' ? r[v] : v;
  }
  let pc = 0;
  for (let fuel = 100000; fuel; fuel--) {
    const i = code[pc++],
      a = get(i.a),
      b = get(i.b);
    if (i.op === 'jump') {
      pc = i.d;
      continue;
    }
    if (i.op === 'test') {
      if (!a) pc = i.d;
      continue;
    }
    if (i.op === 'return') return a;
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
