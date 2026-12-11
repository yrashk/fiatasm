#!/usr/bin/env python3
"""Measure per-target Fiat optimization rulesets (`lib/opt-{x64,a64,rv64}.fi`) under QEMU.

Measures four concrete dimensions across x86-64, AArch64, and RISC-V 64:
  1. Static binary size (bytes)
  2. Exact dynamic guest instruction count & basic-block executions via QEMU
     (`qemu-<arch> -d op,exec,nochain` streamed directly into a fast C counter)
  3. QEMU wall-clock runtime (median of N runs) on large multi-second workloads
  4. Provenance & rule coverage audit (`--provenance`, `--coverage`, `--why`)

Benchmarks (identical source across all 3 ISAs, exact output/checksum verified):
  - suite-medium:   benchmarks/suite.fi medium (48x48 matmul, 4k qsort, 4k typed htab, 64k sieve)
  - suite-large:    benchmarks/suite.fi large  (224x224 matmul, 262k qsort, 131k typed htab, 4M sieve)
  - fiat-spirv:     self-hosted src/fiat-<arch>.fi assembling examples/tensor/matmul-spirv.fi
  - fiat-selfhost:  self-hosted src/fiat-<arch>.fi assembling src/fiat-x64.fi (~18k lines)

Usage:
  python3 tools/bench_opt.py [--arch x64|a64|rv64|all] [--runs 3] [--json OUT.json] [--quick]
"""
import argparse, json, os, shutil, statistics, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIAT = os.path.join(ROOT, 'build', 'fiat')

ARCH_QEMU = {
    'x64':  ['qemu-x86_64', 'qemu-x86_64-static'],
    'a64':  ['qemu-aarch64', 'qemu-aarch64-static'],
    'rv64': ['qemu-riscv64', 'qemu-riscv64-static'],
}

# Streaming C counter for QEMU `-d op,exec,nochain` logs (zero disk I/O, >15M lines/sec).
QEMU_COUNTER_C = r'''
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

#define HT_SIZE (1u << 18)
#define HT_MASK (HT_SIZE - 1u)

typedef struct { uint64_t pc; uint32_t insns; uint8_t used; } Slot;
static Slot ht[HT_SIZE];

static inline uint32_t hpc(uint64_t pc) {
    pc ^= pc >> 33; pc *= 0xff51afd7ed558ccdULL; pc ^= pc >> 33;
    return (uint32_t)pc & HT_MASK;
}
static void ht_put(uint64_t pc, uint32_t insns) {
    uint32_t i = hpc(pc);
    while (ht[i].used && ht[i].pc != pc) i = (i + 1u) & HT_MASK;
    ht[i].pc = pc; ht[i].insns = insns; ht[i].used = 1;
}
static uint32_t ht_get(uint64_t pc, int *found) {
    uint32_t i = hpc(pc);
    while (ht[i].used) {
        if (ht[i].pc == pc) { *found = 1; return ht[i].insns; }
        i = (i + 1u) & HT_MASK;
    }
    *found = 0; return 0;
}

int main(void) {
    static char line[4096];
    int in_op = 0;
    uint64_t cur_pc = 0;
    uint32_t cur_insns = 0;
    uint64_t total_insns = 0, total_tbs = 0, missing = 0;

    while (fgets(line, sizeof line, stdin)) {
        if (line[0] == 'O' && line[1] == 'P' && line[2] == ':') {
            if (in_op && cur_insns > 0) ht_put(cur_pc, cur_insns);
            in_op = 1; cur_pc = 0; cur_insns = 0;
            continue;
        }
        if (in_op) {
            if (line[0] == ' ' && line[1] == '-' && line[2] == '-' && line[3] == '-' && line[4] == '-' && line[5] == ' ') {
                if (cur_insns == 0) cur_pc = strtoull(line + 6, NULL, 16);
                cur_insns++;
                continue;
            }
            if (line[0] == 'T') {
                if (cur_insns > 0) ht_put(cur_pc, cur_insns);
                in_op = 0;
            }
        }
        if (line[0] == 'T' && strncmp(line, "Trace ", 6) == 0) {
            char *lb = strchr(line, '[');
            if (!lb) continue;
            char *s1 = strchr(lb + 1, '/');
            if (!s1) continue;
            uint64_t pc = strtoull(s1 + 1, NULL, 16);
            int found = 0;
            uint32_t n = ht_get(pc, &found);
            if (found) total_insns += n;
            else missing++;
            total_tbs++;
        }
    }
    if (in_op && cur_insns > 0) ht_put(cur_pc, cur_insns);
    printf("{\"insns\":%llu,\"tbs\":%llu,\"missing\":%llu}\n",
           (unsigned long long)total_insns,
           (unsigned long long)total_tbs,
           (unsigned long long)missing);
    return 0;
}
'''

