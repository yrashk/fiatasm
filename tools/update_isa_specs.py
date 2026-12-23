#!/usr/bin/env python3
"""Fetch and vendor authoritative upstream machine-readable ISA specifications into
`third_party/isa-specs/`, recording provenance and SHA-256 digests in `manifest.json`.

Usage:
  python3 tools/update_isa_specs.py --all            # update all vendored specs
  python3 tools/update_isa_specs.py rv64 x64         # update selected ISAs
  python3 tools/update_isa_specs.py --all --regen    # update specs and regenerate lib/gen/*-ext.fi
  python3 tools/update_isa_specs.py --from-cache /tmp/fiat-spec-cache --all

Vendored layout (`third_party/isa-specs/`):
  - rv64/: riscv/riscv-opcodes (`LICENSE`, `arg_lut.csv`, `extensions/*`)
  - x64/:  intelxed/xed (`LICENSE`, `datafiles/*`)
  - a64/:  Arm MRA XML (`notice.xml`, `a64-xml.tar.xz` — deterministic XML-only archive)
  - tileir/: NVIDIA/cuda-tile (`LICENSE.txt`, operation, type, and attribute TableGen declarations)
  - manifest.json: upstream URLs, revisions, and SHA-256 checksums for every vendored file
"""
import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR_DIR = os.path.join(ROOT, 'third_party', 'isa-specs')

RV64_BASE = 'https://raw.githubusercontent.com/riscv/riscv-opcodes/master'
RV64_EXTENSIONS = [
    'rv_i', 'rv64_i', 'rv_m', 'rv64_m', 'rv_a', 'rv64_a',
    'rv_f', 'rv64_f', 'rv_d', 'rv64_d', 'rv_c', 'rv64_c',
    'rv_zicsr', 'rv_zifencei',
    'rv_zba', 'rv64_zba', 'rv_zbb', 'rv64_zbb', 'rv_zbc', 'rv_zbs', 'rv64_zbs',
    'rv_v',
]

X64_BASE = 'https://raw.githubusercontent.com/intelxed/xed/main'
X64_DATAFILES = [
    'datafiles/xed-isa.txt',
    'datafiles/hswbmi/hsw-bmi-vex-isa.xed.txt',
    'datafiles/hswbmi/tzcnt-isa.xed.txt',
    'datafiles/hsw/lzcnt-isa.xed.txt',
    'datafiles/avx/avx-isa.txt',
    'datafiles/hswavx/hsw-int256-isa.txt',
    'datafiles/hswavx/hsw-vshift-isa.txt',
    'datafiles/hswavx/avx-fma-isa.xed.txt',
    'datafiles/hswavx/gather-isa.txt',
    'datafiles/avx512f/avx512-foundation-isa.xed.txt',
]

A64_XML_URL = 'https://developer.arm.com/-/media/developer/products/architecture/armv9-a-architecture/2023-12/ISA_A64_xml_A_profile-2023-12.tar.gz'


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def fetch_url(url, cache_path=None, timeout=120):
    if cache_path and os.path.isfile(cache_path):
        return open(cache_path, 'rb').read()
    req = urllib.request.Request(url, headers={'User-Agent': 'curl/8.5.0', 'Accept': '*/*'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if cache_path:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, 'wb') as f:
            f.write(data)
    return data


def write_vendored(rel_path, data, file_records):
    dst = os.path.join(VENDOR_DIR, rel_path)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, 'wb') as f:
        f.write(data)
    file_records[rel_path] = {
        'bytes': len(data),
        'sha256': sha256_bytes(data),
    }


def update_rv64(cache_dir):
    files = {}
    # License + arg_lut.csv
    for name in ('LICENSE', 'arg_lut.csv'):
        cpath = os.path.join(cache_dir, 'rv64', name) if cache_dir else None
        data = fetch_url(f'{RV64_BASE}/{name}', cpath)
        write_vendored(f'rv64/{name}', data, files)
    for ext in RV64_EXTENSIONS:
        cpath = os.path.join(cache_dir, 'rv64', ext) if cache_dir else None
        data = fetch_url(f'{RV64_BASE}/extensions/{ext}', cpath)
        write_vendored(f'rv64/extensions/{ext}', data, files)
    print(f'vendored rv64: {len(files)} files ({sum(v["bytes"] for v in files.values()) / 1024:.1f} KiB)')
    return {
        'upstream': 'https://github.com/riscv/riscv-opcodes',
        'revision': 'master',
        'license': 'BSD-3-Clause',
        'files': files,
    }


