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
  M_RET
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
  int argc, slots, len;
  MInsn code[M_CODE];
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
      for (int i = 3; i < n - 3; i += 4) {
        if (s.count >= M_ARGS || i + 2 >= n - 3 || !m_name(t[i]) || m_lookup(&s, t[i]) >= 0 ||
            strcmp(t[i + 1], ":") || strcmp(t[i + 2], "u64") ||
            (i + 3 != n - 3 && (strcmp(t[i + 3], ",") || i + 4 == n - 3)))
          return line;
        strcpy(s.names[s.count++], t[i]);
      }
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
    int k = cond || ret ? 1 : 2;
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
  return done ? 0 : line + 1;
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
  for (int j = 0; j < f.argc; j++) {
    MValue v;
    if (strlen(argv[j]) > 63 || !m_value(&scope, argv[j], &v))
      return 1;
    r[j] = v.n;
  }
  int pc = 0;
  for (int fuel = 100000; fuel; fuel--) {
    const MInsn *i = f.code + pc++;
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
