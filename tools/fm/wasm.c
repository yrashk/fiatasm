/* WebAssembly Core 2.0, chapter 5. Parse each region within its declared
 * byte limit. Never expand local counts, allocate section sizes or recurse
 * on guest control flow. Opcode and operand forms come from Fiat rules. */
#include "wasm_lower.h"
#include <setjmp.h>
#include <stdlib.h>
#include <string.h>

enum immediate {
    W_NONE, W_BLOCK, W_ELSE, W_END, W_INDEX, W_PAIR, W_LABELS, W_TYPES,
    W_REF, W_ZERO, W_ZEROS, W_INIT, W_DATA, W_MEM, W_MEM_LANE, W_LANE,
    W_I32, W_I64, W_B4, W_B8, W_B16
};

static const struct opcode {
    const char *name;
    enum immediate imm;
    const char *in, *out;
    uint8_t alignment, lanes;
} ops[768] = {
#include "wasm_ops.h"
};

typedef struct Validator Validator;
typedef struct {
    Validator *v;
    Lower *lower;
    uint64_t initial, initial_high;
    uint32_t initial_global;
    const uint8_t *bytes;
    size_t pos, end;
    uint32_t functions, bodies, segments, data_count;
    int has_count;
    uint8_t *can_else;
    size_t capacity;
    const char *error;
    jmp_buf stop;
} Reader;

static void fail(Reader *r, const char *reason) {
    r->error = reason;
    longjmp(r->stop, 1);
}

#include "wasm_check.h"
#include "wasm_emit.h"

static const uint8_t *take(Reader *r, size_t n) {
    if (n > r->end - r->pos) fail(r, "unexpected end of section or function");
    r->pos += n;
    return r->bytes + (r->pos - n);
}

static unsigned byte(Reader *r) { return *take(r, 1); }

/* The last group may have fewer than seven meaningful bits. Its unused
 * bits must all match the sign bit for signed immediates, or be zero. */
static uint64_t leb(Reader *r, unsigned width, int sign) {
    uint64_t value = 0;
    for (unsigned shift = 0; ; shift += 7) {
        unsigned b = byte(r), left = width - shift;
        if (left <= 7) {
            if (b & 128) fail(r, "integer representation too long");
            unsigned mask = (127u << (left - sign)) & 127;
            if ((b & mask) && (!sign || (b & mask) != mask))
                fail(r, "integer too large");
        }
        value |= (uint64_t)(b & 127) << shift;
        if (!(b & 128)) {
            if (sign && (b & 64) && shift + 7 < 64)
                value |= UINT64_MAX << (shift + 7);
            return value;
        }
    }
}

static uint32_t u32(Reader *r) { return (uint32_t)leb(r, 32, 0); }

static size_t enter(Reader *r) {
    size_t outer = r->end;
    uint32_t n = u32(r);
    if (n > outer - r->pos) fail(r, "length out of bounds");
    r->end = r->pos + n;
    return outer;
}

static void leave(Reader *r, size_t outer) {
    if (r->pos != r->end) fail(r, "section size mismatch");
    r->end = outer;
}

static Types name(Reader *r) {
    size_t outer = enter(r);
    Types result = {r->bytes + r->pos, r->end - r->pos};
    while (r->pos < r->end) {
        unsigned b = byte(r);
        if (b < 128) continue;
        if (b < 0xc2 || b > 0xf4) fail(r, "malformed UTF-8 encoding");
        unsigned n = b < 0xe0 ? 1 : b < 0xf0 ? 2 : 3;
        unsigned lo = b == 0xe0 ? 0xa0 : b == 0xf0 ? 0x90 : 0x80;
        unsigned hi = b == 0xed ? 0x9f : b == 0xf4 ? 0x8f : 0xbf;
        if (n > r->end - r->pos) fail(r, "malformed UTF-8 encoding");
        while (n--) {
            b = byte(r);
            if (b < lo || b > hi) fail(r, "malformed UTF-8 encoding");
            lo = 0x80;
            hi = 0xbf;
        }
    }
    leave(r, outer);
    return result;
}

