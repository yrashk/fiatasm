/* Included by function.c to share ABI moves, constants and spill encoders. */
#include "../../ports/c/include/fiat/dag.h"
typedef struct {
  Byte length, flip, steps, data[24];
  Byte small;
  unsigned short offset;
  Byte count;
} DagCover;
typedef struct {
  Byte length, data[8];
} DagSmall;
typedef struct {
  const char *name;
  int arity, domain;
  DagCover cover[3];
} DagOp;
typedef struct {
  unsigned short length;
  const Byte *bytes;
} DagFragment;
#ifdef DAG_INPUT
#include DAG_INPUT
#else
#include "function_dag.h"
#endif
enum { DAG_COUNT = sizeof dag_ops / sizeof *dag_ops };
#ifdef DAG_INPUT
static const DagFragment dag_fragments[DAG_COUNT][3] = {0};
#endif
static int dag_inline(int id, enum fp_target target) {
  return id && !dag_fragments[id - 1][target].length ? dag_ops[id - 1].cover[target].count : 0;
}
int fp_dag_find(const char *key) {
  if (!key)
    return -1;
  if (!strcmp(key, "const"))
    return 0;
  unsigned hash = 0;
  for (const unsigned char *p = (const unsigned char *)key; *p; p++)
    hash = hash * 33 + *p;
  unsigned mask = sizeof dag_names / sizeof *dag_names - 1;
  for (unsigned slot = hash & mask; dag_names[slot]; slot = (slot + 1) & mask) {
    int id = dag_names[slot];
    if (!strcmp(key, dag_ops[id - 1].name))
      return id;
  }
  return -1;
}
const char *fp_dag_name(int op) {
  if (!op)
    return "const";
  return op > 0 && op <= DAG_COUNT ? dag_ops[op - 1].name : NULL;
}
int fp_dag_arity(int op) {
  if (!op)
    return 0;
  return op > 0 && op <= DAG_COUNT ? dag_ops[op - 1].arity : -1;
}
int fp_dag_domain(int op) { return op > 0 && op <= DAG_COUNT ? dag_ops[op - 1].domain : 0; }
static int dag_fits(int domain, uint64_t bits) {
  if (domain < 0) {
    domain = -domain;
    bits += UINT64_C(1) << (domain - 1);
  }
  return bits < (UINT64_C(1) << domain);
}
int fp_dag_steps(int op, enum fp_target t) {
  if ((unsigned)t > FP_RV64IM || op < 1 || op > DAG_COUNT)
    return 0;
  return dag_ops[op - 1].cover[t].steps;
}
static void dag_get(Emit *e, int h, int reg) {
  if (h >= 0)
    mov(e, reg, h);
  else
    stack(e, 5 - h, reg, 0);
}
enum { DAG_PARTS = FP_DAG_PARTS, DAG_LIMIT = FP_DAG_MAX * DAG_PARTS };
/* Recipes refer only to leaves with covers on every target. Expand
 * once before computing liveness so shared local values have one home. */
static size_t dag_flat(const fp_dag_node *, int, enum fp_target, Byte *, size_t, int);

static size_t dag_unroll(fp_dag_node *flat, const fp_dag_node *nodes, int count,
                         enum fp_target target, Byte *out, size_t cap) {
  unsigned map[FP_DAG_MAX + 3] = {0, 1, 2};
  int n = 0;
  for (int i = 0; i < count; i++) {
    fp_dag_node v = nodes[i];
    if (v.op < 0 || v.op > DAG_COUNT)
      return 0;
    if (v.op) {
      const DagOp *op = &dag_ops[v.op - 1];
      const DagCover *c = &op->cover[target];
      if (v.a >= (unsigned)i + 3 || (op->arity == 2 && v.b >= (unsigned)i + 3))
        return 0;
      v.a = map[v.a];
      v.b = op->arity == 2 ? map[v.b] : 0;
      if (dag_inline(v.op, target)) {
        unsigned local[DAG_PARTS + 2] = {v.a, v.b};
        for (int k = 0; k < c->count; k++) {
          fp_dag_node part = dag_parts[c->offset + k];
          part.a = local[part.a];
          part.b = local[part.b];
          local[k + 2] = n + 3;
          flat[n++] = part;
        }
        map[i + 3] = n + 2;
        continue;
      }
    }
    map[i + 3] = n + 3;
    flat[n++] = v;
  }
  return dag_flat(flat, n, target, out, cap, 0);
}

/* Keep short graphs on the stack. Only large expansions need a heap buffer. */
static size_t dag_expand(const fp_dag_node *nodes, int count, enum fp_target target, Byte *out,
                         size_t cap) {
  fp_dag_node local[256];
  int need = 0;
  for (int i = 0; i < count; i++) {
    int id = nodes[i].op;
    if (id < 0 || id > DAG_COUNT)
      return 0;
    int parts = dag_inline(id, target);
    if (parts > DAG_PARTS)
      return 0;
    need += parts ? parts : 1;
  }
  if (need <= 256)
    return dag_unroll(local, nodes, count, target, out, cap);
  fp_dag_node *flat = (fp_dag_node *)malloc(sizeof(*flat) * need);
  if (!flat)
    return 0;
  size_t size = dag_unroll(flat, nodes, count, target, out, cap);
  free(flat);
  return size;
}

