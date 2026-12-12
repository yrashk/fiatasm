// genrun.ts – runner for modules written by `fiat-ts --emit-code` (docs/CODEGEN.md), mirroring
// ports/python/fiat/genrun.py:
//   fiat-ts-gen --ext                      print the generated file's extension
//   fiat-ts-gen GEN.ts --dump-model OUT    write the model GEN builds, as --dump-model would
//   fiat-ts-gen GEN.ts OUT [ARG...]        assemble GEN with ARGs, as fiat0 IN OUT ARG... would
// GEN imports nothing, so it loads from any directory; built.ts supplies the engine. Runs on a
// worker thread with a 1 GiB stack, as cli.ts does.
import { readFileSync, writeFileSync, chmodSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { Worker, isMainThread, workerData, parentPort } from 'node:worker_threads';
import { FiatDie, FiatErrors } from './engine.ts';
import { program, run } from './built.ts';
import type { Generated } from './built.ts';
import { render } from './model.ts';

const USAGE = 'usage: fiat-ts-gen --ext | GEN.ts --dump-model OUT | GEN.ts OUT [ARG...]\n';

const read = (p: string): string | null => {
  try { return readFileSync(p).toString('latin1'); } catch { return null; }
};

async function main(argv: string[]): Promise<number> {
  if (argv.length === 1 && argv[0] === '--ext') { process.stdout.write('.ts\n'); return 0; }
  if (argv.length < 2 || (argv[1] === '--dump-model' && argv.length !== 3)) { process.stderr.write(USAGE); return 2; }
  const gen = (await import(pathToFileURL(resolve(argv[0])).href)) as Generated;
  let out: string, data: Uint8Array;
  try {
    if (argv[1] === '--dump-model') { out = argv[2]; data = Buffer.from(render(...program(gen, read)), 'latin1'); }
    else { out = argv[1]; data = run(gen, argv.slice(2), read); }
  } catch (e) {
    if (e instanceof FiatErrors) { process.stderr.write(Buffer.from('fiat: ' + e.lines.map((l) => l + '\n').join(''), 'latin1')); return 1; }
    if (e instanceof FiatDie) { process.stderr.write(Buffer.from(`fiat: ${e.message}\n`, 'latin1')); return 1; }
    throw e;
  }
  try {
    writeFileSync(out, data);
    if (argv[1] !== '--dump-model') chmodSync(out, 0o755);
  } catch {
    process.stderr.write('fiat: cannot write output\n'); return 1;
  }
  return 0;
}

if (isMainThread) {
  const w = new Worker(new URL(import.meta.url), { workerData: process.argv.slice(2), resourceLimits: { stackSizeMb: 1024 } });
  w.on('message', (rc: number) => { process.exitCode = rc; });
  w.on('error', (e) => { console.error(e); process.exitCode = 70; });
} else {
  main(workerData as string[]).then((rc) => parentPort!.postMessage(rc));
}
