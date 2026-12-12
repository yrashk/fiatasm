"""Check file and argument handling in the command-line hosts using disposable inputs."""
from pathlib import Path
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
