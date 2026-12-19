"""Repeat fresh-process passes on the frozen workloads written by slices.py."""

import csv, hashlib, statistics, subprocess, sys
from pathlib import Path


def measure(root):
    with (root / "latency.csv").open("w") as out:
        writer = csv.writer(out)
        writer.writerow(
            ["arch", "mode", "run", "ops", "blocks", "bytes", "first_ns", "repeat_ns", "sha256"]
        )
        for arch in ("rv64", "a64", "x64"):
            d = root / arch
            for mode in ("neutral", "size", "priced", "hybrid"):
                rows = []
                data = (d / (mode + ".input")).read_bytes()
                for trial in range(7):
                    p = subprocess.run([d / "gen"], input=data, capture_output=True, check=True)
                    first, repeat = [s.split() for s in p.stderr.decode().splitlines()]
                    digest = hashlib.sha256(p.stdout).hexdigest()
                    if rows and rows[0][-1] != digest:
                        raise RuntimeError("nondeterministic output")
                    rows.append(
                        [
                            arch,
                            mode,
                            trial,
                            first[2],
                            first[4],
                            first[6],
                            float(first[-2]),
                            float(repeat[-2]),
                            digest,
                        ]
                    )
                writer.writerows(rows)
                print(arch, mode, *(statistics.median(r[j] for r in rows) for j in (6, 7)))


if __name__ == "__main__":
    measure(Path(sys.argv[1]))
