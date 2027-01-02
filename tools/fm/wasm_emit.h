/* Private to wasm.c. Only rule names and integer literals enter Fiat
 * source. Export names and custom-section bytes stay in the reader. */
#include <inttypes.h>
#include <stdarg.h>
#include <stdio.h>

static void emit_line(Reader *r, const char *fmt, ...) {
    Lower *l = r->lower;
    char line[128];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(line, sizeof line, fmt, ap);
    va_end(ap);
    if (n < 0 || (size_t)n >= sizeof line) fail(r, "assembly line too long");
    if (l->len > SIZE_MAX - (size_t)n - 1) fail(r, "assembly too large");
    while (l->cap <= l->len + (size_t)n)
        l->text = grow(r, l->text, &l->cap, 1);
    memcpy(l->text + l->len, line, (size_t)n + 1);
    l->len += (size_t)n;
}

#include "wasm_cache.h"

/* Keep the two halves of a vector adjacent through Lira control joins,
 * local slots and calls. The validator still sees a single v128. */
static size_t words(Types t) {
    size_t n = t.n;
    for (size_t i = 0; i < t.n; ++i) n += t.p[i] == V128;
    return n;
}

static const char *slot_type(Reader *r, uint8_t t) {
    if (t == I32) return "i32";
    if (t == I64 || t == V128) return "i64";
    if (t == F32) return "f32";
    if (t == F64) return "f64";
    if (t == FUNCREF) return "funcref";
    if (t == EXTERNREF) return "externref";
    fail(r, "unsupported slot type");
    return NULL;
}

static void emit_types(Reader *r, Types types) {
    for (size_t i = 0; i < types.n; ++i) {
        emit_line(r, "wl.push_ty %s\n", slot_type(r, types.p[i]));
        if (types.p[i] == V128) emit_line(r, "wl.push_ty i64\n");
    }
}

static void emit_entry(Reader *r, uint32_t extra) {
    Lower *l = r->lower;
    Validator *v = r->v;
    Types result = frame(r, 0)->sig.out;
    if (result.n > 65536) fail(r, "too many results");
    for (size_t i = 0; i < result.n; ++i) slot_type(r, result.p[i]);
    const char *ty = words(result) == 1 ? slot_type(r, result.p[0]) : "void";
    if (v->params.n > 65536 || extra > 65536 - v->params.n)
        fail(r, "function exceeds 65536 local slots");
    size_t count = v->params.n + extra, locals = 0;
    free(l->local_slots);
    l->local_slots = calloc(count, sizeof *l->local_slots);
    if (count && !l->local_slots) fail(r, "out of memory");
    for (size_t i = 0; i < count; ++i) {
        l->local_slots[i] = locals;
        locals += 1 + (local_at(r, (uint32_t)i) == V128);
    }
    if (locals > 65536) fail(r, "function exceeds 65536 local slots");
    extra = (uint32_t)(locals - words(v->params));
    l->dead_depth = l->body_peak = 0;
    l->extra = extra;
    cache_reset(l);
    if (l->nested) {
        emit_line(r, "wl.fn_begin %u, %zu, %u, %s\n", l->target, words(v->params), extra, ty);
    } else {
        l->results = result.p;
        l->nresults = result.n;
        l->nargs = v->params.n;
        l->params = v->params.p;
        l->locals = locals;
        /* The register rules use one slot per local and live operand.
         * Reject imports (their host shim has no guest instruction stream). */
        l->register_leaf = !strcmp(l->arch, "x64") && locals < 7 &&
            result.n == 1 && *result.p == I32 && !v->globals.n &&
            (!l->module || l->target >= l->module->nimports);
        for (size_t i = 0; l->register_leaf && i < count; ++i)
            if (local_at(r, (uint32_t)i) != I32) l->register_leaf = 0;
        emit_line(r, "include \"lib/lira-%s.fi\"\ninclude \"lib/wasm-selected.fi\"\n", l->arch);
        emit_line(r, "wl.entry %zu, %s, %d\n", locals, ty, l->module != NULL);
        if (l->module) {
            for (size_t i = 0; i < v->globals.n; ++i) {
                const struct global_plan *g = l->module->globals + i;
                emit_line(r, "wl.global %zu, %s\n", g->slot, slot_type(r, g->type));
                if (g->type == V128) emit_line(r, "wl.global %zu, i64\n", g->slot + 1);
            }
        }
    }
    memset(l->local_uses, 0, sizeof l->local_uses);
    l->pin_at = 0;
    l->cache_peak = l->uses_selector = 0;
    l->loop_seen = l->calls_seen = 0;
    l->extra_pins_safe = 1;
    if (l->module && !strcmp(l->arch, "x64")) {
        /* Reserve a byte per register. Only the full body tells us whether
         * every use of this local went through the register cache. */
        l->pin_at = l->len + strlen("wc.pin 0x");
        emit_line(r, "wc.pin 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff\n");
    }
    if (words(result) > 1) emit_line(r, "wl.shape 0, %zu\n", words(result));
    for (size_t i = 0; i < count; ++i) {
        uint8_t t = local_at(r, (uint32_t)i);
        emit_line(r, "wl.local %zu, %s\n", l->local_slots[i], slot_type(r, t));
        if (t == V128) emit_line(r, "wl.local %zu, i64\n", l->local_slots[i] + 1);
    }
    l->active = 1;
}

