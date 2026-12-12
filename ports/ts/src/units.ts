// units.ts – `use "path" as NAME` (SPEC 10.2); fiat0's load_unit().
//
// Layer: port L2, called while loading. A unit is built in a World of its own, sharing only the
// session, and must build cleanly. The user sees its image as bytes(NAME) and its settled
// top-level integer names as `let NAME.X = V` lines, appended in bytewise name order (docs/MODEL.md),
// never symbol order (AGENTS rule 5). Names holding `.` or `~` (locals) are not exported.
import type { Where } from './diag.ts';
import { FiatErrors } from './diag.ts';
import { linkProgram } from './engine.ts';
import { load } from './loader.ts';
import { parse } from './parser.ts';
import { settle } from './settle.ts';
import { num, op, word } from './tokens.ts';
import type { Tok } from './tokens.ts';
import type { Node } from './nodes.ts';
import { World } from './world.ts';
import type { Sym } from './world.ts';

export function loadUnit(w: World, path: string, prefix: Sym, depth: number, at: Where): void {
  const u = new World(w.session);
  const session = w.session, first = session.srcOvers.length, outer = session.loadingOverlay;
  session.loadingOverlay = false;   // a unit is a world of its own, wherever its `use` stands
  load(u, path, depth);
  const top: Node[] = [];
  parse(u, top, 0, false);
  // the unit's own `with` overlays apply inside it only (SPEC 10.2)
  const mine = session.srcOvers.splice(first);
  session.loadingOverlay = true;
  const over: Node[] = [];
  for (const p of mine) {
    u.lines = [];
    load(u, p, 0);
    parse(u, over, 0, false);
  }
  session.loadingOverlay = outer;
  settle(u, top, linkProgram(u, over));
  if (u.errs.length) throw new FiatErrors(u.errs);
  let image = '';
  for (const c of u.out) image += String.fromCharCode(c);
  prefix.ubytes = image;
  const exports = [...u.syms.values()].filter((s) => s.round === u.round && s.val.kind === 'int' && !s.name.includes('.') && !s.name.includes('~'));
  exports.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));   // names hold one byte per char
  for (const s of exports) {
    const ts: Tok[] = [word(w.intern('let')), word(w.intern(`${prefix.name}.${s.name}`))];
    if (s.val.cls) ts.push(op(':'), word(w.intern(s.val.cls.name)));
    ts.push(op('='), num(s.val.v));
    w.lines.push({ toks: ts, at });
  }
}
