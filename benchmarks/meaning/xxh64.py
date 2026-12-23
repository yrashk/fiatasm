"""Native Linux x86-64. Fixed-key XXH64, independently checked with libxxhash."""

from pathlib import Path
from statistics import median
from subprocess import run, check_output
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import platform

if platform.machine() != "x86_64":
    raise SystemExit("requires native x86-64 Linux")
here = Path("benchmarks/meaning")


def source(n):
    args = "sabc"[: n + 1]
    body = [
        f"meaning hash{n}(" + ",".join(x + ":u64" for x in args) + ")->u64",
        f"h=s+{2870177450012600261+8*n}",
    ]
    for x in args[1:]:
        body.extend(
            [
                f"v={x}*14029467366897019727",
                "l=v<<31",
                "r=v>>33",
                "v=l|r",
                "v=v*11400714785074694791",
                "h=h^v",
                "l=h<<27",
                "r=h>>37",
                "h=l|r",
                "h=h*11400714785074694791",
                "h=h+9650029242287828579",
            ]
        )
    body.extend(
        [
            "r=h>>33",
            "h=h^r",
            "h=h*14029467366897019727",
            "r=h>>29",
            "h=h^r",
            "h=h*1609587929392839161",
            "r=h>>32",
            "return h^r",
            "end",
        ]
    )
    return "\n".join(body) + "\n"


def timed(cmd):
    start = perf_counter_ns()
    run(cmd, check=True)
    return (perf_counter_ns() - start) / 1e6


with TemporaryDirectory() as tmp:
    d = Path(tmp)
    timed(
        [
            "gcc",
            "-O2",
            "-std=c99",
            "-Itools/fm",
            here / "compile.c",
            "tools/fm/function.c",
            "-o",
            d / "emit",
        ]
    )
    inputs = [source(i) for i in range(1, 4)]
    for i, s in enumerate(inputs, 1):
        (d / f"{i}.meaning").write_text(s)
    data = "".join(s.strip().replace("\n", "@") + "\n" for s in inputs)
    rows = check_output([d / "emit", "0", "30000", d / "batch"], text=True, input=data).splitlines()
    print("words bytes emit_ns parse_emit_ns")
    for i, row in enumerate(rows, 1):
        print(i, row)
    asm = [".text"]
    for i in range(1, 4):
        asm.extend([".balign 32", f".globl gen{i}", f"gen{i}:", f'.incbin "{d}/{i}.bin"'])
    asm.append('.section .note.GNU-stack,"",@progbits')
    (d / "raw.s").write_text("\n".join(asm) + "\n")
    cli = []
    for _ in range(5):
        cli.append(
            sum(
                timed(
                    [
                        "build/fiatm",
                        "synth",
                        "--target",
                        "x64",
                        d / f"{i}.meaning",
                        "-o",
                        d / f"{i}.bin",
                    ]
                )
                for i in range(1, 4)
            )
        )
    assert (d / "batch").read_bytes() == b"".join(
        (d / f"{i}.bin").read_bytes() for i in range(1, 4)
    )
    clang = [
        timed(["clang", "-O2", "-DREFERENCE", "-c", here / "xxh64.c", "-o", d / "ref.o"])
        for _ in range(5)
    ]
    print("CLI ms (3 fiatm processes, 1 clang process)", median(cli), median(clang))
    print(check_output(["nm", "-S", "--radix=d", d / "ref.o"], text=True))
    timed(
        [
            "gcc",
            "-O2",
            here / "xxh64.c",
            d / "raw.s",
            d / "ref.o",
            "-l:libxxhash.so.0",
            "-o",
            d / "run",
        ]
    )
    samples = [
        list(map(float, line.split())) for line in check_output([d / "run"], text=True).splitlines()
    ]
    print("ns per 8+16+24 byte batch (generated, Clang)", *map(median, zip(*samples)))