static uint8_t ref_type(Reader *r) {
    unsigned t = byte(r);
    if (t != 0x70 && t != 0x6f) fail(r, "malformed reference type");
    return t;
}

static int is_value(unsigned t) {
    return (t >= 0x7b && t <= 0x7f) || t == 0x70 || t == 0x6f;
}

static uint8_t value_type(Reader *r) {
    uint8_t t = byte(r);
    if (!is_value(t)) fail(r, "malformed value type");
    return t;
}

static Types types(Reader *r) {
    uint32_t n = u32(r);
    Types ts = {r->bytes + r->pos, n};
    for (; n; --n) value_type(r);
    return ts;
}

static void limits(Reader *r, int memory) {
    unsigned flags = (unsigned)leb(r, 1, 0);
    uint32_t min = u32(r);
    uint32_t max = flags ? u32(r) : min;
    if (!r->v) return;
    if (min > max) fail(r, "size minimum must not be greater than maximum");
    if (memory) {
        if (max > 65536) fail(r, "memory size must be at most 65536 pages (4GiB)");
        if (r->v->memory) fail(r, "multiple memories");
        r->v->memory = 1;
        if (r->lower && r->lower->init) {
            r->lower->init->memory_bounded = flags;
            r->lower->init->minimum = (uint64_t)min << 16;
            r->lower->init->maximum = (uint64_t)(flags ? max : 65536) << 16;
        }
    } else if (r->lower && r->lower->init) {
        fw_module *m = r->lower->init;
        m->tables[m->ntables++] = (struct table_plan){
            .minimum = min, .maximum = flags ? max : UINT32_MAX, .bounded = flags
        };
    }
}

static void table(Reader *r) {
    uint8_t t = ref_type(r);
    limits(r, 0);
    if (r->lower && r->lower->init) {
        fw_module *m = r->lower->init;
        m->tables[m->ntables - 1].type = t;
    }
    if (r->v) APPEND(r->v->tables, t);
}

static Global global_type(Reader *r) {
    Global g;
    g.type = value_type(r);
    g.mut = byte(r);
    if (g.mut > 1) fail(r, "malformed mutability");
    return g;
}

static void zero(Reader *r) {
    if (byte(r)) fail(r, "zero byte expected");
}

