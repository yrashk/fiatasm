// encrun.ts – runner for encoders written by `fiat-ts --emit-encoder` (docs/ENCODERS.md, the check protocol),
// mirroring ports/python/fiat-py-encrun:
//   fiat-ts-encrun ENCODER < REQUESTS
// Each request line is `RULE-ID<TAB>@ADDR<TAB>ARG...`: the statement's address in decimal, then a register by
// name, a number in decimal. Each answer line is the bytes as lowercase hex, `-` TAB the reason for none
// (docs/ENCODERS.md, "Reasons"; `\` as `\\`, characters outside printable ASCII as `\xHH`), or `?` for a
// rule without a function.
// Node strips types only from files named .ts, and ENCODER may have any name: it is copied to a temporary
// directory as encoder.ts, imported (it imports nothing) and the copy removed. Nothing is compiled.
import { copyFileSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

type Arg = string | bigint;
interface Encoder {
  readonly BY_ID: ReadonlyMap<string, (at: bigint, args: readonly Arg[]) => Uint8Array | null>;
  readonly why: (id: string, at: bigint, args: readonly Arg[]) => string | null;
}

async function main(argv: string[]): Promise<number> {
  if (argv.length !== 1) { process.stderr.write('usage: fiat-ts-encrun ENCODER < REQUESTS\n'); return 2; }
  const dir = mkdtempSync(join(tmpdir(), 'fiat-ts-enc-'));
  let m: Encoder;
  try {
    const p = join(dir, 'encoder.ts');
    copyFileSync(argv[0], p);
    m = (await import(pathToFileURL(p).href)) as Encoder;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
  const out: string[] = [];
  const lines = readFileSync(0, 'latin1').split('\n');
  if (lines[lines.length - 1] === '') lines.pop();
  for (const line of lines) {
    const w = line.split('\t');
    const f = m.BY_ID.get(w[0]);
    if (f === undefined) { out.push('?'); continue; }
    const at = w.length > 1 && w[1].startsWith('@') ? BigInt(w[1].slice(1)) : 0n;
    const args = w.slice(2).map((a): Arg => (/^[0-9-]/.test(a) ? BigInt(a) : a));
    const b = f(at, args);
    if (b !== null) { out.push(Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('')); continue; }
    const r = m.why(w[0], at, args) ?? '';
    out.push('-\t' + r.replace(/[^ -~]|\\/g, (c) => (c === '\\' ? '\\\\' : '\\x' + c.charCodeAt(0).toString(16).padStart(2, '0'))));
  }
  process.stdout.write(out.map((l) => l + '\n').join(''));
  return 0;
}

main(process.argv.slice(2)).then((rc) => { process.exitCode = rc; });
