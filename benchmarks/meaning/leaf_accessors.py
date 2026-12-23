"""Compare extracted single-field accessors with Clang on Linux x86-64."""

import argparse
import ctypes
from pathlib import Path
import random
import shutil
import subprocess as sp
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from property_vm import MASK, bpf_step

CASES = [
    ("sqlite3", "sqlite3_last_insert_rowid"),
    ("sqlite3", "sqlite3_changes64"),
    ("sqlite3", "sqlite3_total_changes64"),
    ("zstd_decompress", "ZSTD_nextSrcSizeToDecompress"),
]


def run(root, modules):
    rng = random.Random(111)
    asm = [".text"]
    driver = ["typedef unsigned long U;", '#include "linux.h"', "static U a[4096];",
              "int main(void) { for (U i=0;i<4096;++i) a[i]=i;"]
    for i, (module, name) in enumerate(CASES):
        bc = root/f"{name}.bc"
        so = bc.with_suffix(".so")
        sp.check_call(["llvm-extract", "--func="+name, modules/(module+".bc"), "-o", bc])
        sp.check_call(["clang", "-O2", "-shared", "-fPIC", bc, "-o", so])
        ref = getattr(ctypes.CDLL(str(so)), name)
        ref.argtypes = [ctypes.c_void_p]
        ref.restype = ctypes.c_uint64
        cells = (ctypes.c_uint64*4096)(*range(4096))
        # Let the independent native accessor identify the selected cell.
        slot = ref(cells)
        assert slot < len(cells)
        bpf = sp.check_output(["build/llvm-leaf", bc])
        rv = sp.run(["build/llvm-leaf-rv64", bc], capture_output=True)
        assert bool(rv.returncode) == (module == "zstd_decompress")
        if not rv.returncode:
            asm.append(f".balign 4\n.global f{i}\nf{i}:\n.byte " + ",".join(map(str, rv.stdout)))
            driver.append(f"extern U f{i}(U*);")
        for _ in range(64):
            cells[slot] = rng.getrandbits(64)
            expected = ref(cells)
            # Rebase the selected word onto the VM's one modeled cell.
            regs = [0, 504-8*slot] + [0]*8 + [512]
            for j in range(0, len(bpf), 8):
                step = bpf_step(bpf[j:j+8], 0, 0, cells[slot], registers=regs)
                assert step["pc"] == (MASK if j+8 == len(bpf) else 1)
            assert regs[0] == expected
            if not rv.returncode:
                driver.append(f"a[{slot}]={cells[slot]}UL; if(f{i}(a)!={expected}UL) return {i+1};")
        print(name, "offset", slot*8, "eBPF/RV64 bytes", len(bpf), len(rv.stdout) or "out of range")
    driver.append("return 0; }")
    for lang, src in (("assembler", asm), ("c", driver)):
        sp.run(["clang", "--target=riscv64-linux-gnu", "-march=rv64im", "-mabi=lp64",
                "-ffreestanding", "-fno-stack-protector", "-fno-pic", "-Ibenchmarks/meaning",
                "-x"+lang, "-c", "-", "-o", root/lang], input="\n".join(src), text=True, check=True)
    sp.check_call(["ld.lld", "--no-relax", "-static", root/"assembler", root/"c", "-o", root/"run"])
    sp.check_call([shutil.which("qemu-riscv64") or "qemu-riscv64-static", root/"run"], timeout=30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("modules", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), args.modules)