static void expression(Reader *r) {
    size_t depth = 0;
    for (;;) {
        unsigned code = byte(r);
        if (code == 0xfc || code == 0xfd) {
            uint32_t sub = u32(r);
            if (sub > 255) fail(r, "illegal opcode");
            code = (code - 0xfb) * 256 + sub;
        }
        const struct opcode *op = &ops[code];
        if (!op->name) fail(r, "illegal opcode");
        uint32_t a = 0, b = 0;
        uint64_t bits = 0;
        unsigned lane = 0;
        Types vector = {0};
        Signature block = {0};
        switch (op->imm) {
        case W_BLOCK: {
            const uint8_t *t = take(r, 1);
            if (is_value(*t)) {
                block.out = (Types){t, 1};
            } else if (*t != 0x40) {
                r->pos--;
                uint64_t index = leb(r, 33, 1);
                if (index > UINT32_MAX) fail(r, "malformed block type");
                if (r->v) block = type_at(r, (uint32_t)index);
            }
            if (depth == r->capacity) {
                if (depth > SIZE_MAX / 2) fail(r, "control stack too large");
                size_t cap = depth ? depth * 2 : 32;
                uint8_t *p = realloc(r->can_else, cap);
                if (!p) fail(r, "out of memory");
                r->can_else = p;
                r->capacity = cap;
            }
            r->can_else[depth++] = !strcmp(op->name, "w.if");
            break;
        }
        case W_ELSE:
            if (!depth || !r->can_else[depth - 1]) fail(r, "unexpected else");
            r->can_else[depth - 1] = 0;
            break;
        case W_END:
            if (!depth) {
                if (r->v) close_frame(r, 0);
                return;
            }
            --depth;
            break;
        case W_NONE: break;
        case W_INDEX: a = u32(r); break;
        case W_PAIR: a = u32(r); b = u32(r); break;
        case W_LABELS: {
            uint32_t n = u32(r);
            int emit = r->lower && r->lower->active && !r->lower->dead_depth;
            uint32_t targets[256];
            int table = emit && !strcmp(r->lower->arch, "x64") && n >= 6 && n <= 256;
            if (emit) {
                Lower *l = r->lower;
                if (l->cached) {
                    unsigned reg = l->cache[--l->cached].reg;
                    cache_flush(r);
                    emit_line(r, "wc.selector r%u\n", reg);
                } else {
                    cache_flush(r);
                    emit_line(r, "wl.switch\n");
                }
            }
            if (r->v) pop(r, I32);
            size_t arity = 0;
            for (uint32_t i = 0; ; ++i) {
                a = u32(r);
                if (r->v) {
                    Types target = label(r, a);
                    if (i && target.n != arity) fail(r, "type mismatch");
                    arity = target.n;
                    size_t saved = r->v->values.n;
                    consume(r, target);
                    r->v->values.n = saved;
                }
                if (i == n) break;
                if (table) {
                    targets[i] = a;
                    if (arity || frame(r, a)->height != r->v->values.n) {
                        table = 0;
                        for (uint32_t j = 0; j < i; ++j)
                            emit_line(r, "wl.case %u, %u\n", j, targets[j]);
                    }
                }
                if (emit && !table) emit_line(r, "wl.case %u, %u\n", i, a);
            }
            if (table) {
                emit_line(r, "wc.table %u\n", n);
                for (uint32_t i = 0; i < n; ++i)
                    emit_line(r, "wc.target %u\n", targets[i]);
            }
            break;
        }
        case W_TYPES: vector = types(r); break;
        case W_REF: a = ref_type(r); break;
        case W_ZERO: zero(r); break;
        case W_ZEROS: zero(r); zero(r); break;
        case W_INIT: case W_DATA:
            if (!r->has_count) fail(r, "data count section required");
            a = u32(r);
            if (op->imm == W_INIT) zero(r);
            break;
        case W_MEM: case W_MEM_LANE:
            a = u32(r);
            if (a >= 32) fail(r, "malformed memop flags");
            b = u32(r);
            if (op->imm == W_MEM_LANE) lane = byte(r);
            break;
        case W_LANE: lane = byte(r); break;
        case W_I32: bits = leb(r, 32, 1); break;
        case W_I64: bits = leb(r, 64, 1); break;
        case W_B4: case W_B8: {
            unsigned count = op->imm == W_B4 ? 4 : 8;
            for (unsigned i = 0; i < count; ++i)
                bits |= (uint64_t)byte(r) << (8 * i);
            break;
        }
        case W_B16: vector = (Types){take(r, 16), 16}; break;
        }
        if (r->lower && r->lower->active && (op->imm == W_ELSE || op->imm == W_END))
            block = frame(r, 0)->sig;
        int vector_drop = r->v && !strcmp(op->name, "drop") && r->v->values.n &&
                          r->v->values.p[r->v->values.n - 1] == V128;
        if (r->v) instruction(r, op, a, b, lane, vector, block);
        if (r->lower && r->v->constant) {
            /* Zero denotes null. A function reference holds index + 1. */
            r->initial_global = !strcmp(op->name, "global.get") ? a + 1 : 0;
            r->initial_high = 0;
            if (op->imm == W_B16) {
                r->initial = 0;
                for (unsigned i = 0; i < 8; ++i) {
                    r->initial |= (uint64_t)vector.p[i] << (8*i);
                    r->initial_high |= (uint64_t)vector.p[i+8] << (8*i);
                }
            } else if (!strcmp(op->name, "ref.func")) r->initial = (uint64_t)a + 1;
            else r->initial = op->imm == W_I32 ? (uint32_t)bits : bits;
        }
        if (r->lower && r->lower->active) {
            int literal = op->imm == W_I32 || op->imm == W_I64 ||
                          op->imm == W_B4 || op->imm == W_B8;
            emit_instruction(r, op, literal ? bits : a, b, block, vector, lane, vector_drop);
        }
    }
}

