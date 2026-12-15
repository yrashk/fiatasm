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
  M_ADVANCE,
  M_MAP,
  M_CALL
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
  int divides, straight, literal_rhs, calls;
  uint64_t factors;
} MProgram;
enum { M_FUNCTIONS = 16, M_CALL_SLOTS = 12 };
typedef struct {
  int count;
  MProgram unit[M_FUNCTIONS];
} MModule;
/* Calls pack up to six one-byte slot indices in a.n, arity in a.id and target in b.id. */
static inline int m_arg(const MInsn *i, int k) { return (int)((i->a.n >> (8 * k)) & 255); }

typedef struct {
  int start, patch, scope, loop, otherwise;
} MBlock;
/* Only parser-local tokens borrow the source. No pointer escapes in MProgram. */
typedef struct {
  const char *p;
  size_t len;
} MToken;
typedef struct {
  MToken names[M_VARS];
  int count;
  MBlock blocks[M_DEPTH];
  int depth;
} MScope;

static inline int m_alpha(char c) {
  return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_';
}
static inline int m_digit(char c) { return c >= '0' && c <= '9'; }
#define M_IS(t, lit) ((t).len == sizeof(lit) - 1 && !memcmp((t).p, lit, sizeof(lit) - 1))
static inline int m_same(MToken a, MToken b) {
  return a.len == b.len && a.p[0] == b.p[0] && (a.len == 1 || !memcmp(a.p, b.p, a.len));
}
static inline int m_name(MToken t) {
  /* The scanner already checked the rest of the identifier. */
  return m_alpha(t.p[0]) &&
         (t.len == 1 ||
          !(M_IS(t, "meaning") || M_IS(t, "if") || M_IS(t, "else") || M_IS(t, "while") ||
            M_IS(t, "return") || M_IS(t, "end") || M_IS(t, "u64")));
}
static inline int m_lookup(const MScope *s, MToken t) {
  for (int i = 0; i < s->count; i++)
    if (m_same(t, s->names[i]))
      return i;
  return -1;
}
static inline int m_number(const char *p, size_t n, MValue *v) {
  v->id = -1;
  v->n = 0;
  int hex = n >= 2 && p[0] == '0' && p[1] == 'x';
  if (hex) {
    p += 2;
    n -= 2;
  }
  if (!n)
    return 0;
  for (size_t j = 0; j < n; j++) {
    unsigned c = (unsigned char)p[j];
    unsigned d = c - '0';
    if (d > 9) {
      d = (c | 32u) - 'a';
      if (!hex || d > 5)
        return 0;
      d += 10;
    }
    if (hex) {
      if (v->n > (UINT64_MAX >> 4))
        return 0;
      v->n = (v->n << 4) | d;
    } else {
      if (v->n > UINT64_MAX / 10 || (v->n == UINT64_MAX / 10 && d > UINT64_MAX % 10))
        return 0;
      v->n = v->n * 10 + d;
    }
  }
  return 1;
}
static inline int m_value(const MScope *s, MToken t, MValue *v) {
  if (m_digit(*t.p))
    return m_number(t.p, t.len, v);
  v->n = 0;
  v->id = m_lookup(s, t);
  return v->id >= 0;
}
static inline int m_tokens(const char **src, MToken *t) {
  /* ASCII identifier and numeral continuations. Keep bytes 128..255
   * zero so the outer scanner can reject a non-ASCII byte. */
  static const char word[256] =
      "................................"  /* 0..31 */
      "................xxxxxxxxxx......"  /* digits */
      ".xxxxxxxxxxxxxxxxxxxxxxxxxx....x"  /* A-Z and underscore */
      ".xxxxxxxxxxxxxxxxxxxxxxxxxx....."; /* a-z */
  const char *p = *src;
  while (*p == ' ')
    p++;
  int n = 0;
  while (*p && *p != '\n') {
    char c = *p++;
    if (c == ' ' || c == '\t' || c == '\r')
      continue;
    if (c == ';') {
      while (*p && *p != '\n')
        if ((unsigned char)*p++ > 127)
          return -1;
      break;
    }
    if (n == 32 || (unsigned char)c > 127)
      return -1;
    const char *start = p - 1;
    if (word[(unsigned char)c] == 'x') {
      while (word[(unsigned char)*p] == 'x')
        p++;
    } else if ((*p == '=' && (c == '!' || c == '<' || c == '>' || c == '=')) ||
               (c == '-' && *p == '>') || ((c == '<' || c == '>') && *p == c))
      p++;
    size_t l = (size_t)(p - start);
    if (l > 63)
      return -1;
    t[n].p = start;
    t[n++].len = l;
    if (*p == ' ')
      p++;
  }
  if (p - *src > M_LINE)
    return -1;
  *src = p + (*p == '\n');
  return n;
}
static inline int m_operator(MToken t) {
  if (t.len == 1) {
    switch (t.p[0]) {
    case '+':
      return M_ADD;
    case '-':
      return M_SUB;
    case '*':
      return M_MUL;
    case '&':
      return M_AND;
    case '|':
      return M_OR;
    case '^':
      return M_XOR;
    case '/':
      return M_DIV;
    case '%':
      return M_REM;
    case '<':
      return M_LT;
    case '>':
      return M_GT;
    }
  } else if (t.len == 2) {
    if (M_IS(t, "<<"))
      return M_SHL;
    if (M_IS(t, ">>"))
      return M_SHR;
    if (M_IS(t, "=="))
      return M_EQ;
    if (M_IS(t, "!="))
      return M_NE;
    if (M_IS(t, "<="))
      return M_LE;
    if (M_IS(t, ">="))
      return M_GE;
  }
  return M_COPY;
}
/* Shared final analysis for text and typed frontends. */
static inline int m_finish(MProgram *f) {
  memset(f->incoming, 0, (size_t)f->len);
  memset(f->last, 0, sizeof f->last);
  f->straight = !f->calls;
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
/* Return the failing line, or zero. A local introduced inside a block dies at its end. */
static inline int m_parse_one(const char *src, MProgram *f, const MModule *prev) {
  f->calls = 0;
  MScope s;
  s.count = s.depth = 0;
  f->name[0] = 0;
  f->buffer = 0;
  uint64_t available = 0;
  f->argc = f->slots = f->len = 0;
  int line = 0, returned = 0, done = 0;
  while (*src) {
    MToken t[32];
    line++;
    int n = m_tokens(&src, t);
    if (!n)
      continue;
    if (n < 0 || done)
      return line;
    if (!*f->name) {
      if (n < 6 || !M_IS(t[0], "meaning") || !m_name(t[1]) || !M_IS(t[2], "(") ||
          !M_IS(t[n - 3], ")") || !M_IS(t[n - 2], "->") ||
          (!M_IS(t[n - 1], "u64") && !M_IS(t[n - 1], "bytes")))
        return line;
      memcpy(f->name, t[1].p, t[1].len);
      f->name[t[1].len] = 0;
      f->buffer = n >= 9 && M_IS(t[5], "bytes");
      if (M_IS(t[n - 1], "bytes")) {
        if (n != 17 || !f->buffer)
          return line;
        f->buffer = 2;
      }
      for (int i = 3; i < n - 3; i += 4) {
        if (s.count >= M_ARGS || i + 2 >= n - 3 || !m_name(t[i]) || m_lookup(&s, t[i]) >= 0 ||
            !M_IS(t[i + 1], ":") ||
            !(i < 3 + 4 * f->buffer ? M_IS(t[i + 2], "bytes") : M_IS(t[i + 2], "u64")) ||
            (i + 3 != n - 3 && (!M_IS(t[i + 3], ",") || i + 4 == n - 3)))
          return line;
        s.names[s.count++] = t[i];
      }
      if (f->buffer && s.count < 2)
        return line;
      f->slots = f->argc = s.count;
      continue;
    }
    if (n == 1 && M_IS(t[0], "end")) {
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
    if (f->buffer == 2) {
      int disjoint = (n == 5 || n == 7) && M_IS(t[n - 1], "disjoint");
      n -= disjoint;
      if (at || (n != 4 && n != 6) || !M_IS(t[0], "map") || !m_same(t[1], s.names[0]) ||
          !M_IS(t[2], "=") || !m_same(t[n - 1], s.names[1]))
        return line;
      int op = n == 4 ? M_COPY : m_operator(t[4]);
      if (n == 6 && (!m_same(t[3], s.names[0]) || op < M_AND || op > M_XOR))
        return line;
      i->op = M_MAP;
      i->a.id = op;
      i->b.id = disjoint;
      returned = 1;
      continue;
    }
    if (n == 1 && M_IS(t[0], "else")) {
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
    int loop = M_IS(t[0], "while"), cond = loop || M_IS(t[0], "if"), ret = M_IS(t[0], "return");
    /* The first argument is an opaque cursor. Only advance can change
     * it or the remaining length. Retain a lower bound within one arm. */
    if (f->buffer) {
      if (n == 3 && M_IS(t[0], "advance") && m_same(t[1], s.names[0])) {
        if (!m_value(&s, t[2], &i->a) || i->a.id >= 0 || !i->a.n || i->a.n > 32 ||
            i->a.n > available)
          return line;
        i->op = M_ADVANCE;
        available -= i->a.n;
        continue;
      }
      int load = n == 5 && M_IS(t[1], "=");
      int k = load ? 2 : 0;
      if ((load || n == 4) && m_same(t[k + 1], s.names[0])) {
        MToken op = t[k];
        int width = (load ? M_IS(op, "load8") : M_IS(op, "store8"))     ? 1
                    : (load ? M_IS(op, "load32") : M_IS(op, "store32")) ? 4
                    : (load ? M_IS(op, "load64") : M_IS(op, "store64")) ? 8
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
        if (m_same(t[0], s.names[0]) || !m_name(t[0]))
          return line;
        i->op = M_LOAD;
      } else {
        for (int q = 0; q < n; q++)
          if (m_same(t[q], s.names[0]))
            return line;
      }
      if (!ret && !cond && m_same(t[0], s.names[1]))
        return line;
    }
    int k = cond || ret ? 1 : 2;
    if (prev && !ret && !cond && n >= 6 && M_IS(t[2], "call") && M_IS(t[4], "(") &&
        M_IS(t[n - 1], ")")) {
      int u = 0;
      while (u < prev->count && (strlen(prev->unit[u].name) != t[3].len ||
                                 memcmp(prev->unit[u].name, t[3].p, t[3].len)))
        u++;
      if (u == prev->count)
        return line;
      int arity = prev->unit[u].argc;
      if (n != (arity ? 5 + 2 * arity : 6))
        return line;
      for (int k = 0; k < arity; k++) {
        int v = m_lookup(&s, t[5 + 2 * k]);
        if (v < 0 || (k && !M_IS(t[4 + 2 * k], ",")))
          return line;
        i->a.n |= (uint64_t)v << (8 * k);
      }
      i->a.id = arity;
      i->b.id = u;
      i->op = M_CALL;
      f->calls = 1;
    } else if (i->op != M_LOAD) {
      if ((n != k + 1 && n != k + 3) || !m_value(&s, t[k], &i->a))
        return line;
      i->op = M_COPY;
      if (n == k + 3) {
        int op = m_operator(t[k + 1]);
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
      if (!m_name(t[0]) || !M_IS(t[1], "="))
        return line;
      i->dst = m_lookup(&s, t[0]);
      if (i->dst < 0) {
        if (s.count == M_VARS)
          return line;
        i->dst = s.count;
        s.names[s.count++] = t[0];
        if (f->slots < s.count)
          f->slots = s.count;
      }
    }
  }
  if (!done)
    return line + 1;
  return m_finish(f);
}
#undef M_IS
static inline int m_parse(const char *src, MProgram *f) { return m_parse_one(src, f, NULL); }
/* Borrow writable source during parsing only. Restore the delimiter even on error. */
static inline int m_parse_module(char *src, MModule *m) {
  m->count = 0;
  if (strncmp(src, "module\n", 7) || strlen(src) > 65536)
    return 1;
  src += 7;
  for (;;) {
    if (m->count == M_FUNCTIONS)
      return 1;
    char *end = strstr(src, "\n---\n");
    if (end)
      *end = 0;
    MProgram *f = &m->unit[m->count];
    int err = m_parse_one(src, f, m);
    if (end)
      *end = '\n';
    if (err || f->buffer || (f->calls && f->slots > M_CALL_SLOTS))
      return 1;
    for (int j = 0; j < m->count; j++)
      if (!strcmp(m->unit[j].name, f->name))
        return 1;
    m->count++;
    if (!end)
      return 0;
    src = end + 5;
  }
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
static inline int m_execute(const MProgram *f, const MProgram *all, uint64_t *r,
                            unsigned char *data, uint64_t *result, int *fuel) {
  size_t pos = 0;
  int pc = 0;
  while (*fuel > 0) {
    (*fuel)--;
    const MInsn *i = f->code + pc++;
    if (i->op == M_CALL) {
      uint64_t args[M_VARS + 1] = {0};
      for (int j = 0; j < i->a.id; j++)
        args[j] = r[m_arg(i, j)];
      if (m_execute(all + i->b.id, all, args, NULL, &r[i->dst], fuel))
        return 1;
      continue;
    }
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
static inline int m_eval(char *src, int argc, const char *const *argv, uint64_t *result,
                         char *mapped) {
  int fuel = 100000;
  if (!strncmp(src, "module\n", 7)) {
    MModule m;
    if (m_parse_module(src, &m))
      return 1;
    MProgram *entry = &m.unit[m.count - 1];
    if (argc != entry->argc)
      return 1;
    uint64_t args[M_VARS + 1] = {0};
    for (int j = 0; j < argc; j++) {
      MValue v;
      if (strlen(argv[j]) > 63 || !m_number(argv[j], strlen(argv[j]), &v))
        return 1;
      args[j] = v.n;
    }
    return m_execute(entry, m.unit, args, NULL, result, &fuel);
  }
  MProgram f;
  if (m_parse(src, &f) || argc != f.argc)
    return 1;
  uint64_t r[M_VARS + 1] = {0};

  unsigned char data[32768];

  for (int j = f.buffer; j < f.argc; j++) {
    MValue v;
    if (strlen(argv[j]) > 63 || !m_number(argv[j], strlen(argv[j]), &v))
      return 1;
    r[j] = v.n;
  }
  if (f.buffer == 2) {
    if (r[2] > sizeof data)
      return 1;
    const char *digits = "0123456789abcdef";
    for (int k = 0; k < 2; k++) {
      const char *h = argv[k];
      if (strncmp(h, "0x", 2) || strlen(h + 2) != 2 * r[2])
        return 1;
      for (size_t j = 0; j < r[2]; j++) {
        char pair[] = {'0', 'x', h[2 + 2 * j], h[3 + 2 * j], 0};
        MValue v;
        if (!m_number(pair, 4, &v))
          return 1;
        unsigned char b = (unsigned char)v.n;
        if (!k) {
          data[j] = b;
          continue;
        }
        int op = f.code[0].a.id;
        if (op == M_XOR)
          b ^= data[j];
        if (op == M_AND)
          b &= data[j];
        if (op == M_OR)
          b |= data[j];
        mapped[2 + 2 * j] = digits[b >> 4];
        mapped[3 + 2 * j] = digits[b & 15];
      }
    }
    mapped[0] = '0';
    mapped[1] = 'x';
    mapped[2 + 2 * r[2]] = 0;
    return 0;
  }
  if (f.buffer) {
    const char *hex = argv[0];
    if (r[1] > sizeof data || strncmp(hex, "0x", 2) || strlen(hex + 2) != 2 * r[1])
      return 1;
    for (size_t j = 0; j < r[1]; j++) {
      char pair[] = {'0', 'x', hex[2 + 2 * j], hex[3 + 2 * j], 0};
      MValue v;
      if (!m_number(pair, 4, &v))
        return 1;
      data[j] = (unsigned char)v.n;
    }
  }
  return m_execute(&f, NULL, r, data, result, &fuel);
}
static inline int m_command(int argc, const char *const *argv) {
  char *src = argc ? m_read(argv[0]) : NULL;
  uint64_t result = 0;
  char mapped[65539];
  mapped[0] = 0;
  int rc = !src || m_eval(src, argc - 1, argv + 1, &result, mapped);
  free(src);
  if (!rc && mapped[0])
    puts(mapped);
  else if (!rc)
    printf("%llu\n", (unsigned long long)result);
  if (rc)
    fprintf(stderr, "invalid meaning program, arguments or execution limit\n");
  return rc;
}
#endif
