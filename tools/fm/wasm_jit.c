/* SysV AMD64 host for Wasm integer leaves. Compile via libfiat in memory.
 * Guest arguments, locals and operands occupy a fresh bounded frame per call.
 * Code is published only after its mapping transitions from RW to RX. */
#define _GNU_SOURCE
#include "wasm_lower.h"
#include "../../include/fiat.h"
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#ifdef __x86_64__
#include <xmmintrin.h>
#endif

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
    uint8_t executable, start, fp, params[];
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
    p->start = l->start;
    p->fp = l->fp;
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
                           size_t field_size, int execute, int start, fw_program **out) {
    if (!out) return "missing program output";
    *out = NULL;
    if (!field && field_size) return "null export name";
#if !defined(__x86_64__) || !defined(__linux__)
    return "requires Linux x86-64";
#endif
    if (!arch || (strcmp(arch, "x64") && strcmp(arch, "a64") && strcmp(arch, "rv64")))
        return "unsupported target";
    Lower l = {.module = m, .arch = arch, .field = field, .field_size = field_size};
    if (start) {
        l.start = l.found = 1;
        l.target = m->start;
    }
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
    return compile(NULL, "x64", bytes, size, field, field_size, 1, 0, out);
}

const char *fw_aot(const uint8_t *bytes, size_t size, const uint8_t *field,
                   size_t field_size, fw_program **out) {
    return compile(NULL, "x64", bytes, size, field, field_size, 0, 0, out);
}

const char *fw_aot_for(const char *target, const uint8_t *bytes, size_t size,
                       const uint8_t *field, size_t field_size, fw_program **out) {
    return compile(NULL, target, bytes, size, field, field_size, 0, 0, out);
}

const char *fw_export(const fw_module *m, const uint8_t *field, size_t field_size,
                      fw_program **out) {
    if (!m) return "missing module";
    return compile(m, "x64", m->bytes, m->size, field, field_size, 1, 0, out);
}

const char *fw_export_aot(const fw_module *m, const uint8_t *field, size_t field_size,
                          fw_program **out) {
    if (!m) return "missing module";
    return compile(m, "x64", m->bytes, m->size, field, field_size, 0, 0, out);
}

const char *fw_start(const fw_module *m, int executable, fw_program **out) {
    if (!out) return "missing program output";
    *out = NULL;
    if (!m || !m->has_start) return "no start function";
    return compile(m, "x64", m->bytes, m->size, NULL, 0, !!executable, 1, out);
}

void fw_instance_free(fw_instance *instance) {
    if (!instance) return;
    const fw_module *m = instance->module;
    for (size_t i = 0; i < m->ntables; ++i) {
        uint64_t *table = instance->state + 5 + fw_table_slot(m, i);
        if (table[0]) munmap((void *)(uintptr_t)table[0], table[2] * 8);
    }
    if (instance->state[0])
        munmap((void *)(uintptr_t)instance->state[0], instance->state[2]);
    free(instance);
}

uint8_t *fw_instance_memory(fw_instance *instance, size_t *size) {
    if (!instance || !size) return NULL;
    *size = instance->state[1];
    return (uint8_t *)(uintptr_t)instance->state[0];
}

int fw_instance_grow(fw_instance *instance, uint32_t delta) {
    if (!instance) return -1;
    uint64_t old = instance->state[1];
    uint64_t next = old + ((uint64_t)delta << 16);
    if (next > instance->state[2]) return -1;
    instance->state[1] = next;
    return (int)(old >> 16);
}

static const struct export_plan *lookup(const fw_module *m, const uint8_t *name, size_t n) {
    for (size_t i = 0; i < m->nexports; ++i) {
        const struct export_plan *e = m->exports + i;
        if (e->size == n && (!n || !memcmp(e->name, name, n))) return e;
    }
    return NULL;
}

const char *fw_global_get(const fw_instance *instance, const uint8_t *name, size_t n,
                          uint64_t *value) {
    if (!instance || (!name && n) || !value) return "missing global argument";
    const struct export_plan *e = lookup(instance->module, name, n);
    if (!e || e->kind != 3) return "unknown global export";
    *value = instance->state[5 + e->index];
    return NULL;
}

static int matches(const uint8_t *bytes, size_t size, const char *name) {
    return name && strlen(name) == size && !memcmp(bytes, name, size);
}

static const char *bind_import(const struct host_import *imp, const fw_binding *bindings,
                               size_t count, uint64_t *slots) {
    for (size_t i = 0; i < count; ++i) {
        const fw_binding *b = &bindings[i];
        if (!matches(imp->module, imp->module_size, b->module) ||
            !matches(imp->field, imp->field_size, b->field)) continue;
        if (!b->call || b->nargs != imp->nargs || b->nresults != imp->nresults ||
            (b->nargs && (!b->params || memcmp(b->params, imp->params, b->nargs))) ||
            (b->nresults && (!b->results || memcmp(b->results, imp->results, b->nresults))))
            return "incompatible import type";
        memcpy(slots, &b->call, sizeof b->call);
        slots[1] = (uintptr_t)b->context;
        return NULL;
    }
    return "unknown import";
}