static void constant(Reader *r, uint8_t type) {
    if (r->v) {
        r->v->constant = 1;
        open_frame(r, (Signature){.out = {&type, 1}}, 0, 0);
    }
    expression(r);
    if (r->v) r->v->constant = 0;
}

static void element(Reader *r) {
    uint32_t mode = u32(r);
    if (mode > 7) fail(r, "malformed element segment");
    uint32_t table_index = 0;
    if (!(mode & 1)) {
        if (mode & 2) table_index = u32(r);
        constant(r, I32);
    }
    uint8_t type = FUNCREF;
    if (mode & 3) {
        if (mode & 4) type = ref_type(r);
        else zero(r);
    }
    if (r->v) {
        if (!(mode & 1) && table_at(r, table_index) != type) fail(r, "type mismatch");
        APPEND(r->v->elements, type);
    }
    uint32_t count = u32(r);
    struct element_plan *plan = NULL;
    if (r->lower && r->lower->init) {
        fw_module *m = r->lower->init;
        if (count > r->end - r->pos) fail(r, "length out of bounds");
        plan = &m->elements[m->nelements++];
        plan->table = table_index;
        plan->offset = (uint32_t)r->initial;
        plan->from_global = r->initial_global;
        plan->size = count;
        plan->mode = mode & 3;
        if (count) {
            plan->refs = calloc(count, sizeof *plan->refs);
            if (!plan->refs) fail(r, "out of memory");
        }
    }
    for (uint32_t i = 0; i < count; ++i) {
        if (mode & 4) constant(r, type);
        else {
            uint32_t index = u32(r);
            if (r->v) function_at(r, index)->declared = 1;
            r->initial = (uint64_t)index + 1;
        }
        /* The high bit marks a global initializer until instantiation. */
        if (plan) plan->refs[i] = (mode & 4) && r->initial_global ?
            (UINT64_C(1) << 63) | (r->initial_global - 1) : r->initial;
    }
}

static void data(Reader *r) {
    uint32_t mode = u32(r);
    if (mode > 2) fail(r, "malformed data segment");
    uint32_t memory = mode == 2 ? u32(r) : 0;
    if (mode != 1) {
        if (r->v && (!r->v->memory || memory)) fail(r, "unknown memory");
        constant(r, I32);
    }
    uint32_t n = u32(r);
    const uint8_t *bytes = take(r, n);
    if (r->lower && r->lower->init) {
        fw_module *m = r->lower->init;
        m->segments[m->nsegments++] = (struct segment){
            bytes, (uint32_t)r->initial, n, r->initial_global, mode == 1};
    }
}

static void function_body(Reader *r) {
    size_t offset = r->pos;
    size_t outer = enter(r);
    Validator *v = r->v;
    if (v) {
        if (v->next_body >= v->funcs.n) fail(r, "unexpected function body");
        v->funcs.p[v->next_body].offset = offset;
        Signature sig = v->funcs.p[v->next_body++].sig;
        v->params = sig.in;
        v->locals.n = 0;
        open_frame(r, (Signature){.out = sig.out}, 0, 0);
    }
    uint32_t locals = 0;
    for (uint32_t n = u32(r); n; --n) {
        uint32_t count = u32(r);
        if (count > UINT32_MAX - locals) fail(r, "too many locals");
        locals += count;
        uint8_t t = value_type(r);
        if (v) {
            LocalGroup g = {(uint64_t)locals + v->params.n, t};
            APPEND(v->locals, g);
        }
    }
    Lower *l = r->lower;
    if (l && l->found && v->next_body - 1 == l->target) emit_entry(r, locals);
    expression(r);
    if (l && l->active) {
        cache_flush(r);
        select_pin(l);
        /* Portable SIMD uses two temporary words above the operand stack
         * while applying a scalar operation to an individual lane. */
        size_t scratch = l->simd && strcmp(l->arch, "x64") ? 2 : 0;
        if (l->nested) {
            size_t need = l->extra + l->body_peak + scratch;
            if (need > 131072) fail(r, "callee exceeds stack limit");
            emit_line(r, "wl.callee_end %u, %zu\n", l->target, need);
        } else {
            l->peak += scratch;
            emit_line(r, "wl.exit\n");
        }
        l->active = 0;
        l->finished = 1;
    }
    leave(r, outer);
}

