/* Public C99 syntax tree for whole meaning functions. All names and arrays
 * are borrowed. Keep them alive through rendering. See docs/MEANING_API.md. */
#ifndef FP_MEANING_BUILDER_H
#define FP_MEANING_BUILDER_H
#include "../../../common/meaning.h"

typedef struct {
  const char *name;
  uint64_t number;
} fp_m_atom;
typedef struct {
  fp_m_atom left;
  const char *op;
  fp_m_atom right;
} fp_m_expr;
typedef struct fp_m_statement fp_m_statement;
typedef struct {
  const fp_m_statement *items;
  size_t count;
} fp_m_block;
typedef enum {
  FP_M_ASSIGN,
  FP_M_RETURN,
  FP_M_IF,
  FP_M_WHILE,
  FP_M_CALL,
  FP_M_LOAD,
  FP_M_STORE,
  FP_M_ADVANCE,
  FP_M_MAP
} fp_m_kind;
struct fp_m_statement {
  fp_m_kind kind;
  const char *target, *source;
  fp_m_expr value;
  fp_m_block body, otherwise;
  const char *args[M_ARGS];
  size_t argc;
  uint64_t offset;
  unsigned width;
  int disjoint;
};
typedef struct {
  const char *name;
  int bytes;
} fp_m_param;
typedef struct {
  const char *name;
  fp_m_param params[M_ARGS];
  size_t argc;
  fp_m_block body;
  int returns_bytes;
} fp_m_function;
typedef struct {
  const fp_m_function *functions;
  size_t count;
} fp_m_program;

#ifndef __cplusplus
/* These compound literals live until the end of the enclosing C block. */
#define FP_M_BLOCK(...)                                                                            \
  ((fp_m_block){(const fp_m_statement[]){__VA_ARGS__},                                             \
                sizeof((const fp_m_statement[]){__VA_ARGS__}) / sizeof(fp_m_statement)})
#define FP_M_PROGRAM(...)                                                                          \
  ((fp_m_program){(const fp_m_function[]){__VA_ARGS__},                                            \
                  sizeof((const fp_m_function[]){__VA_ARGS__}) / sizeof(fp_m_function)})
static inline fp_m_expr fp_m_ref(const char *name) {
  return (fp_m_expr){.left = {name ? name : "", 0}};
}
static inline fp_m_expr fp_m_num(uint64_t n) { return (fp_m_expr){.left = {NULL, n}}; }
static inline fp_m_expr fp_m_bin(fp_m_expr a, const char *op, fp_m_expr b) {
  return (fp_m_expr){a.left, a.op || b.op || !op ? "" : op, b.left};
}
static inline fp_m_statement fp_m_assign(const char *d, fp_m_expr e) {
  return (fp_m_statement){.kind = FP_M_ASSIGN, .target = d, .value = e};
}
static inline fp_m_statement fp_m_ret(fp_m_expr e) {
  return (fp_m_statement){.kind = FP_M_RETURN, .value = e};
}
static inline fp_m_statement fp_m_if(fp_m_expr e, fp_m_block yes, fp_m_block no) {
  return (fp_m_statement){.kind = FP_M_IF, .value = e, .body = yes, .otherwise = no};
}
static inline fp_m_statement fp_m_while(fp_m_expr e, fp_m_block body) {
  return (fp_m_statement){.kind = FP_M_WHILE, .value = e, .body = body};
}
static inline fp_m_statement fp_m_call(const char *d, const char *callee, size_t argc,
                                       const char *const *args) {
  fp_m_statement s = {.kind = FP_M_CALL, .target = d, .source = callee, .argc = argc};
  if (args && argc <= M_ARGS)
    for (size_t i = 0; i < argc; i++)
      s.args[i] = args[i];
  return s;
}
static inline fp_m_statement fp_m_load(const char *d, unsigned bits, const char *p, uint64_t off) {
  return (fp_m_statement){
      .kind = FP_M_LOAD, .target = d, .source = p, .width = bits, .offset = off};
}
static inline fp_m_statement fp_m_store(unsigned bits, const char *p, uint64_t off, fp_m_expr e) {
  return (fp_m_statement){
      .kind = FP_M_STORE, .target = p, .width = bits, .offset = off, .value = e};
}
static inline fp_m_statement fp_m_advance(const char *p, uint64_t n) {
  return (fp_m_statement){.kind = FP_M_ADVANCE, .target = p, .offset = n};
}
static inline fp_m_statement fp_m_map(const char *d, const char *s, const char *op, int disjoint) {
  return (fp_m_statement){
      .kind = FP_M_MAP, .target = d, .source = s, .value = {.op = op}, .disjoint = disjoint};
}
#endif

