"""Verify host-language API, --emit-code + append_source, and --emit-encoder examples across ports."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HOST_API = ROOT / "tests" / "host_api"
ISA = HOST_API / "isa.fi"
REF = HOST_API / "ref.fi"


def parse_kv(output: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in output.strip().splitlines():
        k, _, v = line.partition(":")
        out[k] = v
    return out


def build_c_lib(tmp: Path) -> Path:
    cc = shlex.split(os.environ.get("CC", "cc"))
    objs = []
    for src in sorted((ROOT / "ports" / "c" / "src").glob("*.c")):
        if src.name in ("main.c", "genrun.c"):
            continue
        obj = tmp / f"c_{src.stem}.o"
        sp.check_call(
            [*cc, "-std=c99", "-O2", "-Wall", "-Wextra", f"-I{ROOT / 'ports/c/include'}", "-c", str(src), "-o", str(obj)]
        )
        objs.append(obj)
    lib = tmp / "libfiat-c.a"
    sp.check_call(["ar", "rc", str(lib), *[str(o) for o in objs]])
    return lib


def run_port(port: Path, db: Path, tmp: Path) -> str:
    lang = port.parent.name
    work = tmp / lang
    work.mkdir()
    ext = {"python": ".py", "ts": ".ts", "rust": ".rs", "cpp": ".cpp", "c": ".c", "lean": ".lean"}[lang]
    enc_ext = ".hpp" if lang == "cpp" else ext
    model = work / f"isa_model{ext}"
    enc = work / f"isa_enc{enc_ext}"

    sp.check_call([str(port), "--emit-code", str(ISA), str(model)])
    sp.check_call([str(port), "--emit-encoder", str(db), str(enc)])

    if lang == "python":
        env = {**os.environ, "PYTHONPATH": f"{ROOT / 'ports/python'}:{work}"}
        return sp.check_output([sys.executable, str(HOST_API / "example.py")], env=env, text=True)

    if lang == "ts":
        return sp.check_output(
            ["node", "--experimental-strip-types", str(HOST_API / "example.ts"), str(work)],
            text=True,
        )

    if lang == "rust":
        shutil.copyfile(HOST_API / "example.rs", work / "example.rs")
        lib = ROOT / "ports" / "rust" / "target" / "release" / "libfiat.rlib"
        if not lib.exists():
            sp.check_call(
                ["cargo", "build", "-q", "--release", "--offline", "--manifest-path", str(ROOT / "ports/rust/Cargo.toml")]
            )
        exe = work / "example"
        sp.check_call([
            "rustc", "--edition=2021", "-O",
            "--extern", f"fiat={lib}",
            "-L", f"dependency={ROOT / 'ports/rust/target/release/deps'}",
            str(work / "example.rs"), "-o", str(exe),
        ])
        return sp.check_output([str(exe), str(ISA)], text=True)

    if lang == "cpp":
        cxx = shlex.split(os.environ.get("CXX", "c++"))
        exe = work / "example"
        sp.check_call([
            *cxx, "-std=c++20", "-O2", "-Wall", "-Wextra",
            f"-I{ROOT / 'ports/cpp/include'}", f"-I{work}",
            str(HOST_API / "example.cpp"), str(model), "-o", str(exe), "-lpthread",
        ])
        return sp.check_output([str(exe), str(ISA)], text=True)

    if lang == "c":
        cc = shlex.split(os.environ.get("CC", "cc"))
        lib = build_c_lib(work)
        exe = work / "example"
        sp.check_call([
            *cc, "-std=c99", "-O2", "-Wall", "-Wextra",
            f"-I{ROOT / 'ports/c/include'}", f"-I{work}",
            str(HOST_API / "example.c"), str(model), str(lib), "-o", str(exe), "-lpthread",
        ])
        return sp.check_output([str(exe), str(ISA)], text=True)

    if lang == "lean":
        elan_bin = str(Path.home() / ".elan" / "bin")
        env = {**os.environ, "PATH": f"{elan_bin}:{os.environ.get('PATH', '')}"}
        lean_dir = ROOT / "ports" / "lean"
        lib = lean_dir / ".lake" / "build" / "lib" / "libfiat_Fiat.a"
        shim = lean_dir / ".lake" / "build" / "lib" / "libcompile_shim.a"
        olean_dir = lean_dir / ".lake" / "build" / "lib" / "lean"
        sp.check_call(["lake", "build", "Fiat", "Fiat:static", "libcompile_shim"], cwd=lean_dir, env=env)
        shutil.copyfile(HOST_API / "example.lean", work / "example.lean")
        env_lean = {**env, "LEAN_PATH": f"{olean_dir}:{work}"}
        for mod in ("isa_model", "isa_enc", "example"):
            sp.check_call(
                ["lean", "-R", str(work), "-o", str(work / f"{mod}.olean"),
                 "-c", str(work / f"{mod}.c"), str(work / f"{mod}.lean")],
                env=env_lean,
            )
        exe = work / "example"
        sp.check_call(
            ["leanc", "-O1", "-o", str(exe),
             str(work / "example.c"), str(work / "isa_model.c"), str(work / "isa_enc.c"),
             str(lib), str(shim)],
            env=env,
        )
        return sp.check_output([str(exe), str(ISA)], text=True)

    raise SystemExit(f"unknown port language: {lang}")


def main() -> None:
    elan_bin = str(Path.home() / ".elan" / "bin")
    has_lean = shutil.which("lake", path=f"{elan_bin}:{os.environ.get('PATH', '')}") is not None
    default_ports = [
        ROOT / "ports/python/fiat-py",
        ROOT / "ports/c/fiat-c",
        ROOT / "ports/cpp/fiat-cpp",
        ROOT / "ports/rust/fiat-rust",
        ROOT / "ports/ts/fiat-ts",
    ]
    if has_lean:
        default_ports.append(ROOT / "ports/lean/fiat-lean")
    ports = [Path(p) for p in sys.argv[1:]] or default_ports
    with tempfile.TemporaryDirectory(prefix="fiat-host-api-") as d:
        tmp = Path(d)
        ref_out = tmp / "ref.bin"
        sp.check_call([str(ROOT / "build/fiat0"), str(REF), str(ref_out)])
        want = ref_out.read_bytes().hex()
        assert want, "empty reference image"

        db = tmp / "isa.db"
        sp.check_call([str(ROOT / "ports/c/fiat-c"), "--rule-db", str(ISA), str(db)])

        for port in ports:
            lang = port.parent.name
            got = parse_kv(run_port(port, db, tmp))
            for mode in ("api", "model", "encoder"):
                if got.get(mode) != want:
                    raise AssertionError(f"{lang} ({mode}): got {got.get(mode)!r}, want {want!r}")
            if got.get("why") != "no form takes the operands":
                raise AssertionError(f"{lang} (why): got {got.get('why')!r}")
            print(f"host-api: {lang} ok (api = model = encoder = fiat0, {len(want) // 2} bytes)")


if __name__ == "__main__":
    main()
