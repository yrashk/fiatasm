/* SysV AMD64 host for Wasm integer leaves. Compile via libfiat in memory.
 * Guest arguments, locals and operands occupy a fresh bounded frame per call.
 * Code is published only after its mapping transitions from RW to RX. */
#define _GNU_SOURCE
#include "wasm_lower.h"
#include "../../include/fiat.h"
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

static const struct {
    const char *path;
    size_t size;
    const uint8_t *data;
} rules[] = {
#include "wasm_rules.h"
};

struct fw_program {
    void *code;
    size_t size, slots, nargs;
    uint8_t executable, result, params[];
};

void fw_free(fw_program *p) {
    if (!p) return;
    if (p->code) munmap(p->code, p->size);
    free(p);
}

const uint8_t *fw_image(const fw_program *p, size_t *size, size_t *slots) {
    if (!p || !size || !slots) return NULL;
    *size = p->size;
    *slots = p->slots;
    return p->code;
}

static const char *publish(const Lower *l, fiat_bytes image, int execute, fw_program **out) {
    if (image.size <= 0 || !image.data) return "empty native image";
    fw_program *p = calloc(1, sizeof *p + l->nargs);
    if (!p) return "out of memory";
    p->executable = execute;
    p->nargs = l->nargs;
    p->result = l->result;
    if (l->nargs) memcpy(p->params, l->params, l->nargs);
    p->slots = l->locals + l->peak;
    if (!p->slots) p->slots = 1;
    p->size = (size_t)image.size;
    p->code = mmap(NULL, p->size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p->code == MAP_FAILED) {
        free(p);
        return "cannot allocate code";
    }
    memcpy(p->code, image.data, p->size);
    if (mprotect(p->code, p->size, PROT_READ | (execute ? PROT_EXEC : 0))) {
        fw_free(p);
        return "cannot set image permissions";
    }
    *out = p;
    return NULL;
}

static const char *compile(const char *arch, const uint8_t *bytes, size_t size,
                           const uint8_t *field,
                           size_t field_size, int execute, fw_program **out) {
    if (!out) return "missing program output";
    *out = NULL;
    if (!field && field_size) return "null export name";
#if !defined(__x86_64__) || !defined(__linux__)
    return "requires Linux x86-64";
#endif
    if (!arch || (strcmp(arch, "x64") && strcmp(arch, "a64") && strcmp(arch, "rv64")))
        return "unsupported target";
    Lower l = {.arch = arch, .field = field, .field_size = field_size};
    const char *error = fw_lower(bytes, size, &l);
    if (!error) {
        fiat *f = fiat_new(NULL);
        if (!f) error = "cannot initialize libfiat";
        else {
            const char *path = "wasm-leaf.fi";
            for (size_t i = 0; i < sizeof rules / sizeof *rules; ++i)
                if (fiat_put(f, rules[i].path, rules[i].data, rules[i].size))
                    error = "cannot load Fiat rules";
            if (!error && (fiat_put(f, path, l.text, (int64_t)l.len) || fiat_build(f, path)))
                error = "libfiat rejected Wasm lowering";
            if (!error)
                error = publish(&l, fiat_out(f), execute, out);
            fiat_free(f);
        }
    }
    free(l.text);
    return error;
}

const char *fw_compile(const uint8_t *bytes, size_t size, const uint8_t *field,
                       size_t field_size, fw_program **out) {
    return compile("x64", bytes, size, field, field_size, 1, out);
}

const char *fw_aot(const uint8_t *bytes, size_t size, const uint8_t *field,
                   size_t field_size, fw_program **out) {
    return compile("x64", bytes, size, field, field_size, 0, out);
}

const char *fw_aot_for(const char *target, const uint8_t *bytes, size_t size,
                       const uint8_t *field, size_t field_size, fw_program **out) {
    return compile(target, bytes, size, field, field_size, 0, out);
}

int fw_call(const fw_program *p, const uint64_t *args, size_t nargs, uint64_t *result) {
    if (!p || !p->executable || !result || (!args && nargs) || nargs != p->nargs) return -1;
    uint64_t *slots = calloc(p->slots, sizeof *slots);
    if (!slots) return -2;
    for (size_t i = 0; i < nargs; ++i)
        slots[i] = p->params[i] == 0x7f ? (uint32_t)args[i] : args[i];
    typedef int (*Entry)(uint64_t *);
    Entry entry;
    memcpy(&entry, &p->code, sizeof entry);
    int status = entry(slots);
    if (!status) *result = p->result == 0x7f ? (uint32_t)slots[0] : slots[0];
    free(slots);
    return status;
}
