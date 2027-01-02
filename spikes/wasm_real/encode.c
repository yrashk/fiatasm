// Untimed preparation only. Encode the full RGB source using upstream QOI.
#define QOI_IMPLEMENTATION
#include "qoi.h"

int main(void) {
    qoi_desc desc = {512, 512, 3, QOI_SRGB};
    static unsigned char rgb[512 * 512 * 3];
    if (fread(rgb, 1, sizeof rgb, stdin) != sizeof rgb || getchar() != EOF)
        return 1;
    int length;
    void *encoded = qoi_encode(rgb, &desc, &length);
    if (!encoded) return 1;
    int ok = fwrite(encoded, 1, length, stdout) == (size_t)length;
    free(encoded);
    return !ok;
}
