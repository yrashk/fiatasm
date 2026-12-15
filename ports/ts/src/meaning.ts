// Native construction of whole functions. See docs/MEANING_API.md.
import { evaluate, parseProgram } from './function.ts';
export type Atom = string | bigint;
const operators = [
  '+',
  '-',
  '*',
  '/',
  '%',
  '&',
  '|',
  '^',
  '<<',
  '>>',
  '==',
  '!=',
  '<',
  '<=',
  '>',
  '>=',
] as const;
export type Operator = (typeof operators)[number];
export type Expr = Atom | { left: Atom; op: Operator; right: Atom };
export const bin = (left: Atom, op: Operator, right: Atom): Expr => ({ left, op, right });
export type Width = 8 | 32 | 64;
export type Kind = 'u64' | 'bytes';
export type Param = string | [string, Kind];
export type Statement =
  | { kind: 'assign'; target: string; value: Expr }
  | { kind: 'return'; value: Expr }
  | { kind: 'if'; condition: Expr; body: Block; otherwise?: Block }
  | { kind: 'while'; condition: Expr; body: Block }
  | { kind: 'call'; target: string; callee: string; args: string[] }
  | { kind: 'load'; target: string; pointer: string; width: Width; offset: bigint }
  | { kind: 'store'; pointer: string; width: Width; offset: bigint; value: Atom }
  | { kind: 'advance'; pointer: string; amount: bigint }
  | { kind: 'map'; target: string; source: string; op: '' | '&' | '|' | '^'; disjoint: boolean };

