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

static const char *integer_type(Reader *r, uint8_t t) {
    if (t == I32) return "i32";
    if (t == I64) return "i64";
    fail(r, "unsupported non-integer type");
    return NULL;
}

static void emit_entry(Reader *r, uint32_t extra) {
    Lower *l = r->lower;
    Validator *v = r->v;
    Types result = frame(r, 0)->sig.out;
    if (result.n != 1) fail(r, "expected one integer result");
    const char *ty = integer_type(r, result.p[0]);
    l->result = result.p[0];
    l->nargs = v->params.n;
    l->params = v->params.p;
    /* Keep all byte offsets in the signed 32-bit displacement range.
     * Bound expansion of compressed local groups in the assembly input. */
    if (l->nargs > 65536 || extra > 65536 - l->nargs)
        fail(r, "integer leaf exceeds 65536 local slots");
    l->locals = l->nargs + extra;
    emit_line(r, "include \"lib/lira-%s.fi\"\ninclude \"lib/wasm-entry.fi\"\n", l->arch);
    emit_line(r, "wl.entry %zu, %s\n", l->locals, ty);
    for (size_t i = 0; i < l->locals; ++i)
        emit_line(r, "wl.local %zu, %s\n", i, integer_type(r, local_at(r, (uint32_t)i)));
    l->active = 1;
}

static void emit_instruction(Reader *r, const struct opcode *op, uint64_t value,
                             Signature block) {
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
    if (r->v->values.n > l->peak) l->peak = r->v->values.n;
    if (op->imm == W_BLOCK) {
        if (block.in.n || block.out.n > 1) fail(r, "unsupported block signature");
        const char *ty = block.out.n ? integer_type(r, block.out.p[0]) : "void";
        emit_line(r, "%s %s\n", name, ty);
    } else if (op->imm == W_ELSE || op->imm == W_END) {
        emit_line(r, "%s\n", name);
    } else if (!strcmp(name, "w.return") || !strcmp(name, "unreachable")) {
        emit_line(r, "%s\n", name);
        l->dead_depth = depth;
    } else if (op->imm == W_LABELS || !strcmp(name, "br")) {
        emit_line(r, "br %" PRIu64 "\n", value);
        l->dead_depth = depth;
    } else if (!strcmp(name, "br_if")) {
        emit_line(r, "br_if %" PRIu64 "\n", value);
    } else if (op->imm == W_I32 || op->imm == W_I64)
        emit_line(r, "%s 0x%" PRIx64 "\n", name, value);
    else if (!strncmp(name, "local.", 6))
        emit_line(r, "%s %" PRIu64 "\n", name, value);
    else if (op->imm == W_NONE &&
             ((!strncmp(name, "i32.", 4) || !strncmp(name, "i64.", 4)) &&
              !strpbrk(op->in, "fFv")))
        emit_line(r, "%s\n", name);
    else if (!strcmp(name, "select") || !strcmp(name, "select.typed"))
        emit_line(r, "select\n");
    else if (!strcmp(name, "nop") || !strcmp(name, "drop"))
        emit_line(r, "%s\n", name);
    else
        fail(r, name);
}
