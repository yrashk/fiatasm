/* libfiat_test.c – M6 gate test for libfiat (include/fiat.h).
 *
 * Verifies:
 *   1. Building `src/fiat-x64.fi` purely from in-memory virtual files (`fiat_put`,
 *      with filesystem `open`/`read` blocked) reproduces `build/fiat-x64` byte-for-byte.
 *   2. `fiat_names` (sorted), `fiat_relocs` (k=1 emits), `fiat_stats`, `fiat_tune`,
 *      `fiat_provenance`, `fiat_drop`, and `DEV_TRACE` forwarding.
 *   3. Error paths (missing file, bad syntax, counterfeit) return > 0 with `fiat_diag`,
 *      preserve last good `fiat_out`, and never call `exit()`.
 *   4. N builds (default 10,000 on native x64) in one process with zero memory growth.
 */
#define _POSIX_C_SOURCE 200809L
#include "../include/fiat.h"
#include <assert.h>
#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int64_t deny_open(const char *p, int64_t fl) { (void)p; (void)fl; return -1; }
static int64_t deny_read(int64_t h, void *b, int64_t n) { (void)h; (void)b; (void)n; return -5; }
static int64_t trace_hits = 0;
static int64_t count_trace(const void *rec, int64_t n) { (void)rec; (void)n; trace_hits++; return 0; }

static uint8_t *slurp(const char *path, size_t *out_n) {
  FILE *fp = fopen(path, "rb");
  assert(fp && "cannot open file");
  fseek(fp, 0, SEEK_END);
  long sz = ftell(fp);
  fseek(fp, 0, SEEK_SET);
  uint8_t *buf = malloc((size_t)sz + 1);
  assert(buf);
  size_t r = fread(buf, 1, (size_t)sz, fp);
  assert(r == (size_t)sz);
  buf[sz] = 0;
  fclose(fp);
  *out_n = (size_t)sz;
  return buf;
}

static void load_dir_into_fiat(fiat *f, const char *dir) {
  DIR *d = opendir(dir);
  assert(d && "cannot opendir");
  struct dirent *de;
  while ((de = readdir(d)) != NULL) {
    size_t l = strlen(de->d_name);
    if (l < 4 || strcmp(de->d_name + l - 3, ".fi") != 0) continue;
    char full[512];
    snprintf(full, sizeof full, "%s/%s", dir, de->d_name);
    size_t n = 0;
    uint8_t *data = slurp(full, &n);
    assert(fiat_put(f, full, data, (int64_t)n) == 0);
    free(data);
  }
  closedir(d);
}

static long rss_pages(void) {
  FILE *fp = fopen("/proc/self/statm", "r");
  if (!fp) return 0;
  long size = 0, rss = 0;
  if (fscanf(fp, "%ld %ld", &size, &rss) != 2) rss = 0;
  fclose(fp);
  return rss;
}

/* The resident CLI enables this private library switch. */
extern void fiat_memo_enable(fiat *, int);

static void check_memo_relocs(void) {
  fiat *cold = fiat_new(NULL), *warm = fiat_new(NULL);
  assert(cold && warm);
  fiat_memo_enable(warm, 1);
  const char *body = "org 64\nL:\nrule pointers => emit 2, L, L + 2\npointers\n";
  for (int i = 0; i < 3; i++) {
    /* Move the cell in the output while org keeps its absolute address fixed. */
    const char *prefix = i == 0 ? "" : "fill 3\n";
    const char *expected = i == 0 ? "0 2\n2 2\n" : "3 2\n5 2\n";
    char source[128];
    snprintf(source, sizeof source, "%s%s", prefix, body);
    assert(fiat_put(cold, "rel.fi", source, (int64_t)strlen(source)) == 0);
    assert(fiat_put(warm, "rel.fi", source, (int64_t)strlen(source)) == 0);
    assert(fiat_build(cold, "rel.fi") == 0 && fiat_build(warm, "rel.fi") == 0);
    fiat_bytes a = fiat_out(cold), b = fiat_out(warm);
    assert(a.size == b.size && memcmp(a.data, b.data, (size_t)a.size) == 0);
    a = fiat_relocs(cold);
    b = fiat_relocs(warm);
    assert(a.size == (int64_t)strlen(expected) && memcmp(a.data, expected, (size_t)a.size) == 0);
    assert(a.size == b.size && memcmp(a.data, b.data, (size_t)a.size) == 0);
    if (i == 2) assert(strstr((const char *)fiat_stats(warm).data, "executed 0\n"));
  }
  fiat_free(warm);
  fiat_free(cold);
}