/* Stack rules audited to leave r8..r10 and XMM9..12 alone. Local
 * accesses outside the cache disqualify that individual slot below. */
static int pin_safe_stack_rule(const char *name) {
    static const char *const safe[] = {
        "br", "br_if", "w.return", "local.set", "local.tee", "global.get",
        "global.set", "select", "memory.fill", "memory.copy", "i32.load8_s",
        "i32.store", "i32.store8", "i32.store16", "i32.eq", "i32.ne",
        "i32.eqz", "i32.gt_s", "i32.lt_s", "i32.ge_s", "i32.le_s",
        "i32.add", "i32.sub", "i32.mul", "i32.or", "i32.shl"
    };
    for (size_t i = 0; i < sizeof safe / sizeof *safe; ++i)
        if (!strcmp(name, safe[i])) return 1;
    return 0;
}

static void select_pin(Lower *l) {
    if (!l->pin_at) return;
    /* A nested body shares the outer ABI save/restore cost across
     * invocations. A count of 255 marks a slot used by a stack rule. */
    /* r10 is free in the restricted integer subset below. r9 and
     * r8 are free only if the operand cache never grows into them.
     * A switch reserves r9 for its selector. */
    int loop = l->loop_seen && l->extra_pins_safe;
    unsigned available[] = {1, loop, loop && !l->uses_selector && l->cache_peak < 5,
                            loop && l->cache_peak < 4, loop, loop, loop, loop};
    for (unsigned reg = 0; reg < sizeof available / sizeof *available; ++reg) {
        if (!available[reg]) continue;
        unsigned best = loop ? 3 : l->nested ? 7 : 31, slot = 255;
        /* MOVD transfers and caller saves cost more than a GPR move. */
        if (loop && l->calls_seen) best = 7;
        if (reg >= 4) best = 15;
        for (unsigned i = 0; i < sizeof l->local_uses; ++i) {
            if (l->local_uses[i] <= best || l->local_uses[i] == 255) continue;
            best = l->local_uses[i];
            slot = i;
        }
        if (slot == 255) break;
        size_t pos = l->pin_at + reg * strlen("0xff, ");
        l->text[pos] = "0123456789abcdef"[slot >> 4];
        l->text[pos + 1] = "0123456789abcdef"[slot & 15];
        l->local_uses[slot] = 0;
        l->pinned = 1;
    }
}

static void emit_host(Reader *r, uint32_t index, Signature sig) {
    const fw_module *m = r->lower->module;
    size_t slot = m->global_words + 2 * (m->nsegments + index);
    if (slot >= INT32_MAX / 8) fail(r, "too many imports");
    emit_line(r, "wl.host %zu, %zu, %zu\n", slot, words(sig.in), words(sig.out));
    emit_types(r, sig.out);
}

static void emit_call(Reader *r, uint32_t index) {
    Function *fn = function_at(r, index);
    const char *ty = words(fn->sig.out) == 1 ? slot_type(r, fn->sig.out.p[0]) : "void";
    const fw_module *m = r->lower->module;
    if (index < m->nimports) {
        emit_host(r, index, fn->sig);
    } else {
        if (!fn->queued) {
            APPEND(r->v->callees, index);
            fn->queued = 1;
        }
        emit_line(r, "wl.invoke %u, %zu, %s\n", index, words(fn->sig.in), ty);
        if (words(fn->sig.out) > 1) emit_types(r, fn->sig.out);
    }
}

