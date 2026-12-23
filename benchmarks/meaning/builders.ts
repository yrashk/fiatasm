import { createRequire } from 'node:module';
import { Program, Meaning, Block, bin } from '../../ports/ts/src/meaning.ts';
const emit = createRequire(import.meta.url)('../../build/meaning.node');
function build(n: bigint) {
  return new Program().add(
    new Meaning('mix', ['x'], new Block().assign('x', bin('x', '*', 9n)).ret(bin('x', '+', n))),
  );
}
const p = build(11n);
const targets = ['x64', 'a64', 'rv64im'] as const;
for (let r = 0; r < 10; r++)
  for (let a = 0; a < 3; a++)
    for (const k of [1, 2]) {
      let sum = 0;
      const start = process.hrtime.bigint();
      for (let i = 0; i < 10000; i++)
        sum += (k === 1 ? p : build(BigInt(i & 127))).compile(targets[a], emit).length;
      const ns = Number(process.hrtime.bigint() - start) / 10000;
      if (r) console.log([r, a, k, ns, sum].join(','));
    }
