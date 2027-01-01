/* WebAssembly Core 2.0, chapter 5. Parse each region within its declared
 * byte limit. Never expand local counts, allocate section sizes or recurse
 * on guest control flow. Opcode and operand forms come from Fiat rules. */
#include "wasm.h"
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
} ops[768] = {
#include "wasm_ops.h"
};

typedef struct {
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

static void name(Reader *r) {
    size_t outer = enter(r);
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
}

static void ref_type(Reader *r) {
    unsigned t = byte(r);
    if (t != 0x70 && t != 0x6f) fail(r, "malformed reference type");
}

static int is_value(unsigned t) {
    return (t >= 0x7b && t <= 0x7f) || t == 0x70 || t == 0x6f;
}

static void value_type(Reader *r) {
    if (!is_value(byte(r))) fail(r, "malformed value type");
}

static void types(Reader *r) {
    for (uint32_t n = u32(r); n; --n) value_type(r);
}

static void limits(Reader *r) {
    unsigned flags = (unsigned)leb(r, 1, 0);
    u32(r);
    if (flags) u32(r);
}

static void global_type(Reader *r) {
    value_type(r);
    if (byte(r) > 1) fail(r, "malformed mutability");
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
        switch (op->imm) {
        case W_BLOCK: {
            unsigned b = *take(r, 1);
            if (b != 0x40 && !is_value(b)) {
                r->pos--;
                if (leb(r, 33, 1) > UINT32_MAX) fail(r, "malformed block type");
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
            if (!depth) return;
            --depth;
            break;
        case W_NONE: break;
        case W_INDEX: u32(r); break;
        case W_PAIR: u32(r); u32(r); break;
        case W_LABELS:
            for (uint32_t n = u32(r); n; --n) u32(r);
            u32(r);
            break;
        case W_TYPES: types(r); break;
        case W_REF: ref_type(r); break;
        case W_ZERO: zero(r); break;
        case W_ZEROS: zero(r); zero(r); break;
        case W_INIT: case W_DATA:
            if (!r->has_count) fail(r, "data count section required");
            u32(r);
            if (op->imm == W_INIT) zero(r);
            break;
        case W_MEM: case W_MEM_LANE:
            if (u32(r) >= 32) fail(r, "malformed memop flags");
            u32(r);
            if (op->imm == W_MEM_LANE) byte(r);
            break;
        case W_LANE: byte(r); break;
        case W_I32: leb(r, 32, 1); break;
        case W_I64: leb(r, 64, 1); break;
        case W_B4: take(r, 4); break;
        case W_B8: take(r, 8); break;
        case W_B16: take(r, 16); break;
        }
    }
}

static void element(Reader *r) {
    uint32_t mode = u32(r);
    if (mode > 7) fail(r, "malformed element segment");
    if (!(mode & 1)) {
        if (mode & 2) u32(r);
        expression(r);
    }
    if (mode & 3) {
        if (mode & 4) ref_type(r);
        else zero(r);
    }
    for (uint32_t n = u32(r); n; --n) {
        if (mode & 4) expression(r);
        else u32(r);
    }
}

static void data(Reader *r) {
    uint32_t mode = u32(r);
    if (mode > 2) fail(r, "malformed data segment");
    if (mode == 2) u32(r);
    if (mode != 1) expression(r);
    take(r, u32(r));
}

static void function_body(Reader *r) {
    size_t outer = enter(r);
    uint32_t locals = 0;
    for (uint32_t n = u32(r); n; --n) {
        uint32_t count = u32(r);
        if (count > UINT32_MAX - locals) fail(r, "too many locals");
        locals += count;
        value_type(r);
    }
    expression(r);
    leave(r, outer);
}

static void section(Reader *r, unsigned id) {
    if (id == 0) {
        name(r);
        r->pos = r->end;
        return;
    }
    uint32_t n = u32(r);
    switch (id) {
    case 3: r->functions = n; break;
    case 8: return; /* start function index */
    case 10: r->bodies = n; break;
    case 11: r->segments = n; break;
    case 12:
        r->has_count = 1;
        r->data_count = n;
        return;
    }
    for (; n; --n) {
        switch (id) {
        case 1:
            if (leb(r, 7, 0) != 0x60) fail(r, "malformed function type");
            types(r);
            types(r);
            break;
        case 2:
            name(r);
            name(r);
            switch (byte(r)) {
            case 0: u32(r); break;
            case 1: ref_type(r); limits(r); break;
            case 2: limits(r); break;
            case 3: global_type(r); break;
            default: fail(r, "malformed import kind");
            }
            break;
        case 3: u32(r); break;
        case 4: ref_type(r); limits(r); break;
        case 5: limits(r); break;
        case 6: global_type(r); expression(r); break;
        case 7:
            name(r);
            if (byte(r) > 3) fail(r, "malformed export kind");
            u32(r);
            break;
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
        leave(r, outer);
    }
    if (r->functions != r->bodies)
        fail(r, "function and code section have inconsistent lengths");
    if (r->has_count && r->data_count != r->segments)
        fail(r, "data count and data section have inconsistent lengths");
}

const char *fw_decode(const uint8_t *bytes, size_t size, size_t *offset) {
    Reader reader = {.bytes = bytes, .end = size};
    if (!bytes) return "null input";
    module(&reader);
    free(reader.can_else);
    if (offset) *offset = reader.pos;
    return reader.error;
}
