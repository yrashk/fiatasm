// Host API and generator example in TypeScript (docs/HOST_API.md).
//
// Usage: node --experimental-strip-types tests/host_api/example.ts <gen_dir>
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { appendSource, assemble, linkProgram, runProgram } from '../../ports/ts/src/engine.ts';
import { program } from '../../ports/ts/src/built.ts';
import type { Generated } from '../../ports/ts/src/built.ts';

const genDir = process.argv[2];
if (!genDir) throw new Error('usage: example.ts <gen_dir>');

const isaModel = await import(pathToFileURL(resolve(genDir, 'isa_model.ts')).href) as Generated;
const isaEnc = await import(pathToFileURL(resolve(genDir, 'isa_enc.ts')).href);

type Gpr = keyof typeof isaEnc.CLASS_gpr;
type Op =
  | { kind: 'prolog' }
  | { kind: 'epilog' }
  | { kind: 'ldi'; d: Gpr; imm: bigint }
  | { kind: 'mov'; d: Gpr; s: Gpr }
  | { kind: 'add_imm'; d: Gpr; tmp: Gpr; imm: bigint }
  | { kind: 'bz'; s: Gpr; target: string }
  | { kind: 'jr'; target: string };

function readDisk(path: string): string | null {
  try { return readFileSync(path).toString('latin1'); } catch { return null; }
}

class SourceBuilder {
  private readonly blocks = new Map<string, string[]>();
  block(name: string): string[] {
    let list = this.blocks.get(name);
    if (!list) { list = []; this.blocks.set(name, list); }
    return list;
  }
  render(header = ''): string {
    const out: string[] = header ? [header] : [];
    for (const [name, stmts] of this.blocks) {
      out.push(`${name}:`);
      for (const s of stmts) out.push(`    ${s}`);
    }
    return out.join('\n') + '\n';
  }
}

function buildSource(): SourceBuilder {
  const b = new SourceBuilder();
  b.block('entry').push('prolog', 'ldi r0, 10', 'ldi r1, 0');
  b.block('loop').push('bz r0, done', 'add_imm r1, r2, 3', 'add_imm r0, r2, -1', 'jr loop');
  b.block('done').push('mov r0, r1', 'epilog');
  return b;
}

function hex(bytes: Uint8Array): string {
  return Buffer.from(bytes).toString('hex');
}

function must(b: Uint8Array | null): Uint8Array {
  if (!b) throw new Error('encoding refused');
  return b;
}

function concat(a: Uint8Array, b: Uint8Array): Uint8Array {
  const out = new Uint8Array(a.length + b.length);
  out.set(a, 0);
  out.set(b, a.length);
  return out;
}

class BlockBuilder {
  private readonly ops: Op[];
  constructor(ops: Op[]) { this.ops = ops; }
  prolog(): this { this.ops.push({ kind: 'prolog' }); return this; }
  epilog(): this { this.ops.push({ kind: 'epilog' }); return this; }
  ldi(d: Gpr, imm: bigint): this { this.ops.push({ kind: 'ldi', d, imm }); return this; }
  mov(d: Gpr, s: Gpr): this { this.ops.push({ kind: 'mov', d, s }); return this; }
  addImm(d: Gpr, tmp: Gpr, imm: bigint): this { this.ops.push({ kind: 'add_imm', d, tmp, imm }); return this; }
  bz(s: Gpr, target: string): this { this.ops.push({ kind: 'bz', s, target }); return this; }
  jr(target: string): this { this.ops.push({ kind: 'jr', target }); return this; }
}

class TypedBlockAssembler {
  private readonly blocks = new Map<string, Op[]>();
  block(name: string): BlockBuilder {
    let list = this.blocks.get(name);
    if (!list) { list = []; this.blocks.set(name, list); }
    return new BlockBuilder(list);
  }
  private encode(op: Op, at: bigint, labels: ReadonlyMap<string, bigint>): Uint8Array {
    switch (op.kind) {
      case 'prolog': return must(isaEnc.prolog());
      case 'epilog': return must(isaEnc.epilog());
      case 'ldi': return must(isaEnc.ldi_gpr_n(op.d, op.imm));
      case 'mov': return must(isaEnc.mov_gpr_gpr(op.d, op.s));
      case 'add_imm': return concat(must(isaEnc.ldi_gpr_n(op.tmp, op.imm)), must(isaEnc.add_gpr_gpr(op.d, op.tmp)));
      case 'bz': return must(isaEnc.bz_gpr_n(at, op.s, labels.get(op.target)!));
      case 'jr': return must(isaEnc.jr_n(at, labels.get(op.target)!));
    }
  }
  assemble(): Uint8Array {
    let labels = new Map<string, bigint>();
    for (const name of this.blocks.keys()) labels.set(name, 0n);
    for (let round = 0; round < 16; round++) {
      const next = new Map<string, bigint>();
      const chunks: Uint8Array[] = [];
      let pos = 0n;
      for (const [name, ops] of this.blocks) {
        next.set(name, pos);
        for (const op of ops) {
          const c = this.encode(op, pos, labels);
          chunks.push(c);
          pos += BigInt(c.length);
        }
      }
      if ([...next].every(([k, v]) => labels.get(k) === v)) {
        const out = new Uint8Array(Number(pos));
        let off = 0;
        for (const c of chunks) { out.set(c, off); off += c.length; }
        return out;
      }
      labels = next;
    }
    throw new Error('block layout did not settle');
  }
}

const isaPath = resolve(dirname(fileURLToPath(import.meta.url)), 'isa.fi');
const apiSrc = buildSource().render(`include "${isaPath}"`);
const apiBytes = assemble('main.fi', [], [], (p) => (p === 'main.fi' ? apiSrc : readDisk(p)));

const modelProg = appendSource(program(isaModel, readDisk), 'main.fi', buildSource().render());
const modelBytes = runProgram(modelProg.world, modelProg.top, linkProgram(modelProg.world, modelProg.over));

const a = new TypedBlockAssembler();
a.block('entry').prolog().ldi('r0', 10n).ldi('r1', 0n);
a.block('loop').bz('r0', 'done').addImm('r1', 'r2', 3n).addImm('r0', 'r2', -1n).jr('loop');
a.block('done').mov('r0', 'r1').epilog();
const encBytes = a.assemble();

const pushId = [...isaEnc.BY_ID.keys()].find((id: string) => id.startsWith('push@'));
const why = isaEnc.why(pushId!, 0n, ['sp']) ?? '';

console.log(`api:${hex(apiBytes)}`);
console.log(`model:${hex(modelBytes)}`);
console.log(`encoder:${hex(encBytes)}`);
console.log(`why:${why}`);