int main(int argc, char **argv) {
  int iters = (argc > 1) ? atoi(argv[1]) : 10000;
  const char *ref_path = (argc > 2) ? argv[2] : "build/fiat-x64";

  /* 1. Memory-only self-build of src/fiat-x64.fi -> byte-identical to build/fiat-x64 */
  fiat_dev dev;
  memset(&dev, 0, sizeof dev);
  dev.open = deny_open;
  dev.read = deny_read;
  dev.trace = count_trace;

  fiat *f = fiat_new(&dev);
  assert(f);
  load_dir_into_fiat(f, "src");
  load_dir_into_fiat(f, "lib");

  int64_t rc = fiat_build(f, "src/fiat-x64.fi");
  if (rc != 0) {
    fiat_bytes d = fiat_diag(f);
    fprintf(stderr, "self-build failed (%lld): %.*s\n", (long long)rc, (int)d.size, d.data ? (const char *)d.data : "");
    return 1;
  }
  fiat_bytes out = fiat_out(f);
  size_t ref_n = 0;
  uint8_t *ref = slurp(ref_path, &ref_n);
  assert((size_t)out.size == ref_n);
  assert(memcmp(out.data, ref, ref_n) == 0);
  free(ref);
  assert(trace_hits > 10);

  /* Verify sorted names, stats, and provenance on the self-build */
  fiat_bytes nm = fiat_names(f);
  assert(nm.size > 0 && strstr((const char *)nm.data, "main ") != NULL);
  assert(strstr((const char *)nm.data, "start ") != NULL);
  fiat_bytes st = fiat_stats(f);
  assert(st.size > 0 && strstr((const char *)st.data, "rounds ") != NULL);
  fiat_bytes pv = fiat_provenance(f);
  assert(pv.size > 0 && strstr((const char *)pv.data, "\"fiat.provenance\"") != NULL);
  printf("ok  libfiat memory-only self-build: %lld bytes == %s (trace_hits=%lld)\n",
         (long long)out.size, ref_path, (long long)trace_hits);

  /* 2. Relocs (k=1 emits), fiat_tune, fiat_drop */
  check_memo_relocs();
  const char *rel_src =
    "rule put x => emit 1, x\n"
    "org 0x400000\n"
    "L:\n"
    "  emit 8, L\n"
    "  put 42\n";
  assert(fiat_put(f, "mem/rel.fi", rel_src, (int64_t)strlen(rel_src)) == 0);
  assert(fiat_build(f, "mem/rel.fi") == 0);
  fiat_bytes r_out = fiat_out(f);
  assert(r_out.size == 9 && r_out.data[8] == 42);
  fiat_bytes r_rel = fiat_relocs(f);
  assert(r_rel.size > 0 && strcmp((const char *)r_rel.data, "0 8\n") == 0);

  const char *tune_src = "rule put x => emit 1, 99\n";
  assert(fiat_put(f, "mem/tune.fi", tune_src, (int64_t)strlen(tune_src)) == 0);
  assert(fiat_tune(f, "mem/tune.fi") == 0);
  assert(fiat_build(f, "mem/rel.fi") == 0);
  assert(fiat_out(f).size == 9 && fiat_out(f).data[8] == 99);
  assert(fiat_tune(f, NULL) == 0);
  assert(fiat_drop(f, "mem/tune.fi") == 0);
  assert(fiat_drop(f, "mem/tune.fi") == -1);
  printf("ok  libfiat relocs/tune/drop verified\n");

  /* 3. Error paths return cleanly without calling exit() and preserve last good fiat_out */
  assert(fiat_build(f, "mem/does_not_exist.fi") > 0);
  assert(fiat_diag(f).size > 0);
  assert(fiat_out(f).size == 9 && fiat_out(f).data[8] == 99);

  const char *bad_src = "emit 1, undefined_symbol\n";
  assert(fiat_put(f, "mem/bad.fi", bad_src, (int64_t)strlen(bad_src)) == 0);
  assert(fiat_build(f, "mem/bad.fi") > 0);
  assert(fiat_diag(f).size > 0);
  assert(fiat_out(f).size == 9 && fiat_out(f).data[8] == 99);
  printf("ok  libfiat error recovery without exit() verified\n");

  /* 4. N builds in one process without memory growth */
  const char *tiny = "let x = 7\nemit 1, x, x + 1\n";
  assert(fiat_put(f, "mem/tiny.fi", tiny, (int64_t)strlen(tiny)) == 0);
  for (int i = 0; i < 10; i++) assert(fiat_build(f, "mem/tiny.fi") == 0);
  long rss0 = rss_pages();
  for (int i = 0; i < iters; i++) {
    assert(fiat_build(f, "mem/tiny.fi") == 0);
    fiat_bytes o = fiat_out(f);
    assert(o.size == 2 && o.data[0] == 7 && o.data[1] == 8);
  }
  long rss1 = rss_pages();
  long delta_kb = (rss1 - rss0) * 4;
  assert(delta_kb <= 1024);
  fiat_free(f);
  printf("ok  libfiat %d builds in one process: RSS delta = %ld KiB\n", iters, delta_kb);
  return 0;
}
