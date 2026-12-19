import { Program, Meaning, Block, bin, type Atom } from '../../ports/ts/src/meaning.ts';
import { createRequire } from 'node:module';
function show(p: Program, ...args: Atom[]) {
  if (process.env.FP_COMPILE) {
    const emit = createRequire(import.meta.url)('../../build/meaning.node');
    for (const target of ['x64', 'a64', 'rv64im'] as const)
      console.log(Buffer.from(p.compile(target, emit)).toString('hex'));
  }
  console.log(p.source() + '=' + p.evaluate(...args));
}
const yes = new Block().assign('x', 6n);
const step = new Meaning(
  'step',
  ['x'],
  new Block().ifElse(bin('x', '==', 0n), yes, new Block().assign('x', bin('x', '+', 1n))).ret('x'),
);
const loop = new Block().call('x', step, 'x').assign('n', bin('n', '-', 1n));
const run = new Meaning('run', ['x', 'n'], new Block().whileDo('n', loop).ret('x'));
const program = new Program().add(step).add(run);
const branch = program.functions[0].body.statements[0];
if (branch.kind !== 'if') throw new Error('expected if');
const assignment = branch.body.statements[0];
if (assignment.kind !== 'assign' || assignment.value !== 6n) throw new Error('expected assignment');
assignment.value = 7n;
show(program, 2n ** 64n - 1n, 3n);
show(new Program().add(new Meaning('limit', [], new Block().ret(2n ** 64n - 1n))));
const body = new Block().load('v', 8, 'p', 0n).store(8, 'p', 0n, 'v').advance('p', 1n);
show(
  new Program().add(
    new Meaning('consume', [['p', 'bytes'], 'n'], new Block().whileDo(bin('n', '>=', 1n), body).ret('n')),
  ),
  '0x0102',
  2n,
);
show(
  new Program().add(
    new Meaning(
      'apply',
      [['d', 'bytes'], ['s', 'bytes'], 'n'],
      new Block().map('d', 's', '^', true),
      'bytes',
    ),
  ),
  '0xff0f',
  '0x0f01',
  2n,
);
for (const bad of [
  run,
  new Meaning('bad\nend', [], new Block().ret(0n)),
  new Meaning('bad', [], new Block().ret(2n ** 64n)),
]) {
  let failed = false;
  try {
    new Program().add(bad).source();
  } catch {
    failed = true;
  }
  if (!failed) throw new Error('invalid builder accepted');
}