static void function(Reader *r, int imported) {
    uint32_t index = u32(r);
    if (r->v) {
        Function fn = {.sig = type_at(r, index)};
        APPEND(r->v->funcs, fn);
        if (imported) r->v->next_body++;
    }
}

static void global(Reader *r, int imported) {
    Global g = global_type(r);
    if (!imported) constant(r, g.type);
    if (r->lower && r->lower->init) {
        fw_module *m = r->lower->init;
        slot_type(r, g.type);
        struct global_plan *plan = &m->globals[m->nglobals++];
        plan->slot = m->global_words;
        m->global_words += 1 + (g.type == V128);
        plan->type = g.type;
        plan->mut = g.mut;
        if (imported) m->imported_globals++;
        else {
            plan->bits = r->initial;
            plan->high = r->initial_high;
            plan->from_global = r->initial_global;
        }
    }
    if (r->v) {
        APPEND(r->v->globals, g);
        if (imported) r->v->imported_globals++;
    }
}

static void section(Reader *r, unsigned id) {
    if (id == 0) {
        name(r);
        r->pos = r->end;
        return;
    }
    uint32_t n = u32(r);
    if (r->lower && n && id == 9 && !r->lower->module && !r->lower->init)
        fail(r, "element segments require an instance");
    if (r->lower && id == 8 && !r->lower->module && !r->lower->init)
        fail(r, "start requires an instance");
    if (r->lower && n && id == 2 && !r->lower->module && !r->lower->init)
        fail(r, "imports require an instance");
    if (r->lower && n && id == 11 && !r->lower->module && !r->lower->init)
        fail(r, "data segments require an instance");
    if (r->lower && r->lower->init && n &&
        (id == 2 || id == 4 || id == 6 || id == 7 || id == 9 || id == 11)) {
        fw_module *m = r->lower->init;
        if (n > r->end - r->pos) fail(r, "length out of bounds");
        if (id == 2) {
            m->tables = calloc(n, sizeof *m->tables);
            if (!m->tables) fail(r, "out of memory");
            m->globals = calloc(n, sizeof *m->globals);
            if (!m->globals) fail(r, "out of memory");
            m->imports = calloc(n, sizeof *m->imports);
            if (!m->imports) fail(r, "out of memory");
        } else if (id == 4) {
            struct table_plan *plans = calloc(m->ntables + n, sizeof *plans);
            if (!plans) fail(r, "out of memory");
            if (m->ntables) memcpy(plans, m->tables, m->ntables * sizeof *plans);
            free(m->tables);
            m->tables = plans;
        } else if (id == 7) {
            m->exports = calloc(n, sizeof *m->exports);
            if (!m->exports) fail(r, "out of memory");
        } else if (id == 9) {
            m->elements = calloc(n, sizeof *m->elements);
            if (!m->elements) fail(r, "out of memory");
        } else if (id == 6) {
            struct global_plan *plans = calloc(m->nglobals + n, sizeof *plans);
            if (!plans) fail(r, "out of memory");
            if (m->nglobals) memcpy(plans, m->globals, m->nglobals * sizeof *plans);
            free(m->globals);
            m->globals = plans;
        } else {
            m->segments = calloc(n, sizeof *m->segments);
            if (!m->segments) fail(r, "out of memory");
        }
    }
    switch (id) {
    case 3: r->functions = n; break;
    case 8:
        if (r->lower && r->lower->init) {
            r->lower->init->has_start = 1;
            r->lower->init->start = n;
        }
        if (r->v) {
            Signature sig = function_at(r, n)->sig;
            if (sig.in.n || sig.out.n) fail(r, "start function");
        }
        return;
    case 10: r->bodies = n; break;
    case 11: r->segments = n; break;
    case 12:
        r->has_count = 1;
        r->data_count = n;
        return;
    }
    for (; n; --n) {
        switch (id) {
        case 1: {
            if (leb(r, 7, 0) != 0x60) fail(r, "malformed function type");
            Signature sig;
            sig.in = types(r);
            sig.out = types(r);
            if (r->v) APPEND(r->v->types, sig);
            break;
        }
        case 2: {
            Types module = name(r);
            Types field = name(r);
            unsigned kind = byte(r);
            fw_module *m = r->lower ? r->lower->init : NULL;
            struct resource_name source = {module.p, field.p, module.n, field.n};
            switch (kind) {
            case 0:
                function(r, 1);
                if (r->lower && r->lower->init) {
                    fw_module *m = r->lower->init;
                    Signature sig = r->v->funcs.p[m->nimports].sig;
                    for (size_t i = 0; i < sig.in.n; ++i) slot_type(r, sig.in.p[i]);
                    for (size_t i = 0; i < sig.out.n; ++i) slot_type(r, sig.out.p[i]);
                    m->imports[m->nimports++] = (struct host_import){
                        module.p, field.p, sig.in.p, sig.out.p,
                        module.n, field.n, sig.in.n, sig.out.n
                    };
                }
                break;
            case 1:
                table(r);
                if (m) m->tables[m->imported_tables++].source = source;
                break;
            case 2:
                limits(r, 1);
                if (m) m->memory_import = source;
                break;
            case 3:
                global(r, 1);
                if (m) m->globals[m->nglobals - 1].source = source;
                break;
            default: fail(r, "malformed import kind");
            }
            break;
        }
        case 3: function(r, 0); break;
        case 4: table(r); break;
        case 5: limits(r, 1); break;
        case 6: global(r, 0); break;
        case 7: {
            Types field = name(r);
            unsigned kind = byte(r);
            if (kind > 3) fail(r, "malformed export kind");
            uint32_t index = u32(r);
            if (r->v) check_export(r, field, kind, index);
            Lower *l = r->lower;
            if (l && l->init) {
                fw_module *m = l->init;
                m->exports[m->nexports++] = (struct export_plan){field.p, field.n, index, kind};
            }
            if (l && !l->init && !l->found && !kind && field.n == l->field_size &&
                (!field.n || !memcmp(field.p, l->field, field.n))) {
                l->found = 1;
                l->target = index;
            }
            break;
        }
        case 9: element(r); break;
        case 10: function_body(r); break;
        case 11: data(r); break;
        }
    }
}