export class Block {
  statements: Statement[] = [];
  append(statement: Statement) {
    this.statements.push(statement);
    return this;
  }
  assign(target: string, value: Expr) {
    return this.append({ kind: 'assign', target, value });
  }
  ret(value: Expr) {
    return this.append({ kind: 'return', value });
  }
  ifElse(condition: Expr, body: Block, otherwise?: Block) {
    return this.append({ kind: 'if', condition, body, otherwise });
  }
  whileDo(condition: Expr, body: Block) {
    return this.append({ kind: 'while', condition, body });
  }
  call(target: string, fn: string | Meaning, ...args: string[]) {
    return this.append({ kind: 'call', target, callee: typeof fn === 'string' ? fn : fn.name, args });
  }
  load(target: string, width: Width, pointer: string, offset: bigint) {
    return this.append({ kind: 'load', target, width, pointer, offset });
  }
  store(width: Width, pointer: string, offset: bigint, value: Atom) {
    return this.append({ kind: 'store', width, pointer, offset, value });
  }
  advance(pointer: string, amount: bigint) {
    return this.append({ kind: 'advance', pointer, amount });
  }
  map(target: string, source: string, op: '' | '&' | '|' | '^' = '', disjoint = false) {
    return this.append({ kind: 'map', target, source, op, disjoint });
  }
}
export class Meaning {
  name: string;
  params: Param[];
  body: Block;
  result: Kind;
  constructor(name: string, params: Param[], body: Block, result: Kind = 'u64') {
    this.name = name;
    this.params = params;
    this.body = body;
    this.result = result;
  }
}
function check(ok: boolean) {
  if (!ok) throw new Error('invalid meaning node');
}
function id(n: string) {
  check(typeof n === 'string' && /^[a-zA-Z_][a-zA-Z_0-9]*$/.test(n));
  return n;
}
function literal(a: bigint) {
  check(typeof a === 'bigint' && a >= 0n && a < 1n << 64n);
  return a.toString();
}
function atom(a: Atom) {
  return typeof a === 'string' ? id(a) : literal(a);
}
function expr(e: Expr) {
  if (typeof e !== 'object') return atom(e);
  check(operators.includes(e.op));
  return atom(e.left) + ' ' + e.op + ' ' + atom(e.right);
}
function render(b: Block, depth = 0): string {
  check(depth <= 32);
  let out = '';
  for (const s of b.statements) {
    if (s.kind === 'load' || s.kind === 'store') check([8, 32, 64].includes(s.width));
    switch (s.kind) {
      case 'assign':
        out += id(s.target) + ' = ' + expr(s.value);
        break;
      case 'return':
        out += 'return ' + expr(s.value);
        break;
      case 'if':
      case 'while':
        out += s.kind + ' ' + expr(s.condition) + '\n' + render(s.body, depth + 1);
        if (s.kind === 'if' && s.otherwise) out += 'else\n' + render(s.otherwise, depth + 1);
        out += 'end';
        break;
      case 'call':
        out += id(s.target) + ' = call ' + id(s.callee) + '(' + s.args.map(id).join(', ') + ')';
        break;
      case 'load':
        out += id(s.target) + ' = load' + s.width + ' ' + id(s.pointer) + ' ' + literal(s.offset);
        break;
      case 'store':
        out += 'store' + s.width + ' ' + id(s.pointer) + ' ' + literal(s.offset) + ' ' + atom(s.value);
        break;
      case 'advance':
        out += 'advance ' + id(s.pointer) + ' ' + literal(s.amount);
        break;
      case 'map':
        check(['', '&', '|', '^'].includes(s.op));
        out +=
          'map ' +
          id(s.target) +
          ' = ' +
          (s.op ? s.target + ' ' + s.op + ' ' : '') +
          id(s.source) +
          (s.disjoint ? ' disjoint' : '');
        break;
      default:
        throw new Error('unknown statement');
    }
    out += '\n';
    check(out.length <= 65536);
  }
  return out;
}
function typeName(t: Kind) {
  check(t === 'bytes' || t === 'u64');
  return t;
}
export class Program {
  functions: Meaning[] = [];
  add(fn: Meaning) {
    this.functions.push(fn);
    return this;
  }
  source() {
    check(this.functions.length >= 1 && this.functions.length <= 16);
    const src =
      (this.functions.length > 1 ? 'module\n' : '') +
      this.functions
        .map((f) => {
          const params = f.params.map((p) =>
            typeof p === 'string' ? id(p) + ': u64' : id(p[0]) + ': ' + typeName(p[1]),
          );
          return (
            'meaning ' +
            id(f.name) +
            '(' +
            params.join(', ') +
            ') -> ' +
            typeName(f.result) +
            '\n' +
            render(f.body) +
            'end\n'
          );
        })
        .join('---\n');
    parseProgram(src);
    return src;
  }
  compile(target: 'x64' | 'a64' | 'rv64im', backend: (data: Uint8Array, target: number) => Uint8Array) {
    const arch = ['x64', 'a64', 'rv64im'].indexOf(target);
    check(arch >= 0 && this.functions.length >= 1 && this.functions.length <= 16);
    const out = [1, this.functions.length];
    function string(s: string) {
      check(s.length <= 63);
      for (let i = 0; i < s.length; i++) {
        const c = s.charCodeAt(i);
        check(c > 0 && c < 128);
        out.push(c);
      }
      out.push(0);
    }
    function number(n: bigint) {
      check(typeof n === 'bigint' && n >= 0n && n < 1n << 64n);
      for (let i = 0; i < 8; i++) {
        out.push(Number(n & 255n));
        n >>= 8n;
      }
    }
    function put(a: Atom) {
      if (typeof a === 'string') {
        out.push(1);
        string(id(a));
      } else {
        out.push(0);
        number(a);
      }
    }
    function expression(e: Expr) {
      if (typeof e === 'object') {
        check(operators.includes(e.op));
        put(e.left);
        out.push(1);
        string(e.op);
        put(e.right);
      } else {
        put(e);
        out.push(0);
      }
    }
    function block(b: Block, depth: number) {
      const n = b.statements.length;
      check(depth <= 32 && n <= 256);
      out.push(n & 255, n >> 8);
      for (const s of b.statements) {
        switch (s.kind) {
          case 'assign':
            out.push(0);
            string(id(s.target));
            expression(s.value);
            break;
          case 'return':
            out.push(1);
            expression(s.value);
            break;
          case 'if':
            out.push(2);
            expression(s.condition);
            block(s.body, depth + 1);
            block(s.otherwise ?? new Block(), depth + 1);
            break;
          case 'while':
            out.push(3);
            expression(s.condition);
            block(s.body, depth + 1);
            break;
          case 'call':
            check(s.args.length <= 6);
            out.push(4);
            string(id(s.target));
            string(id(s.callee));
            out.push(s.args.length);
            for (const a of s.args) string(id(a));
            break;
          case 'load':
            check([8, 32, 64].includes(s.width));
            out.push(5);
            string(id(s.target));
            string(id(s.pointer));
            out.push(s.width);
            number(s.offset);
            break;
          case 'store':
            check([8, 32, 64].includes(s.width));
            out.push(6);
            string(id(s.pointer));
            out.push(s.width);
            number(s.offset);
            put(s.value);
            break;
          case 'advance':
            out.push(7);
            string(id(s.pointer));
            number(s.amount);
            break;
          case 'map':
            out.push(8);
            string(id(s.target));
            string(id(s.source));
            string(s.op);
            out.push(s.disjoint ? 1 : 0);
            break;
          default:
            throw new Error('unknown statement');
        }
        check(out.length <= 1048576);
      }
    }
    for (const f of this.functions) {
      string(id(f.name));
      check(f.params.length <= 6);
      out.push(f.params.length);
      for (const p of f.params) {
        if (typeof p === 'string') {
          string(id(p));
          out.push(0);
        } else {
          string(id(p[0]));
          out.push(typeName(p[1]) === 'bytes' ? 1 : 0);
        }
      }
      out.push(typeName(f.result) === 'bytes' ? 1 : 0);
      block(f.body, 0);
    }
    return backend(Uint8Array.from(out), arch);
  }
  evaluate(...args: Atom[]) {
    return evaluate(this.source(), args.map(String));
  }
}
