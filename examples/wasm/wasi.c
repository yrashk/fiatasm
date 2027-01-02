/* Minimal WASI Preview 1 host for a trusted command on Linux x86-64.
 *
 *   make build/libfiatwasm.so
 *   cc -std=c99 -Itools/fm examples/wasm/wasi.c -Lbuild -lfiatwasm -o build/wasi
 *   LD_LIBRARY_PATH=build build/wasi guest arg < command.wasm
 *
 * Supply a module up to 1 MiB with an exported _start() and no start section.
 * args_sizes_get and args_get expose only the supplied strings, including
 * "guest" as argv[0] (32 strings, 4096 bytes including NULs).
 * fd_write accepts stdout and stderr, up to 16 vectors
 * per call and 64 KiB total. proc_exit unwinds to the host. No filesystem,
 * environment, guest stdin or other imports. Guest execution has no timeout.
 */
#include "wasm.h"
#include <stdio.h>
#include <string.h>

enum { MAX_ARGS = 32, ARG_BYTES = 4096, MAX_IOV = 16, OUTPUT_BYTES = 65536 };
enum { BADF = 8, FAULT = 21, FBIG = 22, INVAL = 28, IO = 29 };
enum { GUEST_EXIT = 100, HOST_ERROR = 125 };

typedef struct {
    char **args;
    size_t count, bytes, remaining;
    uint32_t exit_code;
} Host;

/* Guest fields are little-endian like the host and can be unaligned. */
static uint32_t get32(const uint8_t *p) {
    uint32_t x;
    memcpy(&x, p, 4);
    return x;
}

static void put32(uint8_t *p, uint32_t x) {
    memcpy(p, &x, 4);
}

static int fits(size_t size, size_t offset, size_t len) {
    return offset <= size && len <= size - offset;
}

/* An errno is a normal guest result. Only proc_exit unwinds the guest. */
static int result(uint64_t *slots, uint32_t code) {
    slots[0] = code;
    return 0;
}

static int args_sizes_get(void *ctx, uint64_t *slots, uint8_t *mem, size_t size) {
    Host *h = ctx;
    size_t count = (uint32_t)slots[0], bytes = (uint32_t)slots[1];
    if (!fits(size, count, 4) || !fits(size, bytes, 4)) return result(slots, FAULT);
    put32(mem + count, (uint32_t)h->count);
    put32(mem + bytes, (uint32_t)h->bytes);
    return result(slots, 0);
}

static int args_get(void *ctx, uint64_t *slots, uint8_t *mem, size_t size) {
    Host *h = ctx;
    size_t table = (uint32_t)slots[0], buf = (uint32_t)slots[1];
    if (!fits(size, table, h->count * 4) || !fits(size, buf, h->bytes))
        return result(slots, FAULT);
    if (table < buf + h->bytes && buf < table + h->count * 4)
        return result(slots, INVAL);
    for (size_t i = 0; i < h->count; ++i) {
        size_t len = strlen(h->args[i]) + 1;
        put32(mem + table + 4*i, (uint32_t)buf);
        memcpy(mem + buf, h->args[i], len);
        buf += len;
    }
    return result(slots, 0);
}

static int fd_write(void *ctx, uint64_t *slots, uint8_t *mem, size_t size) {
    Host *h = ctx;
    uint32_t fd = (uint32_t)slots[0], count = (uint32_t)slots[2];
    size_t table = (uint32_t)slots[1], written = (uint32_t)slots[3];
    if (fd != 1 && fd != 2) return result(slots, BADF);
    if (count > MAX_IOV) return result(slots, INVAL);
    if (!fits(size, table, count * 8) || !fits(size, written, 4))
        return result(slots, FAULT);

    /* Validate every vector before emitting anything. Delay the result
     * store until after all reads, since it can alias an input vector. */
    size_t total = 0;
    for (size_t i = 0; i < count; ++i) {
        const uint8_t *vec = mem + table + 8*i;
        size_t ptr = get32(vec), len = get32(vec + 4);
        if (!fits(size, ptr, len)) return result(slots, FAULT);
        if (len > h->remaining - total) return result(slots, FBIG);
        total += len;
    }
    FILE *stream = fd == 1 ? stdout : stderr;
    for (size_t i = 0; i < count; ++i) {
        const uint8_t *vec = mem + table + 8*i;
        size_t len = get32(vec + 4);
        size_t n = fwrite(mem + get32(vec), 1, len, stream);
        h->remaining -= n;
        if (n != len) return result(slots, IO);
    }
    if (fflush(stream)) return result(slots, IO);
    put32(mem + written, (uint32_t)total);
    return result(slots, 0);
}

static int proc_exit(void *ctx, uint64_t *slots, uint8_t *mem, size_t size) {
    (void)mem;
    (void)size;
    ((Host *)ctx)->exit_code = (uint32_t)slots[0];
    return GUEST_EXIT;
}

int main(int argc, char **argv) {
    Host host = {.args = argv + 1, .count = (size_t)(argc - 1), .remaining = OUTPUT_BYTES};
    if (host.count > MAX_ARGS) return HOST_ERROR;
    for (size_t i = 0; i < host.count; ++i) {
        host.bytes += strlen(host.args[i]) + 1;
        if (host.bytes > ARG_BYTES) return HOST_ERROR;
    }

    static uint8_t wasm[1024 * 1024 + 1];
    size_t len = fread(wasm, 1, sizeof wasm, stdin);
    if (len == sizeof wasm || ferror(stdin)) return HOST_ERROR;

    static const uint8_t i32[] = {0x7f, 0x7f, 0x7f, 0x7f};
    const char *ns = "wasi_snapshot_preview1";
    fw_binding imports[] = {
        {ns, "args_sizes_get", i32, i32, 2, 1, args_sizes_get, &host},
        {ns, "args_get", i32, i32, 2, 1, args_get, &host},
        {ns, "fd_write", i32, i32, 4, 1, fd_write, &host},
        {ns, "proc_exit", i32, NULL, 1, 0, proc_exit, &host},
    };
    fw_module *module = NULL;
    fw_program *program = NULL;
    fw_instance *instance = NULL;
    const char *error = fw_module_new(wasm, len, &module);
    if (!error) error = fw_instance_link(module, imports, sizeof imports / sizeof *imports, &instance);
    if (!error) error = fw_export(module, (const uint8_t *)"_start", 6, &program);
    int code = HOST_ERROR;
    if (error) fprintf(stderr, "%s\n", error);
    else {
        int status = fw_invoke_many(instance, program, NULL, NULL, 0, NULL, 0);
        if (status == GUEST_EXIT) code = (int)(host.exit_code & 255);
        else if (!status) code = 0;
        else fprintf(stderr, "guest status %d\n", status);
    }
    fw_instance_free(instance);
    fw_free(program);
    fw_module_free(module);
    return code;
}