/* Only validated function IDs are compared. Guest words never become
 * native pointers. Structurally identical types can have different indices. */
static void emit_indirect(Reader *r, uint32_t type, uint32_t table) {
    Signature sig = type_at(r, type);
    emit_line(r, "wl.dispatch %zu\n", fw_table_slot(r->lower->module, table));
    for (size_t i = 0; i < r->v->funcs.n; ++i) {
        Function fn = r->v->funcs.p[i];
        if (!fn.declared || !same_types(sig.in, fn.sig.in) ||
            !same_types(sig.out, fn.sig.out)) continue;
        emit_line(r, "wl.target %zu\n", i);
        emit_call(r, (uint32_t)i);
        emit_line(r, "wl.next_target\n");
    }
    emit_line(r, "wl.foreign %u, %zu, %zu\n", type, words(sig.in), words(sig.out));
    emit_line(r, "wl.dispatch_end %zu\n", words(sig.in));
    emit_types(r, sig.out);
}

/* Keep the entire function on the regular lowering if any edge needs
 * argument shuffling or any reachable operation lacks a register rule. */
static int register_op(const char *name, Signature block, size_t depth, uint64_t value) {
    if (!strcmp(name, "block") || !strcmp(name, "loop"))
        return !block.in.n && !block.out.n;
    if (!strcmp(name, "br") || !strcmp(name, "br_if"))
        return value < depth - 1; /* Exclude the implicit function result. */
    static const char *const names[] = {
        "finish", "local.get", "local.set", "local.tee", "i32.const",
        "i32.add", "i32.sub", "i32.mul", "i32.and", "i32.or", "i32.xor",
        "i32.eqz", "i32.eq", "i32.load", "i32.store"
    };
    for (size_t i = 0; i < sizeof names / sizeof *names; ++i)
        if (!strcmp(name, names[i])) return 1;
    return 0;
}

