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

static const char *slot_type(Reader *r, uint8_t t) {
    if (t == I32) return "i32";
    if (t == I64) return "i64";
    if (t == F32) return "f32";
    if (t == F64) return "f64";
    if (t == FUNCREF) return "funcref";
    if (t == EXTERNREF) return "externref";
    fail(r, "unsupported slot type");
    return NULL;
}

static void emit_types(Reader *r, Types types) {
    for (size_t i = 0; i < types.n; ++i)
        emit_line(r, "wl.push_ty %s\n", slot_type(r, types.p[i]));
}

static void emit_entry(Reader *r, uint32_t extra) {
    Lower *l = r->lower;
    Validator *v = r->v;
    Types result = frame(r, 0)->sig.out;
    if (result.n > 65536) fail(r, "too many results");
    for (size_t i = 0; i < result.n; ++i) slot_type(r, result.p[i]);
    const char *ty = result.n == 1 ? slot_type(r, result.p[0]) : "void";
    if (v->params.n > 65536 || extra > 65536 - v->params.n)
        fail(r, "function exceeds 65536 local slots");
    size_t locals = v->params.n + extra;
    l->dead_depth = l->body_peak = 0;
    l->extra = extra;
    if (l->nested) {
        emit_line(r, "wl.fn_begin %u, %zu, %u, %s\n", l->target, v->params.n, extra, ty);
    } else {
        l->results = result.p;
        l->nresults = result.n;
        l->nargs = v->params.n;
        l->params = v->params.p;
        l->locals = locals;
        emit_line(r, "include \"lib/lira-%s.fi\"\ninclude \"lib/wasm-entry.fi\"\n", l->arch);
        emit_line(r, "wl.entry %zu, %s, %d\n", locals, ty, l->module != NULL);
        if (l->module) {
            for (size_t i = 0; i < v->globals.n; ++i)
                emit_line(r, "wl.global %zu, %s\n", i, slot_type(r, v->globals.p[i].type));
        }
    }
    if (result.n > 1) emit_line(r, "wl.shape 0, %zu\n", result.n);
    for (size_t i = 0; i < locals; ++i)
        emit_line(r, "wl.local %zu, %s\n", i, slot_type(r, local_at(r, (uint32_t)i)));
    l->active = 1;
}

static void emit_host(Reader *r, uint32_t index, Signature sig) {
    const fw_module *m = r->lower->module;
    size_t slot = m->nglobals + 2 * (m->nsegments + index);
    if (slot >= INT32_MAX / 8) fail(r, "too many imports");
    emit_line(r, "wl.host %zu, %zu, %zu\n", slot, sig.in.n, sig.out.n);
    emit_types(r, sig.out);
}

static void emit_call(Reader *r, uint32_t index) {
    Function *fn = function_at(r, index);
    const char *ty = fn->sig.out.n == 1 ? slot_type(r, fn->sig.out.p[0]) : "void";
    const fw_module *m = r->lower->module;
    if (index < m->nimports) {
        emit_host(r, index, fn->sig);
    } else {
        if (!fn->queued) {
            APPEND(r->v->callees, index);
            fn->queued = 1;
        }
        emit_line(r, "wl.invoke %u, %zu, %s\n", index, fn->sig.in.n, ty);
        if (fn->sig.out.n > 1) emit_types(r, fn->sig.out);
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
    emit_line(r, "wl.foreign %u, %zu, %zu\n", type, sig.in.n, sig.out.n);
    emit_line(r, "wl.dispatch_end %zu\n", sig.in.n);
    emit_types(r, sig.out);
}

static void emit_instruction(Reader *r, const struct opcode *op, uint64_t value,
                             uint32_t second, Signature block) {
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
    if (r->v->values.n > l->body_peak) l->body_peak = r->v->values.n;
    if (!l->nested) l->peak = l->body_peak;
    if (op->imm == W_BLOCK) {
        const char *ty = block.out.n == 1 ? slot_type(r, block.out.p[0]) : "void";
        emit_line(r, "%s %s\n", name, ty);
        if (block.in.n || block.out.n > 1)
            emit_line(r, "wl.shape %zu, %zu\n", block.in.n, block.out.n);
    } else if (op->imm == W_ELSE || op->imm == W_END) {
        emit_line(r, "%s\n", name);
        if (op->imm == W_ELSE) emit_types(r, block.in);
        else if (block.out.n > 1) emit_types(r, block.out);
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
        uint64_t slot = l->module->nglobals + 2 * value;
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
    } else if (l->module && !strncmp(name, "global.", 7) && value < l->module->imported_globals)
        emit_line(r, "wl.bound_%s %" PRIu64 "\n", name, value);
    else if (!strncmp(name, "local.", 6) || (l->module && !strncmp(name, "global.", 7)))
        emit_line(r, "%s %" PRIu64 "\n", name, value);
    else if (op->imm == W_NONE &&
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
            if (strcmp(l->arch, "x64")) fail(r, "target has no scalar float backend");
            if (!l->fp) {
                emit_line(r, "include \"lib/wasm-fp-x64.fi\"\ninclude \"lib/wasm-fp.fi\"\n");
                l->fp = 1;
            }
            if (!strcmp(suffix, "ceil") || !strcmp(suffix, "floor") ||
                !strcmp(suffix, "trunc") || !strcmp(suffix, "nearest"))
                l->fp = 2;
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
