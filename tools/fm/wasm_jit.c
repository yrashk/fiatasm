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

struct fw_instance {
    const fw_module *module;
    uint64_t state[];
};

struct fw_program {
    const fw_module *module;
    void *code;
    size_t size, slots, nargs;
    size_t nresults;
    uint8_t executable, params[];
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
    fw_program *p = calloc(1, sizeof *p + l->nargs + l->nresults);
    if (!p) return "out of memory";
    p->module = l->module;
    p->executable = execute;
    p->nargs = l->nargs;
    p->nresults = l->nresults;
    if (l->nresults) memcpy(p->params + l->nargs, l->results, l->nresults);
    if (l->nargs) memcpy(p->params, l->params, l->nargs);
    p->slots = l->locals + l->peak;
    if (!p->slots) p->slots = 1;
    if (l->nested) p->slots += 131072;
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

static const char *compile(const fw_module *m, const char *arch, const uint8_t *bytes, size_t size,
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
    Lower l = {.module = m, .arch = arch, .field = field, .field_size = field_size};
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
    return compile(NULL, "x64", bytes, size, field, field_size, 1, out);
}

const char *fw_aot(const uint8_t *bytes, size_t size, const uint8_t *field,
                   size_t field_size, fw_program **out) {
    return compile(NULL, "x64", bytes, size, field, field_size, 0, out);
}

const char *fw_aot_for(const char *target, const uint8_t *bytes, size_t size,
                       const uint8_t *field, size_t field_size, fw_program **out) {
    return compile(NULL, target, bytes, size, field, field_size, 0, out);
}

const char *fw_export(const fw_module *m, const uint8_t *field, size_t field_size,
                      fw_program **out) {
    if (!m) return "missing module";
    return compile(m, "x64", m->bytes, m->size, field, field_size, 1, out);
}

const char *fw_export_aot(const fw_module *m, const uint8_t *field, size_t field_size,
                          fw_program **out) {
    if (!m) return "missing module";
    return compile(m, "x64", m->bytes, m->size, field, field_size, 0, out);
}

void fw_instance_free(fw_instance *instance) {
    if (!instance) return;
    if (instance->state[0])
        munmap((void *)(uintptr_t)instance->state[0], instance->state[2]);
    free(instance);
}

const char *fw_instance_new(const fw_module *m, fw_instance **out) {
    if (!out) return "missing instance output";
    *out = NULL;
    if (!m) return "missing module";
    for (size_t i = 0; i < m->nsegments; ++i) {
        const struct segment *seg = &m->segments[i];
        if (!seg->passive && (uint64_t)seg->offset + seg->size > m->minimum)
            return "out of bounds memory access";
    }
    size_t limit = (SIZE_MAX - sizeof(fw_instance)) / 8 - 5;
    if (m->nglobals > limit || m->nsegments > (limit - m->nglobals) / 2)
        return "instance too large";
    size_t words = 5 + m->nglobals + 2 * m->nsegments;
    fw_instance *instance = calloc(1, sizeof *instance + words * 8);
    if (!instance) return "out of memory";
    instance->module = m;
    if (m->nglobals) memcpy(instance->state + 5, m->globals, m->nglobals * 8);
    /* Active segments are dropped at instantiation. Passive bytes belong
     * to the module, but each instance can drop its own view. */
    uint64_t *data = instance->state + 5 + m->nglobals;
    for (size_t i = 0; i < m->nsegments; ++i) {
        const struct segment *seg = &m->segments[i];
        if (seg->passive) {
            data[2*i] = (uintptr_t)seg->bytes;
            data[2*i + 1] = seg->size;
        }
    }
    if (m->maximum) {
        /* Reserve all possible pages. Linux supplies zero pages on demand.
         * The generated bounds checks use the current visible byte count. */
        void *base = mmap(NULL, m->maximum, PROT_READ | PROT_WRITE,
                          MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (base == MAP_FAILED) {
            free(instance);
            return "cannot reserve linear memory";
        }
        instance->state[0] = (uintptr_t)base;
        instance->state[1] = m->minimum;
        instance->state[2] = m->maximum;
        for (size_t i = 0; i < m->nsegments; ++i) {
            const struct segment *seg = &m->segments[i];
            if (!seg->passive) memcpy((uint8_t *)base + seg->offset, seg->bytes, seg->size);
        }
    }
    *out = instance;
    return NULL;
}

static int invoke(fw_instance *instance, const fw_program *p, fw_entry linked,
                  const uint64_t *args, size_t nargs, uint64_t *result, size_t capacity) {
    if (!p || (linked ? p->executable : !p->executable) ||
        p->nresults > capacity || (p->nresults && !result) || (!args && nargs) ||
        nargs != p->nargs || p->module != (instance ? instance->module : NULL))
        return -1;
    uint64_t *slots = calloc(p->slots, sizeof *slots);
    if (!slots) return -2;
    for (size_t i = 0; i < nargs; ++i)
        slots[i] = (p->params[i] == 0x7f || p->params[i] == 0x7d) ? (uint32_t)args[i] : args[i];
    int status;
    if (instance) {
        instance->state[3] = (uintptr_t)(slots + p->slots);
        instance->state[4] = 0;
        fw_entry entry = linked;
        if (!entry) memcpy(&entry, &p->code, sizeof entry);
        status = entry(slots, instance->state);
        instance->state[3] = 0;
    } else {
        int (*entry)(uint64_t *);
        memcpy(&entry, &p->code, sizeof entry);
        status = entry(slots);
    }
    if (!status) {
        for (size_t i = 0; i < p->nresults; ++i) {
            uint8_t type = p->params[p->nargs + i];
            result[i] = (type == 0x7f || type == 0x7d) ? (uint32_t)slots[i] : slots[i];
        }
    }
    free(slots);
    return status;
}

int fw_invoke_many(fw_instance *instance, const fw_program *p, fw_entry linked,
                   const uint64_t *args, size_t nargs, uint64_t *results, size_t capacity) {
    if (linked && !instance) return -1;
    return invoke(instance, p, linked, args, nargs, results, capacity);
}

int fw_linked(fw_instance *instance, const fw_program *p, fw_entry linked,
              const uint64_t *args, size_t nargs, uint64_t *result) {
    if (!instance || !linked) return -1;
    return invoke(instance, p, linked, args, nargs, result, 1);
}

int fw_invoke(fw_instance *instance, const fw_program *p, const uint64_t *args,
              size_t nargs, uint64_t *result) {
    return invoke(instance, p, NULL, args, nargs, result, 1);
}

int fw_call(const fw_program *p, const uint64_t *args, size_t nargs, uint64_t *result) {
    return fw_invoke(NULL, p, args, nargs, result);
}
