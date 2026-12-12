/* dis_main.c – command line of dis.c, for testing it against tools/dis.py (issue #122).
 * usage: dis LIB.fi IMAGE [ADDRESS [SKIP [LENGTH]]]
 *
 * Output is byte for byte that of `python3 tools/dis.py`: one line per statement (address, bytes, text, and
 * `    ; not the encoding Fiat would pick` when Fiat would assemble the text differently), `emit 1, N` for a
 * byte nothing decodes. Each statement is decoded from a window of at most 64 bytes, as dis.py `all`.
 * FIAT in the environment names the fiat binary (default: build/fiat beside the tools).
 * Build: cc -std=c99 -O2 -o build/fmdis tools/fm/dis.c tools/fm/dis_main.c tools/fm/means.c tools/fm/ieee.c
 *        (means.c for fm_error). */
#define _POSIX_C_SOURCE 200809L
#include "fm.h"
#include "means.h"
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv) {
  if (argc < 3) { fprintf(stderr, "usage: dis LIB.fi IMAGE [ADDRESS [SKIP [LENGTH]]]\n"); return 1; }
  signal(SIGPIPE, SIG_IGN);
  FILE *f = fopen(argv[2], "rb");
  if (!f) { perror(argv[2]); return 1; }
  size_t n = 0, cap = 1 << 16;
  uint8_t *buf = malloc(cap);
  size_t k;
  while (buf && (k = fread(buf + n, 1, cap - n, f)) > 0) { n += k; if (n == cap) buf = realloc(buf, cap *= 2); }
  fclose(f);
  if (!buf) return 2;
  u64 a[3] = {0, 0, 0};
  for (int i = 3; i < argc && i < 6; i++) a[i - 3] = strtoull(argv[i], NULL, 0);
  size_t skip = a[1] < n ? (size_t)a[1] : n, len = n - skip;
  if (a[2] && a[2] < len) len = (size_t)a[2];
  const uint8_t *d = buf + skip;
  fm_dis *D = fm_dis_new(argv[1], getenv("FIAT"));
  if (!D) { fprintf(stderr, "%s\n", fm_error()); return 1; }
  char text[4096], hex[256];
  for (size_t o = 0; o < len;) {
    size_t w = len - o < 64 ? len - o : 64;
    int size = 0, pref = 1;
    if (fm_dis_one(D, d + o, w, a[0] + o, 1, text, sizeof text, &size, &pref)) {
      for (int i = 0; i < size; i++) sprintf(hex + 2 * i, "%02x", d[o + i]);
      hex[2 * size] = 0;
      printf("%8llx  %-24s %s%s\n", (unsigned long long)(a[0] + o), hex, text, pref ? "" : "    ; not the encoding Fiat would pick");
      o += (size_t)size;
    } else {
      printf("%8llx  %02x%-22s emit 1, %d\n", (unsigned long long)(a[0] + o), d[o], "", d[o]);
      o++;
    }
  }
  fm_dis_free(D);
  free(buf);
  return 0;
}