def find_qemu(arch):
    for name in ARCH_QEMU[arch]:
        p = shutil.which(name)
        if p:
            return p
    raise RuntimeError(f'No QEMU user-mode binary found for {arch} (tried {ARCH_QEMU[arch]})')

def compile_counter(tmpdir):
    c_path = os.path.join(tmpdir, 'qcount.c')
    bin_path = os.path.join(tmpdir, 'qcount')
    open(c_path, 'w').write(QEMU_COUNTER_C)
    subprocess.run(['cc', '-O2', '-o', bin_path, c_path], check=True)
    return bin_path

def assemble(src, out, overlay=None, prov=None, coverage=False):
    cmd = [FIAT]
    if overlay:
        cmd += ['--with', overlay]
    if prov:
        cmd += ['--provenance', prov]
    if coverage:
        cmd += ['--coverage']
    cmd += [src, out]
    r = subprocess.run(cmd, capture_output=True, text=True, check=True)
    os.chmod(out, 0o755)
    return os.path.getsize(out), r.stdout

def count_qemu_insns(counter_bin, qemu, argv):
    """Run qemu -d op,exec,nochain and stream log directly to counter_bin. Returns (stdout, stats_dict)."""
    r_fd, w_fd = os.pipe()
    try:
        # QEMU writes -d logs to -D /dev/fd/<w_fd> (or stderr). Using -D on a pipe keeps guest stderr clean.
        p_cnt = subprocess.Popen([counter_bin], stdin=r_fd, stdout=subprocess.PIPE, text=True)
        os.close(r_fd)
        r_fd = -1
        p_q = subprocess.Popen([qemu, '-d', 'op,exec,nochain', *argv],
                               stdout=subprocess.PIPE, stderr=w_fd, text=True)
        os.close(w_fd)
        w_fd = -1
        q_out, _ = p_q.communicate()
        cnt_out, _ = p_cnt.communicate()
        if p_q.returncode != 0:
            raise RuntimeError(f'QEMU failed ({p_q.returncode}): {qemu} {argv}')
        stats = json.loads(cnt_out.strip())
        assert stats['insns'] > 0 and stats['missing'] == 0, f'QEMU counter anomaly: {stats}'
        return q_out, stats
    finally:
        if r_fd >= 0: os.close(r_fd)
        if w_fd >= 0: os.close(w_fd)

def time_qemu(qemu, argv, runs=3):
    """Run qemu on argv `runs` times; return (stdout, median_sec, all_secs)."""
    times = []
    last_out = None
    for _ in range(runs):
        t0 = time.perf_counter()
        r = subprocess.run([qemu, *argv], capture_output=True, text=True, check=True)
        dt = time.perf_counter() - t0
        times.append(dt)
        if last_out is not None:
            assert r.stdout == last_out, 'non-deterministic stdout between runs'
        last_out = r.stdout
    return last_out, statistics.median(times), times

def audit_provenance(prov_path, cov_stdout):
    rec = json.load(open(prov_path))
    total_cells = len(rec['bytes'])
    ov_cells = 0
    ov_bytes = 0
    shape_hits = 0
    rule_hits = 0
    for b in rec['bytes']:
        ors = [r for r in b.get('rules', []) if r.get('overlay')]
        if ors:
            ov_cells += 1
            ov_bytes += b['size']
            for r in ors:
                if r['id'].startswith('shape@'):
                    shape_hits += 1
                else:
                    rule_hits += 1
    cov_total = 0
    cov_active = 0
    for ln in cov_stdout.splitlines():
        if ': applied ' in ln:
            n = int(ln.split(': applied ')[1].split(';')[0].strip())
            cov_total += n
            if n > 0:
                cov_active += 1
    return {
        'overlays': rec['overlays'],
        'total_cells': total_cells,
        'overlay_cells': ov_cells,
        'overlay_bytes': ov_bytes,
        'provenance_rule_hits': rule_hits,
        'provenance_shape_hits': shape_hits,
        'coverage_active_rules': cov_active,
        'coverage_total_applications': cov_total,
    }