/* Collect errors in the writer. No user string goes to the parser
 * until its entire token has been checked. */
typedef struct {
  char *out;
  size_t len, cap;
  int bad;
} fp_write_writer;
static inline void fp_write_put(fp_write_writer *w, const char *s) {
  if (w->bad)
    return;
  size_t n = strlen(s);
  if (n >= w->cap - w->len) {
    w->bad = 1;
    return;
  }
  memcpy(w->out + w->len, s, n + 1);
  w->len += n;
}
static inline void fp_write_id(fp_write_writer *w, const char *s) {
  if (!s || !m_alpha(*s)) {
    w->bad = 1;
    return;
  }
  for (size_t j = 1; s[j]; j++)
    if (!m_alpha(s[j]) && !m_digit(s[j])) {
      w->bad = 1;
      return;
    }
  fp_write_put(w, s);
}
static inline void fp_write_number(fp_write_writer *w, uint64_t n) {
  char digits[24];
  snprintf(digits, sizeof digits, "%llu", (unsigned long long)n);
  fp_write_put(w, digits);
}
static inline void fp_write_atom(fp_write_writer *w, fp_m_atom a) {
  if (a.name)
    fp_write_id(w, a.name);
  else
    fp_write_number(w, a.number);
}
static inline void fp_write_expr(fp_write_writer *w, fp_m_expr e) {
  fp_write_atom(w, e.left);
  if (!e.op)
    return;
  static const char *const ops[] = {"+",  "-",  "*",  "/",  "%", "&",  "|", "^",
                                    "<<", ">>", "==", "!=", "<", "<=", ">", ">="};
  for (size_t j = 0; j < sizeof ops / sizeof *ops; j++)
    if (!strcmp(e.op, ops[j])) {
      fp_write_put(w, " ");
      fp_write_put(w, e.op);
      fp_write_put(w, " ");
      fp_write_atom(w, e.right);
      return;
    }
  w->bad = 1;
}
static inline void fp_write_render(fp_write_writer *w, fp_m_block block, unsigned depth) {
  if (depth > M_DEPTH || (block.count && !block.items)) {
    w->bad = 1;
    return;
  }
  for (size_t j = 0; j < block.count && !w->bad; j++) {
    const fp_m_statement *s = &block.items[j];
    switch (s->kind) {
    case FP_M_ASSIGN:
      fp_write_id(w, s->target);
      fp_write_put(w, " = ");
      fp_write_expr(w, s->value);
      break;
    case FP_M_RETURN:
      fp_write_put(w, "return ");
      fp_write_expr(w, s->value);
      break;
    case FP_M_IF:
    case FP_M_WHILE:
      fp_write_put(w, s->kind == FP_M_IF ? "if " : "while ");
      fp_write_expr(w, s->value);
      fp_write_put(w, "\n");
      fp_write_render(w, s->body, depth + 1);
      if (s->otherwise.count) {
        if (s->kind != FP_M_IF)
          w->bad = 1;
        fp_write_put(w, "else\n");
        fp_write_render(w, s->otherwise, depth + 1);
      }
      fp_write_put(w, "end");
      break;
    case FP_M_CALL:
      if (s->argc > M_ARGS) {
        w->bad = 1;
        return;
      }
      fp_write_id(w, s->target);
      fp_write_put(w, " = call ");
      fp_write_id(w, s->source);
      fp_write_put(w, "(");
      for (size_t k = 0; k < s->argc; k++) {
        if (k)
          fp_write_put(w, ", ");
        fp_write_id(w, s->args[k]);
      }
      fp_write_put(w, ")");
      break;
    case FP_M_LOAD:
    case FP_M_STORE:
      if (s->width != 8 && s->width != 32 && s->width != 64) {
        w->bad = 1;
        return;
      }
      if (s->kind == FP_M_LOAD) {
        fp_write_id(w, s->target);
        fp_write_put(w, " = load");
      } else
        fp_write_put(w, "store");
      fp_write_number(w, s->width);
      fp_write_put(w, " ");
      fp_write_id(w, s->kind == FP_M_LOAD ? s->source : s->target);
      fp_write_put(w, " ");
      fp_write_number(w, s->offset);
      if (s->kind == FP_M_STORE) {
        if (s->value.op)
          w->bad = 1;
        fp_write_put(w, " ");
        fp_write_atom(w, s->value.left);
      }
      break;
    case FP_M_ADVANCE:
      fp_write_put(w, "advance ");
      fp_write_id(w, s->target);
      fp_write_put(w, " ");
      fp_write_number(w, s->offset);
      break;
    case FP_M_MAP: {
      const char *op = s->value.op;
      fp_write_put(w, "map ");
      fp_write_id(w, s->target);
      fp_write_put(w, " = ");
      if (op && *op) {
        if (op[1] || !strchr("&|^", *op)) {
          w->bad = 1;
          return;
        }
        fp_write_id(w, s->target);
        fp_write_put(w, " ");
        fp_write_put(w, op);
        fp_write_put(w, " ");
      }
      fp_write_id(w, s->source);
      if (s->disjoint)
        fp_write_put(w, " disjoint");
      break;
    }
    default:
      w->bad = 1;
      return;
    }
    fp_write_put(w, "\n");
  }
}
/* Return byte length excluding NUL. Zero signals invalid input or insufficient space. */
static inline size_t fp_m_source(fp_m_program p, char *out, size_t cap) {
  if (!out || !cap || !p.functions || !p.count || p.count > M_FUNCTIONS)
    return 0;
  fp_write_writer w = {out, 0, cap > 65537 ? 65537 : cap, 0};
  if (p.count > 1)
    fp_write_put(&w, "module\n");
  for (size_t j = 0; j < p.count; j++) {
    const fp_m_function *f = &p.functions[j];
    if (f->argc > M_ARGS)
      return 0;
    if (j)
      fp_write_put(&w, "---\n");
    fp_write_put(&w, "meaning ");
    fp_write_id(&w, f->name);
    fp_write_put(&w, "(");
    for (size_t k = 0; k < f->argc; k++) {
      if (k)
        fp_write_put(&w, ", ");
      fp_write_id(&w, f->params[k].name);
      fp_write_put(&w, f->params[k].bytes ? ": bytes" : ": u64");
    }
    fp_write_put(&w, f->returns_bytes ? ") -> bytes\n" : ") -> u64\n");
    fp_write_render(&w, f->body, 0);
    fp_write_put(&w, "end\n");
  }
  if (w.bad)
    return 0;
  MModule checked;
  int err = p.count > 1 ? m_parse_module(out, &checked) : m_parse(out, checked.unit);
  return err ? 0 : w.len;
}
static inline int fp_m_evaluate(fp_m_program p, int argc, const char *const *args, char *out,
                                size_t cap) {
  char text[65537], mapped[65539];
  mapped[0] = 0;
  uint64_t value = 0;
  if (!out || !cap || argc < 0 || argc > M_ARGS || (argc && !args) ||
      !fp_m_source(p, text, sizeof text))
    return 0;
  for (int i = 0; i < argc; i++)
    if (!args[i])
      return 0;
  if (m_eval(text, argc, args, &value, mapped))
    return 0;
  int n = mapped[0] ? snprintf(out, cap, "%s", mapped)
                    : snprintf(out, cap, "%llu", (unsigned long long)value);
  return n >= 0 && (size_t)n < cap;
}
#endif
