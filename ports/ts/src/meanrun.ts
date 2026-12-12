// meanrun.ts – the `--meanings` command line (docs/SIMULATE.md 2): fiat-ts --meanings LIB[,LIB...]
// [--smt STATEMENT [PC [SIZE]] [--portable]]. Mirrors main() in ports/python/fiat/simulate.py.
//
// Layer: port L5 entry, run by cli.ts on the main thread (requests are answered one line at a time, as they
// arrive, so a checker can drive the loop interactively). Answers are written synchronously to stdout.
import { readFileSync, writeSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { Lib, MeansError } from './meanings.ts';
import { USAGE, request } from './simulate.ts';

const out = (s: string, fd = 1): void => { writeSync(fd, s); };

/** argv: the arguments after --meanings. */
export async function main(argv: string[]): Promise<number> {
  if (!argv.length) { out(USAGE, 2); return 2; }
  let lib: Lib;
  try {
    lib = new Lib(argv[0].split(','), (p) => readFileSync(p).toString('latin1'));
  } catch (e) {
    if (e instanceof MeansError) { out(`ERR\t${e.message}\n`); return 1; }
    throw e;
  }
  const rest = argv.slice(1);
  if (!rest.length) {
    out('READY\n');
    const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
    for await (const line of rl) if (line) out(request(lib, line).join('\n') + '\n');
    return 0;
  }
  if (rest[0] === '--smt' && rest.length >= 2) {
    const kind = rest.includes('--portable') ? 'p' : 'n';
    const pos = rest.slice(2).filter((a) => a !== '--portable');
    const ans = request(lib, ['SMT', kind, pos[0] ?? '0', pos[1] ?? '4', rest[1]].join('\t'));
    if (ans[0].startsWith('OK')) { out(ans.slice(1).join('\n') + '\n'); return 0; }
    out(`fiat: ${ans[0]}\n`, 2);
    return 1;
  }
  out(USAGE, 2);
  return 2;
}