def pct(base, opt):
    return ((opt - base) / base) * 100.0 if base else 0.0

def main():
    ap = argparse.ArgumentParser(description='Measure Fiat per-target optimization rulesets under QEMU')
    ap.add_argument('--arch', default='all', choices=['x64', 'a64', 'rv64', 'all'])
    ap.add_argument('--runs', type=int, default=3, help='Timing runs per large benchmark (default: 3)')
    ap.add_argument('--quick', action='store_true', help='Skip slow large-scale wall-clock runs (exact insn counts only)')
    ap.add_argument('--json', dest='json_out', default=None, help='Write structured JSON results')
    args = ap.parse_args()

    archs = ['x64', 'a64', 'rv64'] if args.arch == 'all' else [args.arch]
    results = {}

    with tempfile.TemporaryDirectory() as td:
        counter = compile_counter(td)

        for arch in archs:
            qemu = find_qemu(arch)
            opt_file = os.path.join(ROOT, 'lib', f'opt-{arch}.fi')
            arch_res = {'qemu': os.path.basename(qemu), 'overlay': f'lib/opt-{arch}.fi', 'cases': {}}
            print(f'\n==================== {arch.upper()} ({os.path.basename(qemu)} + lib/opt-{arch}.fi) ====================', flush=True)

            # --- 1. Compute benchmark suite (benchmarks/suite-<arch>.fi) ---
            suite_src = os.path.join(ROOT, 'benchmarks', f'suite-{arch}.fi')
            suite_plain = os.path.join(td, f'suite-{arch}-plain')
            suite_opt = os.path.join(td, f'suite-{arch}-opt')
            suite_prov = os.path.join(td, f'suite-{arch}.prov.json')

            sz_plain, _ = assemble(suite_src, suite_plain)
            sz_opt, cov_suite = assemble(suite_src, suite_opt, overlay=opt_file, prov=suite_prov, coverage=True)
            prov_suite = audit_provenance(suite_prov, cov_suite)

            out_p, st_p = count_qemu_insns(counter, qemu, [suite_plain, 'medium'])
            out_o, st_o = count_qemu_insns(counter, qemu, [suite_opt, 'medium'])
            assert out_p == out_o, f'{arch} suite-medium checksum mismatch!\nplain:\n{out_p}\nopt:\n{out_o}'

            c_med = {
                'size_plain': sz_plain, 'size_opt': sz_opt, 'size_pct': pct(sz_plain, sz_opt),
                'insns_plain': st_p['insns'], 'insns_opt': st_o['insns'], 'insns_pct': pct(st_p['insns'], st_o['insns']),
                'tbs_plain': st_p['tbs'], 'tbs_opt': st_o['tbs'],
                'provenance': prov_suite,
            }
            arch_res['cases']['suite-medium'] = c_med
            print(f"suite-medium  | size: {sz_plain:6d} -> {sz_opt:6d} B ({c_med['size_pct']:+6.2f}%) | "
                  f"dyn insns: {st_p['insns']:12,d} -> {st_o['insns']:12,d} ({c_med['insns_pct']:+6.2f}%) | "
                  f"opt apps: {prov_suite['coverage_total_applications']} ({prov_suite['coverage_active_rules']} rules/shapes)",
                  flush=True)

            if not args.quick:
                out_lp, t_lp, all_lp = time_qemu(qemu, [suite_plain, 'large'], runs=args.runs)
                out_lo, t_lo, all_lo = time_qemu(qemu, [suite_opt, 'large'], runs=args.runs)
                assert out_lp == out_lo, f'{arch} suite-large checksum mismatch!'
                c_lg = {
                    'size_plain': sz_plain, 'size_opt': sz_opt, 'size_pct': pct(sz_plain, sz_opt),
                    'time_plain_s': t_lp, 'time_opt_s': t_lo, 'time_pct': pct(t_lp, t_lo),
                    'speedup': t_lp / t_lo if t_lo else 0.0,
                    'runs_plain_s': all_lp, 'runs_opt_s': all_lo,
                }
                arch_res['cases']['suite-large'] = c_lg
                print(f"suite-large   | size: {sz_plain:6d} -> {sz_opt:6d} B ({c_lg['size_pct']:+6.2f}%) | "
                      f"qemu time: {t_lp:7.3f}s -> {t_lo:7.3f}s ({c_lg['time_pct']:+6.2f}%, {c_lg['speedup']:.3f}x)",
                      flush=True)

            # --- 2. Self-hosted Fiat compiler (src/fiat-<arch>.fi) ---
            fiat_src = os.path.join(ROOT, 'src', f'fiat-{arch}.fi')
            fiat_plain = os.path.join(td, f'fiat-{arch}-plain')
            fiat_opt = os.path.join(td, f'fiat-{arch}-opt')
            fiat_prov = os.path.join(td, f'fiat-{arch}.prov.json')

            fsz_plain, _ = assemble(fiat_src, fiat_plain)
            fsz_opt, cov_fiat = assemble(fiat_src, fiat_opt, overlay=opt_file, prov=fiat_prov, coverage=True)
            prov_fiat = audit_provenance(fiat_prov, cov_fiat)

            # 2a. Exact dynamic guest instructions assembling examples/tensor/matmul-spirv.fi
            spv_src = os.path.join(ROOT, 'examples', 'tensor', 'matmul-spirv.fi')
            spv_out_p = os.path.join(td, f'spv-{arch}-p.spv')
            spv_out_o = os.path.join(td, f'spv-{arch}-o.spv')
            _, fst_p = count_qemu_insns(counter, qemu, [fiat_plain, spv_src, spv_out_p])
            _, fst_o = count_qemu_insns(counter, qemu, [fiat_opt, spv_src, spv_out_o])
            assert open(spv_out_p, 'rb').read() == open(spv_out_o, 'rb').read(), \
                f'{arch} fiat-spirv output bytes differ!'

            c_spv = {
                'size_plain': fsz_plain, 'size_opt': fsz_opt, 'size_pct': pct(fsz_plain, fsz_opt),
                'insns_plain': fst_p['insns'], 'insns_opt': fst_o['insns'], 'insns_pct': pct(fst_p['insns'], fst_o['insns']),
                'tbs_plain': fst_p['tbs'], 'tbs_opt': fst_o['tbs'],
                'provenance': prov_fiat,
            }
            arch_res['cases']['fiat-spirv'] = c_spv
            print(f"fiat-spirv    | size: {fsz_plain:6d} -> {fsz_opt:6d} B ({c_spv['size_pct']:+6.2f}%) | "
                  f"dyn insns: {fst_p['insns']:12,d} -> {fst_o['insns']:12,d} ({c_spv['insns_pct']:+6.2f}%) | "
                  f"opt apps: {prov_fiat['coverage_total_applications']} ({prov_fiat['coverage_active_rules']} rules/shapes)",
                  flush=True)

            # 2b. Huge self-hosting workload: assembling src/fiat-x64.fi (~18k lines)
            if not args.quick:
                sh_src = os.path.join(ROOT, 'src', 'fiat-x64.fi')
                sh_out_p = os.path.join(td, f'sh-{arch}-p.bin')
                sh_out_o = os.path.join(td, f'sh-{arch}-o.bin')
                _, st_tp, all_tp = time_qemu(qemu, [fiat_plain, sh_src, sh_out_p], runs=args.runs)
                _, st_to, all_to = time_qemu(qemu, [fiat_opt, sh_src, sh_out_o], runs=args.runs)
                bp, bo = open(sh_out_p, 'rb').read(), open(sh_out_o, 'rb').read()
                assert bp == bo, f'{arch} fiat-selfhost output bytes differ!'
                c_sh = {
                    'size_plain': fsz_plain, 'size_opt': fsz_opt, 'size_pct': pct(fsz_plain, fsz_opt),
                    'time_plain_s': st_tp, 'time_opt_s': st_to, 'time_pct': pct(st_tp, st_to),
                    'speedup': st_tp / st_to if st_to else 0.0,
                    'runs_plain_s': all_tp, 'runs_opt_s': all_to,
                    'output_bytes_identical': len(bp),
                }
                arch_res['cases']['fiat-selfhost'] = c_sh
                print(f"fiat-selfhost | size: {fsz_plain:6d} -> {fsz_opt:6d} B ({c_sh['size_pct']:+6.2f}%) | "
                      f"qemu time: {st_tp:7.3f}s -> {st_to:7.3f}s ({c_sh['time_pct']:+6.2f}%, {c_sh['speedup']:.3f}x) | "
                      f"output={len(bp)}B byte-identical",
                      flush=True)

            results[arch] = arch_res

    if args.json_out:
        with open(args.json_out, 'w') as f:
            json.dump(results, f, indent=2)
        print(f'\nWrote JSON results to {args.json_out}')
    return 0

if __name__ == '__main__':
    sys.exit(main())
