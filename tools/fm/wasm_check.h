/* Private to wasm.c. Core 2.0 chapter 3 and appendix A.3 validation.
 * Type vectors borrow the module's bytes. Local groups stay compressed.
 * All allocations belong to the validator, including on parse failure. */
typedef struct { const uint8_t *p; size_t n; } Types;
typedef struct { Types in, out; } Signature;
typedef struct { Signature sig; int declared, queued; size_t offset; } Function;
typedef struct { uint64_t end; uint8_t type; } LocalGroup;
typedef struct { uint8_t type, mut; } Global;
typedef struct {
    Signature sig;
    size_t height;
    int loop, needs_else, dead;
} Control;

enum { ANY = 0, I32 = 0x7f, I64 = 0x7e, F32 = 0x7d, F64 = 0x7c,
       V128 = 0x7b, FUNCREF = 0x70, EXTERNREF = 0x6f };

#define VECTOR(T) struct { T *p; size_t n, cap; }
struct Validator {
    VECTOR(Signature) types;
    VECTOR(Function) funcs;
    VECTOR(uint32_t) callees;
    VECTOR(uint8_t) tables, elements, values;
    VECTOR(Global) globals;
    VECTOR(LocalGroup) locals;
    VECTOR(Control) frames;
    VECTOR(Types) exports;
    size_t imported_globals, next_body, vectors;
    int memory, constant;
    Types params;
};

static void release(Validator *v) {
    free(v->types.p);
    free(v->funcs.p);
    free(v->callees.p);
    free(v->tables.p);
    free(v->elements.p);
    free(v->globals.p);
    free(v->locals.p);
    free(v->frames.p);
    free(v->values.p);
    free(v->exports.p);
}

static void *grow(Reader *r, void *p, size_t *cap, size_t stride) {
    if (*cap > SIZE_MAX / 2 / stride) fail(r, "validation stack too large");
    size_t n = *cap ? *cap * 2 : 16;
    void *q = realloc(p, n * stride);
    if (!q) fail(r, "out of memory");
    *cap = n;
    return q;
}

#define APPEND(vec, item) do { \
    if ((vec).n == (vec).cap) \
        (vec).p = grow(r, (vec).p, &(vec).cap, sizeof *(vec).p); \
    (vec).p[(vec).n++] = (item); \
} while (0)

static Signature type_at(Reader *r, uint32_t i) {
    if (i >= r->v->types.n) fail(r, "unknown type");
    return r->v->types.p[i];
}

static Function *function_at(Reader *r, uint32_t i) {
    if (i >= r->v->funcs.n) fail(r, "unknown function");
    return &r->v->funcs.p[i];
}

static uint8_t table_at(Reader *r, uint32_t i) {
    if (i >= r->v->tables.n) fail(r, "unknown table");
    return r->v->tables.p[i];
}

static Global global_at(Reader *r, uint32_t i) {
    if (i >= r->v->globals.n || (r->v->constant && i >= r->v->imported_globals))
        fail(r, "unknown global");
    return r->v->globals.p[i];
}

static uint8_t local_at(Reader *r, uint32_t i) {
    Validator *v = r->v;
    if (i < v->params.n) return v->params.p[i];
    size_t lo = 0, hi = v->locals.n;
    while (lo < hi) {
        size_t mid = lo + (hi - lo) / 2;
        if (i < v->locals.p[mid].end) hi = mid;
        else lo = mid + 1;
    }
    if (lo == v->locals.n) fail(r, "unknown local");
    return v->locals.p[lo].type;
}

static int same_types(Types a, Types b) {
    return a.n == b.n && (!a.n || !memcmp(a.p, b.p, a.n));
}

static Control *frame(Reader *r, uint32_t index) {
    Validator *v = r->v;
    if (index >= v->frames.n) fail(r, "unknown label");
    return &v->frames.p[v->frames.n - 1 - index];
}

static void push(Reader *r, uint8_t type) {
    APPEND(r->v->values, type);
    r->v->vectors += type == V128;
}

