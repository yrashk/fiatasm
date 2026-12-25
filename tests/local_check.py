"""Regression checks for the agent's local test selection."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from local_checks import changed, playground_changed, select
from port_db import database

web = ['site/assets/verify.css', 'tools/site/sitegen/pages.py', 'tools/site/build', 'tools/site/guides.toml']
assert playground_changed(None)
assert not playground_changed([])
assert not playground_changed([*web, 'docs/SSA.md', 'tests/repl.py', 'ports/python/fiat.py', 'ports/lean/Main.lean'])
for path in ('Makefile', '.github/workflows/ci.yml', 'tools/local_checks.py',
             'seed/fiat0.c', 'lib/gen/a64-ext.fi', 'src/repl-linux.fi', 'examples/bf/bf.fi',
             'include/fiat.h', 'ports/c/src/main.c', 'tools/fiat-qemu.sh', 'tools/fiat-wasm.js',
             'tools/site/playground/image/rootfs/etc/profile', 'tools/site/playground/playground.toml'):
    assert playground_changed([*web, path]), path

for linux in (True, False):
    assert select(web, linux) == ['check-site']
    for other in ('src/fiat-x64.fi', 'tools/site/playground/image/base', 'tools/site/playground/playground.toml',
                  'tools/site/new-tool', '.github/workflows/ci.yml', 'tests/repl.py', 'docs/SSA.md', 'unknown'):
        assert select([*web, other], linux) == ['check']
assert select([], True) == ['check-quick']
assert select(['AGENTS.md', 'docs/PORTS.md'], True) == ['check-quick']
assert select(['tests/ssa/test.fi', 'spikes/ssa_fuzz.py', 'tools/mcheck.py'], True) == [
    'check-quick', 'means', 'ssacheck']
assert select(['ports/rust/src/main.rs'], True) == ['check-quick', 'portcheck']
assert select(['ports/lean/Main.lean'], True) == ['check-quick', 'portcheck']
assert select(['ports/c/src/main.c', 'tests/repl.py'], True) == ['check']
assert select(['lib/x64.fi'], True) == ['check']
assert select(['unknown'], True) == ['check']
assert select(['tools/mcheck.py'], False) == ['check']
assert select(None, True) == ['check']

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    def git(*args):
        subprocess.run(['git', *args], cwd=root, check=True)
    git('init', '-q')
    git('config', 'commit.gpgSign', 'false')
    git('config', 'core.hooksPath', '/dev/null')
    (root / 'source').write_text('original')
    git('add', 'source')
    git('-c', 'user.name=test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'initial')
    git('mv', 'source', 'README.md')
    (root / 'new file').touch()
    assert changed(root) == {'source', 'README.md', 'new file'}
    git('-c', 'user.name=test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'rename')
    (root / 'README.md').write_text('edit')
    assert changed(root) == {'README.md', 'new file'}
    assert changed(root, 'HEAD^') == {'source', 'README.md', 'new file'}
    assert changed(root, 'bad-ref') is None
print('local checks: path selection, fallback and Git changes passed')

# Count learner invocations without building an ISA database in the fast gate.
with tempfile.TemporaryDirectory() as directory:
    previous = Path.cwd()
    os.chdir(directory)
    try:
        binary = Path('ports/c/build/fiat-c')
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b'port')
        lib = Path('lib/gen/rv64-ext.fi')
        lib.parent.mkdir(parents=True)
        lib.write_bytes(b'input')
        builds = []

        def run(args, check):
            if args[1] == '--rule-db':
                builds.append(args[2])
            Path(args[-1]).write_bytes(binary.read_bytes() + lib.read_bytes())

        with patch('port_db.subprocess.run', run):
            db = database('rv64')
            assert database('rv64').read_bytes() == b'portinput'
            assert len(builds) == 1
            db.write_bytes(b'broken')
            assert database('rv64').read_bytes() == b'portinput'
            lib.write_bytes(b'edit')
            assert database('rv64').read_bytes() == b'portedit'
            binary.write_bytes(b'new')
            assert database('rv64').read_bytes() == b'newedit'
            assert len(builds) == 4
    finally:
        os.chdir(previous)
print('local checks: database reuse and invalidation passed')
