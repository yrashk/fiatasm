#!/usr/bin/env python3
"""Print the path of a verified cached C-port database for one native library."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(arch):
    # These three libraries and their includes live in lib/. Hash contents,
    # including generated rules, even on branches with older file timestamps.
    files = [Path('ports/c/build/fiat-c'), Path(__file__)]
    files.extend(sorted(p for p in Path('lib').rglob('*.fi')
                        if not any(part.startswith('.') for part in p.parts)))
    key = hashlib.sha256(arch.encode())
    for path in files:
        key.update(str(path).encode() + b'\0' + digest(path).encode())
    return key.hexdigest()


def database(arch):
    cache = Path('build/ruledb')
    cache.mkdir(parents=True, exist_ok=True)
    lib = f'lib/{arch}.fi'
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        # Let the wrapper rebuild the port before fingerprinting the executable.
        subprocess.run(['ports/c/fiat-c', '--dump-model', lib, f'{tmp}/model'], check=True)
        key = inputs(arch)
        db = cache / f'{arch}.db'
        stamp = db.with_suffix('.sha256')
        if db.is_file() and stamp.is_file() and stamp.read_bytes() == f'{key} {digest(db)}'.encode():
            return db
        out = Path(tmp) / db.name
        subprocess.run(['ports/c/fiat-c', '--rule-db', lib, out], check=True)
        if inputs(arch) != key:
            raise SystemExit('rule database inputs changed during learning, retry')
        meta = Path(tmp) / stamp.name
        meta.write_text(f'{key} {digest(out)}')
        out.replace(db)
        meta.replace(stamp)
        return db


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('arch', choices=['x64', 'a64', 'rv64'])
    print(database(parser.parse_args().arch))