static uint8_t pop(Reader *r, uint8_t want) {
    Validator *v = r->v;
    Control *c = frame(r, 0);
    if (v->values.n == c->height) {
        if (c->dead) return want;
        fail(r, "type mismatch");
    }
    uint8_t got = v->values.p[--v->values.n];
    v->vectors -= got == V128;
    if (want && got && want != got) fail(r, "type mismatch");
    return got ? got : want;
}

static void consume(Reader *r, Types ts) {
    for (size_t i = ts.n; i; --i) pop(r, ts.p[i-1]);
}

static void produce(Reader *r, Types ts) {
    for (size_t i = 0; i < ts.n; ++i) push(r, ts.p[i]);
}

static void apply_sig(Reader *r, Signature sig) {
    consume(r, sig.in);
    produce(r, sig.out);
}

static void open_frame(Reader *r, Signature sig, int loop, int conditional) {
    Control c = {sig, r->v->values.n, loop, conditional, 0};
    APPEND(r->v->frames, c);
    produce(r, sig.in);
}

static void close_frame(Reader *r, int at_else) {
    Validator *v = r->v;
    Control c = *frame(r, 0);
    consume(r, c.sig.out);
    if (v->values.n != c.height) fail(r, "type mismatch");
    --v->frames.n;
    if (at_else) {
        open_frame(r, c.sig, 0, 0);
    } else {
        if (c.needs_else && !same_types(c.sig.in, c.sig.out))
            fail(r, "type mismatch");
        if (v->frames.n) produce(r, c.sig.out);
    }
}

static void unreachable(Reader *r) {
    Control *c = frame(r, 0);
    c->dead = 1;
    while (r->v->values.n > c->height)
        r->v->vectors -= r->v->values.p[--r->v->values.n] == V128;
}

static Types label(Reader *r, uint32_t index) {
    Control *c = frame(r, index);
    return c->loop ? c->sig.in : c->sig.out;
}

static int compare_names(const void *a, const void *b) {
    const Types *x = a, *y = b;
    if (x->n != y->n) return x->n > y->n ? 1 : -1;
    return x->n ? memcmp(x->p, y->p, x->n) : 0;
}

static void check_exports(Reader *r) {
    Validator *v = r->v;
    if (v->exports.n < 2) return;
    qsort(v->exports.p, v->exports.n, sizeof(Types), compare_names);
    for (size_t i = 1; i < v->exports.n; i++)
        if (!compare_names(v->exports.p+i-1, v->exports.p+i))
            fail(r, "duplicate export name");
}

static void check_export(Reader *r, Types name, unsigned kind, uint32_t index) {
    APPEND(r->v->exports, name);
    switch (kind) {
    case 0: function_at(r, index)->declared = 1; break;
    case 1: table_at(r, index); break;
    case 2: if (!r->v->memory || index) fail(r, "unknown memory"); break;
    case 3: global_at(r, index); break;
    }
}

static uint8_t scalar(char c) {
    switch (c) {
    case 'i': return I32;
    case 'I': return I64;
    case 'f': return F32;
    case 'F': return F64;
    default: return V128;
    }
}

static int reference(uint8_t t) { return t == FUNCREF || t == EXTERNREF; }

