// Stream oracle for codec_levels.py --lz4. Keep the compressor input
// stable across calls and use the original prefix as decoder dictionary.
#include "lz4.h"
#include <stdint.h>
#include <stdio.h>
#include <string.h>

enum { N = 262144, Block = 65536 };
static char input[N], restored[N], compressed[2 * N];
static LZ4_stream_t stream;

static int record(int key, int n, int offset, int consumed, int length, int capacity) {
    if (length <= 0 || length > capacity || consumed < 0 || consumed > n)
        return 1;
    memset(restored, 0x5a, N);
    int dict = offset ? Block : 0;
    int written = LZ4_decompress_safe_usingDict(compressed, restored, length, consumed,
                                                input + offset - dict, dict);
    if (written != consumed || memcmp(input + offset, restored, consumed))
        return 1;
    // Include consumed bytes in the compared payload for partial blocks.
    uint32_t header[] = {(uint32_t)key, (uint32_t)n, (uint32_t)length + 4, (uint32_t)consumed};
    return fwrite(header, 1, sizeof header, stdout) != sizeof header ||
           fwrite(compressed, 1, length, stdout) != (size_t)length;
}

int main(void) {
    if (fread(input, 1, N, stdin) != N || getchar() != EOF || ferror(stdin))
        return 1;
    const int sizes[] = {0, 1, 4, 12, 13, 14, 15, 16, 19, 20, 31, 255, 256, 4096,
                         65535, 65536, 65546, 65547, 65548, 131072, N};
    const int limits[] = {1, 2, 15, 127, 4096, 65535, N};
    const int accel[] = {1, 2, 7, 64, 65537};
    for (unsigned i = 0; i < sizeof sizes / sizeof *sizes; i++) {
        int n = sizes[i];
        for (unsigned j = 0; j < sizeof accel / sizeof *accel; j++) {
            int len = LZ4_compress_fast_extState(&stream, input, compressed, n,
                                                  sizeof compressed, accel[j]);
            if (record(accel[j], n, 0, n, len, sizeof compressed))
                return 2;
        }
        for (unsigned j = 0; j < sizeof limits / sizeof *limits; j++) {
            int used = n;
            int len = LZ4_compress_destSize(input, compressed, &used, limits[j]);
            if (record(-limits[j], n, 0, used, len, limits[j]))
                return 3;
        }
    }
    for (unsigned j = 0; j < sizeof accel / sizeof *accel; j++) {
        if (!LZ4_initStream(&stream, sizeof stream))
            return 4;
        for (int offset = 0; offset < N; offset += Block) {
            int len = LZ4_compress_fast_continue(&stream, input + offset, compressed, Block,
                                                  sizeof compressed, accel[j]);
            int key = 100000 + (int)j * (N / Block) + offset / Block;
            if (record(key, Block, offset, Block, len, sizeof compressed))
                return 5;
        }
    }
    return fflush(stdout) == EOF;
}
