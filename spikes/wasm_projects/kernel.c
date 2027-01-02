// The record starts with a little-endian uint32 length. Only the generated
// inputs are supported, with exactly WIDTH decoded bytes per record.
#include <stdint.h>
#include <string.h>

#if defined(PROJECT_jsmn)
#include "jsmn.h"
#elif defined(PROJECT_qoi)
static void *destination;
#define QOI_MALLOC(n) ((n) == WIDTH ? destination : NULL)
#define QOI_FREE(p) ((void)0)
#define QOI_NO_STDIO
#define QOI_IMPLEMENTATION
#include "qoi.h"
#elif defined(PROJECT_lz4)
#define LZ4_FREESTANDING 1
#define LZ4_memcpy __builtin_memcpy
#define LZ4_memset __builtin_memset
#define LZ4_memmove __builtin_memmove
#include "lz4.c"
#elif defined(PROJECT_heatshrink)
#define HEATSHRINK_DYNAMIC_ALLOC 0
#include "heatshrink_decoder.c"
#endif

int KERNEL(const uint8_t *record, uint8_t *out) {
    uint32_t size;
    memcpy(&size, record, sizeof(size));
    if (size > STRIDE - sizeof(size)) return 0;
    const uint8_t *src = record + sizeof(size);
#if defined(PROJECT_jsmn)
    jsmn_parser parser;
    jsmn_init(&parser);
    _Static_assert(12 * sizeof(jsmntok_t) == WIDTH, "token layout");
    return jsmn_parse(&parser, (const char *)src, size, (jsmntok_t *)out, 12) == 12;
#elif defined(PROJECT_qoi)
    qoi_desc desc;
    destination = out;
    return qoi_decode(src, size, &desc, 4) == out;
#elif defined(PROJECT_lz4)
    return LZ4_decompress_safe((const char *)src, (char *)out, size, WIDTH) == WIDTH;
#elif defined(PROJECT_heatshrink)
    heatshrink_decoder decoder;
    heatshrink_decoder_reset(&decoder);
    size_t pos = 0, written = 0;
    while (pos < size) {
        size_t consumed, produced;
        if (heatshrink_decoder_sink(&decoder, (uint8_t *)src + pos, size - pos,
                                    &consumed) != HSDR_SINK_OK || !consumed) return 0;
        pos += consumed;
        if (heatshrink_decoder_poll(&decoder, out + written, WIDTH - written,
                                    &produced) < 0) return 0;
        written += produced;
    }
    return written == WIDTH && heatshrink_decoder_finish(&decoder) == HSDR_FINISH_DONE;
#endif
}