def update_x64(cache_dir):
    files = {}
    lic_cache = os.path.join(cache_dir, 'x64', 'LICENSE') if cache_dir else None
    write_vendored('x64/LICENSE', fetch_url(f'{X64_BASE}/LICENSE', lic_cache), files)
    for rel in X64_DATAFILES:
        bn = os.path.basename(rel)
        cpath = os.path.join(cache_dir, 'x64', bn) if cache_dir else None
        data = fetch_url(f'{X64_BASE}/{rel}', cpath)
        write_vendored(f'x64/{rel}', data, files)
    print(f'vendored x64: {len(files)} files ({sum(v["bytes"] for v in files.values()) / 1024:.1f} KiB)')
    return {
        'upstream': 'https://github.com/intelxed/xed',
        'revision': 'main',
        'license': 'Apache-2.0',
        'files': files,
    }


def update_a64(cache_dir):
    files = {}
    cpath = os.path.join(cache_dir, 'a64', 'ISA_A64_xml.tar.gz') if cache_dir else None
    raw = fetch_url(A64_XML_URL, cpath, timeout=180)
    raw_sha = sha256_bytes(raw)

    # Extract XML instruction files + notice.xml sequentially (avoiding gzip seek),
    # then pack deterministically (sorted, mtime=0) into a compact .tar.xz archive.
    entries = {}
    notice_data = None
    skip_xml = {'encodingindex.xml', 'fpsimdindex.xml', 'sveindex.xml', 'mortlachindex.xml', 'shared_pseudocode.xml'}
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as tf:
        for m in tf:
            if not m.isfile():
                continue
            bn = os.path.basename(m.name)
            if bn == 'notice.xml':
                notice_data = tf.extractfile(m).read()
                continue
            if not bn.endswith('.xml') or bn in skip_xml:
                continue
            if bn not in entries:
                entries[bn] = tf.extractfile(m).read()

    if notice_data is not None:
        write_vendored('a64/notice.xml', notice_data, files)

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:xz', preset=6) as out_tf:
        for bn in sorted(entries.keys()):
            blob = entries[bn]
            ti = tarfile.TarInfo(name=bn)
            ti.size = len(blob)
            ti.mtime = 0
            ti.uid = 0
            ti.gid = 0
            ti.uname = ''
            ti.gname = ''
            ti.mode = 0o644
            out_tf.addfile(ti, io.BytesIO(blob))

    xz_bytes = buf.getvalue()
    write_vendored('a64/a64-xml.tar.xz', xz_bytes, files)
    print(f'vendored a64: {len(entries)} XML files packed into a64-xml.tar.xz ({len(xz_bytes) / 1024 / 1024:.2f} MiB)')
    return {
        'upstream': A64_XML_URL,
        'revision': '2023-12',
        'upstream_tarball_sha256': raw_sha,
        'license': 'Arm Architecture XML notice (see a64/notice.xml)',
        'xml_file_count': len(entries),
        'files': files,
    }


WASM_BASE = 'https://raw.githubusercontent.com/WebAssembly/spec/main'
WASM_FILES = [
    ('LICENSE', 'LICENSE'),
    ('lexer.mll', 'interpreter/text/lexer.mll'),
    ('mnemonics.ml', 'interpreter/syntax/mnemonics.ml'),
    ('encode.ml', 'interpreter/binary/encode.ml'),
]


def update_wasm(cache_dir):
    files = {}
    for dst_name, rel_url in WASM_FILES:
        cpath = os.path.join(cache_dir, 'wasm', dst_name) if cache_dir else None
        data = fetch_url(f'{WASM_BASE}/{rel_url}', cpath)
        write_vendored(f'wasm/{dst_name}', data, files)
    print(f'vendored wasm: {len(files)} files ({sum(v["bytes"] for v in files.values()) / 1024:.1f} KiB)')
    return {
        'upstream': 'https://github.com/WebAssembly/spec',
        'revision': 'main',
        'license': 'Apache-2.0',
        'files': files,
    }


SPIRV_BASE = 'https://raw.githubusercontent.com/KhronosGroup/SPIRV-Headers/main'
SPIRV_FILES = [
    ('LICENSE', 'LICENSE'),
    ('spirv.core.grammar.json', 'include/spirv/unified1/spirv.core.grammar.json'),
]


def update_spirv(cache_dir):
    files = {}
    for dst_name, rel_url in SPIRV_FILES:
        cpath = os.path.join(cache_dir, 'spirv', dst_name) if cache_dir else None
        data = fetch_url(f'{SPIRV_BASE}/{rel_url}', cpath)
        write_vendored(f'spirv/{dst_name}', data, files)
    print(f'vendored spirv: {len(files)} files ({sum(v["bytes"] for v in files.values()) / 1024:.1f} KiB)')
    return {
        'upstream': 'https://github.com/KhronosGroup/SPIRV-Headers',
        'revision': 'main',
        'license': 'MIT',
        'files': files,
    }


