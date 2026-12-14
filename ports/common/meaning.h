/* Standalone meaning programs. Shared by fiatm and the C/C++ host tools.
 * Parsing creates bounded, structured jumps. No execution of input during compilation. */
#ifndef FIAT_MEANING_H
#define FIAT_MEANING_H
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { M_ARGS = 6, M_VARS = 32, M_CODE = 256, M_DEPTH = 32, M_LINE = 1024 };
enum MOp {
  M_ADD,
  M_SUB,
  M_MUL,
  M_AND,
  M_OR,
  M_XOR,
  M_DIV,
  M_REM,
  M_SHL,
  M_SHR,
  M_EQ,
  M_NE,
  M_LT,
  M_LE,
  M_GT,
  M_GE,
  M_COPY,
  M_JZ,
  M_JMP,
  M_RET,
  M_LOAD,
  M_STORE,
  M_ADVANCE
};
typedef struct {
  int id;
  uint64_t n;
} MValue; /* -1 for a literal */
typedef struct {
  int op, dst;
  MValue a, b;
  int line;
} MInsn;
typedef struct {
  char name[64];
  int argc, slots, len, buffer;
  MInsn code[M_CODE];
  /* Target-independent facts shared by all emissions of this parsed function. */
  unsigned char incoming[M_CODE], last[M_VARS + 1];
  int divides, straight, literal_rhs;
  uint64_t factors;
} MProgram;
typedef struct {
  int start, patch, scope, loop, otherwise;
} MBlock;
typedef struct {
  char names[M_VARS][64];
  int count;
  MBlock blocks[M_DEPTH];
  int depth;
} MScope;

