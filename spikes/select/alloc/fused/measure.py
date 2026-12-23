"""Repeated direct compilation in fresh processes, and matched execution ratios."""

from pathlib import Path
import csv, hashlib, statistics, subprocess, sys


def timing(root):
    with (root / "compile.csv").open("w") as f:
        log = csv.writer(f)
        log.writerow(
            ["arch", "mode", "trial", "ops", "blocks", "bytes", "first_ns", "repeat_ns", "sha256"]
        )
        for arch in ["rv64", "a64", "x64"]:
            d = root / arch
            data = (d / "input").read_bytes()
            for mode in ["fixed", "cached", "joint"]:
                expected = (d / mode).read_bytes()
                rows = []
                for i in range(7):
                    cmd = [d / "gen"] + ([] if mode == "joint" else [mode])
                    p = subprocess.run(cmd, input=data, capture_output=True, check=True)
                    if p.stdout != expected:
                        raise ValueError("changed bytes")
                    x, y = [line.split() for line in p.stderr.decode().splitlines()]
                    rows.append([float(x[-2]), float(y[-2])])
                    log.writerow(
                        [
                            arch,
                            mode,
                            i,
                            x[2],
                            x[4],
                            x[6],
                            *rows[-1],
                            hashlib.sha256(expected).hexdigest(),
                        ]
                    )
                print(
                    arch,
                    mode,
                    "first and repeat ns",
                    *[round(statistics.mean(s), 2) for s in zip(*rows)]
                )
            with (d / "size.csv").open() as sizes:
                counts = list(csv.DictReader(sizes))
            times = {}
            for file in sorted(d.glob("runtime*.csv")):
                with file.open() as runs:
                    for row in csv.DictReader(runs):
                        times.setdefault(row["variant"], {})[file.name, row["pair"]] = int(
                            row["ns"]
                        ) / int(row["loops"])
            for mode in counts[0]:
                ratios = [times[mode][i] / v - 1 for i, v in times["llvm"].items()]
                print(
                    arch,
                    mode,
                    "bytes",
                    sum(int(row[mode]) for row in counts),
                    "ns/sweep",
                    round(statistics.median(times[mode].values())),
                    "paired %",
                    round(100 * statistics.median(ratios), 2),
                    "faster",
                    sum(r < 0 for r in ratios),
                    "of",
                    len(ratios),
                )


if __name__ == "__main__":
    timing(Path(sys.argv[1]))
