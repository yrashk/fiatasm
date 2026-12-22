"""Extract 256 KiB samples from a local copy of the Silesia corpus.

Source: https://sun.aei.polsl.pl/~sdeor/corpus/silesia.zip
Sample the center of each member by default. No corpus data is vendored.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile


DIGEST = "0626e25f45c0ffb5dc801f13b7c82a3b75743ba07e3a71835a41e3d9f63c77af"
NAMES = "dickens mozilla mr nci ooffice osdb reymont samba sao webster x-ray xml".split()
SIZE = 256 * 1024


def extract(path, dest, position):
    with path.open("rb") as src:
        digest = sha256()
        for block in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(block)
        if digest.hexdigest() != DIGEST:
            raise ValueError("unexpected Silesia archive")
        with ZipFile(src) as archive:
            if sorted(archive.namelist()) != NAMES:
                raise ValueError("unexpected members")
            dest.mkdir(parents=True, exist_ok=True)
            for name in NAMES:
                raw = archive.read(name)
                start = {"first": 0, "quarter": (len(raw) - SIZE) // 4,
                         "center": (len(raw) - SIZE) // 2,
                         "last": len(raw) - SIZE}[position]
                data = raw[start:start + SIZE]
                if len(data) != SIZE:
                    raise ValueError("short input")
                (dest / name).write_bytes(data)
                print(name, start, sha256(data).hexdigest())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("--position", choices=("first", "quarter", "center", "last"), default="center")
    args = p.parse_args()
    extract(args.archive, args.dest, args.position)
