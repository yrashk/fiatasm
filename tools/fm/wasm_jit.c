/* Linux host for Wasm modules. Compile via libfiat in memory.
 * Guest arguments, locals and operands occupy a fresh bounded frame per call.
 * Code is published only after its mapping transitions from RW to RX. */
#define _GNU_SOURCE
#include "wasm_lower.h"
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#ifdef __x86_64__
#include <xmmintrin.h>
#endif

unsigned fw_abi_version(void) { return FW_ABI_VERSION; }

#ifndef FW_RUNTIME_ONLY
#include "../../include/fiat.h"

static const struct {
    const char *path;
    size_t size;
    const uint8_t *data;
} rules[] = {
#include "wasm_rules.h"
};
#endif

struct registration {
    struct registration *next;
    fw_instance *provider;
    const fw_program *program;
    fw_entry linked;
};

struct fw_instance {
    const fw_module *module;
    uint64_t length;
    int bounded;
    uint64_t *scratch;
    size_t capacity;
    struct registration *references;
    fw_instance *self;
    int (*dispatch)(fw_instance *, uint64_t *, uint64_t, uint32_t);
    uint64_t tag; /* Immediately before state[0], read by ref.func and wl.target. */
    uint64_t state[];
};

struct fw_program {
    const fw_module *module;
    void *code;
    size_t size, slots, locals, nargs;
    size_t nresults, param_count, result_count;
    uint32_t index;
    uint8_t executable, start, fp, indexed, params[];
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

static const char *describe(const Lower *l, fw_program **out) {
    /* One declared tag and up to two physical tags per value. Both
     * signature lengths are bounded by emit_entry before publication. */
    fw_program *p = calloc(1, sizeof *p + 3 * (l->nargs + l->nresults));
    if (!p) return "out of memory";
    p->module = l->module;
    p->start = l->start;
    p->fp = l->fp;
    p->param_count = l->nargs;
    p->result_count = l->nresults;
    if (l->nresults) memcpy(p->params + l->nargs, l->results, l->nresults);
    if (l->nargs) memcpy(p->params, l->params, l->nargs);
    /* Retain the declared signature for indirect calls, followed by
     * one type per physical word for the public invocation ABI. */
    uint8_t *physical = p->params + l->nargs + l->nresults;
    for (size_t i = 0; i < l->nargs + l->nresults; ++i) {
        uint8_t t = p->params[i];
        *physical++ = t;
        if (t == 0x7b) *physical++ = t;
        size_t *n = i < l->nargs ? &p->nargs : &p->nresults;
        *n += 1 + (t == 0x7b);
    }
    p->locals = l->locals;
    p->slots = l->locals + l->peak;
    if (!p->slots) p->slots = 1;
    if (l->nested) p->slots += 131072;
    *out = p;
    return NULL;
}

/* Zero selects the named export, -1 the start, index + 1 a private function.
 * Emitters may change l->target while visiting nested function bodies. */
static void select_target(Lower *l, int64_t target) {
    if (target) {
        l->start = target < 0;
        l->found = 1;
        l->target = l->start ? l->module->start : (uint32_t)(target - 1);
    }
}

static void remember_index(fw_program *p, int64_t target) {
    if (target > 0) {
        p->indexed = 1;
        p->index = (uint32_t)(target - 1);
    }
}

#if defined(__aarch64__)
static const char native_arch[] = "a64";
#elif defined(__riscv) && __riscv_xlen == 64
static const char native_arch[] = "rv64";
#elif defined(__x86_64__)
static const char native_arch[] = "x64";
#else
#error Unsupported Wasm target
#endif

static const char *attach(const fw_module *m, const uint8_t *field, size_t field_size,
                          int64_t target, fw_program **out) {
    if (!out) return "missing program output";
    *out = NULL;
    if (!m || (!field && field_size)) return "missing export";
    if (target < 0 && !m->has_start) return "no start function";
    Lower l = {.module = m, .arch = native_arch, .field = field, .field_size = field_size};
    select_target(&l, target);
    const char *error = fw_lower(m->bytes, m->size, &l);
    if (!error) error = describe(&l, out);
    if (!error) remember_index(*out, target);
    free(l.text);
    return error;
}

const char *fw_attach(const fw_module *m, const uint8_t *field, size_t field_size,
                      fw_program **out) {
    return attach(m, field, field_size, 0, out);
}

const char *fw_attach_start(const fw_module *m, fw_program **out) {
    return attach(m, NULL, 0, -1, out);
}

const char *fw_attach_function(const fw_module *m, uint32_t index, fw_program **out) {
    return attach(m, NULL, 0, (int64_t)index + 1, out);
}

#ifndef FW_RUNTIME_ONLY
static const char *publish(const Lower *l, fiat_bytes image, int execute, fw_program **out) {
    if (image.size <= 0 || !image.data) return "empty native image";
    fw_program *p;
    const char *error = describe(l, &p);
    if (error) return error;
    p->executable = execute;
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
    if (execute) __builtin___clear_cache((char *)p->code, (char *)p->code + p->size);
    *out = p;
    return NULL;
}

static const char *compile(const fw_module *m, const char *arch, const uint8_t *bytes, size_t size,
                           const uint8_t *field,
                           size_t field_size, int execute, int64_t target, fw_program **out) {
    if (!out) return "missing program output";
    *out = NULL;
    if (!field && field_size) return "null export name";
#if !defined(__linux__)
    return "requires Linux";
#endif
    if (!arch || (strcmp(arch, "x64") && strcmp(arch, "a64") && strcmp(arch, "rv64")))
        return "unsupported target";
    Lower l = {.module = m, .arch = arch, .field = field, .field_size = field_size};
    select_target(&l, target);
    const char *error = fw_lower(bytes, size, &l);
    if (!error) {
        fiat *f = fiat_new(NULL);
        if (!f) error = "cannot initialize libfiat";
        else {
            const char *path = "wasm-leaf.fi";
            for (size_t i = 0; i < sizeof rules / sizeof *rules; ++i)
                if (fiat_put(f, rules[i].path, rules[i].data, rules[i].size))
                    error = "cannot load Fiat rules";
            const char *selection = l.register_leaf && l.has_loop
                ? "include \"wasm-reg32.fi\"\n" :
                !strcmp(arch, "x64") ? "include \"wasm-entry.fi\"\ninclude \"wasm-cache-x64.fi\"\n"
#ifndef FW_NO_WASM_PEEPHOLES
                                       "include \"wasm-peephole-x64.fi\"\n"
#endif
                                     : "include \"wasm-entry.fi\"\n";
#ifndef FW_NO_WASM_PEEPHOLES
            /* Amortize the entry save and restore over repeated uses.
             * The unusual value 255 marks a slot used by a stack rule. */
            char pinned[256];
            unsigned best = 31, slot = 0;
            for (unsigned i = 0; i < sizeof l.local_uses; ++i) {
                if (l.local_uses[i] > best && l.local_uses[i] != 255) {
                    best = l.local_uses[i];
                    slot = i;
                }
            }
            if (best >= 32) {
                snprintf(pinned, sizeof pinned, "%slet wc_slot = %u\ninclude \"wasm-pin-x64.fi\"\n", selection, slot);
                selection = pinned;
            }
#endif
            if (fiat_put(f, "lib/wasm-selected.fi", selection, strlen(selection)))
                error = "cannot select Wasm rules";
            if (!error && (fiat_put(f, path, l.text, (int64_t)l.len) || fiat_build(f, path)))
                error = "libfiat rejected Wasm lowering";
            if (!error)
                error = publish(&l, fiat_out(f), execute, out);
            fiat_free(f);
        }
    }
    if (!error) remember_index(*out, target);
    free(l.text);
    return error;
}

const char *fw_compile(const uint8_t *bytes, size_t size, const uint8_t *field,
                       size_t field_size, fw_program **out) {
    return compile(NULL, native_arch, bytes, size, field, field_size, 1, 0, out);
}

const char *fw_aot(const uint8_t *bytes, size_t size, const uint8_t *field,
                   size_t field_size, fw_program **out) {
    return compile(NULL, native_arch, bytes, size, field, field_size, 0, 0, out);
}

const char *fw_aot_for(const char *target, const uint8_t *bytes, size_t size,
                       const uint8_t *field, size_t field_size, fw_program **out) {
    return compile(NULL, target, bytes, size, field, field_size, 0, 0, out);
}

const char *fw_export(const fw_module *m, const uint8_t *field, size_t field_size,
                      fw_program **out) {
    if (!m) return "missing module";
    return compile(m, native_arch, m->bytes, m->size, field, field_size, 1, 0, out);
}

const char *fw_export_aot(const fw_module *m, const uint8_t *field, size_t field_size,
                          fw_program **out) {
    return fw_export_aot_for(m, native_arch, field, field_size, out);
}

const char *fw_export_aot_for(const fw_module *m, const char *target,
                              const uint8_t *field, size_t field_size, fw_program **out) {
    if (!m) return "missing module";
    return compile(m, target, m->bytes, m->size, field, field_size, 0, 0, out);
}

const char *fw_start(const fw_module *m, int executable, fw_program **out) {
    if (!out) return "missing program output";
    *out = NULL;
    if (!m || !m->has_start) return "no start function";
    return compile(m, native_arch, m->bytes, m->size, NULL, 0, !!executable, -1, out);
}

const char *fw_function(const fw_module *m, uint32_t index, int executable, fw_program **out) {
    if (!m) return "missing module";
    return compile(m, native_arch, m->bytes, m->size, NULL, 0, !!executable, (int64_t)index + 1, out);
}

const char *fw_start_aot_for(const fw_module *m, const char *arch, fw_program **out) {
    if (!out) return "missing program output";
    *out = NULL;
    if (!m || !m->has_start) return "no start function";
    return compile(m, arch, m->bytes, m->size, NULL, 0, 0, -1, out);
}

const char *fw_function_aot_for(const fw_module *m, const char *arch,
                                uint32_t index, fw_program **out) {
    if (!m) return "missing module";
    return compile(m, arch, m->bytes, m->size, NULL, 0, 0, (int64_t)index + 1, out);
}

#endif /* FW_RUNTIME_ONLY */

const char *fw_register(fw_instance *caller, fw_instance *provider,
                        const fw_program *p, fw_entry linked) {
    if (!caller || !provider || !p || !p->indexed || provider->module != p->module ||
        p->executable == !!linked) return "invalid function registration";
    struct registration *r = malloc(sizeof *r);
    if (!r) return "out of memory";
    *r = (struct registration){caller->references, provider, p, linked};
    caller->references = r;
    return NULL;
}

static int dispatch(fw_instance *caller, uint64_t *slots, uint64_t ref, uint32_t type) {
    if (type >= caller->module->ntypes) return 19;
    const struct signature_plan *sig = caller->module->types + type;
    for (struct registration *r = caller->references; r; r = r->next) {
        const fw_program *p = r->program;
        if (ref != (r->provider->tag | ((uint64_t)p->index + 1))) continue;
        if (sig->nargs != p->param_count || sig->nresults != p->result_count ||
            (p->param_count && memcmp(sig->params, p->params, p->param_count)) ||
            (p->result_count && memcmp(sig->results, p->params + p->param_count, p->result_count)))
            return 19;
        return fw_invoke_many(r->provider, p, r->linked, slots, p->nargs, slots, p->nresults);
    }
    return 19;
}

void fw_instance_free(fw_instance *instance) {
    if (!instance) return;
    free(instance->scratch);
    while (instance->references) {
        struct registration *r = instance->references;
        instance->references = r->next;
        free(r);
    }
    const fw_module *m = instance->module;
    for (size_t i = m->imported_tables; i < m->ntables; ++i) {
        uint64_t *table = instance->state + 5 + fw_table_slot(m, i);
        if (table[0]) munmap((void *)(uintptr_t)table[0], table[2] * 8);
    }
    for (size_t i = 0; i < m->nelements; ++i)
        free((void *)(uintptr_t)instance->state[5 + fw_element_slot(m, i)]);
    if (instance->state[0] && !m->memory_import.module)
        munmap((void *)(uintptr_t)instance->state[0], instance->state[2]);
    free(instance);
}

uint8_t *fw_instance_memory(fw_instance *instance, size_t *size) {
    if (!instance || !size) return NULL;
    *size = *(uint64_t *)(uintptr_t)instance->state[1];
    return (uint8_t *)(uintptr_t)instance->state[0];
}

int fw_instance_grow(fw_instance *instance, uint32_t delta) {
    if (!instance) return -1;
    uint64_t *length = (uint64_t *)(uintptr_t)instance->state[1];
    uint64_t old = *length;
    uint64_t next = old + ((uint64_t)delta << 16);
    if (next > instance->state[2]) return -1;
    *length = next;
    return (int)(old >> 16);
}

static const struct export_plan *lookup(const fw_module *m, const uint8_t *name, size_t n) {
    for (size_t i = 0; i < m->nexports; ++i) {
        const struct export_plan *e = m->exports + i;
        if (e->size == n && (!n || !memcmp(e->name, name, n))) return e;
    }
    return NULL;
}

static uint64_t *global_slot(const fw_instance *instance, size_t index) {
    uint64_t *slot = (uint64_t *)instance->state + 5 + instance->module->globals[index].slot;
    return index < instance->module->imported_globals ? (uint64_t *)(uintptr_t)*slot : slot;
}

const char *fw_global_get(const fw_instance *instance, const uint8_t *name, size_t n,
                          uint64_t *value) {
    return fw_global_read(instance, name, n, value, 1);
}

const char *fw_global_read(const fw_instance *instance, const uint8_t *name, size_t n,
                           uint64_t *value, size_t capacity) {
    if (!instance || (!name && n) || !value) return "missing global argument";
    const struct export_plan *e = lookup(instance->module, name, n);
    if (!e || e->kind != 3) return "unknown global export";
    size_t nwords = instance->module->globals[e->index].type == 0x7b ? 2 : 1;
    if (capacity < nwords) return "global buffer too small";
    memcpy(value, global_slot(instance, e->index), nwords * sizeof *value);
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

static const char *resolve(const struct resource_name *source, const fw_provider *providers,
                           size_t count, unsigned kind, fw_instance **owner, uint32_t *index,
                           const fw_binding *bindings, size_t nbindings) {
    for (size_t i = 0; i < nbindings; ++i)
        if (matches(source->module, source->module_size, bindings[i].module) &&
            matches(source->field, source->field_size, bindings[i].field))
            return "incompatible import type";
    for (size_t i = 0; i < count; ++i) {
        if (!matches(source->module, source->module_size, providers[i].name)) continue;
        *owner = providers[i].instance;
        if (!*owner) return "missing provider";
        const struct export_plan *e = lookup((*owner)->module, source->field, source->field_size);
        if (!e) break;
        if (e->kind != kind) return "incompatible import type";
        *index = e->index;
        return NULL;
    }
    return "unknown import";
}

static const char *resources(fw_instance *instance, const fw_provider *providers, size_t count,
                             const fw_binding *bindings, size_t nbindings) {
    const fw_module *m = instance->module;
    fw_instance *owner = NULL;
    uint32_t index = 0;
    if (m->memory_import.module) {
        const char *err = resolve(&m->memory_import, providers, count, 2, &owner, &index, bindings, nbindings);
        if (err) return err;
        uint64_t current = *(uint64_t *)(uintptr_t)owner->state[1];
        if (current < m->minimum || (m->memory_bounded &&
            (!owner->bounded || owner->state[2] > m->maximum))) return "incompatible import type";
        instance->bounded = owner->bounded;
        memcpy(instance->state, owner->state, 3 * sizeof(uint64_t));
    } else {
        instance->bounded = m->memory_bounded;
        instance->length = m->minimum;
        instance->state[1] = (uintptr_t)&instance->length;
        instance->state[2] = m->maximum;
    }
    for (size_t i = 0; i < m->nglobals; ++i) {
        const struct global_plan *g = m->globals + i;
        uint64_t *slot = instance->state + 5 + g->slot;
        if (i < m->imported_globals) {
            const char *err = resolve(&g->source, providers, count, 3, &owner, &index, bindings, nbindings);
            if (err) return err;
            const struct global_plan *actual = owner->module->globals + index;
            if (actual->type != g->type || actual->mut != g->mut) return "incompatible import type";
            uint64_t *origin = global_slot(owner, index);
            slot[0] = (uintptr_t)origin;
            if (g->type == 0x7b) slot[1] = (uintptr_t)(origin + 1);
        } else {
            uint64_t *src = g->from_global ? global_slot(instance, g->from_global - 1) : NULL;
            slot[0] = src ? src[0] : g->bits;
            if (g->type == 0x7b) slot[1] = src ? src[1] : g->high;
            if (!g->from_global && g->type == 0x70 && g->bits)
                slot[0] |= instance->tag;
        }
    }
    /* Length cells survive re-export. The following word points at the
     * original definition, whose declared limits govern every import. */
    uint64_t *cells = instance->state + 5 + fw_element_slot(m, m->nelements);
    for (size_t i = 0; i < m->ntables; ++i) {
        const struct table_plan *plan = m->tables + i;
        uint64_t *table = instance->state + 5 + fw_table_slot(m, i);
        if (i < m->imported_tables) {
            const char *err = resolve(&plan->source, providers, count, 1, &owner, &index, bindings, nbindings);
            if (err) return err;
            uint64_t *src = owner->state + 5 + fw_table_slot(owner->module, index);
            uint64_t *cell = (uint64_t *)(uintptr_t)src[1];
            const struct table_plan *def = (const struct table_plan *)(uintptr_t)cell[1];
            if (def->type != plan->type || cell[0] < plan->minimum ||
                (plan->bounded && (!def->bounded || def->maximum > plan->maximum)))
                return "incompatible import type";
            memcpy(table, src, 3 * sizeof *table);
        } else {
            cells[2*i] = plan->minimum;
            cells[2*i + 1] = (uintptr_t)plan;
            table[1] = (uintptr_t)(cells + 2*i);
        }
    }
    for (size_t i = 0; i < m->nelements; ++i)
        instance->state[5 + fw_element_slot(m, i) + 1] = (uintptr_t)(cells + 2*m->ntables + i);
    return NULL;
}

static uint32_t initial_offset(const fw_instance *instance, uint32_t source, uint32_t literal) {
    return source ? (uint32_t)*global_slot(instance, source - 1) : literal;
}

const char *fw_instance_bind(const fw_module *m, const fw_binding *bindings, size_t count,
                               const fw_provider *providers, size_t nproviders,
                               const fw_program *start, fw_entry linked, int *trap, fw_instance **out) {
    const char *error = fw_instance_bind_keep(m, bindings, count, providers, nproviders,
                                               start, linked, trap, out);
    if (error && out && *out) {
        fw_instance_free(*out);
        *out = NULL;
    }
    return error;
}

const char *fw_instance_bind_keep(const fw_module *m, const fw_binding *bindings, size_t count,
                               const fw_provider *providers, size_t nproviders,
                               const fw_program *start, fw_entry linked, int *trap, fw_instance **out) {
    if (trap) *trap = 0;
    if (!out) return "missing instance output";
    *out = NULL;
    if (!m) return "missing module";
    if (m->has_start != (start != NULL)) return "start function mismatch";
    if (start && (!start->start || start->module != m || start->executable == !!linked))
        return "invalid start program";
    if (!start && linked) return "unexpected linked start";
    if (count && !bindings) return "missing bindings";
    if (nproviders && !providers) return "missing providers";
    /* Section counts are u32, so all sums fit in the 64-bit host size. */
    size_t words = 5 + fw_element_slot(m, m->nelements) + 2*m->ntables + m->nelements;
    if (words > INT32_MAX / 8) return "instance too large";
    fw_instance *instance = calloc(1, sizeof *instance + words * 8);
    if (!instance) return "out of memory";
    static uint64_t next_tag;
    uint64_t id = __atomic_add_fetch(&next_tag, 1, __ATOMIC_RELAXED);
    if (id > UINT32_MAX) {
        free(instance);
        return "function reference namespace exhausted";
    }
    instance->self = instance;
    instance->dispatch = dispatch;
    instance->tag = id << 32;
    instance->module = m;
    const char *error = resources(instance, providers, nproviders, bindings, count);
    if (error) {
        free(instance);
        return error;
    }
    /* Active segments are dropped at instantiation. Passive bytes belong
     * to the module, but each instance can drop its own view. */
    uint64_t *data = instance->state + 5 + m->global_words;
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
            const struct host_import *imp = m->imports + i;
            for (size_t j = 0; j < nproviders; ++j) {
                if (!providers[j].instance ||
                    !matches(imp->module, imp->module_size, providers[j].name)) continue;
                const struct export_plan *e = lookup(providers[j].instance->module,
                                                     imp->field, imp->field_size);
                if (e && e->kind) error = "incompatible import type";
            }
            free(instance);
            return error;
        }
    }
    for (size_t i = m->imported_tables; i < m->ntables; ++i) {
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
        table[2] = maximum;
    }
    if (!m->memory_import.module && m->maximum) {
        /* Reserve all possible pages. Linux supplies zero pages on demand.
         * The generated bounds checks use the current visible byte count. */
        void *base = mmap(NULL, m->maximum, PROT_READ | PROT_WRITE,
                          MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (base == MAP_FAILED) {
            fw_instance_free(instance);
            return "cannot reserve linear memory";
        }
        instance->state[0] = (uintptr_t)base;
    }
    /* Core 2.0 initializes elements before data. Check one whole segment
     * at a time. A later trap leaves earlier writes visible to importers. */
    for (size_t i = 0; i < m->nelements; ++i) {
        const struct element_plan *e = &m->elements[i];
        if (!(e->mode & 1)) {
            uint64_t *table = instance->state + 5 + fw_table_slot(m, e->table);
            uint64_t end = (uint64_t)initial_offset(instance, e->from_global, e->offset) + e->size;
            if (end > *(uint64_t *)(uintptr_t)table[1]) {
                if (trap) *trap = 16;
                *out = instance;
                return "out of bounds table access";
            }
        }
        if (!e->size || e->mode == 3) continue;
        uint64_t *dest;
        if (e->mode == 1) {
            uint64_t *view = instance->state + 5 + fw_element_slot(m, i);
            dest = calloc(e->size, sizeof *dest);
            if (!dest) {
                fw_instance_free(instance);
                return "out of memory";
            }
            view[0] = (uintptr_t)dest;
            *(uint64_t *)(uintptr_t)view[1] = e->size;
        } else {
            uint64_t base = instance->state[5 + fw_table_slot(m, e->table)];
            dest = (uint64_t *)(uintptr_t)base + initial_offset(instance, e->from_global, e->offset);
        }
        for (uint32_t j = 0; j < e->size; ++j) {
            uint64_t ref = e->refs[j];
            dest[j] = ref >> 63 ? *global_slot(instance, (uint32_t)ref) :
                      ref ? instance->tag | ref : 0;
        }
    }
    for (size_t i = 0; i < m->nsegments; ++i) {
        const struct segment *seg = &m->segments[i];
        if (!seg->passive) {
            uint32_t offset = initial_offset(instance, seg->from_global, seg->offset);
            if ((uint64_t)offset + seg->size > *(uint64_t *)(uintptr_t)instance->state[1]) {
                if (trap) *trap = 14;
                *out = instance;
                return "out of bounds memory access";
            }
            if (seg->size) memcpy((uint8_t *)(uintptr_t)instance->state[0] + offset, seg->bytes, seg->size);
        }
    }
    if (start) {
        int status = fw_invoke_many(instance, start, linked, NULL, 0, NULL, 0);
        if (status) {
            if (trap) *trap = status;
            *out = instance;
            return "start function failed";
        }
    }
    *out = instance;
    return NULL;
}

const char *fw_instance_start(const fw_module *m, const fw_binding *bindings,
                              size_t count, const fw_program *start, fw_entry linked,
                              int *trap, fw_instance **out) {
    return fw_instance_bind(m, bindings, count, NULL, 0, start, linked, trap, out);
}

const char *fw_instance_import(const fw_module *m, const fw_provider *providers,
                               size_t count, fw_instance **out) {
    return fw_instance_bind(m, NULL, 0, providers, count, NULL, NULL, NULL, out);
}

static int invoke(fw_instance *instance, const fw_program *p, fw_entry linked,
                  const uint64_t *args, size_t nargs, uint64_t *result, size_t capacity) {
    if (!p || (linked ? p->executable : !p->executable) ||
        p->nresults > capacity || (p->nresults && !result) || (!args && nargs) ||
        nargs != p->nargs || p->module != (instance ? instance->module : NULL))
        return -1;
    /* Calls through registered tables and host imports can return to the
     * same instance. Bound nested native entries across the whole thread. */
    static __thread unsigned entries;
    if (entries >= 32) return 15;
    /* An active caller can still be using this instance's frame while a
     * callback reenters it. Give nested calls independent storage. */
    int reusable = instance && !instance->state[3];
    uint64_t *slots;
    if (reusable) {
        if (instance->capacity < p->slots) {
            slots = realloc(instance->scratch, p->slots * sizeof *slots);
            if (!slots) return -2;
            instance->scratch = slots;
            instance->capacity = p->slots;
        }
        slots = instance->scratch;
    } else {
        slots = malloc(p->slots * sizeof *slots);
        if (!slots) return -2;
    }
    /* The validator guarantees that each operand is written before use.
     * Callee prologues zero their own locals. Only the root needs help. */
    memset(slots + nargs, 0, (p->locals - nargs) * sizeof *slots);
    const uint8_t *physical = p->params + p->param_count + p->result_count;
    for (size_t i = 0; i < nargs; ++i)
        slots[i] = (physical[i] == 0x7f || physical[i] == 0x7d) ? (uint32_t)args[i] : args[i];
    int status;
#ifdef __x86_64__
    /* Wasm requires nearest-even, gradual underflow and masked exceptions.
     * Preserve the embedding thread's control and exception flags. */
    unsigned previous = 0;
    if (p->fp) {
        if ((p->fp == 2 && !__builtin_cpu_supports("sse4.1")) ||
            (p->fp == 3 && !__builtin_cpu_supports("sse4.2"))) {
            if (!reusable) free(slots);
            return -3;
        }
        previous = _mm_getcsr();
        _mm_setcsr(0x1f80);
    }
#elif defined(__aarch64__)
    uint64_t fpcr, fpsr;
    __asm__ volatile("mrs %0, fpcr\nmrs %1, fpsr\nmsr fpcr, xzr" : "=r"(fpcr), "=r"(fpsr));
#elif defined(__riscv_flen)
    unsigned fcsr;
    __asm__ volatile("frcsr %0" : "=r"(fcsr));
#endif
    if (instance) {
        uint64_t limit = instance->state[3], depth = instance->state[4];
        ++entries;
        instance->state[3] = (uintptr_t)(slots + p->slots);
        instance->state[4] = 0;
        fw_entry entry = linked;
        if (!entry) memcpy(&entry, &p->code, sizeof entry);
        status = entry(slots, instance->state);
        instance->state[3] = limit;
        instance->state[4] = depth;
        --entries;
    } else {
        int (*entry)(uint64_t *);
        memcpy(&entry, &p->code, sizeof entry);
        status = entry(slots);
    }
#ifdef __x86_64__
    if (p->fp) _mm_setcsr(previous);
#elif defined(__aarch64__)
    __asm__ volatile("msr fpcr, %0\nmsr fpsr, %1" :: "r"(fpcr), "r"(fpsr));
#elif defined(__riscv_flen)
    __asm__ volatile("fscsr %0" :: "r"(fcsr));
#endif
    if (!status) {
        for (size_t i = 0; i < p->nresults; ++i) {
            uint8_t type = physical[p->nargs + i];
            result[i] = (type == 0x7f || type == 0x7d) ? (uint32_t)slots[i] : slots[i];
        }
    }
    if (!reusable) free(slots);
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