size_t fp_dag_emit(const fp_dag_node *nodes, size_t count, enum fp_target target,
                   unsigned char *out, size_t cap) {
  if (!nodes || !count || count > FP_DAG_MAX || (unsigned)target > FP_RV64IM || !out ||
      cap < FP_DAG_BYTES)
    return 0;
  return dag_flat(nodes, (int)count, target, out, cap, 0);
}

static size_t dag_flat(const fp_dag_node *nodes, int n, enum fp_target target, Byte *out,
                       size_t cap, int fragment) {
  /* Scratch pair used in the offline proofs. The four homes preserve
   * shared results across destructive operations and argument reloads. */
  static const int bank[][6] = {
      {0, 1, 8, 9, 10, 11}, {9, 10, 11, 12, 13, 14}, {5, 6, 7, 28, 29, 30}};
  const int *r = bank[target];
  int16_t last[DAG_LIMIT + 3], home_id[DAG_LIMIT + 3];
  int free_at[4] = {0};
  memset(last, 0, (n + 3) * sizeof(*last));
  int spills = 0, slots[FP_DAG_MAX + DAG_PARTS];
  for (int i = 0; i < n; i++) {
    fp_dag_node v = nodes[i];
    if (!v.op)
      continue;
    if (v.op < 1 || v.op > DAG_COUNT)
      return 0;
    if (dag_inline(v.op, target))
      return dag_expand(nodes, n, target, out, cap);
    int arity = dag_ops[v.op - 1].arity, domain = dag_ops[v.op - 1].domain;
    if (!dag_ops[v.op - 1].cover[target].steps || v.a >= (unsigned)i + 3 ||
        (arity == 2 && v.b >= (unsigned)i + 3) || (domain && !dag_fits(domain, v.literal)))
      return 0;
    last[v.a] = i + 1;
    if (arity == 2)
      last[v.b] = i + 1;
  }
  for (int i = 0; i < 3; i++)
    home_id[i] = fragment ? -1 - i : arg_reg((enum MTarget)target, i);
  for (int i = 0; i < n - 1; i++) {
    /* A result consumed only by its successor stays in the accumulator. */
    if (last[i + 3] <= i + 2) {
      home_id[i + 3] = r[0];
      continue;
    }
    int k = 0;
    while (k < 4 && free_at[k] > i + 1)
      k++;
    if (k == 4) {
      int slot = 0;
      while (slot < spills && slots[slot] > i + 1)
        slot++;
      if (slot == FP_DAG_MAX + DAG_PARTS)
        return 0;
      if (slot == spills)
        spills++;
      slots[slot] = last[i + 3];
      home_id[i + 3] = -1 - slot - (fragment ? 6 : 0);
    } else {
      home_id[i + 3] = r[k + 2];
      free_at[k] = last[i + 3];
    }
  }
  if (fragment)
    spills += 6;
  Emit e = {.p = out, .base = out, .t = (enum MTarget)target, .frame = (8 * spills + 15) & ~15};
  adjust(&e, 1);
  /* A fragment receives the two scratch registers. It borrows only
   * the homes it allocated and restores them before returning inline. */
  if (fragment) {
    for (int i = 0; i < fragment; i++)
      stack(&e, 6 + i, r[i], 1);
    for (int i = 0; i < 4; i++)
      if (free_at[i])
        stack(&e, 8 + i, r[i + 2], 1);
  }
  for (int i = 0; i < n; i++) {
    /* One constant or cover with loads and a spill, plus the epilogue. */
    if ((size_t)(e.p - out) + 96 > cap)
      return 0;
    fp_dag_node v = nodes[i];
    if (!v.op)
      literal(&e, r[0], v.literal);
    else {
      const DagCover *c = &dag_ops[v.op - 1].cover[target];
      /* Copy the right operand before overwriting a forwarded result. */
      if (dag_ops[v.op - 1].arity == 2) {
        unsigned rhs = c->flip ? v.a : v.b;
        dag_get(&e, rhs == (unsigned)i + 2 && i ? r[0] : home_id[rhs], r[1]);
      }
      const Byte *data = c->data;
      int length = c->length;
      if (dag_ops[v.op - 1].domain) {
        int input = i && v.a == (unsigned)i + 2 ? r[0] : home_id[v.a];
        const DagSmall *small = NULL;
        int signed_field = dag_ops[v.op - 1].domain < 0;
        if (c->small && v.literal + (signed_field ? 32 : 0) < 64)
          small = &dag_small[c->small - 1][v.literal & 63];
        if (small && small->length) {
          dag_get(&e, input, r[0]);
          data = small->data;
          length = small->length;
        } else {
          /* A flipped constant would destroy a forwarded input. Move first. */
          dag_get(&e, input, r[c->flip]);
          literal(&e, r[1 - c->flip], v.literal);
        }
      } else {
        unsigned lhs = c->flip ? v.b : v.a;
        if (!i || lhs != (unsigned)i + 2)
          dag_get(&e, home_id[lhs], r[0]);
      }
      if (c->count) {
        const DagFragment *part = &dag_fragments[v.op - 1][target];
        length = part->length;
        if (!length || (size_t)(e.p - out) + length + 96 > cap)
          return 0;
        data = part->bytes;
      }
      memcpy(e.p, data, length);
      e.p += length;
    }
    if (i < n - 1) {
      int h = home_id[i + 3];
      if (h < 0)
        stack(&e, 5 - h, r[0], 1);
      else
        mov(&e, h, r[0]);
    }
  }
  if (fragment) {
    for (int i = 0; i < 4; i++)
      if (free_at[i])
        stack(&e, 8 + i, r[i + 2], 0);
    adjust(&e, 0);
    return (size_t)(e.p - out);
  }
  adjust(&e, 0);
  mov(&e, target == FP_RV64IM ? 10 : 0, r[0]);
  ret_insn(&e);
  return (size_t)(e.p - out);
}
static int dag_num(const char *arg, uint64_t *value) {
  MValue v;
  if (!arg || !*arg || !m_number(arg, strlen(arg), &v))
    return 0;
  *value = v.n;
  return 1;
}
static int dag_immediate(int domain, const char *arg, uint64_t *value) {
  if (domain < 0 && arg && arg[0] == '-') {
    if (!dag_num(arg + 1, value) || *value > (UINT64_C(1) << (-domain - 1)))
      return 0;
    *value = 0 - *value;
  } else if (!dag_num(arg, value))
    return 0;
  return dag_fits(domain, *value);
}
int fm_dag_main(int argc, char **argv) {
  if (argc == 1 && !strcmp(*argv, "--list")) {
    for (int i = 1; i <= DAG_COUNT; i++)
      printf("%s %d %d %d %d\n", fp_dag_name(i), fp_dag_arity(i), fp_dag_steps(i, FP_X64),
             fp_dag_steps(i, FP_A64), fp_dag_steps(i, FP_RV64IM));
    return 0;
  }
  if (argc != 2)
    goto usage;
  enum fp_target target;
  if (!strcmp(*argv, "x64"))
    target = FP_X64;
  else if (!strcmp(*argv, "a64"))
    target = FP_A64;
  else if (!strcmp(*argv, "rv64im"))
    target = FP_RV64IM;
  else
    goto usage;
  FILE *f = fopen(argv[1], "rb");
  if (!f) {
    perror(argv[1]);
    return 1;
  }
  fp_dag_node nodes[FP_DAG_MAX];
  int n = 0, line = 0;
  char buf[256];
  for (;;) {
    int c;
    size_t used = 0;
    line++;
    while ((c = fgetc(f)) != EOF && c != '\n') {
      if (!c || used + 1 == sizeof buf)
        goto bad;
      buf[used++] = (char)c;
    }
    if (c == EOF && !used)
      break;
    buf[used] = 0;
    const char *ws = " \t\r\n";
    char *name = strtok(buf, ws);
    if (!name)
      continue;
    int op = fp_dag_find(name), arity = fp_dag_arity(op);
    uint64_t a, b = 0, imm = 0;
    int domain = fp_dag_domain(op);
    if (n == FP_DAG_MAX || arity < 0 || !dag_num(strtok(NULL, ws), &a) ||
        (arity == 2 && !dag_num(strtok(NULL, ws), &b)) ||
        (domain && !dag_immediate(domain, strtok(NULL, ws), &imm)) || strtok(NULL, ws) ||
        (arity && (a >= (unsigned)n + 3 || b >= (unsigned)n + 3 || !fp_dag_steps(op, target))))
      goto bad;
    nodes[n++] = (fp_dag_node){op, (unsigned)a, (unsigned)b, domain ? imm : a};
  }
  if (ferror(f) || !n)
    goto bad;
  fclose(f);
  Byte *code = (Byte *)malloc(FP_DAG_EXPANDED_BYTES);
  size_t len = fp_dag_emit(nodes, n, target, code, FP_DAG_EXPANDED_BYTES);
  for (size_t i = 0; i < len; i++)
    printf("%02x", code[i]);
  free(code);
  if (!len)
    return 1;
  puts("");
  return 0;
bad:
  fprintf(stderr, "%s:%d: invalid DAG or unsupported projection for %s\n", argv[1], line, *argv);
  fclose(f);
  return 1;
usage:
  fprintf(stderr, "usage: fiatm synth --dag --list | --dag x64|a64|rv64im FILE\n");
  return 2;
}
