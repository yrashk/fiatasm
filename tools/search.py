#!/usr/bin/env python3
"""Offline, opt-in overlay rule search (PLAN M6a, SPEC §12).

Tries candidate rules from --candidates one by one (greedy coordinate descent),
verifies semantics with --bench (if given) and coverage with --coverage, keeps
only verified improvements, and emits an overlay .fi file annotated with @for
and @tested.

Usage:
  python3 tools/search.py SOURCE.fi --candidates CANDS.fi --out OVERLAY.fi \
      [--bench "CMD {bin}"] [--fiat build/fiat0]
"""
import argparse, json, os, re, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_FIAT = os.path.join(ROOT, 'build', 'fiat')

def split_candidates(text):
    """Split a candidate .fi file into individual (head, block_text) rules."""
    lines = text.splitlines()
    cands = []
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if not ln or ln.startswith(';'):
            i += 1
            continue
        start = i
        while i < len(lines) and lines[i].strip().startswith('@'):
            i += 1
        if i >= len(lines):
            break
        hdr = lines[i].strip()
        if not hdr.startswith('rule '):
            i += 1
            continue
        head = hdr.split()[1]
        if '=>' in hdr:
            block = '\n'.join(lines[start:i + 1])
            cands.append((head, block))
            i += 1
        else:
            depth = 1
            i += 1
            while i < len(lines) and depth > 0:
                s = lines[i].strip()
                if s.startswith(('if ', 'rule ')):
                    if '=>' not in s:
                        depth += 1
                elif s == 'end' or s.startswith('end ') or s.startswith('end;'):
                    depth -= 1
                i += 1
            block = '\n'.join(lines[start:i])
            cands.append((head, block))
    return cands

def run_assemble(fiat, src, out_bin, overlay=None, trace=None, coverage=False):
    cmd = [fiat]
    if overlay:
        cmd += ['--with', overlay]
    if trace:
        cmd += ['--trace', trace]
    if coverage:
        cmd += ['--coverage']
    cmd += [src, out_bin]
    return subprocess.run(cmd, capture_output=True, text=True)

def collect_rule_ids(trace_path):
    """Map rule head -> most-used rule_id from a JSONL trace."""
    counts = {}
    with open(trace_path) as f:
        for ln in f:
            ev = json.loads(ln)
            rid = ev.get('rule')
            if not rid or '@' not in rid:
                continue
            head = rid.split('@', 1)[0]
            counts.setdefault(head, {})
            counts[head][rid] = counts[head].get(rid, 0) + 1
    out = {}
    for head, m in counts.items():
        out[head] = max(m.items(), key=lambda kv: kv[1])[0]
    return out

def measure(bin_path, bench_cmd):
    """Return (ok, score). Lower score is better. Default metric is binary size."""
    sz = os.path.getsize(bin_path)
    if not bench_cmd:
        return True, float(sz)
    cmd = bench_cmd.replace('{bin}', bin_path)
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if p.returncode != 0:
        return False, float('inf')
    out = p.stdout.strip()
    try:
        return True, float(out.splitlines()[-1]) if out else float(sz)
    except ValueError:
        return True, float(sz)

def main():
    ap = argparse.ArgumentParser(description='Fiat offline overlay rule search (M6a / Wave 7)')
    ap.add_argument('source', help='Input .fi program')
    ap.add_argument('--candidates', required=True, help='Candidate rules .fi file')
    ap.add_argument('--out', required=True, help='Output overlay .fi file (written only on improvement)')
    ap.add_argument('--bench', default=None, help='Verification/benchmark command (use {bin} placeholder)')
    ap.add_argument('--prove', action='store_true', help='Gate every candidate on Z3 equivalence checks for its operand cases')
    ap.add_argument('--arch', default='x64', choices=['x64', 'a64', 'rv64'], help='Target architecture for --prove')
    ap.add_argument('--fiat', default=DEFAULT_FIAT, help='Path to fiat0 binary')
    args = ap.parse_args()

    prove_mod = None
    if args.prove:
        import importlib.util
        spec = importlib.util.spec_from_file_location('fiat_prove', os.path.join(ROOT, 'tools', 'prove.py'))
        prove_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(prove_mod)

    cands = split_candidates(open(args.candidates).read())
    with tempfile.TemporaryDirectory() as tmp:
        base_bin = os.path.join(tmp, 'base.bin')
        base_tr = os.path.join(tmp, 'base.trace')
        p = run_assemble(args.fiat, args.source, base_bin, trace=base_tr)
        if p.returncode != 0:
            sys.stderr.write(f'search: baseline failed:\n{p.stderr}')
            return 1
        ok, base_score = measure(base_bin, args.bench)
        if not ok:
            sys.stderr.write('search: baseline benchmark failed\n')
            return 1
        rule_ids = collect_rule_ids(base_tr)

        best_score = base_score
        accepted = []  # list of (head, block, delta_str, proved)

        for idx, (head, block) in enumerate(cands):
            trial_ov = os.path.join(tmp, f'trial_{idx}.fi')
            trial_bin = os.path.join(tmp, f'trial_{idx}.bin')
            with open(trial_ov, 'w') as f:
                for _, b, _, _ in accepted:
                    f.write(b + '\n\n')
                f.write(block + '\n')
            p = run_assemble(args.fiat, args.source, trial_bin, overlay=trial_ov, coverage=True)
            if p.returncode != 0:
                continue
            # Ensure the newly added candidate was actually applied
            applied = re.findall(r'applied (\d+)', p.stdout)
            if not applied or int(applied[-1]) == 0:
                continue
            if prove_mod is not None:
                try:
                    proved = prove_mod.prove_all([args.arch], overlay=trial_ov, rule_filter=head, fiat=args.fiat)
                except (OSError, ValueError, subprocess.SubprocessError) as err:
                    print(f'search: proof failed for {head}: {err}', file=sys.stderr)
                    proved = False
                if not proved:
                    continue
            ok, sc = measure(trial_bin, args.bench)
            if not ok:
                continue
            if sc < best_score:
                accepted.append((head, block, f'{best_score:g} -> {sc:g}', prove_mod is not None))
                best_score = sc

        if not accepted:
            print(f'search: no improvement over baseline ({base_score:g})')
            return 0

        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, 'w') as f:
            f.write(f'; Auto-generated overlay by tools/search.py for {args.source}\n')
            f.write(f'; Baseline: {base_score:g} -> Best: {best_score:g}\n\n')
            for head, block, delta, proved in accepted:
                if '@for ' not in block and head in rule_ids:
                    f.write(f'@for "{rule_ids[head]}"\n')
                if proved:
                    f.write(f'@proven "z3 QF_ABV: {args.arch} {head} operand cases (unsat)"\n')
                f.write(f'@tested "search: {delta}"\n')
                f.write(block + '\n\n')
        print(f'search: found {len(accepted)} improvement(s): {base_score:g} -> {best_score:g} ({args.out})')
        return 0

if __name__ == '__main__':
    sys.exit(main())
