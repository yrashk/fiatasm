/* jit.c – In-process JIT using libfiat.a (include/fiat.h).
 *
 * Loads the host ISA library into libfiat's virtual filesystem via `fiat_put`,
 * assembles a native function from an in-memory string (zero syscalls inside
 * libfiat), maps the emitted bytes into an executable page, and invokes it as
 * a C function pointer.
 *
 * Build (from repo root):
 *   make build/libfiat.a
 *   cc -std=c99 -O2 -Wall -Wextra examples/embed-jit/jit.c build/libfiat.a -o build/embed-jit
 *   ./build/embed-jit
 */
#define _DARWIN_C_SOURCE
#define _DEFAULT_SOURCE
#include "../../include/fiat.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#ifdef __APPLE__
#include <libkern/OSCacheControl.h>
#include <pthread.h>
#endif

#if defined(__aarch64__) || defined(__arm64__)
static const char ISA_LIB[] = "lib/a64.fi";
static const char ISA_EXT[] = "lib/gen/a64-ext.fi";
/* AAPCS64: x0 = a, x1 = b -> returns a * 3 + b */
static const char JIT_SRC[] =
    "include \"lib/a64.fi\"\n"
    "add x2, x0, x0\n"
    "add x0, x2, x0\n"
    "add x0, x0, x1\n"
    "ret\n";
#elif defined(__x86_64__)
static const char ISA_LIB[] = "lib/x64.fi";
static const char ISA_EXT[] = "lib/gen/x64-ext.fi";
/* SysV AMD64: rdi = a, rsi = b -> returns a * 3 + b */
static const char JIT_SRC[] =
    "include \"lib/x64.fi\"\n"
    "lea rax, [rdi + rdi*2 + 0]\n"
    "add rax, rsi\n"
    "ret\n";
#else
#error "Unsupported host architecture for embed-jit example"
#endif

typedef int64_t (*jit_fn)(int64_t, int64_t);

static int put_file(fiat *eng, const char *path) {
    FILE *fp = fopen(path, "rb");
    if (!fp) { perror(path); return -1; }
    fseek(fp, 0, SEEK_END);
    long sz = ftell(fp);
    fseek(fp, 0, SEEK_SET);
    char *buf = malloc((size_t)sz);
    if (!buf) { fclose(fp); return -1; }
    size_t got = fread(buf, 1, (size_t)sz, fp);
    fclose(fp);
    int rc = (got == (size_t)sz && fiat_put(eng, path, buf, (int64_t)sz) == 0) ? 0 : -1;
    free(buf);
    return rc;
}

int main(void) {
    fiat *eng = fiat_new(NULL);
    if (!eng) {
        fprintf(stderr, "fiat_new failed\n");
        return 1;
    }

    if (put_file(eng, ISA_LIB) != 0 ||
        put_file(eng, ISA_EXT) != 0 ||
        fiat_put(eng, "jit.fi", JIT_SRC, (int64_t)strlen(JIT_SRC)) != 0 ||
        fiat_build(eng, "jit.fi") != 0) {
        fiat_bytes diag = fiat_diag(eng);
        fprintf(stderr, "assembly failed:\n%.*s\n", (int)diag.size, diag.data);
        fiat_free(eng);
        return 1;
    }

    fiat_bytes code = fiat_out(eng);
    size_t page = 4096;
#ifdef __APPLE__
    void *mem = mmap(NULL, page, PROT_READ | PROT_WRITE | PROT_EXEC,
                     MAP_PRIVATE | MAP_ANONYMOUS | MAP_JIT, -1, 0);
#else
    void *mem = mmap(NULL, page, PROT_READ | PROT_WRITE,
                     MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
#endif
    if (mem == MAP_FAILED) {
        perror("mmap");
        fiat_free(eng);
        return 1;
    }

#ifdef __APPLE__
    pthread_jit_write_protect_np(0);
    memcpy(mem, code.data, (size_t)code.size);
    pthread_jit_write_protect_np(1);
    sys_icache_invalidate(mem, (size_t)code.size);
#else
    memcpy(mem, code.data, (size_t)code.size);
    if (mprotect(mem, page, PROT_READ | PROT_EXEC) != 0) {
        perror("mprotect");
        munmap(mem, page);
        fiat_free(eng);
        return 1;
    }
    __builtin___clear_cache((char *)mem, (char *)mem + code.size);
#endif

    jit_fn fn;
    memcpy(&fn, &mem, sizeof fn);
    int64_t res = fn(14, 5); /* 14 * 3 + 5 = 47 */

    munmap(mem, page);
    fiat_free(eng);

    if (res != 47) {
        fprintf(stderr, "embed-jit mismatch: got %lld, want 47\n", (long long)res);
        return 1;
    }
    printf("embed-jit ok: %lld bytes assembled, fn(14, 5) = %lld\n",
           (long long)code.size, (long long)res);
    return 0;
}