/* Keep Reader in the caller's frame so its state survives longjmp. */
static void module(Reader *r) {
    if (setjmp(r->stop)) return;
    if (memcmp(take(r, 4), "\0asm", 4)) fail(r, "magic header not detected");
    if (memcmp(take(r, 4), "\1\0\0\0", 4)) fail(r, "unknown binary version");
    unsigned previous = 0;
    while (r->pos < r->end) {
        unsigned id = byte(r);
        if (id > 12) fail(r, "malformed section id");
        /* Data count (12) precedes code (10) and data (11). */
        unsigned order = id == 12 ? 10 : id >= 10 ? id + 1 : id;
        if (id) {
            if (order <= previous) fail(r, "unexpected content after last section");
            previous = order;
        }
        size_t outer = enter(r);
        section(r, id);
        if (id == 7 && r->v) check_exports(r);
        leave(r, outer);
    }
    if (r->functions != r->bodies)
        fail(r, "function and code section have inconsistent lengths");
    if (r->has_count && r->data_count != r->segments)
        fail(r, "data count and data section have inconsistent lengths");
    Lower *l = r->lower;
    if (l && l->module && l->found && l->target < l->module->nimports) {
        /* A start or re-export can name an import with no code body. */
        Signature sig = function_at(r, l->target)->sig;
        r->v->params = sig.in;
        open_frame(r, (Signature){.out = sig.out}, 0, 0);
        emit_entry(r, 0);
        size_t arguments = words(sig.in);
        for (size_t i = 0; i < arguments; ++i)
            emit_line(r, "local.get %zu\n", i);
        emit_host(r, l->target, sig);
        emit_line(r, "wl.exit\n");
        l->peak = words(sig.in) > words(sig.out) ? words(sig.in) : words(sig.out);
        l->finished = 1;
        l->active = 0;
    }
    /* Emit reachable callees once in discovery order. Validation has already
     * established each body boundary. Recursion never recurses in the reader. */
    if (r->lower && r->v->callees.n) {
        Validator *v = r->v;
        r->lower->nested = 1;
        for (size_t i = 0; i < v->callees.n; ++i) {
            uint32_t target = v->callees.p[i];
            r->pos = v->funcs.p[target].offset;
            v->next_body = r->lower->target = target;
            function_body(r);
        }
        r->pos = r->end;
    }
}

