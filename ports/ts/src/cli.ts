// cli.ts – fiat0-compatible CLI over engine.ts: fiat-ts [--dump-model | --emit-code | --query Q] [--with RULES.fi]... IN.fi OUT [ARG...]
// --dump-model writes the canonical model (docs/MODEL.md) to OUT instead of assembling.
// --query Q writes the answer to L3 query Q (query.ts, docs/QUERY.md) to OUT.
// --emit-code writes TypeScript that builds the model directly (codegen.ts, docs/CODEGEN.md).
// Writes OUT and exits 0, or prints "fiat: " and the diagnostics on stderr and exits 1.
// The build runs on a worker thread with a 1 GiB stack: rules nest 256 deep. Only the worker
// loads the engine (dynamic imports), so the main thread starts fast.
import { readFileSync, writeFileSync, chmodSync } from 'node:fs';
import { Worker, isMainThread, workerData, parentPort } from 'node:worker_threads';

const read = (p: string): string | null => {
  try { return readFileSync(p).toString('latin1'); } catch { return null; }
};

async function run(argv: string[]): Promise<number> {
  const { FiatDie, FiatErrors } = await import('./diag.ts');
  let a = 0;
  const overs: string[] = [];
  let model = '', q: string | null = null;
  while (a + 1 < argv.length && (argv[a] === '--with' || argv[a] === '--query' || argv[a] === '--dump-model' || argv[a] === '--emit-code')) {
    if (argv[a] === '--with') { overs.push(argv[a + 1]); a += 2; }
    else if (argv[a] === '--query') { q = argv[a + 1]; a += 2; }
    else { model = argv[a]; a += 1; }
  }
  if (argv.length - a < 2) { process.stderr.write('usage: fiat-ts [--dump-model | --emit-code | --query Q] [--with RULES.fi]... IN.fi OUT [ARG...]\n'); return 2; }
  let image: Uint8Array;
  try {
    image = q !== null ? Buffer.from((await import('./query.ts')).query(argv[a], q, argv.slice(a + 2), overs, read), 'latin1')
      : model === '--dump-model' ? Buffer.from((await import('./model.ts')).dumpModel(argv[a], overs, read), 'latin1')
      : model ? Buffer.from((await import('./codegen.ts')).emit(argv[a], overs, read), 'ascii')
      : (await import('./engine.ts')).assemble(argv[a], argv.slice(a + 2), overs, read);
  } catch (e) {
    if (e instanceof FiatErrors) { process.stderr.write(Buffer.from('fiat: ' + e.lines.map((l) => l + '\n').join(''), 'latin1')); return 1; }
    if (e instanceof FiatDie) { process.stderr.write(Buffer.from(`fiat: ${e.message}\n`, 'latin1')); return 1; }
    throw e;
  }
  try {
    writeFileSync(argv[a + 1], image);
    chmodSync(argv[a + 1], 0o755);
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
  run(workerData as string[]).then((rc) => parentPort?.postMessage(rc));
}
