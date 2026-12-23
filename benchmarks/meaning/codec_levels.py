"""Compare Zstd or LZ4 objects at multiple settings and block boundaries on x86-64 Linux."""

import argparse
import hashlib
from pathlib import Path
import struct
import subprocess as sp
import tempfile

DRIVER = r"""
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include "zstd.h"

enum { N = 262144 };
static unsigned char input[N], restored[N], compressed[2*N];
int main(void) {
    if (fread(input, 1, N, stdin) != N || getchar() != EOF || ferror(stdin))
        return 1;
    const int levels[] = {-5,-1,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22};
    const unsigned sizes[] = {0,1,32,127,4096,65535,131071,131072,131073,N};
    for (unsigned i = 0; i < sizeof(levels)/sizeof(*levels); i++) {
        for (unsigned j = 0; j < sizeof(sizes)/sizeof(*sizes); j++) {
            unsigned n = sizes[j];
            size_t len = ZSTD_compress(compressed, sizeof compressed, input, n, levels[i]);
            if (!len || len > sizeof compressed || ZSTD_isError(len)) {
                fprintf(stderr, "compress level %d size %u\n", levels[i], n);
                return 2;
            }
            memset(restored, 0x5a, N);
            size_t written = ZSTD_decompress(restored, n, compressed, len);
            if (written != n || memcmp(input, restored, n)) {
                fprintf(stderr, "decompress level %d size %u\n", levels[i], n);
                return 3;
            }
            uint32_t header[] = {(uint32_t)levels[i], n, (uint32_t)len};
            if (fwrite(header, 1, sizeof header, stdout) != sizeof header ||
                fwrite(compressed, 1, len, stdout) != len)
                return 4;
        }
    }
    return fflush(stdout) == EOF;
}
"""


def frames(binary, data, count=250):
    stream = sp.check_output([binary], input=data)
    rows = {}
    pos = 0
    while pos < len(stream):
        level, size, length = struct.unpack_from("<iII", stream, pos)
        pos += 12
        key = (level, size)
        if not length or key in rows or pos + length > len(stream):
            raise ValueError((binary, "bad record", key))
        rows[key] = stream[pos : pos + length]
        pos += length
    if len(rows) != count:
        raise ValueError((binary, len(rows)))
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--lz4", action="store_true", help="exercise LZ4 blocks instead of Zstd frames")
    p.add_argument("include", type=Path, help="path containing zstd.h or lz4.h")
    p.add_argument("reference", type=Path)
    p.add_argument("object", type=Path, nargs="+")
    p.add_argument("--input", action="append", type=Path, required=True, help="256 KiB sample")
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "compare.c"
        if args.lz4:
            src = Path(__file__).with_name("lz4_blocks.c")
            count = 272
        else:
            src.write_text(DRIVER)
            count = 250
        binaries = []
        for i, obj in enumerate([args.reference, *args.object]):
            exe = Path(tmp) / f"run{i}"
            sp.run(
                [
                    "clang",
                    "-O2",
                    "-fuse-ld=lld",
                    "-static",
                    "-I",
                    args.include,
                    src,
                    obj,
                    "-o",
                    exe,
                ],
                check=True,
            )
            binaries.append(exe)
        for datafile in args.input:
            data = datafile.read_bytes()
            if len(data) != 262144:
                raise ValueError((datafile, "expected 256 KiB"))
            print(datafile, hashlib.sha256(data).hexdigest(), flush=True)
            expected = frames(binaries[0], data, count)
            for obj, exe in zip(args.object, binaries[1:]):
                actual = frames(exe, data, count)
                for key, frame in expected.items():
                    if actual.get(key) != frame:
                        raise ValueError((datafile, obj, "stream mismatch", key))
                print(obj, len(actual), "matched", flush=True)


if __name__ == "__main__":
    main()