static const char *read_module(const uint8_t *bytes, size_t size, size_t *offset, Validator *v, Lower *lower) {
    Reader reader = {.bytes = bytes, .end = size, .v = v, .lower = lower};
    if (!bytes) return "null input";
    module(&reader);
    free(reader.can_else);
    if (offset) *offset = reader.pos;
    return reader.error;
}

const char *fw_decode(const uint8_t *bytes, size_t size, size_t *offset) {
    return read_module(bytes, size, offset, NULL, NULL);
}

const char *fw_validate(const uint8_t *bytes, size_t size, size_t *offset) {
    Validator v = {0};
    const char *result = read_module(bytes, size, offset, &v, NULL);
    release(&v);
    return result;
}

const char *fw_lower(const uint8_t *bytes, size_t size, Lower *lower) {
    const char *result = fw_validate(bytes, size, NULL);
    if (result) return result;
    Validator v = {0};
    result = read_module(bytes, size, NULL, &v, lower);
    free(lower->local_slots);
    release(&v);
    if (!result && !lower->finished) return "unknown function export";
    return result;
}

void fw_module_free(fw_module *m) {
    if (!m) return;
    for (size_t i = 0; i < m->nelements; ++i) free(m->elements[i].refs);
    free(m->elements);
    free(m->types);
    free(m->exports);
    free(m->tables);
    free(m->imports);
    free(m->segments);
    free(m->globals);
    free(m->bytes);
    free(m);
}

const char *fw_module_new(const uint8_t *bytes, size_t size, fw_module **out) {
    if (!out) return "missing module output";
    *out = NULL;
    if (!bytes || !size) return "missing module bytes";
    fw_module *m = calloc(1, sizeof *m);
    if (!m) return "out of memory";
    m->bytes = malloc(size);
    if (!m->bytes) {
        fw_module_free(m);
        return "out of memory";
    }
    memcpy(m->bytes, bytes, size);
    m->size = size;
    Validator v = {0};
    Lower lower = {.init = m};
    const char *error = read_module(m->bytes, size, NULL, &v, &lower);
    if (!error && v.types.n) {
        m->types = calloc(v.types.n, sizeof *m->types);
        if (!m->types) error = "out of memory";
        else for (size_t i = 0; i < v.types.n; ++i) {
            Signature sig = v.types.p[i];
            m->types[m->ntypes++] = (struct signature_plan){
                sig.in.p, sig.out.p, sig.in.n, sig.out.n
            };
        }
    }
    release(&v);
    if (error) fw_module_free(m);
    else *out = m;
    return error;
}