const char *fw_instance_new(const fw_module *m, fw_instance **out) {
    return fw_instance_link(m, NULL, 0, out);
}

const char *fw_instance_link(const fw_module *m, const fw_binding *bindings,
                             size_t count, fw_instance **out) {
    return fw_instance_start(m, bindings, count, NULL, NULL, NULL, out);
}

const char *fw_instance_start(const fw_module *m, const fw_binding *bindings,
                              size_t count, const fw_program *start, fw_entry linked,
                              int *trap, fw_instance **out) {
    if (trap) *trap = 0;
    if (!out) return "missing instance output";
    *out = NULL;
    if (!m) return "missing module";
    if (m->has_start != (start != NULL)) return "start function mismatch";
    if (start && (!start->start || start->module != m || start->executable == !!linked))
        return "invalid start program";
    if (!start && linked) return "unexpected linked start";
    if (count && !bindings) return "missing bindings";
    for (size_t i = 0; i < m->nelements; ++i) {
        const struct element_plan *e = &m->elements[i];
        if (!(e->mode & 1) && (uint64_t)e->offset + e->size > m->tables[e->table].minimum)
            return "out of bounds table access";
    }
    for (size_t i = 0; i < m->nsegments; ++i) {
        const struct segment *seg = &m->segments[i];
        if (!seg->passive && (uint64_t)seg->offset + seg->size > m->minimum)
            return "out of bounds memory access";
    }
    /* Section counts are u32, so all sums fit in the 64-bit host size. */
    size_t words = 5 + fw_element_slot(m, m->nelements);
    if (words > INT32_MAX / 8) return "instance too large";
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
    for (size_t i = 0; i < m->nimports; ++i) {
        const char *error = bind_import(m->imports + i, bindings, count,
                                        data + 2 * (m->nsegments + i));
        if (error) {
            free(instance);
            return error;
        }
    }
    for (size_t i = 0; i < m->ntables; ++i) {
        uint64_t *table = instance->state + 5 + fw_table_slot(m, i);
        const struct table_plan *plan = &m->tables[i];
        if (!plan->maximum) continue;
        /* Limit growth before a non-null fill can touch billions of slots. */
        uint32_t maximum = plan->maximum > (1u << 24) ? (1u << 24) : plan->maximum;
        if (plan->minimum > maximum) {
            fw_instance_free(instance);
            return "table exceeds instance limit";
        }
        size_t bytes = (size_t)maximum * 8;
        void *base = mmap(NULL, bytes, PROT_READ | PROT_WRITE,
                          MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
        if (base == MAP_FAILED) {
            fw_instance_free(instance);
            return "cannot reserve table";
        }
        table[0] = (uintptr_t)base;
        table[1] = plan->minimum;
        table[2] = maximum;
    }
    for (size_t i = 0; i < m->nelements; ++i) {
        const struct element_plan *e = &m->elements[i];
        if (e->mode == 1) {
            uint64_t *view = instance->state + 5 + fw_element_slot(m, i);
            view[0] = (uintptr_t)e->refs;
            view[1] = e->size;
        } else if (!(e->mode & 1) && e->size) {
            uint64_t base = instance->state[5 + fw_table_slot(m, e->table)];
            memcpy((uint64_t *)(uintptr_t)base + e->offset, e->refs, (size_t)e->size * 8);
        }
    }
    if (m->maximum) {
        /* Reserve all possible pages. Linux supplies zero pages on demand.
         * The generated bounds checks use the current visible byte count. */
        void *base = mmap(NULL, m->maximum, PROT_READ | PROT_WRITE,
                          MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (base == MAP_FAILED) {
            fw_instance_free(instance);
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
    if (start) {
        int status = fw_invoke_many(instance, start, linked, NULL, 0, NULL, 0);
        if (status) {
            if (trap) *trap = status;
            fw_instance_free(instance);
            return "start function failed";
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
#ifdef __x86_64__
    /* Wasm requires nearest-even, gradual underflow and masked exceptions.
     * Preserve the embedding thread's control and exception flags. */
    unsigned previous = 0;
    if (p->fp) {
        if (p->fp == 2 && !__builtin_cpu_supports("sse4.1")) {
            free(slots);
            return -3;
        }
        previous = _mm_getcsr();
        _mm_setcsr(0x1f80);
    }
#endif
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
#ifdef __x86_64__
    if (p->fp) _mm_setcsr(previous);
#endif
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
