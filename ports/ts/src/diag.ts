// diag.ts – locations and the two ways a build fails.
//
// Layer: port L0, shared by every module. A fatal error (FiatDie) stops the build at once, as
// fiat0's die() does; diagnostics (FiatErrors) are collected over a round and reported together.
// Messages are latin-1 strings, one char per byte, formatted `path:line: message` as fiat0 prints.

/** A source location: file (null when none) and 1-based line. */
export type Where = readonly [file: string | null, line: number];

/** A fatal error: fiat0 prints `fiat: MESSAGE` and exits 1. */
export class FiatDie extends Error {}

/** The build finished with diagnostics, one `path:line: message` per line. */
export class FiatErrors extends Error {
  readonly lines: readonly string[];
  constructor(lines: readonly string[]) { super(lines.join('\n')); this.lines = lines; }
}

/** Stop the build: `path:line: message`, or the bare message without a file. */
export function die(at: Where | null, message: string): never {
  throw new FiatDie(at && at[0] !== null ? `${at[0]}:${at[1]}: ${message}` : message);
}

/** Exhaustiveness check for switches over discriminated unions. */
export function unreachable(x: never): never {
  throw new Error(`unreachable: ${String(x)}`);
}