static void instruction(Reader *r, const struct opcode *op, uint32_t a, uint32_t b,
                        unsigned lane, Types vector, Signature block) {
    Validator *v = r->v;
#define IS(s) (!strcmp(op->name, s))
    if (v->constant && op->imm != W_END && !IS("global.get") &&
        !IS("ref.null") && !IS("ref.func") && !strstr(op->name, ".const"))
        fail(r, "constant expression required");
    if (op->lanes && lane >= op->lanes) fail(r, "invalid lane index");
    if (IS("i8x16.shuffle")) {
        for (size_t i = 0; i < 16; i++)
            if (vector.p[i] >= 32) fail(r, "invalid lane index");
    }
    if (op->imm == W_MEM || op->imm == W_MEM_LANE) {
        if (!v->memory) fail(r, "unknown memory");
        if (a > op->alignment) fail(r, "alignment must not be larger than natural");
    }
    if (*op->in || *op->out) {
        for (size_t i = strlen(op->in); i; i--) pop(r, scalar(op->in[i-1]));
        if (*op->out) push(r, scalar(*op->out));
    } else if (op->imm == W_BLOCK) {
        if (IS("w.if")) pop(r, I32);
        consume(r, block.in);
        open_frame(r, block, IS("loop"), IS("w.if"));
    } else if (op->imm == W_END || op->imm == W_ELSE) {
        close_frame(r, op->imm == W_ELSE);
    } else if (IS("unreachable")) {
        unreachable(r);
    } else if (IS("br") || IS("br_if")) {
        Types target = label(r, a);
        if (IS("br_if")) pop(r, I32);
        consume(r, target);
        if (IS("br_if")) produce(r, target);
        else unreachable(r);
    } else if (IS("br_table.hdr")) {
        /* Labels were checked while reading their vector. */
        consume(r, label(r, a));
        unreachable(r);
    } else if (IS("w.return")) {
        consume(r, v->frames.p[0].sig.out);
        unreachable(r);
    } else if (IS("w.call")) {
        apply_sig(r, function_at(r, a)->sig);
    } else if (IS("call_indirect")) {
        if (table_at(r, b) != FUNCREF) fail(r, "type mismatch");
        pop(r, I32);
        apply_sig(r, type_at(r, a));
    } else if (IS("drop")) {
        pop(r, ANY);
    } else if (IS("select")) {
        pop(r, I32);
        uint8_t x = pop(r, ANY), y = pop(r, x);
        if (reference(y)) fail(r, "type mismatch");
        push(r, y);
    } else if (IS("select.typed")) {
        if (vector.n != 1) fail(r, "invalid result arity");
        pop(r, I32);
        consume(r, vector);
        consume(r, vector);
        produce(r, vector);
    } else if (IS("local.get") || IS("local.set") || IS("local.tee")) {
        uint8_t t = local_at(r, a);
        if (!IS("local.get")) pop(r, t);
        if (!IS("local.set")) push(r, t);
    } else if (IS("global.get") || IS("global.set")) {
        Global g = global_at(r, a);
        if (IS("global.set")) {
            if (!g.mut) fail(r, "global is immutable");
            pop(r, g.type);
        } else {
            if (g.mut && v->constant) fail(r, "constant expression required");
            push(r, g.type);
        }
    } else if (IS("ref.func")) {
        Function *fn = function_at(r, a);
        if (v->constant) fn->declared = 1;
        if (!fn->declared) fail(r, "undeclared function reference");
        push(r, FUNCREF);
    } else if (IS("ref.null")) {
        push(r, (uint8_t)a);
    } else if (IS("ref.is_null")) {
        uint8_t ty = pop(r, ANY);
        if (ty && !reference(ty)) fail(r, "type mismatch");
        push(r, I32);
    } else if (IS("data.drop")) {
        if (a >= r->data_count) fail(r, "unknown data segment");
    } else if (IS("elem.drop")) {
        if (a >= v->elements.n) fail(r, "unknown elem segment");
    } else if (!strncmp(op->name, "memory.", 7)) {
        if (!v->memory) fail(r, "unknown memory");
        if (IS("memory.init") && a >= r->data_count) fail(r, "unknown data segment");
        if (!IS("memory.size")) pop(r, I32);
        if (IS("memory.size") || IS("memory.grow")) push(r, I32);
        else { pop(r, I32); pop(r, I32); }
    } else if (!strncmp(op->name, "table.", 6)) {
        uint8_t t = table_at(r, IS("table.init") ? b : a);
        if (IS("table.get")) {
            pop(r, I32);
            push(r, t);
        } else if (IS("table.set")) {
            pop(r, t);
            pop(r, I32);
        } else if (IS("table.size")) {
            push(r, I32);
        } else if (IS("table.grow")) {
            pop(r, I32);
            pop(r, t);
            push(r, I32);
        } else {
            if (IS("table.init")) {
                if (a >= v->elements.n) fail(r, "unknown elem segment");
                if (v->elements.p[a] != t) fail(r, "type mismatch");
            }
            if (IS("table.copy") && table_at(r, b) != t) fail(r, "type mismatch");
            pop(r, I32);
            pop(r, IS("table.fill") ? t : I32);
            pop(r, I32);
        }
    } else if (!IS("nop")) {
        fail(r, "unknown instruction signature");
    }
#undef IS
}