static void emit_instruction(Reader *r, const struct opcode *op, uint64_t value,
                             uint32_t second, Signature block, Types vector,
                             unsigned lane, int vector_drop) {
    Lower *l = r->lower;
    const char *name = op->name;
    size_t depth = r->v->frames.n;
    /* Validation has already popped an end frame or opened the else arm.
     * Omit dead instructions until the corresponding join, including
     * nested unreachable blocks whose operands may be polymorphic. */
    if (l->dead_depth) {
        if ((op->imm == W_ELSE && depth == l->dead_depth) ||
            (op->imm == W_END && depth + 1 == l->dead_depth))
            l->dead_depth = 0;
        else
            return;
    }
    size_t height = r->v->values.n + r->v->vectors;
    if (l->register_leaf) {
        if (!strncmp(name, "local.", 6)) {
            size_t slot = l->local_slots[value];
            if (slot < sizeof l->local_uses) l->local_uses[slot] = 255;
        }
        if (!strcmp(name, "loop")) l->has_loop = 1;
        if (l->locals + height > 7 || !register_op(name, block, depth, value))
            l->register_leaf = 0;
    }
    if (height > l->body_peak) l->body_peak = height;
    if (!l->nested) l->peak = l->body_peak;
    if (!l->register_leaf && !strcmp(l->arch, "x64")) {
        int handled = cache_instruction(r, op, value, second);
        if (l->cached > l->cache_peak) l->cache_peak = l->cached;
        /* Only admit loops whose rules never need Lira's t0 scratch.
         * Calls spill volatile pins. Indirect calls reserve the selector. */
        if (l->extra_pins_safe) {
            if (!strcmp(name, "loop")) l->loop_seen = 1;
            if (op->imm == W_LABELS) l->uses_selector = 1;
            if (!strcmp(name, "w.call") || !strcmp(name, "call_indirect")) {
                l->calls_seen = 1;
                if (!strcmp(name, "call_indirect")) l->uses_selector = 1;
            } else if (!handled && op->imm != W_BLOCK && op->imm != W_END && op->imm != W_ELSE &&
                       op->imm != W_LABELS && !pin_safe_stack_rule(name))
                l->extra_pins_safe = 0;
        }
        if (l->module && !strncmp(name, "local.", 6) &&
            local_at(r, (uint32_t)value) == I32) {
            size_t slot = l->local_slots[value];
            if (slot < sizeof l->local_uses) {
                unsigned char *uses = &l->local_uses[slot];
                if (!handled) *uses = 255;
                else if (*uses < 254) ++*uses;
            }
        }
        if (handled) return;
        cache_flush(r);
    }
    if (op >= ops + 0x200) {
        if (!l->simd) {
            if (!l->fp)
                emit_line(r, "include \"lib/wasm-fp-%s.fi\"\ninclude \"lib/wasm-fp.fi\"\n", l->arch);
            const char *suffix = strcmp(l->arch, "x64") ? "-lira" : "";
            emit_line(r, "include \"lib/wasm-simd.fi\"\n");
            emit_line(r, "include \"lib/wasm-simd-int%s.fi\"\n", suffix);
            emit_line(r, "include \"lib/wasm-simd-fp%s.fi\"\n", suffix);
            l->fp = *suffix ? 1 : 3;
            l->simd = 1;
        }
        if (op->imm == W_B16) {
            uint64_t lo = 0, hi = 0;
            for (unsigned i = 0; i < 8; ++i) {
                lo |= (uint64_t)vector.p[i] << (8*i);
                hi |= (uint64_t)vector.p[i+8] << (8*i);
            }
            emit_line(r, "%s 0x%" PRIx64 ", 0x%" PRIx64 "\n", name, lo, hi);
        } else if (op->imm == W_LANE) emit_line(r, "%s %u\n", name, lane);
        else if (op->imm == W_MEM || op->imm == W_MEM_LANE) {
            if (!l->module) fail(r, "memory requires instance");
            emit_line(r, "%s %u, %u\n", name, second, lane);
        } else emit_line(r, "%s\n", name);
        return;
    }
    if (vector_drop) {
        emit_line(r, "drop\ndrop\n");
        return;
    }
    if ((!strcmp(name, "select") || !strcmp(name, "select.typed")) &&
        r->v->values.n && r->v->values.p[r->v->values.n - 1] == V128) {
        emit_line(r, "wl.select128\n");
        return;
    }
    if (op->imm == W_BLOCK) {
        const char *ty = words(block.out) == 1 ? slot_type(r, block.out.p[0]) : "void";
        emit_line(r, "%s %s\n", name, ty);
        if (words(block.in) || words(block.out) > 1)
            emit_line(r, "wl.shape %zu, %zu\n", words(block.in), words(block.out));
    } else if (op->imm == W_ELSE || op->imm == W_END) {
        emit_line(r, "%s\n", name);
        if (op->imm == W_ELSE) emit_types(r, block.in);
        else if (words(block.out) > 1) emit_types(r, block.out);
    } else if (!strcmp(name, "w.return") || !strcmp(name, "unreachable")) {
        emit_line(r, "%s\n", name);
        l->dead_depth = depth;
    } else if (op->imm == W_LABELS || !strcmp(name, "br")) {
        emit_line(r, "br %" PRIu64 "\n", value);
        l->dead_depth = depth;
    } else if (!strcmp(name, "br_if")) {
        emit_line(r, "br_if %" PRIu64 "\n", value);
    } else if (op->imm == W_I32 || op->imm == W_I64 || op->imm == W_B4 || op->imm == W_B8)
        emit_line(r, "%s 0x%" PRIx64 "\n", name, value);
    else if (l->module && op->imm == W_MEM && name[0] != 'v')
        emit_line(r, "%s %" PRIu64 ", %u\n", name, value, second);
    else if (l->module && (!strcmp(name, "memory.size") || !strcmp(name, "memory.grow")))
        emit_line(r, "%s\n", name);
    else if (l->module && !strcmp(name, "memory.copy"))
        emit_line(r, "memory.copy 0, 0\n");
    else if (l->module && !strcmp(name, "memory.fill"))
        emit_line(r, "memory.fill 0\n");
    else if (l->module && (op->imm == W_INIT || op->imm == W_DATA)) {
        uint64_t slot = l->module->global_words + 2 * value;
        if (slot >= INT32_MAX / 8) fail(r, "too many data segments");
        emit_line(r, "%s %" PRIu64 "\n", name, slot);
    } else if (l->module && !strcmp(name, "w.call")) {
        emit_call(r, (uint32_t)value);
    } else if (l->module && !strcmp(name, "call_indirect")) {
        emit_indirect(r, (uint32_t)value, second);
    } else if (!strcmp(name, "ref.func")) {
        emit_line(r, "ref.func %" PRIu64 "\n", value);
    } else if (!strcmp(name, "ref.null")) {
        emit_line(r, "ref.null %s\n", slot_type(r, (uint8_t)value));
    } else if (!strcmp(name, "ref.is_null")) {
        emit_line(r, "ref.is_null\n");
    } else if (l->module && (!strncmp(name, "table.", 6) || !strcmp(name, "elem.drop"))) {
        const fw_module *m = l->module;
        uint32_t i = (uint32_t)value;
        if (!strcmp(name, "table.init"))
            emit_line(r, "table.init %zu, %zu\n", fw_element_slot(m, i), fw_table_slot(m, second));
        else if (!strcmp(name, "table.copy"))
            emit_line(r, "table.copy %zu, %zu\n", fw_table_slot(m, i), fw_table_slot(m, second));
        else if (!strcmp(name, "elem.drop"))
            emit_line(r, "elem.drop %zu\n", fw_element_slot(m, i));
        else if (!strcmp(name, "table.size"))
            emit_line(r, "table.size %zu\n", fw_table_slot(m, i));
        else
            emit_line(r, "%s %zu, %s\n", name, fw_table_slot(m, i), slot_type(r, table_at(r, i)));
    } else if (l->module && !strncmp(name, "global.", 7)) {
        const struct global_plan *g = l->module->globals + value;
        const char *prefix = value < l->module->imported_globals ? "wl.bound_" : "";
        if (g->type == V128 && !strcmp(name, "global.set"))
            emit_line(r, "%s%s %zu\n", prefix, name, g->slot + 1);
        emit_line(r, "%s%s %zu\n", prefix, name, g->slot);
        if (g->type == V128 && !strcmp(name, "global.get"))
            emit_line(r, "%s%s %zu\n", prefix, name, g->slot + 1);
    } else if (!strncmp(name, "local.", 6)) {
        size_t slot = l->local_slots[value];
        if (local_at(r, (uint32_t)value) != V128)
            emit_line(r, "%s %zu\n", name, slot);
        else {
            if (strcmp(name, "local.get"))
                emit_line(r, "local.set %zu\nlocal.set %zu\n", slot + 1, slot);
            if (strcmp(name, "local.set"))
                emit_line(r, "local.get %zu\nlocal.get %zu\n", slot, slot + 1);
        }
    } else if (op->imm == W_NONE &&
             ((!strncmp(name, "i32.", 4) || !strncmp(name, "i64.", 4)) &&
              !strpbrk(op->in, "fFv")))
        emit_line(r, "%s\n", name);
    else if (strstr(name, ".reinterpret_") || !strncmp(name, "i32.trunc_", 10) ||
             !strncmp(name, "i64.trunc_", 10))
        emit_line(r, "%s\n", name);
    else if (op->imm == W_NONE && (!strncmp(name, "f32.", 4) || !strncmp(name, "f64.", 4))) {
        const char *suffix = name + 4;
        if (strcmp(suffix, "abs") && strcmp(suffix, "neg") && strcmp(suffix, "min") &&
            strcmp(suffix, "max") && strcmp(suffix, "copysign") && strncmp(suffix, "convert_", 8)) {
            if (!l->fp) {
                emit_line(r, "include \"lib/wasm-fp-%s.fi\"\ninclude \"lib/wasm-fp.fi\"\n", l->arch);
                l->fp = 1;
            }
            if (!strcmp(suffix, "ceil") || !strcmp(suffix, "floor") ||
                !strcmp(suffix, "trunc") || !strcmp(suffix, "nearest"))
                if (l->fp < 2) l->fp = 2;
        }
        emit_line(r, "%s\n", name);
    }
    else if (!strcmp(name, "select") || !strcmp(name, "select.typed"))
        emit_line(r, "select\n");
    else if (!strcmp(name, "nop") || !strcmp(name, "drop"))
        emit_line(r, "%s\n", name);
    else
        fail(r, name);
}
