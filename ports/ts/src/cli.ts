// cli.ts – fiat0-compatible CLI over engine.ts: fiat-ts [--dump-model | --emit-code | --rule-db | --emit-encoder | --query Q] [--with RULES.fi]... IN.fi OUT [ARG...]
// --dump-model writes the canonical model (docs/MODEL.md) to OUT instead of assembling.
// --rule-db writes the rule database (ruledb.ts, docs/RULEDB.md) of the library IN.fi to OUT. Its probes are
// spread over FIAT_JOBS worker threads (default: the CPU count), each answering batches in probe order, so
// the database does not depend on the job count.
// --query Q writes the answer to L3 query Q (query.ts, docs/QUERY.md) to OUT.
// --emit-code writes TypeScript that builds the model directly (codegen.ts, docs/CODEGEN.md).
// --emit-encoder writes a TypeScript encoder module (encoder.ts, docs/ENCODERS.md) generated from the rule
// database IN.
// Writes OUT and exits 0, or prints "fiat: " and the diagnostics on stderr and exits 1.
// --meanings LIB[,LIB...] answers simulation and SMT requests (meanrun.ts, docs/SIMULATE.md) on the main thread.
// The build runs on a worker thread with a 1 GiB stack: rules nest 256 deep. Only the worker
// loads the engine (dynamic imports), so the main thread starts fast.
import { readFileSync, writeFileSync, chmodSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import { Worker, isMainThread, workerData, parentPort } from 'node:worker_threads';
import { basename } from 'node:path';
import type { Job, Probe, Runner, Wire } from './ruledb.ts';

const read = (p: string): string | null => {
  try { return readFileSync(p).toString('latin1'); } catch { return null; }
};

async function run(argv: string[]): Promise<number> {
  const { FiatDie, FiatErrors } = await import('./diag.ts');
  /** The rule database text at p, or a fatal error. */
  const readDb = (p: string): string => {
    const t = read(p);
    if (t === null) throw new FiatDie(`cannot open ${p}`);
    return t;
  };
  let a = 0;
  const overs: string[] = [];
  let model = '', q: string | null = null;
  while (a + 1 < argv.length && (argv[a] === '--with' || argv[a] === '--query' || argv[a] === '--dump-model' || argv[a] === '--emit-code' || argv[a] === '--rule-db' || argv[a] === '--emit-encoder')) {
    if (argv[a] === '--with') { overs.push(argv[a + 1]); a += 2; }
    else if (argv[a] === '--query') { q = argv[a + 1]; a += 2; }
    else { model = argv[a]; a += 1; }
  }
  if (argv.length - a < 2) { process.stderr.write('usage: fiat-ts [--dump-model | --emit-code | --rule-db | --emit-encoder | --query Q] [--with RULES.fi]... IN.fi OUT [ARG...]\n'); return 2; }
  let image: Uint8Array;
  try {
    image = q !== null ? Buffer.from((await import('./query.ts')).query(argv[a], q, argv.slice(a + 2), overs, read), 'latin1')
      : model === '--dump-model' ? Buffer.from((await import('./model.ts')).dumpModel(argv[a], overs, read), 'latin1')
      : model === '--rule-db' ? Buffer.from(await (await import('./ruledb.ts')).build(argv[a], read, pool), 'latin1')
      : model === '--emit-encoder' ? Buffer.from((await import('./encoder.ts')).emit(readDb(argv[a]), basename(argv[a])), 'latin1')
      : model ? Buffer.from((await import('./codegen.ts')).emit(argv[a], overs, read), 'ascii')
      : (await import('./engine.ts')).assemble(argv[a], argv.slice(a + 2), overs, read);
  } catch (e) {
    if (e instanceof FiatErrors) { process.stderr.write(Buffer.from('fiat: ' + e.lines.map((l) => l + '\n').join(''), 'latin1')); return 1; }
    if (e instanceof FiatDie) { process.stderr.write(Buffer.from(`fiat: ${e.message}\n`, 'latin1')); return 1; }
    throw e;
  } finally {
    await Promise.all(probers.map((w) => w.terminate()));
  }
  try {
    writeFileSync(argv[a + 1], image);
    chmodSync(argv[a + 1], 0o755);
  } catch {
    process.stderr.write('fiat: cannot write output\n'); return 1;
  }
  return 0;
}

const STACK_MB = 1024;

/** A batch runner over FIAT_JOBS probe workers (ruledb.ts Runner). Batches are cut into chunks that idle
 * workers take in turn; answers go back to their probe's index. */
const probers: Worker[] = [];
function pool(job: Job): Runner {
  const n = Number(process.env.FIAT_JOBS) || availableParallelism() || 1;
  const workers = probers;
  return async (probes: readonly Probe[]): Promise<(Wire | null)[]> => {
    if (n <= 1) return (await import('./ruledb.ts')).inline(job, read)(probes);
    while (workers.length < n) {
      const w = new Worker(new URL(import.meta.url), { workerData: { ruledb: job }, resourceLimits: { stackSizeMb: STACK_MB } });
      workers.push(w);
    }
    const out: (Wire | null)[] = new Array(probes.length).fill(null);
    const size = Math.max(1, Math.min(32, Math.ceil(probes.length / (n * 4))));
    let next = 0;
    const work = (w: Worker): Promise<void> => new Promise((resolve, reject) => {
      const take = () => {
        if (next >= probes.length) { w.off('message', got); w.off('error', reject); resolve(); return; }
        const lo = next;
        next = Math.min(probes.length, lo + size);
        w.postMessage({ lo, probes: probes.slice(lo, next) });
      };
      const got = (m: { lo: number; res: (Wire | null)[] }): void => { for (let i = 0; i < m.res.length; i++) out[m.lo + i] = m.res[i]; take(); };
      w.on('message', got);
      w.on('error', reject);
      take();
    });
    await Promise.all(workers.map(work));
    return out;
  };
}

/** A probe worker: answers batches of probes against one library. */
function prober(job: Job): void {
  const mod = import('./ruledb.ts');   // listen at once: a message must not arrive before the listener
  const known = new Set(job.known), files = new Map<string, string | null>();
  const cached = (p: string): string | null => { if (!files.has(p)) files.set(p, read(p)); return files.get(p) ?? null; };
  parentPort?.on('message', (m: { lo: number; probes: Probe[] }) => {
    mod.then(({ probe }) => parentPort?.postMessage({ lo: m.lo, res: m.probes.map((p) => probe(job, known, cached, p)) }));
  });
}

if (isMainThread && process.argv[2] === '--eval-meaning') {
  try {
    const { evaluate } = await import('./function.ts');
    const { readFileSync } = await import('node:fs');
    console.log(evaluate(readFileSync(process.argv[3]).toString('latin1'), process.argv.slice(4)).toString());
  } catch {
    console.error('invalid meaning program, arguments or execution limit');
    process.exitCode = 1;
  }
} else if (isMainThread && process.argv[2] === '--meanings') {
  import('./meanrun.ts').then((m) => m.main(process.argv.slice(3))).then((rc) => { process.exitCode = rc; });
} else if (isMainThread) {
  const w = new Worker(new URL(import.meta.url), { workerData: process.argv.slice(2), resourceLimits: { stackSizeMb: STACK_MB } });
  w.on('message', (rc: number) => { process.exitCode = rc; });
  w.on('error', (e) => { console.error(e); process.exitCode = 70; });
} else if (workerData.ruledb) {
  prober(workerData.ruledb);
} else {
  run(workerData as string[]).then((rc) => parentPort?.postMessage(rc));
}
