/* Runtime-only env.dev adapter for the statically linked Fiat Wasm test.
 * Assembly inputs are packed at link time. Keep the result in memory
 * until the guest exits successfully, then send its bytes to the driver. */
#include "../tools/fm/wasm.h"
#include <stdio.h>
#include <string.h>

extern const uint8_t wasm[], wasm_end[], files[];
extern int guest_entry(uint64_t *, uint64_t *);

typedef struct {
    const char *name;
    size_t offset, size;
    int directory;
} File;

static const File inputs[] = {
#include "files.h"
};

/* Resolve relative includes such as src/../lib/std.fi only in the catalog. */
static const File *lookup(const char *path, int directory) {
    char name[4096] = "";
    size_t used = 0;
    if (*path == '/') return NULL;
    while (*path) {
        size_t n = strcspn(path, "/");
        if (n == 2 && !memcmp(path, "..", 2)) {
            if (!used) return NULL;
            while (used && name[used - 1] != '/') --used;
            if (used) --used;
        } else if (n && !(n == 1 && *path == '.')) {
            if (used) name[used++] = '/';
            if (n >= sizeof name - used) return NULL;
            memcpy(name + used, path, n);
            used += n;
        }
        path += n;
        if (*path) ++path;
    }
    name[used] = 0;
    for (size_t i = 0; i < sizeof inputs / sizeof *inputs; ++i)
        if (directory == inputs[i].directory && !strcmp(name, inputs[i].name)) return inputs + i;
    return NULL;
}

enum { EXIT_GUEST = 100, HOST_ERROR = 101, OUTPUT = 3, FIRST_INPUT = 4, NFD = 256 };
typedef struct {
    fw_instance *instance;
    const char *args[3];
    size_t argv[3], heap, count;
    uint64_t exit_code;
    int writing;
    const File *fd[NFD];
    size_t cursor[NFD];
    uint8_t out[65536];
} Device;

static int span(size_t size, uint64_t p, uint64_t n) {
    return p <= size && n <= size - p;
}

static int dev(void *context, uint64_t *slots, uint8_t *mem, size_t size) {
    Device *d = context;
    uint64_t op = slots[0], a = slots[1], b = slots[2], n = slots[3];
    slots[0] = UINT64_MAX; /* Device error, distinct from a host trap. */
    switch (op) {
    case 0: { /* READ */
        if (!span(size, b, n)) return HOST_ERROR;
        if (a == 0) slots[0] = 0;
        if (a >= NFD || !d->fd[a]) break;
        const File *file = d->fd[a];
        size_t left = file->size - d->cursor[a];
        if (n > left) n = left;
        memcpy(mem + b, files + file->offset + d->cursor[a], n);
        d->cursor[a] += n;
        slots[0] = n;
        break;
    }
    case 1: /* WRITE */
        if (!span(size, b, n)) return HOST_ERROR;
        if (a == OUTPUT && d->writing) {
            if (n > sizeof d->out - d->count) return HOST_ERROR;
            memcpy(d->out + d->count, mem + b, n);
            d->count += n;
            slots[0] = n;
        } else if (a == 1 || a == 2) {
            slots[0] = fwrite(mem + b, 1, n, stderr);
        }
        break;
    case 2: /* OPEN */
    case 7: { /* DIR */
        if (a >= size || !memchr(mem + a, 0, size - a < 4096 ? size - a : 4096))
            return HOST_ERROR;
        const char *path = (const char *)mem + a;
        if (op == 2 && b) {
            if (!strcmp(path, d->args[2])) {
                d->writing = 1;
                d->count = 0;
                slots[0] = OUTPUT;
            }
            break;
        }
        const File *file = lookup(path, op == 7);
        if (!file) break;
        if (op == 7) {
            if (file->size > n || !span(size, b, file->size)) break;
            memcpy(mem + b, files + file->offset, file->size);
            slots[0] = file->size;
        } else {
            for (size_t i = FIRST_INPUT; i < NFD; ++i) {
                if (d->fd[i]) continue;
                d->fd[i] = file;
                d->cursor[i] = 0;
                slots[0] = i;
                break;
            }
        }
        break;
    }
    case 3: /* CLOSE */
        if (a < NFD) d->fd[a] = NULL;
        if (a == OUTPUT) d->writing = 0;
        slots[0] = 0;
        break;
    case 4: /* EXIT */
        d->exit_code = a;
        return EXIT_GUEST;
    case 5: /* ARG */
        if (!d->argv[0]) {
            size_t next = 0x2000;
            for (int i = 0; i < 3; ++i) {
                size_t len = strlen(d->args[i]) + 1;
                if (!span(size, next, len)) return HOST_ERROR;
                d->argv[i] = next;
                memcpy(mem + next, d->args[i], len);
                next += len;
            }
        }
        slots[0] = a < 3 ? d->argv[a] : 0;
        break;
    case 6: { /* MEM */
        if (a > (UINT64_C(1) << 32) - d->heap) break;
        size_t end = d->heap + ((a + 4095) & ~UINT64_C(4095));
        if (end > size && fw_instance_grow(d->instance, (end - size + 65535) / 65536) < 0) break;
        slots[0] = d->heap;
        d->heap = end;
        break;
    }
    default:
        return HOST_ERROR;
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc != 3 || fw_abi_version() != FW_ABI_VERSION) return 2;
    Device device = {.args = {"fiat-wasm", argv[1], argv[2]}, .heap = 0x200000};
    uint8_t args[] = {0x7f, 0x7e, 0x7e, 0x7e};
    fw_binding binding = {"env", "dev", args, args + 1, 4, 1, dev, &device};
    fw_module *module = NULL;
    fw_program *program = NULL;
    const char *error = fw_module_new(wasm, (uintptr_t)wasm_end - (uintptr_t)wasm, &module);
    if (!error) error = fw_attach(module, (const uint8_t *)"_start", 6, &program);
    if (!error) error = fw_instance_link(module, &binding, 1, &device.instance);
    int status = error ? HOST_ERROR : fw_linked(device.instance, program, guest_entry, NULL, 0, NULL);
    fw_instance_free(device.instance);
    fw_free(program);
    fw_module_free(module);
    if (error) fprintf(stderr, "%s\n", error);
    if (status != EXIT_GUEST || device.exit_code) {
        fprintf(stderr, "Fiat status %d, exit %llu\n", status, (unsigned long long)device.exit_code);
        return 1;
    }
    return fwrite(device.out, 1, device.count, stdout) != device.count;
}