AIR_BASE = 'https://raw.githubusercontent.com/llvm/llvm-project/llvmorg-13.0.1'
AIR_FILES = [
    ('LICENSE.TXT', 'llvm/LICENSE.TXT'),
    ('Instruction.def', 'llvm/include/llvm/IR/Instruction.def'),
    ('LLVMBitCodes.h', 'llvm/include/llvm/Bitcode/LLVMBitCodes.h'),
]

TILEIR_BASE = 'https://raw.githubusercontent.com/NVIDIA/cuda-tile/main'
TILEIR_IR = 'include/cuda_tile/Dialect/CudaTile/IR'
TILEIR_FILES = ['LICENSE.txt'] + [
    f'{TILEIR_IR}/{name}' for name in (
        'BytecodeOpcodes.td', 'BytecodeTypeOpcodes.td', 'BytecodeAttrOpcodes.td',
        'Ops.td', 'AttrDefs.td', 'PreviewOps.td', 'PreviewFeatures.td',
    )
]


def update_tileir(cache_dir):
    files = {}
    for name in TILEIR_FILES:
        rel = f'tileir/{name}'
        cpath = os.path.join(cache_dir, rel) if cache_dir else None
        write_vendored(rel, fetch_url(f'{TILEIR_BASE}/{name}', cpath), files)
    print(f'vendored tileir: {len(files)} files ({sum(v["bytes"] for v in files.values()) / 1024:.1f} KiB)')
    return {
        'upstream': 'https://github.com/NVIDIA/cuda-tile',
        'revision': 'main',
        'license': 'Apache-2.0 WITH LLVM-exception',
        'files': files,
    }


def update_llvm(cache_dir):
    import llvm_spec
    files = {}
    for name, path in llvm_spec.FILES.items():
        rel = 'llvm/' + name
        cache = os.path.join(cache_dir, rel) if cache_dir else None
        write_vendored(rel, fetch_url(f'{llvm_spec.BASE}/{path}', cache), files)
    return {
        'upstream': 'https://github.com/llvm/llvm-project',
        'revision': llvm_spec.VERSION,
        'license': 'Apache-2.0 WITH LLVM-exception',
        'files': files,
    }


def update_air(cache_dir):
    files = {}
    for dst_name, rel_url in AIR_FILES:
        cpath = os.path.join(cache_dir, 'air', dst_name) if cache_dir else None
        data = fetch_url(f'{AIR_BASE}/{rel_url}', cpath)
        write_vendored(f'air/{dst_name}', data, files)
    print(f'vendored air: {len(files)} files ({sum(v["bytes"] for v in files.values()) / 1024:.1f} KiB)')
    return {
        'upstream': 'https://github.com/llvm/llvm-project',
        'revision': 'llvmorg-13.0.1',
        'license': 'Apache-2.0 WITH LLVM-exception',
        'files': files,
    }


def main():
    ap = argparse.ArgumentParser(description='Fetch and vendor upstream machine-readable ISA specs')
    updaters = {
        'rv64': update_rv64, 'a64': update_a64, 'x64': update_x64, 'wasm': update_wasm,
        'spirv': update_spirv, 'air': update_air, 'llvm': update_llvm, 'tileir': update_tileir,
    }
    ap.add_argument('isas', nargs='*', choices=list(updaters), help='ISAs to update')
    ap.add_argument('--all', action='store_true', help='Update all vendored ISAs')
    ap.add_argument('--from-cache', default=None, help='Optional local cache directory to reuse downloaded files')
    ap.add_argument('--regen', action='store_true', help='Regenerate lib/gen/*-ext.fi after updating specs')
    args = ap.parse_args()

    targets = list(updaters) if args.all else args.isas
    if not targets:
        ap.error('specify at least one ISA or --all')

    os.makedirs(VENDOR_DIR, exist_ok=True)
    manifest_path = os.path.join(VENDOR_DIR, 'manifest.json')
    manifest = json.load(open(manifest_path, encoding='utf-8')) if os.path.isfile(manifest_path) else {
        'schema_version': 1,
        'updater': 'python3 tools/update_isa_specs.py --all',
        'isas': {},
    }

    for isa in targets:
        manifest['isas'][isa] = updaters[isa](args.from_cache)

    with open(manifest_path, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2, sort_keys=False)
        f.write('\n')
    print(f'wrote {os.path.relpath(manifest_path, ROOT)}')

    if args.regen:
        subprocess.run(
            [sys.executable, os.path.join(ROOT, 'tools', 'gen_isa_rules.py')] + targets,
            check=True,
        )


if __name__ == '__main__':
    main()
