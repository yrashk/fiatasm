/* mem.c – memory for the C port: allocation that never fails quietly, arenas and byte buffers.
 *
 * Layer: support, below everything else. Out of memory ends the process (exit 2), as in fiat0.
 * Arenas hand out zeroed, 16-byte-rounded blocks from 1 MiB chunks; arena_reset keeps the newest
 * chunk, so a world's scratch arena settles into one chunk reused for every top-level cell. */
#include "fp_internal.h"

enum { CHUNK_MIN = 1 << 20 };

void *xrealloc(void *p, size_t n) {
  void *r = realloc(p, n ? n : 1);
  if (!r) { fputs("fiat: out of memory\n", stderr); exit(2); }
  return r;
}

char *xstrdup(const char *s) {
  size_t n = strlen(s) + 1;
  return memcpy(xrealloc(NULL, n), s, n);
}

void *arena_more(Arena *a, size_t n) {
  size_t cap = n > CHUNK_MIN ? n : CHUNK_MIN;
  Chunk *k = xrealloc(NULL, CHUNK_HEAD + cap);
  k->cap = cap; k->used = 0; k->next = a->head;
  return a->head = k;
}

static void free_chain(Chunk *k) {
  while (k) { Chunk *next = k->next; free(k); k = next; }
}

void arena_reset(Arena *a) {
  if (!a->head) return;
  free_chain(a->head->next);
  a->head->next = NULL; a->head->used = 0;
}

void arena_free(Arena *a) { free_chain(a->head); a->head = NULL; }

void buf_reserve(Buf *b, size_t extra) {
  if (b->n + extra + 1 <= b->cap) return;
  b->cap = (b->n + extra + 1) * 2 + 64;
  b->d = xrealloc(b->d, b->cap);
}

void buf_vprintf(Buf *b, const char *f, va_list a) {
  char t[1024];
  int n = vsnprintf(t, sizeof t, f, a);
  if (n < 0) return;
  buf_put(b, t, (size_t)(n < (int)sizeof t ? n : (int)sizeof t - 1));
}

void buf_printf(Buf *b, const char *f, ...) {
  va_list a;
  va_start(a, f); buf_vprintf(b, f, a); va_end(a);
}