static inline int m_alpha(char c) {
  return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_';
}
static inline int m_digit(char c) { return c >= '0' && c <= '9'; }
static inline int m_name(const char *s) {
  if (!m_alpha(*s) || strlen(s) > 63)
    return 0;
  const char *reserved[] = {"meaning", "if", "else", "while", "return", "end", "u64"};
  for (size_t i = 0; i < sizeof reserved / sizeof *reserved; i++)
    if (!strcmp(s, reserved[i]))
      return 0;
  while (*++s)
    if (!m_alpha(*s) && !m_digit(*s))
      return 0;
  return 1;
}
static inline int m_lookup(MScope *s, const char *name) {
  for (int i = 0; i < s->count; i++)
    if (!strcmp(name, s->names[i]))
      return i;
  return -1;
}
static inline int m_value(MScope *s, const char *t, MValue *v) {
  v->id = m_lookup(s, t);
  v->n = 0;
  if (v->id >= 0)
    return 1;
  int base = 10;
  if (t[0] == '0' && t[1] == 'x') {
    t += 2;
    base = 16;
  }
  if (!*t)
    return 0;
  for (; *t; t++) {
    int d = m_digit(*t)              ? *t - '0'
            : *t >= 'a' && *t <= 'f' ? *t - 'a' + 10
            : *t >= 'A' && *t <= 'F' ? *t - 'A' + 10
                                     : 16;
    if (d >= base || v->n > (UINT64_MAX - d) / base)
      return 0;
    v->n = v->n * base + d;
  }
  return 1;
}
static inline int m_tokens(const char *p, char t[][64]) {
  int n = 0;
  while (*p && *p != ';') {
    if (strchr(" \t\r", *p)) {
      p++;
      continue;
    }
    if (n >= 32)
      return -1;
    const char *start = p++;
    if (m_alpha(*start) || m_digit(*start)) {
      while (m_alpha(*p) || m_digit(*p))
        p++;
    } else if ((*p == '=' && strchr("!<>=", *start)) || (*start == '-' && *p == '>') ||
               ((*start == '<' || *start == '>') && *p == *start))
      p++;
    size_t l = (size_t)(p - start);
    if (l > 63)
      return -1;
    memcpy(t[n], start, l);
    t[n++][l] = 0;
  }
  return n;
}
/* Return the failing line, or zero. A local introduced inside a block dies at its end. */
static inline int m_parse(const char *src, MProgram *f) {
  MScope s;
  s.count = s.depth = 0;
  f->name[0] = 0;
  f->buffer = 0;
  uint64_t available = 0;
  f->argc = f->slots = f->len = 0;
  int line = 0, returned = 0, done = 0;
  while (*src) {
    char buf[M_LINE + 1], t[32][64];
    line++;
    size_t l = strcspn(src, "\n");
    if (l > M_LINE)
      return line;
    for (size_t k = 0; k < l; k++)
      if ((unsigned char)src[k] > 127)
        return line;
    memcpy(buf, src, l);
    buf[l] = 0;
    src += l;
    if (*src)
      src++;
    int n = m_tokens(buf, t);
    if (!n)
      continue;
    if (n < 0 || done)
      return line;
    if (!*f->name) {
      if (n < 6 || strcmp(t[0], "meaning") || !m_name(t[1]) || strcmp(t[2], "(") ||
          strcmp(t[n - 3], ")") || strcmp(t[n - 2], "->") || strcmp(t[n - 1], "u64"))
        return line;
      strcpy(f->name, t[1]);
      f->buffer = n >= 9 && !strcmp(t[5], "bytes");
      for (int i = 3; i < n - 3; i += 4) {
        if (s.count >= M_ARGS || i + 2 >= n - 3 || !m_name(t[i]) || m_lookup(&s, t[i]) >= 0 ||
            strcmp(t[i + 1], ":") || strcmp(t[i + 2], i == 3 && f->buffer ? "bytes" : "u64") ||
            (i + 3 != n - 3 && (strcmp(t[i + 3], ",") || i + 4 == n - 3)))
          return line;
        strcpy(s.names[s.count++], t[i]);
      }
      if (f->buffer && s.count < 2)
        return line;
      f->slots = f->argc = s.count;
      continue;
    }
    if (n == 1 && !strcmp(t[0], "end")) {
      if (!s.depth) {
        if (!returned)
          return line;
        done = 1;
        continue;
      }
      available = 0;
      MBlock b = s.blocks[--s.depth];
      s.count = b.scope;
      if (b.loop) {
        if (f->len == M_CODE)
          return line;
        MInsn *j = &f->code[f->len++];
        memset(j, 0, sizeof *j);
        j->op = M_JMP;
        j->dst = b.start;
        j->line = line;
      }
      f->code[b.patch].dst = f->len;
      continue;
    }
    if (returned || f->len == M_CODE)
      return line;
    int at = f->len++;
    MInsn *i = &f->code[at];
    memset(i, 0, sizeof *i);
    i->line = line;
    if (n == 1 && !strcmp(t[0], "else")) {
      available = 0;
      if (!s.depth)
        return line;
      MBlock *b = &s.blocks[s.depth - 1];
      if (b->loop || b->otherwise)
        return line;
      b->otherwise = 1;
      s.count = b->scope;
      f->code[b->patch].dst = at + 1;
      b->patch = at;
      i->op = M_JMP;
      continue;
    }
    int loop = !strcmp(t[0], "while"), cond = loop || !strcmp(t[0], "if"), ret = !strcmp(t[0], "return");
    /* The first argument is an opaque cursor. Only advance can change
     * it or the remaining length. Retain a lower bound within one arm. */
    if (f->buffer) {
      if (n == 3 && !strcmp(t[0], "advance") && !strcmp(t[1], s.names[0])) {
        if (!m_value(&s, t[2], &i->a) || i->a.id >= 0 || !i->a.n || i->a.n > 32 || i->a.n > available)
          return line;
        i->op = M_ADVANCE;
        available -= i->a.n;
        continue;
      }
      int load = n == 5 && !strcmp(t[1], "=");
      int k = load ? 2 : 0;
      if ((load || n == 4) && !strcmp(t[k + 1], s.names[0])) {
        const char *op = t[k];
        int width = !strcmp(op, load ? "load8" : "store8")     ? 1
                    : !strcmp(op, load ? "load32" : "store32") ? 4
                    : !strcmp(op, load ? "load64" : "store64") ? 8
                                                               : 0;
        if (!width || !m_value(&s, t[k + 2], &i->a) || i->a.id >= 0 || i->a.n > 24 || i->a.n % 8 ||
            i->a.n + width > available)
          return line;
        i->a.id = width; /* memory records pack width and displacement in a */
        if (!load) {
          if (!m_value(&s, t[3], &i->b) || i->b.id == 0)
            return line;
          i->op = M_STORE;
          continue;
        }
        if (!strcmp(t[0], s.names[0]) || !m_name(t[0]))
          return line;
        i->op = M_LOAD;
      } else {
        for (int q = 0; q < n; q++)
          if (!strcmp(t[q], s.names[0]))
            return line;
      }
      if (!ret && !cond && !strcmp(t[0], s.names[1]))
        return line;
    }
    int k = cond || ret ? 1 : 2;
    if (i->op != M_LOAD) {
      if ((n != k + 1 && n != k + 3) || !m_value(&s, t[k], &i->a))
        return line;
      i->op = M_COPY;
      if (n == k + 3) {
        const char *ops[] = {"+",  "-",  "*",  "&",  "|", "^",  "/", "%",
                             "<<", ">>", "==", "!=", "<", "<=", ">", ">="};
        int op = 0;
        while (op < M_COPY && strcmp(ops[op], t[k + 1]))
          op++;
        if (op == M_COPY || !m_value(&s, t[k + 2], &i->b))
          return line;
        if ((op == M_SHL || op == M_SHR) && i->b.id >= 0)
          return line;
        i->op = op;
      }
    }
    if (cond)
      available = f->buffer && i->op == M_GE && i->a.id == 1 && i->b.id < 0 ? i->b.n : 0;
    if (cond || ret) {
      if (i->op != M_COPY) {
        if (f->len == M_CODE)
          return line;
        i->dst = M_VARS;
        i = &f->code[f->len++];
        memset(i, 0, sizeof *i);
        i->line = line;
        i->a.id = M_VARS;
      }
      if (ret) {
        i->op = M_RET;
        returned = !s.depth;
        continue;
      }
      if (s.depth == M_DEPTH)
        return line;
      MBlock *b = &s.blocks[s.depth++];
      b->scope = s.count;
      b->start = at;
      b->patch = f->len - 1;
      b->loop = loop;
      b->otherwise = 0;
      i->op = M_JZ;
    } else {
      if (!m_name(t[0]) || strcmp(t[1], "="))
        return line;
      i->dst = m_lookup(&s, t[0]);
      if (i->dst < 0) {
        if (s.count == M_VARS)
          return line;
        i->dst = s.count;
        strcpy(s.names[s.count++], t[0]);
        if (f->slots < s.count)
          f->slots = s.count;
      }
    }
  }
  if (!done)
    return line + 1;
  memset(f->incoming, 0, (size_t)f->len);
  memset(f->last, 0, sizeof f->last);
  f->straight = 1;
  f->divides = f->literal_rhs = 0;
  f->factors = 0;
  for (int j = 0; j < f->len; j++) {
    const MInsn *i = f->code + j;
    if (i->op == M_JMP || i->op == M_JZ) {
      if (i->dst >= f->len)
        return i->line;
      f->incoming[i->dst]++;
      f->straight = 0;
    }
    if (i->op > M_RET)
      continue;
    if (i->op <= M_COPY)
      f->last[i->dst] = (unsigned char)j;
    if (i->a.id >= 0)
      f->last[i->a.id] = (unsigned char)j;
    if (i->op < M_COPY) {
      f->divides |= i->op == M_DIV || i->op == M_REM;
      if (i->b.id >= 0)
        f->last[i->b.id] = (unsigned char)j;
      else {
        f->literal_rhs = 1;
        if (i->op == M_MUL && i->b.n < 64 && i->a.id >= 0)
          f->factors |= UINT64_C(1) << i->b.n;
      }
    }
  }
  return 0;
}
static inline char *m_read(const char *path) {
  FILE *f = fopen(path, "rb");
  if (!f)
    return NULL;
  char *p = (char *)malloc(65537);
  if (p) {
    size_t n = fread(p, 1, 65537, f);
    if (n > 65536 || ferror(f) || memchr(p, 0, n)) {
      free(p);
      p = NULL;
    } else
      p[n] = 0;
  }
  fclose(f);
  return p;
}
/* A bounded executable oracle. Count IR records, including branch tests. */
static inline uint64_t m_get(MValue v, const uint64_t *r) { return v.id < 0 ? v.n : r[v.id]; }
static inline int m_eval(const char *src, int argc, const char *const *argv, uint64_t *result) {
  MProgram f;
  if (m_parse(src, &f) || argc != f.argc)
    return 1;
  uint64_t r[M_VARS + 1] = {0};
  MScope scope;
  scope.count = 0;
  unsigned char data[32768];
  size_t pos = 0;
  for (int j = f.buffer; j < f.argc; j++) {
    MValue v;
    if (strlen(argv[j]) > 63 || !m_value(&scope, argv[j], &v))
      return 1;
    r[j] = v.n;
  }
  if (f.buffer) {
    const char *hex = argv[0];
    if (r[1] > sizeof data || strncmp(hex, "0x", 2) || strlen(hex + 2) != 2 * r[1])
      return 1;
    for (size_t j = 0; j < r[1]; j++) {
      char pair[] = {'0', 'x', hex[2 + 2 * j], hex[3 + 2 * j], 0};
      MValue v;
      if (!m_value(&scope, pair, &v))
        return 1;
      data[j] = (unsigned char)v.n;
    }
  }
  int pc = 0;
  for (int fuel = 100000; fuel; fuel--) {
    const MInsn *i = f.code + pc++;
    if (i->op == M_ADVANCE) {
      if (i->a.n > r[1])
        return 1;
      pos += i->a.n;
      r[1] -= i->a.n;
      continue;
    }
    if (i->op == M_LOAD || i->op == M_STORE) {
      if (i->a.n + i->a.id > r[1])
        return 1;
      uint64_t x = 0;
      for (int k = 0; k < i->a.id; k++) {
        size_t index = pos + i->a.n + k;
        if (i->op == M_LOAD)
          x |= (uint64_t)data[index] << (8 * k);
        else
          data[index] = (unsigned char)(m_get(i->b, r) >> (8 * k));
      }
      if (i->op == M_LOAD)
        r[i->dst] = x;
      continue;
    }
    uint64_t a = m_get(i->a, r), b = m_get(i->b, r), v;
    switch (i->op) {
    case M_ADD:
      v = a + b;
      break;
    case M_SUB:
      v = a - b;
      break;
    case M_MUL:
      v = a * b;
      break;
    case M_AND:
      v = a & b;
      break;
    case M_OR:
      v = a | b;
      break;
    case M_XOR:
      v = a ^ b;
      break;
    case M_DIV:
      v = b ? a / b : UINT64_MAX;
      break;
    case M_REM:
      v = b ? a % b : a;
      break;
    case M_SHL:
      v = b < 64 ? a << b : 0;
      break;
    case M_SHR:
      v = b < 64 ? a >> b : 0;
      break;
    case M_EQ:
      v = a == b;
      break;
    case M_NE:
      v = a != b;
      break;
    case M_LT:
      v = a < b;
      break;
    case M_LE:
      v = a <= b;
      break;
    case M_GT:
      v = a > b;
      break;
    case M_GE:
      v = a >= b;
      break;
    case M_COPY:
      v = a;
      break;
    case M_JMP:
      pc = i->dst;
      continue;
    case M_JZ:
      if (!a)
        pc = i->dst;
      continue;
    case M_RET:
      *result = a;
      return 0;
    default:
      return 1;
    }
    r[i->dst] = v;
  }
  return 1;
}
static inline int m_command(int argc, const char *const *argv) {
  char *src = argc ? m_read(argv[0]) : NULL;
  uint64_t result;
  int rc = !src || m_eval(src, argc - 1, argv + 1, &result);
  free(src);
  if (!rc)
    printf("%llu\n", (unsigned long long)result);
  if (rc)
    fprintf(stderr, "invalid meaning program, arguments or execution limit\n");
  return rc;
}
#endif
