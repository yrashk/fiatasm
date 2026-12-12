"""Check file and argument handling in the command-line hosts using disposable inputs."""
from pathlib import Path
import os
import resource
import signal
import subprocess
import tempfile

BUILD = Path(__file__).resolve().parents[1] / 'build'
FIAT = BUILD / 'fiat'

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    src, out = root / 'in.fi', root / 'out'
    source = 'rule pick => emit 1, 0\npick\n'
    src.write_text(source)
    overlays = []
    for n in range(1, 18):
        overlay = root / f'{n}.fi'
        overlay.write_text(f'rule pick => emit 1, {n}\n')
        overlays.extend(['--with', overlay])
    subprocess.run([FIAT, *overlays, src, out], check=True)
    assert src.read_text() == source, 'overlay options shifted OUT onto the input'
    assert out.read_bytes() == bytes([17]), 'last overlay must win'

    src.write_text('emit 1, arg(0), arg(60), arg(100), arg(101)\n')
    args = [str(i) for i in range(101)]
    for opts in ([], overlays * 2):
        subprocess.run([FIAT, *opts, src, out, *args], check=True)
        assert out.read_bytes() == b'060100', 'argument list truncated'

    # A buffered write can succeed and fail only when fclose flushes it.
    def limit_file():
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (1, 1))

    src.write_text('answer:\nemit 1, 1, 2, 3\n')
    for command in ([FIAT], [BUILD / 'fiat-client'], [FIAT, '--names', out],
                    [FIAT, '--trace', out], [FIAT, '--provenance', out]):
        # Give sidecar builds an empty image so only the sidecar can hit the limit.
        if len(command) > 1:
            src.write_text('answer:\n')
        target = out if len(command) == 1 else root / 'image'
        result = subprocess.run([*command, src, target], preexec_fn=limit_file,
                                env=dict(os.environ, FIAT_SOCK=str(root / 'absent')), capture_output=True)
        assert result.returncode > 0 and b'cannot write' in result.stderr, (command, result)
