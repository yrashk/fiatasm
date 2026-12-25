"""Choose inner-loop Make targets. Unknown changes always get the full gate."""
import os
from pathlib import Path
import platform
import subprocess
import sys


def changed(root, base=None):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=root, stderr=subprocess.DEVNULL)
    try:
        rev = git('merge-base', 'HEAD', base).strip().decode() if base else 'HEAD'
        paths = git('diff', '--no-renames', '--name-only', '-z', rev, '--')
        paths += git('ls-files', '--others', '--exclude-standard', '-z')
        return {os.fsdecode(p) for p in paths.split(b'\0') if p}
    except (OSError, subprocess.CalledProcessError):
        return None


TARGETS = {
    'tools/mcheck.py': 'means', 'tools/ssa_interp.py': 'ssacheck',
    'tools/ssa_means.py': 'ssacheck', 'spikes/ssa_fuzz.py': 'ssacheck',
    'spikes/prove_ssa.py': 'ssacheck', 'spikes/prove_models.py': 'prove-models',
    'spikes/prove_check.py': 'prove-lowering', 'tools/examples_check.py': 'examples-check',
    'spikes/lexcheck.py': 'lexer', 'spikes/twins.py': 'twins', 'tests/repl.py': 'replcheck',
    'spikes/gen_isa_diff.py': 'isa', 'spikes/isa_diff.py': 'isa',
    'tools/fiat_lsp.py': 'wave6', 'spikes/lsp_check.py': 'wave6',
}


def playground_changed(paths):
    """Cover stage-fiat, its Make prerequisites and the VM build and smoke tests."""
    return paths is None or any(
        p.startswith(('lib/', 'src/', 'examples/', 'ports/c/', 'tools/site/playground/image/'))
        or p in ('Makefile', '.github/workflows/ci.yml', 'tools/local_checks.py',
                 'seed/fiat0.c', 'include/fiat.h', 'tools/fiat-qemu.sh', 'tools/fiat-wasm.js',
                 'tools/site/playground/playground.toml')
        for p in paths)


def select(paths, linux):
    if paths is None:
        return ['check']
    # The playground image and its manifest also feed the ARM image jobs.
    web = [p.startswith(('site/', 'tools/site/sitegen/')) or
           p in ('tools/site/build', 'tools/site/guides.toml') for p in paths]
    if any(web):
        return ['check-site'] if all(web) else ['check']
    targets = set()
    for path in paths:
        if path in ('AGENTS.md', 'README.md', 'STATUS.md', 'DECISIONS.md', 'PLAN.md') or (
                path.startswith('docs/') and path.endswith('.md')):
            continue
        if not linux:
            return ['check']
        if path in TARGETS:
            targets.add(TARGETS[path])
        elif path.startswith('tests/ssa/'):
            targets.add('ssacheck')
        elif path.startswith('examples/'):
            targets.add('examples-check')
        elif path.startswith(('ports/cpp/', 'ports/rust/', 'ports/ts/', 'ports/python/', 'ports/lean/')):
            targets.add('portcheck')
            if path.startswith('ports/python/'):
                targets.add('observe')
        elif path.startswith('spikes/prove_') and path.endswith('.py'):
            targets.add('wave7')
        else:
            return ['check']
    if 'wave7' in targets:
        targets -= {'prove-lowering', 'prove-models'}
    return ['check-quick', *sorted(targets)]


if __name__ == '__main__':
    paths = changed(Path.cwd(), os.getenv('CHECK_BASE'))
    if paths is None:
        print('Cannot determine changed files. Running the full gate.', file=sys.stderr)
    if sys.argv[1:] == ['--playground']:
        print('true' if playground_changed(paths) else 'false')
        sys.exit(0)
    print(*select(paths, platform.system() == 'Linux' and platform.machine() == 'x86_64'))
