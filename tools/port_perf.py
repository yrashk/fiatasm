#!/usr/bin/env python3
"""Port speed guard (docs/PORTS.md): catch major slowdowns, e.g. during the idiomatic pass.

Times each port building src/fiat-{x64,a64,rv64}.fi, best of N, and divides by build/fiat0's
best time in the same run, so machine speed and steady load mostly cancel. Fails when a
ratio exceeds its baseline in tests/port_perf.json by more than --tolerance (default 1.3x)
and the time exceeds the baseline's by more than SLACK seconds.

  tools/port_perf.py [--runs N] [--tolerance X] [--record] PORT...
  tools/port_perf.py --against OLD [--runs N] [--tolerance X] PORT
--record rewrites the baseline for the ports given. Run on an otherwise idle machine.
--against times PORT and OLD (e.g. a saved pre-change binary) interleaved, best of N each,
and fails when PORT is slower than OLD by the tolerance; use it when the machine is busy.
"""
import argparse, json, os, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORES = ['x64', 'a64', 'rv64']
BASE = os.path.join(ROOT, 'tests', 'port_perf.json')
SLACK = 0.05


def best(cmd, runs):
    t = float('inf')
    for _ in range(runs):
        t0 = time.perf_counter()
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True)
        dt = time.perf_counter() - t0
        if r.returncode: sys.exit(f'perf: {" ".join(cmd)} failed: {r.stderr.decode()[:300]}')
        t = min(t, dt)
    return t


def against(a):
    bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'out')
        for p in (a.ports[0], a.against): best([p, 'src/fiat-a64.fi', out], 1)
        for c in CORES:
            tn = to = float('inf')
            for _ in range(max(a.runs, 5)):
                to = min(to, best([a.against, f'src/fiat-{c}.fi', out], 1))
                tn = min(tn, best([a.ports[0], f'src/fiat-{c}.fi', out], 1))
            ok = tn <= to * a.tolerance or tn <= to + SLACK
            bad += not ok
            print(f"{'ok    ' if ok else 'SLOWER'} {c}: {tn:.3f}s vs old {to:.3f}s = {tn / to:.2f}x")
    print(f'perf: {"ALL OK" if not bad else f"{bad} regression(s)"} against {a.against} (tolerance {a.tolerance}x)')
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--runs', type=int, default=3)
    ap.add_argument('--tolerance', type=float, default=1.3)
    ap.add_argument('--record', action='store_true')
    ap.add_argument('--against')
    ap.add_argument('ports', nargs='+')
    a = ap.parse_args()
    if a.against: return against(a)
    base = json.load(open(BASE)) if os.path.exists(BASE) else {}
    bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'out')
        # Warm each port once: wrappers build on demand and caches fill.
        for p in a.ports: best([p, 'src/fiat-a64.fi', out], 1)
        ref = {c: best(['build/fiat0', f'src/fiat-{c}.fi', out], a.runs) for c in CORES}
        for p in a.ports:
            name = os.path.basename(p)
            for c in CORES:
                t = best([p, f'src/fiat-{c}.fi', out], a.runs)
                ratio = t / ref[c]
                key = f'{name} {c}'
                if a.record:
                    base[key] = round(ratio, 3); print(f'record {key}: {t:.2f}s = {ratio:.2f}x fiat0'); continue
                if key not in base: print(f'new    {key}: {t:.2f}s = {ratio:.2f}x fiat0 (no baseline)'); continue
                # Sub-second builds are noisy: also allow SLACK seconds over the scaled baseline.
                ok = ratio <= base[key] * a.tolerance or t <= base[key] * ref[c] + SLACK
                bad += not ok
                print(f"{'ok    ' if ok else 'SLOWER'} {key}: {t:.2f}s = {ratio:.2f}x fiat0, baseline {base[key]:.2f}x")
    if a.record:
        with open(BASE, 'w') as f: json.dump(dict(sorted(base.items())), f, indent=1); f.write('\n')
        return 0
    print(f'perf: {"ALL OK" if not bad else f"{bad} regression(s)"} (tolerance {a.tolerance}x)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
