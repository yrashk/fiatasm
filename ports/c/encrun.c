/* encrun.c – driver for a generated C encoder (docs/ENCODERS.md, the check protocol); built by fiat-c-encrun.
 *
 * Compiled as one translation unit with the generated file, which fiat-c-encrun copies to enc.c beside it.
 * Reads requests `RULE-ID<TAB>@ADDR<TAB>ARG...` from stdin (the statement's address and a number in
 * decimal, a register by name) and writes one line each: the bytes as lowercase hex, `-` TAB the reason
 * for none (docs/ENCODERS.md, "Reasons"; `\` as `\\`, a byte outside printable ASCII as `\xHH`), `?` for
 * an unknown rule. */
#include "enc.c"
#include <stdio.h>
#include <stdlib.h>

int main(void) {
  size_t cap = 1 << 12, nw = 16;
  char *line = malloc(cap);
  const char **w = malloc(sizeof *w * nw);
  uint8_t out[_fiat_max_bytes + 1];
  if (!line || !w) return 2;
  for (;;) {
    size_t n = 0;
    while (fgets(line + n, (int)(cap - n), stdin)) {   /* one whole line, however long */
      n += strlen(line + n);
      if (n && line[n - 1] == '\n') break;
      if (n + 1 >= cap && !(line = realloc(line, cap *= 2))) return 2;
    }
    if (!n) break;
    if (line[n - 1] == '\n') line[--n] = 0;
    size_t k = 0;
    for (char *p = line;;) {                          /* fields between tabs */
      if (k == nw && !(w = realloc(w, sizeof *w * (nw *= 2)))) return 2;
      w[k++] = p;
      char *t = strchr(p, '\t');
      if (!t) break;
      *t = 0; p = t + 1;
    }
    const char *why = 0;
    int64_t at = 0;
    for (const char *c = k > 1 && w[1][0] == '@' ? w[1] + 1 : ""; *c >= '0' && *c <= '9'; c++) at = at * 10 + (*c - '0');
    int r = k < 2 ? -2 : _fiat_encode_why(w[0], at, (int)k - 2, w + 2, out, &why);
    if (r == -2) fputs("?\n", stdout);
    else if (r < 0) {
      fputs("-\t", stdout);
      for (const unsigned char *c = (const unsigned char *)why; *c; c++)
        if (*c == '\\') fputs("\\\\", stdout);
        else if (*c >= ' ' && *c <= '~') putchar(*c);
        else printf("\\x%02x", *c);
      putchar('\n');
    }
    else { for (int i = 0; i < r; i++) printf("%02x", out[i]); putchar('\n'); }
  }
  free(line); free(w);
  return fflush(stdout) ? 1 : 0;
}
