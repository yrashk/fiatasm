/* Basic-block register allocation for the x64 lowering. Between boundaries
 * the youngest integer words live only in registers, above the committed
 * stack at s0. Locals remain addressable, with a clean register copy while
 * its value survives. No aliases, references or pointers cross a join. */
static void cache_reset(Lower *l) {
    /* r3 is reserved for addresses and variable shift counts. */
    static const unsigned pool[] = {0, 1, 2, 4, 5, 6};
    l->cached = 0;
    l->constant_at = 0;
    for (unsigned i = 0; i < 6; ++i) {
        l->cache[i].reg = pool[i];
        l->cache[i].local = 0;
        l->cache[i].byte_max = 0;
    }
}

static void cache_flush(Reader *r) {
    Lower *l = r->lower;
    for (unsigned i = 0; i < l->cached; ++i) {
        struct cached_word *w = &l->cache[i];
        emit_line(r, "wc.spill r%u, %u, %s\n", w->reg, i, w->type == I32 ? "i32" : "i64");
    }
    if (l->cached) emit_line(r, "add s0, %u\n", 8*l->cached);
    cache_reset(l);
}

/* Each register has one stack owner. Reuse an inactive register by
 * swapping its position in the free list, without moving any bytes. */
static int cache_instruction(Reader *r, const struct opcode *op, uint64_t value,
                             uint32_t offset) {
    Lower *l = r->lower;
    const char *name = op->name;
    unsigned n = l->cached;
    size_t constant_at = l->constant_at;
    l->constant_at = 0;
    struct cached_word *words = l->cache;
    if (!strncmp(name, "local.", 6)) {
        uint8_t type = local_at(r, (uint32_t)value);
        if (type != I32 && type != I64) return 0;
        unsigned slot = (unsigned)l->local_slots[value];
        if (!strcmp(name, "local.get")) {
            if (n == 6) { cache_flush(r); n = 0; }
            for (unsigned i = n; i < 6; ++i) {
                if (words[i].local != slot + 1) continue;
                struct cached_word tmp = words[n];
                words[n] = words[i];
                words[i] = tmp;
                /* A reused word changes the live stack even though it
                 * needs no move. Don't match through that transition. */
                emit_line(r, "wc.reuse r%u\n", words[n].reg);
                ++l->cached;
                return 1;
            }
            emit_line(r, "wc.get r%u, %u, %s\n", words[n].reg, slot, type == I32 ? "i32" : "i64");
            words[n].byte_max = 0;
            words[n].type = type;
            words[n].local = slot + 1;
            ++l->cached;
        } else {
            if (!n) return 0;
            int same = words[n-1].local == slot + 1;
            if (!same) {
                emit_line(r, "wc.set %u, r%u\n", slot, words[n-1].reg);
                for (unsigned i = 0; i < 6; ++i)
                    if (words[i].local == slot + 1) words[i].local = 0;
                words[n-1].local = slot + 1;
            }
            if (!strcmp(name, "local.set")) {
                if (same) emit_line(r, "wc.discard\n");
                --l->cached;
            }
        }
        return 1;
    }
    if (op->imm == W_I32 || op->imm == W_I64) {
        if (n == 6) { cache_flush(r); n = 0; }
        words[n].byte_max = 0;
        words[n].type = op->imm == W_I32 ? I32 : I64;
        words[n].local = 0;
        if (op->imm == W_I32) value = (uint32_t)value;
        l->constant_at = l->len;
        l->peak_before_constant = l->cache_peak;
        l->constant_value = value;
        emit_line(r, "wc.const r%u, 0x%" PRIx64 "\n", words[n].reg, value);
        ++l->cached;
        return 1;
    }
    if (!n) return 0;
    if (!strcmp(name, "br_if")) {
        unsigned cond = words[--l->cached].reg;
        cache_flush(r);
        emit_line(r, "wc.br_if r%u, %" PRIu64 "\n", cond, value);
        return 1;
    }
    if (strncmp(name, "i32.", 4) && strncmp(name, "i64.", 4)) return 0;
    const char *suffix = name + 4;
    if (op->imm == W_MEM && l->module) {
        int store = !strncmp(suffix, "store", 5);
        if (strstr(suffix, "_s") || (store && n < 2)) return 0;
        if (store) {
            const struct cached_word *addr = &words[n-2];
            if (op->alignment == 3 && addr->byte_max)
                emit_line(r, "wc.byte_store8 r%u, r%u, %u, %u\n", addr->reg,
                          words[n-1].reg, offset, (unsigned)addr->byte_max);
            else
                emit_line(r, "wc.store%u r%u, r%u, %u\n", 1u << op->alignment,
                          addr->reg, words[n-1].reg, offset);
            l->cached -= 2;
        } else {
            emit_line(r, "wc.load%u r%u, %u\n", 1u << op->alignment, words[n-1].reg, offset);
            words[n-1].local = 0;
            words[n-1].byte_max = !strcmp(name, "i32.load8_u") ? 255 : 0;
            words[n-1].type = name[1] == '3' ? I32 : I64;
        }
        return 1;
    }
    if (op->imm != W_NONE) return 0;
    if (!strcmp(name, "i64.extend_i32_u") || !strcmp(name, "i32.wrap_i64") ||
        !strcmp(name, "i32.extend8_s") || !strcmp(suffix, "eqz")) {
        emit_line(r, "wc.%s r%u\n", name, words[n-1].reg);
        words[n-1].byte_max = 0;
        words[n-1].type = *op->out == 'i' ? I32 : I64;
        words[n-1].local = 0;
        return 1;
    }
    if (n < 2) return 0;
    static const char *const binary[] = {
        "add", "sub", "mul", "and", "or", "xor", "shl", "shr_u", "div_u", "rem_u",
        "eq", "ne", "lt_u", "ge_u", "le_u", "gt_u"
    };
    for (size_t i = 0; i < sizeof binary / sizeof *binary; ++i) {
        if (strcmp(suffix, binary[i])) continue;
        if (constant_at && (!strcmp(suffix, "shl") || !strcmp(suffix, "shr_u") ||
                            !strcmp(name, "i32.rem_u"))) {
            /* Replace the immediately preceding constant. No instruction
             * or branch target can intervene between these two operations. */
            l->len = constant_at;
            /* The folded operand never occupies a physical register. */
            l->cache_peak = l->peak_before_constant;
            emit_line(r, "wc.%s_imm r%u, 0x%" PRIx64 "\n", name, words[n-2].reg,
                      l->constant_value);
        } else {
            emit_line(r, "wc.%s r%u, r%u\n", name, words[n-2].reg, words[n-1].reg);
        }
        uint64_t bound = 0;
        if (constant_at && !strcmp(name, "i32.shl"))
            bound = (uint64_t)words[n-2].byte_max << (l->constant_value & 31);
        words[n-2].byte_max = bound <= UINT16_MAX ? (uint16_t)bound : 0;
        words[n-2].type = *op->out == 'i' ? I32 : I64;
        words[n-2].local = 0;
        --l->cached;
        return 1;
    }
    return 0;
}
