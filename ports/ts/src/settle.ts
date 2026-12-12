// settle.ts – rounds until nothing changes (SPEC 4, 5); fiat0's settle().
//
// Layer: port L2. Each round runs the top level from scratch: rules and shapes take effect from
// where they stand (newest first), labels and lets decree, output is rebuilt. A round changes
// something if a decree, ghost or ratchet floor differs from the last round; the build settles on
// the first round that changes nothing. 64 rounds in a row with no ratchet move are counterfeit.
// The order of the symbol and ghost maps only feeds `changed`, an OR, so it never leaks.
import { die } from './diag.ts';
import type { Node, Shape } from './nodes.ts';
import { applyShape, exec } from './exec.ts';
import { item, window } from './shapes.ts';
import { UNKNOWN, sameVal } from './world.ts';
import type { World } from './world.ts';

/** Settle the top-level nodes. lastover: the oldest overlay shape, linked above the program's. */
export function settle(w: World, top: readonly Node[], lastover: Shape | null): void {
  const items = top.map((n) => item(n, null, null, ''));
  let quiet = 0;
  for (;;) {
    w.round++; w.changed = w.round === 1; w.moved = false; w.ndecreed = 0; w.flow++;
    w.pos = 0n; w.out = []; w.errs = []; w.scope = w.intern(''); w.shapes = null;
    if (lastover) lastover.older = null;
    for (let i = 0; i < top.length;) {
      const n = top[i];
      if (n.kind === 'rule') {
        const h = n.head;
        n.older = h.rround === w.round ? h.rules : null;
        h.rules = n; h.rround = w.round;
        i++;
        continue;
      }
      if (n.kind === 'shape') {
        n.older = w.shapes; w.shapes = n;
        if (lastover) lastover.older = w.shapes;
        i++;
        continue;
      }
      w.cell = i; w.count = 0; w.dyn = ''; w.under = null; w.hasOrg = false; w.at = n.at;
      const win = window(w, items, i);
      if (win) { applyShape(w, win, win.end - i, 0); i = win.end; }
      else { exec(w, n, null, w.pos, '', 0); i++; }
      if (w.hasOrg) w.pos = w.org;
    }
    if (w.ndecreed !== w.lastNdecreed) w.changed = true;
    w.lastNdecreed = w.ndecreed;
    for (const m of w.cells.values())
      for (const g of m.values()) {
        const v = g.round === w.round ? g.v : UNKNOWN;
        if (!sameVal(v, g.last)) w.changed = true;
        g.last = v;
      }
    for (const s of w.syms.values()) {
      if (s.round === w.round && !sameVal(s.val, s.old)) w.changed = true;
      else if (s.ghost) {
        const v = w.ghostReg(s);
        if (!sameVal(v, s.glast)) w.changed = true;
        s.glast = v;
      }
    }
    if (!w.changed) break;
    quiet = w.moved ? 0 : quiet + 1;
    if (quiet > 64) die(null, 'counterfeit: these decrees never settle');
  }
}
