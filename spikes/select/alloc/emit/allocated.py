"""Separate LLVM quality experiment. All variants share introduced constants."""

import subprocess, sys, tempfile, shutil
from pathlib import Path
from apply import load
from render import render
from live import later_uses


def allocated(arch, root, db, seed, files):
    root = Path(root)

    def binder(a, form, values):
        jobs = sorted(values)
        data = "".join(f"0 {n}\n" for n in jobs)
        replies = subprocess.check_output(
            [root / "gen", "values"], input=data, text=True
        ).splitlines()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "materialized"
            path.write_text(
                "".join(
                    f"{a} {k} -1 {r.split()[1]} {form.format(k)}\n"
                    for k, r in zip(jobs, replies, strict=True)
                )
            )
            return list(load(a, path, True))

    for mode in ("neutral", "priced", "size", "hybrid"):
        table = root / (mode + ".db")
        with tempfile.TemporaryDirectory() as td:
            render(
                arch,
                db,
                seed,
                table,
                td,
                files,
                late=True,
                binder=binder,
                alternate=root / "live.db" if mode == "hybrid" else None,
                live_info=later_uses,
            )
            shutil.copytree(Path(td) / "priced", root / mode, dirs_exist_ok=True)


if __name__ == "__main__":
    allocated(*sys.argv[1:5], sys.argv[5:])
