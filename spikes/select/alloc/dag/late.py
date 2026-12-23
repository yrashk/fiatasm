"""Learn one open materializer, then validate selected instances after planning."""

from collections import Counter
from pathlib import Path
import re
import subprocess
import tempfile
from time import perf_counter
import means
from apply import load
from bind import meaning, equal


def infer(seed):
    forms = Counter()
    for row in Path(seed).read_text().splitlines():
        _, key, tie, _, stmt = row.split(maxsplit=4)
        if "," not in key and tie == "-1":
            for m in re.finditer(r"(?<![\w.])-?\d+\b", stmt):
                if m[0] == key:
                    forms[stmt[: m.start()] + "{}" + stmt[m.end() :]] += 1
    form, count = forms.most_common(1)[0]
    if count < 2:
        raise ValueError("no repeated parameter")
    return form


def validate(arch, form, literals):
    start = perf_counter()
    lib = means.Lib(f"lib/{arch}.fi")
    jobs = [(k, form.format(k)) for k in sorted(literals)]
    data = "".join(f"0 \t{s}\n" for _, s in jobs)
    replies = (
        subprocess.check_output(["build/fiat", "--probe", f"lib/{arch}.fi"], input=data, text=True)
        .split("READY\n")[1]
        .splitlines()
    )
    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "constants"
        with db.open("w") as f:
            for (k, s), reply in zip(jobs, replies, strict=True):
                if not reply.startswith("OK "):
                    raise ValueError(s)
                code = reply.split()[1]
                expr = meaning(lib, arch, s, -1, len(code) // 2, 0)
                if expr is None or not equal(expr, [str(k)]):
                    raise ValueError(s)
                print(arch, k, -1, code, s, file=f)
        rules = list(load(arch, db, True)) if jobs else []
    print(arch, form, len(jobs), "post-plan bindings seconds", round(perf_counter() - start, 3))
    return rules
