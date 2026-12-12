/* encoder.c – encoders generated from a rule database (docs/ENCODERS.md): database text in, C99 out.
 *
 * Layer: port L4 generator over the rule database text (docs/RULEDB.md) only: no engine, no library.
 * Mirrors ports/python/fiat/encoder.py, the reference; the C it writes needs nothing but <stdint.h>
 * and <string.h>, has no mutable globals, and encodes each rule as the engine does for the operands
 * its linear, non-pc forms cover.
 *
 * Generated file (all of it in one translation unit; a tool may also #include it):
 *   enum CLASS { CLASS_REG = value, ... }   one per register class, in database order (a class with
 *                                            a value outside int gets int64_t and macros instead)
 *   int _fiat_lookup_CLASS(name, &value)    a register's value by name: 1 found, 0 not
 *   int RULEFN(operands..., uint8_t *out)   one per rule with a usable form, operands in pattern order:
 *                                            registers as enum CLASS, numbers as int64_t, after the
 *                                            statement's address (int64_t at) when a form has a relative
 *                                            operand. Writes the bytes to out (at least _fiat_max_bytes)
 *                                            and returns their count, or -1 when no form covers them
 *   int _fiat_why_RULEFN(..., out, &why)    the same; on -1, *why (if why is not null) is the reason
 *                                            (docs/ENCODERS.md, "Reasons"), a static string
 *   int _fiat_encode(id, at, nargs, args, out)  BY_ID: by rule identity and the statement's address
 *                                            (dropped where unused), operands as strings (a register by
 *                                            name or value, a number in decimal); -2 for an unknown id
 *   int _fiat_encode_why(..., out, &why)    the same, with the reason
 *
 * Each form checks its register and number conditions, then the conditions carried from the model (an
 * earlier arm's guard negated, its arm's guard, the arm's leading asserts) as `&& _fiat_ok(...)`; a form
 * with none carries no reason scaffolding. The first refusal reason of a form whose register and number
 * conditions held is kept in _fiat_no.
 *
 * Names follow the spec: head, then one word per operand (its class, or `n`), every character outside
 * [A-Za-z0-9_] as `_`, a leading digit prefixed `_`, a C99 keyword suffixed `_`, a repeat `_2`, `_3`, ...
 * C also reserves the standard library's function names: a whole name that is one gets `_` appended.
 * Generated code's own names begin with `_fiat_`. Enum constants are CLASS_REG, made unique (`_2`, ...)
 * against function names, keywords and each other.
 *
 * Encoding: an operand's bits that differ from the form's base select columns; a field (single-bit
 * columns whose operand and output bits both count up, as the reference's runs()) is one shift and
 * mask into a 64-bit word array (output byte j is bits 8*(j%8) of word j/8), other columns one test
 * and XOR per word. Invariants: the output depends only on the database text and the source name;
 * no hash order or address reaches it. */
#include "fp_internal.h"
#include <stdint.h>

typedef struct { uint8_t *b; int n; } Bytes;
typedef struct { const char *name; i64 v; } Reg;
typedef struct {
  const char *name; VEC(Reg) regs;
  const char *tag; bool isenum; VEC(const char *) consts;   /* per unique name, in first-seen order */
  VEC(int32_t) uniq;                                         /* reg index (last value) per unique name */
} Class;
typedef struct { const char *id, *head, *pat, *where; } Rule;
typedef struct { int i; Bytes b; } Col;
typedef struct {
  const char *name, *cls, *base; VEC(Col) cols; VEC(const char *) regs;
  bool hasneg; i64 neg; Bytes sign;
  bool rel; i64 bias;                            /* a relative operand: its offset v - at - bias is learned */
} Op;
typedef struct { const char *id; i64 k, arm; Bytes bytes; bool pc, linear; VEC(Op) ops; } Form;
typedef struct { const char **t; int n; } Toks;   /* model tokens, strings kept whole */
typedef struct { Toks guard; VEC(Toks) body; } Arm;   /* body: top-level nodes; an `if` node is {"if"} */
typedef struct { const char *id; VEC(Arm) arms; } Arms;
typedef struct {
  Arena a; VEC(Class) classes; VEC(Rule) rules; VEC(Form) forms; VEC(Arms) arms;
  unsigned use;              /* condition helpers the generated code needs (USE_*) */
  bool carry; int temps;     /* the rule being written: has carried conditions; temporaries they need */
  bool at;                   /* the rule being written takes the statement's address */
  VEC(const char *) taken;   /* function names and enum constants, for uniqueness */
  char err[256];
} Gen;

/* ---------------------------------------------------------------- reading the database */
static bool is_ws(char c) { return c == ' ' || c == '\t' || c == '\r' || c == '\f' || c == '\v'; }
static char *strip(char *s) {
  while (is_ws(*s)) s++;
  char *e = s + strlen(s);
  while (e > s && is_ws(e[-1])) *--e = 0;
  return s;
}
static bool starts(const char *s, const char *p) { return !strncmp(s, p, strlen(p)); }
static char *tok(char **p) {                     /* next whitespace-separated word, NUL-terminated in place */
  char *s = *p;
  while (is_ws(*s)) s++;
  if (!*s) { *p = s; return NULL; }
  char *e = s;
  while (*e && !is_ws(*e)) e++;
  if (*e) *e++ = 0;
  *p = e;
  return s;
}
static char *dup(Gen *g, const char *s, size_t n) {
  char *r = grab(&g->a, n + 1);
  memcpy(r, s, n);
  return r;
}

static bool parse_num(const char *s, i64 *out) {   /* 0xHEX or -0xHEX, as a 64-bit pattern */
  bool neg = *s == '-';
  if (neg) s++;
  if (s[0] != '0' || (s[1] != 'x' && s[1] != 'X') || !s[2]) return false;
  u64 v = 0;
  for (s += 2; *s; s++) {
    int d = *s >= '0' && *s <= '9' ? *s - '0' : *s >= 'a' && *s <= 'f' ? *s - 'a' + 10 : *s >= 'A' && *s <= 'F' ? *s - 'A' + 10 : -1;
    if (d < 0) return false;
    v = v << 4 | (u64)d;
  }
  *out = (i64)(neg ? 0 - v : v);
  return true;
}
static bool parse_hex(Gen *g, const char *s, Bytes *out) {   /* `-` (none) or hex pairs, in order */
  out->b = NULL; out->n = 0;
  if (!s) return false;
  if (!strcmp(s, "-")) return true;
  size_t n = strlen(s);
  if (n % 2) return false;
  out->b = grab(&g->a, n / 2); out->n = (int)(n / 2);
  for (size_t i = 0; i < n; i++) {
    char c = s[i];
    int d = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
    if (d < 0) return false;
    out->b[i / 2] = (uint8_t)(out->b[i / 2] << 4 | d);
  }
  return true;
}

static Class *find_class(Gen *g, const char *name) {
  for (i64 i = 0; i < g->classes.n; i++) if (!strcmp(g->classes.v[i].name, name)) return &g->classes.v[i];
  return NULL;
}
static bool reg_value(const Class *c, const char *name, i64 *v) {   /* the last value given to name */
  for (i64 i = c->regs.n - 1; i >= 0; i--) if (!strcmp(c->regs.v[i].name, name)) { *v = c->regs.v[i].v; return true; }
  return false;
}

/* A model line's tokens, as the reference's TOK: `"(?:\\.|[^"\\])*"|\S+`. */
static Toks toks(Gen *g, const char *s) {
  VEC(const char *) v = {0};
  for (;;) {
    while (is_ws(*s) || *s == '\n') s++;
    if (!*s) break;
    const char *e = s;
    if (*s == '"') {                             /* a whole string, if it closes */
      const char *q = s + 1;
      while (*q && *q != '"' && !(*q == '\\' && !q[1])) q += *q == '\\' ? 2 : 1;
      if (*q == '"') e = q + 1;
    }
    if (e == s) while (*e && !is_ws(*e) && *e != '\n') e++;
    *VEC_PUSH(v) = dup(g, s, (size_t)(e - s));
    s = e;
  }
  Toks t = {grab(&g->a, sizeof *t.t * (size_t)(v.n + 1)), (int)v.n};
  if (v.n) memcpy(t.t, v.v, sizeof *t.t * (size_t)v.n);
  free(v.v);
  return t;
}

#define BAD(...) do { snprintf(g->err, sizeof g->err, __VA_ARGS__); return false; } while (0)

static bool read_db(Gen *g, char *text) {
  VEC(char *) lines = {0};
  for (char *p = text;;) {
    char *nl = strchr(p, '\n');
    *VEC_PUSH(lines) = p;
    if (!nl) break;
    *nl = 0; p = nl + 1;
  }
  bool ok = false;
  i64 i = 1, n = lines.n;
  Class *cls = NULL;
  Form *f = NULL;
  bool safe = false;
  i64 arms = -1;                                  /* index into g->arms of the open top-level rule, or -1 */
  if (strcmp(lines.v[0], "fiat-ruledb 2")) { snprintf(g->err, sizeof g->err, "not a fiat-ruledb 2 file\n"); goto out; }
  for (; i < n && strcmp(lines.v[i], "forms"); i++) {
    char *l = lines.v[i];
    if (starts(l, "class ")) {
      if ((cls = find_class(g, l + 6))) cls->regs.n = 0;   /* a class seen again starts over */
      else { cls = VEC_PUSH(g->classes); cls->name = dup(g, l + 6, strlen(l + 6)); }
    } else if (starts(l, "  reg ") && cls) {
      char *p = l, *w[4]; int k = 0;
      while (k < 4 && (w[k] = tok(&p))) k++;
      Reg *r = VEC_PUSH(cls->regs);
      if (k != 3 || !parse_num(w[1], &r->v)) { snprintf(g->err, sizeof g->err, "line %lld: bad reg\n", (long long)i + 1); goto out; }
      r->name = dup(g, w[2], strlen(w[2]));
    } else {
      char *s = strip(l);
      if (starts(s, "rule ") && i + 1 < n && starts(strip(lines.v[i + 1]), "pat ")) {
        const char *pat = strip(lines.v[i + 1]) + 4;
        char *p = s, *w[3]; int k = 0;
        while (k < 3 && (w[k] = tok(&p))) k++;
        Rule *r = VEC_PUSH(g->rules);
        r->id = dup(g, w[1], strlen(w[1]));
        r->where = k > 2 ? dup(g, w[2], strlen(w[2])) : "";
        r->pat = dup(g, pat, strlen(pat));
        const char *sp = strchr(pat, ' ');
        r->head = dup(g, pat, sp ? (size_t)(sp - pat) : strlen(pat));
        arms = -1;
        if (*l != ' ') {                         /* a top-level rule: its arms (one list per identity) */
          for (arms = 0; arms < g->arms.n && strcmp(g->arms.v[arms].id, r->id); arms++) ;
          if (arms == g->arms.n) VEC_PUSH(g->arms)->id = r->id;
        }
      } else if (arms >= 0 && starts(l, "  arm") && (!l[5] || l[5] == ' ')) {
        VEC_PUSH(g->arms.v[arms].arms)->guard = toks(g, l + 5);
      } else if (arms >= 0 && g->arms.v[arms].arms.n && starts(l, "    ") && l[4] && l[4] != ' ') {
        Arm *m = &g->arms.v[arms].arms.v[g->arms.v[arms].arms.n - 1];
        static const char *const IF[] = {"if"};
        if (starts(l, "    stmt ")) *VEC_PUSH(m->body) = toks(g, l + 9);
        else { Toks *t = VEC_PUSH(m->body); t->t = (const char **)IF; t->n = 1; }
      } else if (*l != ' ') arms = -1;
    }
  }
  if (i >= n) { snprintf(g->err, sizeof g->err, "no forms section\n"); goto out; }
  for (i++; i < n && strcmp(lines.v[i], "end"); i++) {
    char *p = lines.v[i], *k = tok(&p);
    char *a = k ? tok(&p) : NULL;
    if (!k) continue;
    Op *op = f && f->ops.n ? &f->ops.v[f->ops.n - 1] : NULL;
    bool good = true;
    if (!strcmp(k, "form")) {
      char *b = tok(&p);
      f = VEC_PUSH(g->forms);
      good = a && b;
      if (good) { f->id = dup(g, a, strlen(a)); f->k = strtoll(b, NULL, 10); }
    } else if (!f) good = false;
    else if (!strcmp(k, "bytes")) good = parse_hex(g, a, &f->bytes);
    else if (!strcmp(k, "pc")) f->pc = true;
    else if (!strcmp(k, "path")) {
      char *b = tok(&p);
      good = a && b;
      if (good) f->arm = strtoll(b, NULL, 10);
      safe = true;
      /* The path omits the arguments needed to check a helper's conditions. */
      while (tok(&p)) {
        char *id = tok(&p);
        if (!id || !tok(&p)) { good = false; break; }
        i64 r = 0;
        while (r < g->arms.n && strcmp(g->arms.v[r].id, id)) r++;
        if (r == g->arms.n || g->arms.v[r].arms.n != 1) { safe = false; break; }
        const Arm *m = &g->arms.v[r].arms.v[0];
        if (m->guard.n) safe = false;
        for (i64 j = 0; j < m->body.n; j++) {
          Toks st = m->body.v[j];
          if (st.n && (!strcmp(st.t[0], "assert") || !strcmp(st.t[0], "if"))) safe = false;
        }
      }
    }
    else if (!strcmp(k, "linear")) f->linear = safe && a && !strcmp(a, "1");
    else if (!strcmp(k, "op")) {
      char *c = tok(&p), *w = tok(&p), *bias = NULL;
      if (c && w && !strcmp(c, "num") && !strcmp(w, "rel")) { bias = tok(&p); (void)tok(&p); }
      char *b = tok(&p);
      good = a && c && b;
      if (good) {
        op = VEC_PUSH(f->ops);
        op->name = dup(g, a, strlen(a));
        op->cls = strcmp(c, "num") ? dup(g, c, strlen(c)) : NULL;
        op->base = dup(g, b, strlen(b));
        if (bias) { op->rel = true; op->bias = strtoll(bias, NULL, 10); }
      }
    } else if (!op) good = false;
    else if (!strcmp(k, "regs")) {
      op->regs.n = 0;
      for (char *r = a; r; r = tok(&p)) *VEC_PUSH(op->regs) = dup(g, r, strlen(r));
    } else if (!strcmp(k, "col")) {
      Bytes b;
      good = a && parse_hex(g, tok(&p), &b);
      if (good) {
        int ix = atoi(a); Col *c = NULL;
        for (i64 j = 0; j < op->cols.n; j++) if (op->cols.v[j].i == ix) c = &op->cols.v[j];   /* a dict: last wins */
        if (!c) { c = VEC_PUSH(op->cols); c->i = ix; }
        c->b = b;
      }
    } else if (!strcmp(k, "neg")) {
      (void)tok(&p);
      good = a && parse_num(a, &op->neg) && parse_hex(g, tok(&p), &op->sign);
      op->hasneg = true;
    }
    if (!good) { snprintf(g->err, sizeof g->err, "line %lld: bad `%s`\n", (long long)i + 1, k); goto out; }
  }
  if (i >= n) { snprintf(g->err, sizeof g->err, "no end line\n"); goto out; }
  ok = true;
out:
  free(lines.v);
  return ok;
}

/* ---------------------------------------------------------------- names */
static const char *const KEYWORDS =   /* C99 keywords */
  " auto break case char const continue default do double else enum extern float for goto if inline int long"
  " register restrict return short signed sizeof static struct switch typedef union unsigned void volatile while"
  " _Bool _Complex _Imaginary ";
static const char *const LIBC =       /* C99 library functions a generated name must not redefine */
  " remove rename tmpfile tmpnam fclose fflush fopen freopen setbuf setvbuf fprintf fscanf printf scanf snprintf"
  " sprintf sscanf vfprintf vfscanf vprintf vscanf vsnprintf vsprintf vsscanf fgetc fgets fputc fputs getc"
  " getchar gets putc putchar puts ungetc fread fwrite fgetpos fseek fsetpos ftell rewind clearerr feof ferror"
  " perror atof atoi atol atoll strtod strtof strtold strtol strtoll strtoul strtoull rand srand calloc free"
  " malloc realloc abort atexit exit _Exit getenv system bsearch qsort abs labs llabs div ldiv lldiv mblen"
  " mbtowc wctomb mbstowcs wcstombs memcpy memmove strcpy strncpy strcat strncat memcmp strcmp strcoll strncmp"
  " strxfrm memchr strchr strcspn strpbrk strrchr strspn strstr strtok memset strerror strlen isalnum isalpha"
  " isblank iscntrl isdigit isgraph islower isprint ispunct isspace isupper isxdigit tolower toupper time clock"
  " difftime mktime asctime ctime gmtime localtime strftime setjmp longjmp signal raise setlocale localeconv"
  " imaxabs imaxdiv main size_t ptrdiff_t wchar_t int8_t int16_t int32_t int64_t uint8_t uint16_t uint32_t"
  " uint64_t intptr_t uintptr_t intmax_t uintmax_t NULL ";
static const char *const MATH =       /* <math.h>, also with an f or l suffix */
  " acos asin atan atan2 cos sin tan acosh asinh atanh cosh sinh tanh exp exp2 expm1 frexp ilogb ldexp log log10"
  " log1p log2 logb modf scalbn scalbln cbrt fabs hypot pow sqrt erf erfc lgamma tgamma ceil floor nearbyint rint"
  " lrint llrint round lround llround trunc fmod remainder remquo copysign nan nextafter nexttoward fdim fmax"
  " fmin fma ";
static bool in_list(const char *list, const char *s, size_t n) {
  for (const char *p = list; (p = strstr(p, " ")) && p[1]; p++)
    if (!strncmp(p + 1, s, n) && p[1 + n] == ' ') return true;
  return false;
}
static bool reserved(const char *s) {
  size_t n = strlen(s);
  if (in_list(KEYWORDS, s, n) || in_list(LIBC, s, n) || in_list(MATH, s, n)) return true;
  return n > 1 && (s[n - 1] == 'f' || s[n - 1] == 'l') && in_list(MATH, s, n - 1);
}

static void ident(Buf *b, const char *s) {       /* the spec's sanitised name, appended */
  size_t at = b->n;
  if (!*s || (*s >= '0' && *s <= '9')) buf_puts(b, "_");
  for (; *s; s++) {
    char c = *s;
    bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_';
    buf_put(b, ok ? &c : "_", 1);
  }
  if (in_list(KEYWORDS, b->d + at, b->n - at)) buf_puts(b, "_");
}
static const char *ident_s(Gen *g, const char *s) {
  Buf b = {0};
  ident(&b, s);
  const char *r = dup(g, b.d, b.n);
  free(b.d);
  return r;
}
static bool taken(Gen *g, const char *s) {
  for (i64 i = 0; i < g->taken.n; i++) if (!strcmp(g->taken.v[i], s)) return true;
  return reserved(s);
}
static const char *unique(Gen *g, const char *s) {   /* s, or s_2, s_3, ...: the first not taken; now taken */
  const char *r = s;
  char t[1100];
  for (int k = 2; taken(g, r); k++) { snprintf(t, sizeof t, "%s_%d", s, k); r = dup(g, t, strlen(t)); }
  *VEC_PUSH(g->taken) = r;
  return r;
}

static bool usable(const Form *f) { return f->linear && !f->pc; }

/* Function name per rule (index into g->rules), NULL for a rule without one; as the reference's names(). */
static const char **fn_names(Gen *g) {
  const char **out = grab(&g->a, sizeof *out * (size_t)(g->rules.n + 1));
  VEC(const char *) seen = {0}; VEC(int) count = {0};
  for (i64 r = 0; r < g->rules.n; r++) {
    const Rule *ru = &g->rules.v[r];
    const Form *last = NULL; bool use = false, done = false;
    for (i64 f = 0; f < g->forms.n; f++)
      if (!strcmp(g->forms.v[f].id, ru->id)) { last = &g->forms.v[f]; use |= usable(last); }
    for (i64 q = 0; q < r; q++) if (out[q] && !strcmp(g->rules.v[q].id, ru->id)) done = true;
    if (!use || done) continue;
    Buf b = {0};
    ident(&b, ru->head);
    for (i64 o = 0; o < last->ops.n; o++) {
      buf_puts(&b, "_");
      if (last->ops.v[o].cls) ident(&b, last->ops.v[o].cls); else buf_puts(&b, "n");
    }
    i64 s = 0;
    while (s < seen.n && strcmp(seen.v[s], b.d)) s++;
    if (s == seen.n) { *VEC_PUSH(seen) = dup(g, b.d, b.n); *VEC_PUSH(count) = 0; }
    int c = ++count.v[s];
    if (c > 1) buf_printf(&b, "_%d", c);
    if (reserved(b.d)) buf_puts(&b, "_");
    out[r] = dup(g, b.d, b.n);
    *VEC_PUSH(g->taken) = out[r];
    free(b.d);
  }
  free(seen.v); free(count.v);
  return out;
}

static int cmp_name(const void *a, const void *b) {
  return strcmp(((const Reg *const *)a)[0]->name, ((const Reg *const *)b)[0]->name);
}

/* ---------------------------------------------------------------- writing C */
static void put_cstr(Buf *b, const char *s) {   /* a C string literal */
  buf_puts(b, "\"");
  for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
    if (*p == '"' || *p == '\\') buf_printf(b, "\\%c", *p);
    else if (*p == '?') buf_puts(b, "?\"\"");     /* no trigraphs */
    else if (*p < 32 || *p > 126) buf_printf(b, "\\%03o", *p);
    else buf_put(b, p, 1);
  }
  buf_puts(b, "\"");
}
static void put_comment_text(Buf *b, const char *s) {   /* text inside a comment: no end, start or trigraph */
  for (; *s; s++) {
    buf_put(b, s, 1);
    if ((s[0] == '*' && s[1] == '/') || (s[0] == '/' && s[1] == '*') || (s[0] == '?' && s[1] == '?')) buf_puts(b, " ");
  }
}
static void put_i64(Buf *b, i64 v) {
  if (v == INT64_MIN) buf_puts(b, "INT64_MIN");
  else if (v >= -2147483647 && v <= 2147483647) buf_printf(b, "%lld", (long long)v);
  else if (v < 0) buf_printf(b, "-INT64_C(%lld)", (long long)-v);
  else buf_printf(b, "INT64_C(%lld)", (long long)v);
}
static void put_u64(Buf *b, u64 v) {
  if (v <= 0xffffffffu) buf_printf(b, "0x%llx", (unsigned long long)v);
  else buf_printf(b, "UINT64_C(0x%llx)", (unsigned long long)v);
}

enum { MAXW = 64 };   /* words per form: 512 bytes */
/* Bytes as little-endian words; false if any set bit lies at or past nbytes or past MAXW words. */
static bool words(const Bytes *x, int nbytes, u64 *w, int nw) {
  memset(w, 0, sizeof *w * (size_t)nw);
  for (int j = 0; j < x->n; j++) {
    if (!x->b[j]) continue;
    if (j >= nbytes) return false;
    w[j / 8] |= (u64)x->b[j] << (j % 8 * 8);
  }
  return true;
}
static int bit_index(const Bytes *x) {          /* the one set bit of x, or -1 if none or more */
  int p = -1;
  for (int j = 0; j < x->n; j++) {
    uint8_t c = x->b[j];
    if (!c) continue;
    if (p >= 0 || (c & (c - 1))) return -1;
    p = j * 8;
    while (!(c & 1)) { c >>= 1; p++; }
  }
  return p;
}
static int cmp_col(const void *a, const void *b) {
  int x = ((const Col *)a)->i, y = ((const Col *)b)->i;
  return (x > y) - (x < y);
}

/* `_fiat_w ^= columns of the set bits of _fiat_d`, as the reference's spread(): fields from runs(). */
static bool spread(Gen *g, Buf *o, Op *op, int nbytes, int nw) {
  qsort(op->cols.v, (size_t)op->cols.n, sizeof *op->cols.v, cmp_col);
  int fi = -1, fn = 0, fp = 0;                   /* the open run: first operand bit, length, first output bit */
  u64 w[MAXW];
  for (i64 k = 0; k <= op->cols.n; k++) {
    Col *c = k < op->cols.n ? &op->cols.v[k] : NULL;
    bool in = c && c->i >= 0 && c->i < 64;     /* a 64-bit operand has no other bits */
    int p = in ? bit_index(&c->b) : -1;
    if (in && p >= 0 && fi >= 0 && fi + fn == c->i && fp + fn == p) { fn++; continue; }
    if (fi >= 0) {                                /* close the run: one shift and mask */
      if (fp + fn > nbytes * 8) BAD("form of %s: a column outside its bytes\n", op->name);
      Buf x = {0};
      if (fi) buf_printf(&x, "(_fiat_d >> %d)", fi); else buf_puts(&x, "_fiat_d");
      if (!(fi == 0 && fn == 64)) {
        Buf y = {0};
        buf_printf(&y, "(%s & ", x.d); put_u64(&y, fn == 64 ? ~(u64)0 : ((u64)1 << fn) - 1); buf_puts(&y, ")");
        free(x.d); x = y;
      }
      int s = fp % 64;
      if (s) buf_printf(o, "    _fiat_w[%d] ^= %s << %d;\n", fp / 64, x.d, s);
      else buf_printf(o, "    _fiat_w[%d] ^= %s;\n", fp / 64, x.d);
      if (s && s + fn > 64) buf_printf(o, "    _fiat_w[%d] ^= %s >> %d;\n", fp / 64 + 1, x.d, 64 - s);
      free(x.d);
      fi = -1;
    }
    if (!c) break;
    if (!in) continue;
    if (p >= 0) { fi = c->i; fn = 1; fp = p; continue; }
    if (!words(&c->b, nbytes, w, nw)) BAD("form of %s: a column outside its bytes\n", op->name);
    int any = 0;
    for (int j = 0; j < nw; j++) any |= w[j] != 0;
    if (!any) continue;                           /* XOR of nothing */
    buf_printf(o, "    if (_fiat_d >> %d & 1) {", c->i);
    for (int j = 0; j < nw; j++) if (w[j]) { buf_printf(o, " _fiat_w[%d] ^= ", j); put_u64(o, w[j]); buf_puts(o, ";"); }
    buf_puts(o, " }\n");
  }
  return true;
}

/* ---------------------------------------------------------------- carried conditions
 * Guards and asserts of the model (docs/ENCODERS.md, "Carried conditions"), compiled to C with SPEC 4's
 * 64-bit semantics through small helpers (only those used are written; USE_*). Parsing is the reference's
 * Expr: binary left-associative by level, unary `- ~ !` on an atom. An expression over anything but the
 * form's operands, decimal numbers in 64 bits, the operators, parentheses and fits is not carried.
 * Errors (a zero divisor, a shift count outside 0..63) go to `_fiat_e`, the first one kept; C leaves the
 * order of an operator's operands open, so when both can err the left is sequenced first through a
 * temporary `_fiat_t[i]` (Python raises the left one's error). A truth value used as a number goes
 * through _fiat_b, so compilers do not take a comparison with 2 for a bug. */
enum { USE_OK = 1, USE_I = 2, USE_B = 4, USE_DIV = 8, USE_MOD = 16, USE_SHL = 32, USE_SAR = 64, USE_FITS = 128 };
typedef struct { Buf s; bool err, isbool; } Node;   /* C text; may err; a 0/1 truth value */
typedef struct { const Toks *t; int p, temps; const Form *f; const char **args; bool *used; unsigned use; bool at; } Cx;

static const char *cx_peek(Cx *x) { return x->p < x->t->n ? x->t->t[x->p] : NULL; }
static bool cx_take(Cx *x, const char *want) {
  const char *t = cx_peek(x);
  if (!t || strcmp(t, want)) return false;
  x->p++;
  return true;
}
static int level(const char *t) {                 /* SPEC 4's binary levels; 0 for none */
  static const char *const L[] = {" == != < <= > >= ", " | ", " ^ ", " & ", " << >> ", " + - ", " * / % "};
  if (!t) return 0;
  for (int i = 0; i < 7; i++) if (in_list(L[i], t, strlen(t))) return i + 1;
  return 0;
}
static bool decimal(const char *s, i64 *v) {     /* -?\d+ within 64 bits */
  bool neg = *s == '-';
  u64 x = 0, lim = neg ? (u64)1 << 63 : ((u64)1 << 63) - 1;
  if (neg) s++;
  if (!*s) return false;
  for (; *s; s++) {
    if (*s < '0' || *s > '9' || x > (lim - (u64)(*s - '0')) / 10) return false;
    x = x * 10 + (u64)(*s - '0');
  }
  *v = x == (u64)1 << 63 ? INT64_MIN : neg ? -(i64)x : (i64)x;
  return true;
}
static void operand(Cx *x, Buf *b, const Node *n) {   /* n as an operand: a truth value as a number */
  if (n->isbool) { x->use |= USE_B; buf_printf(b, "_fiat_b(%s)", n->s.d); }
  else buf_puts(b, n->s.d);
}
/* a OP b into r (a, b consumed); OP is a binary operator, or "fits" for fits(a, b). */
static void combine(Cx *x, const char *op, Node *a, Node *b, Node *r) {
  Buf la = {0}, lb = {0}, *o = &r->s;
  memset(r, 0, sizeof *r);
  operand(x, &la, a); operand(x, &lb, b);
  r->err = a->err || b->err;
  if (a->err && b->err) {                         /* the left first: as Python, its error wins */
    int i = x->temps++;
    buf_printf(o, "(_fiat_t[%d] = %s, ", i, la.d);
    la.n = 0; buf_printf(&la, "_fiat_t[%d]", i);
  }
  const char *fnm = !strcmp(op, "/") ? "div" : !strcmp(op, "%") ? "mod" : !strcmp(op, "<<") ? "shl" : !strcmp(op, ">>") ? "sar" : NULL;
  if (fnm) {
    x->use |= *fnm == 'd' ? USE_DIV | USE_I : *fnm == 'm' ? USE_MOD | USE_I : fnm[1] == 'h' ? USE_SHL | USE_I : USE_SAR;
    buf_printf(o, "_fiat_%s(%s, %s, &_fiat_e)", fnm, la.d, lb.d);
    r->err = true;
  } else if (!strcmp(op, "fits")) {
    x->use |= USE_FITS;
    buf_printf(o, "_fiat_fits(%s, %s)", la.d, lb.d);
  } else if (strchr("+-*", *op)) {
    x->use |= USE_I;
    buf_printf(o, "_fiat_i((uint64_t)%s %s (uint64_t)%s)", la.d, op, lb.d);
  } else {
    buf_printf(o, "(%s %s %s)", la.d, op, lb.d);
    r->isbool = !strchr("&|^", *op);
  }
  if (a->err && b->err) buf_puts(o, ")");
  free(la.d); free(lb.d); free(a->s.d); free(b->s.d);
}
static bool cx_expr(Cx *x, int lv, Node *n);
static bool cx_atom(Cx *x, Node *n) {
  const char *t = cx_peek(x);
  i64 v;
  memset(n, 0, sizeof *n);
  if (!t) return false;
  x->p++;
  if (decimal(t, &v)) {
    Buf b = {0};
    put_i64(&b, v);
    buf_printf(&n->s, v < 0 ? "(%s)" : "%s", b.d);
    free(b.d);
    return true;
  }
  for (i64 k = x->f->ops.n - 1; k >= 0; k--) {     /* a dict of names: the last wins */
    if (strcmp(x->f->ops.v[k].name, t)) continue;
    if (x->f->ops.v[k].cls) buf_printf(&n->s, "_fiat_r_%s", x->args[k]);
    else { buf_puts(&n->s, x->args[k]); x->used[k] = true; }
    return true;
  }
  if (x->at && !strcmp(t, "$")) { buf_puts(&n->s, "at"); return true; }   /* the root rule's $: the address */
  if (!strcmp(t, "(")) {
    if (!cx_expr(x, 1, n)) return false;         /* on failure, a parser has freed its node */
    if (cx_take(x, ")")) return true;
    free(n->s.d);
    return false;
  }
  if (!strcmp(t, "-") || !strcmp(t, "~") || !strcmp(t, "!")) {
    Node a;
    if (!cx_atom(x, &a)) return false;
    n->err = a.err;
    if (*t == '!') { buf_printf(&n->s, "(!%s)", a.s.d); n->isbool = true; }
    else {
      Buf b = {0};
      operand(x, &b, &a);
      if (*t == '~') buf_printf(&n->s, "(~%s)", b.d);
      else { x->use |= USE_I; buf_printf(&n->s, "_fiat_i(0 - (uint64_t)%s)", b.d); }
      free(b.d);
    }
    free(a.s.d);
    return true;
  }
  if (!strcmp(t, "fits")) {
    Node a, b;
    if (!cx_take(x, "(") || !cx_expr(x, 1, &a)) return false;
    if (!cx_take(x, ",") || !cx_expr(x, 1, &b)) { free(a.s.d); return false; }
    if (!cx_take(x, ")")) { free(a.s.d); free(b.s.d); return false; }
    combine(x, "fits", &a, &b, n);
    return true;
  }
  return false;
}
static bool cx_expr(Cx *x, int lv, Node *n) {
  if (!cx_atom(x, n)) return false;
  for (int l; (l = level(cx_peek(x))) && l >= lv;) {
    const char *op = x->t->t[x->p++];
    Node b, r;
    if (!cx_expr(x, l + 1, &b)) { free(n->s.d); return false; }
    combine(x, op, n, &b, &r);
    *n = r;
  }
  return true;
}

typedef struct { Buf c; const char *why; } Carry;   /* a condition's C, and its reason (NULL: none) */
typedef VEC(Carry) Carries;
/* Compile toks[from, to) for form f; on success append it (negated if neg) with its reason. */
static void carry(Gen *g, Carries *out, const Form *f, const char **args, bool *used, int *temps,
                  const Toks *t, int to, bool neg, const char *why) {
  Toks s = {t->t, to};
  bool *u = grab(&g->a, (size_t)f->ops.n + 1);
  Cx x = {&s, 0, 0, f, args, u, 0, g->at};
  Node n;
  if (!cx_expr(&x, 1, &n)) return;
  if (x.p != to) { free(n.s.d); return; }
  for (i64 k = 0; k < f->ops.n; k++) used[k] |= u[k];
  g->use |= x.use | USE_OK;
  if (x.temps > *temps) *temps = x.temps;
  Carry *c = VEC_PUSH(*out);
  if (neg) buf_printf(&c->c, "!%s", n.s.d); else buf_puts(&c->c, n.s.d);
  free(n.s.d);
  if (why) { c->why = why[0] ? why : NULL; return; }
  Buf b = {0};
  buf_puts(&b, neg ? "condition fails: ! ( " : "condition fails: ");
  for (int i = 0; i < to; i++) { if (i) buf_puts(&b, " "); buf_puts(&b, t->t[i]); }
  if (neg) buf_puts(&b, " )");
  c->why = dup(g, b.d, b.n);
  free(b.d);
}
static int hexd(char c) { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1; }
static const char *unquote(Gen *g, const char *t) {   /* a model string's text: \xHH a byte, \c c */
  size_t n = strlen(t) - 2;
  const char *s = t + 1;
  char *r = grab(&g->a, n + 1), *o = r;
  for (size_t i = 0; i < n; i++) {
    if (s[i] != '\\' || i + 1 >= n) *o++ = s[i];
    else if (s[i + 1] == 'x' && i + 3 < n && hexd(s[i + 2]) >= 0 && hexd(s[i + 3]) >= 0) { *o++ = (char)(hexd(s[i + 2]) << 4 | hexd(s[i + 3])); i += 3; }
    else *o++ = s[++i];
  }
  *o = 0;
  return r;
}
/* The conditions carried into form f, in checking order (docs/ENCODERS.md). */
static void carried(Gen *g, Carries *out, const Form *f, const char **args, bool *used, int *temps) {
  i64 r = 0;
  while (r < g->arms.n && strcmp(g->arms.v[r].id, f->id)) r++;
  if (r == g->arms.n) return;
  const Arms *a = &g->arms.v[r];
  for (i64 m = 0; m < a->arms.n && m < f->arm; m++)
    if (a->arms.v[m].guard.n) carry(g, out, f, args, used, temps, &a->arms.v[m].guard, a->arms.v[m].guard.n, true, NULL);
  if (f->arm < 0 || f->arm >= a->arms.n) return;
  const Arm *m = &a->arms.v[f->arm];
  if (m->guard.n) carry(g, out, f, args, used, temps, &m->guard, m->guard.n, false, NULL);
  for (i64 i = 0; i < m->body.n; i++) {
    const Toks *st = &m->body.v[i];
    if (st->n && (!strcmp(st->t[0], "if") || !strcmp(st->t[0], "let"))) break;
    if (!st->n || strcmp(st->t[0], "assert")) continue;
    Toks x = {st->t + 1, st->n - 1};
    const char *why = NULL;
    if (x.n > 2 && !strcmp(x.t[x.n - 2], ",") && x.t[x.n - 1][0] == '"') { why = unquote(g, x.t[x.n - 1]); x.n -= 2; }
    carry(g, out, f, args, used, temps, &x, x.n, false, why);
  }
}

/* One form: its condition and, inside it, its bytes. args are the parameter names; used[k] is set
 * when the code reads number operand k. */
#define FAIL(...) do { snprintf(g->err, sizeof g->err, __VA_ARGS__); goto fail; } while (0)
static bool emit_form(Gen *g, Buf *o, const Form *f, const char **args, bool *used) {
  int nbytes = f->bytes.n, nw = (nbytes + 7) / 8;
  Buf cond = {0}, body = {0}, x = {0}, within = {0};
  VEC(i64) al = {0};
  bool needd = false;
  u64 w[MAXW];
  if (nw > MAXW) FAIL("form %s %lld: over %d bytes\n", f->id, (long long)f->k, MAXW * 8);
  words(&f->bytes, nbytes, w, nw);
  if (nw) {
    buf_printf(&body, "    uint64_t _fiat_w[%d] = {", nw);
    for (int j = 0; j < nw; j++) { if (j) buf_puts(&body, ", "); put_u64(&body, w[j]); }
    buf_puts(&body, "};\n");
  }
  for (i64 k = 0; k < f->ops.n; k++) {
    Op *op = &f->ops.v[k];
    const char *a = args[k];
    bool cols = false;
    for (i64 j = 0; j < op->cols.n; j++) for (int b = 0; b < op->cols.v[j].b.n; b++) cols |= op->cols.v[j].b.b[b] != 0;
    if (cond.n) buf_puts(&cond, " && ");
    if (op->cls) {
      const Class *c = find_class(g, op->cls);
      i64 base;
      if (!c) FAIL("form %s: no class %s\n", f->id, op->cls);
      if (!reg_value(c, op->base, &base)) FAIL("form %s: no register %s in %s\n", f->id, op->base, op->cls);
      al.n = 0;                                  /* the values it takes, sorted, unique */
      for (i64 j = 0; j < op->regs.n; j++) {
        i64 v;
        if (!reg_value(c, op->regs.v[j], &v)) FAIL("form %s: no register %s in %s\n", f->id, op->regs.v[j], op->cls);
        i64 q = 0;
        while (q < al.n && al.v[q] < v) q++;
        if (q < al.n && al.v[q] == v) continue;
        VEC_RESERVE(al);
        memmove(&al.v[q + 1], &al.v[q], sizeof *al.v * (size_t)(al.n - q));
        al.v[q] = v; al.n++;
      }
      if (!al.n) buf_puts(&cond, "0");
      else if (al.n == 1) { buf_printf(&cond, "_fiat_r_%s == ", a); put_i64(&cond, al.v[0]); }
      else {
        i64 lo = al.v[0], hi = al.v[al.n - 1];
        bool contiguous = (u64)hi - (u64)lo == (u64)al.n - 1;
        if (contiguous || (u64)hi - (u64)lo < 64) {
          buf_printf(&cond, "(_fiat_r_%s >= ", a); put_i64(&cond, lo);
          buf_printf(&cond, " && _fiat_r_%s <= ", a); put_i64(&cond, hi);
          if (!contiguous) {
            u64 m = 0;
            for (i64 j = 0; j < al.n; j++) m |= (u64)1 << ((u64)al.v[j] - (u64)lo);
            buf_puts(&cond, " && ("); put_u64(&cond, m);
            buf_printf(&cond, " >> (_fiat_r_%s - ", a); put_i64(&cond, lo); buf_puts(&cond, ") & 1)");
          }
          buf_puts(&cond, ")");
        } else {
          buf_puts(&cond, "(");
          for (i64 j = 0; j < al.n; j++) { buf_printf(&cond, "%s_fiat_r_%s == ", j ? " || " : "", a); put_i64(&cond, al.v[j]); }
          buf_puts(&cond, ")");
        }
      }
      if (cols) {
        buf_printf(&body, "    _fiat_d = (uint64_t)_fiat_r_%s", a);
        if (base) { buf_puts(&body, " ^ "); put_u64(&body, (u64)base); }
        buf_puts(&body, ";\n");
        needd = true;
        if (!spread(g, &body, op, nbytes, nw)) goto fail;
      }
      continue;
    }
    i64 base;
    if (!parse_num(op->base, &base)) FAIL("form %s: bad base %s\n", f->id, op->base);
    u64 mask = 0;
    int top = -1;
    for (i64 j = 0; j < op->cols.n; j++)
      if (op->cols.v[j].i >= 0 && op->cols.v[j].i < 64) { mask |= (u64)1 << op->cols.v[j].i; if (op->cols.v[j].i > top) top = op->cols.v[j].i; }
    u64 gaps = top < 0 ? 0 : (((u64)1 << top) - 1) & ~mask;   /* a negative value keeps the base's bits here */
    char ov[600];
    if (op->rel) {                               /* a relative operand: its offset from the address */
      g->use |= USE_I;
      if (op->bias) snprintf(ov, sizeof ov, "_fiat_i((uint64_t)%s - (uint64_t)at - %lluu)", a, (unsigned long long)op->bias);
      else snprintf(ov, sizeof ov, "_fiat_i((uint64_t)%s - (uint64_t)at)", a);
      a = ov;
    }
    x.n = within.n = 0;                          /* x: the operand's bits that differ from the base */
    if (base) { buf_printf(&x, "((uint64_t)%s ^ ", a); put_u64(&x, (u64)base); buf_puts(&x, ")"); }
    else buf_printf(&x, "(uint64_t)%s", a);
    if (~mask) { buf_printf(&within, "(%s & ", x.d); put_u64(&within, ~mask); buf_puts(&within, ")"); }   /* empty: always */
    used[k] |= within.n || cols;
    if (!within.n) buf_puts(&cond, "1");
    else if (!op->hasneg) buf_printf(&cond, "%s == 0", within.d);
    else {
      buf_printf(&cond, "(%s == 0 || ", within.d);
      if (op->neg == INT64_MIN) buf_printf(&cond, "(%s < 0", a);
      else { buf_printf(&cond, "(%s < 0 && %s >= ", a, a); put_i64(&cond, op->neg); }
      if (gaps) { buf_printf(&cond, " && (%s & ", x.d); put_u64(&cond, gaps); buf_puts(&cond, ") == 0"); }
      buf_puts(&cond, "))");
    }
    if (cols) {
      buf_printf(&body, "    _fiat_d = %s", x.d);
      if (~mask) { buf_puts(&body, " & "); put_u64(&body, mask); }
      buf_puts(&body, ";\n");
      needd = true;
      if (!spread(g, &body, op, nbytes, nw)) goto fail;
    }
    if (op->hasneg && within.n) {                /* in the negative range: XOR sign */
      u64 sw[MAXW];
      int any = 0;
      if (!words(&op->sign, nbytes, sw, nw)) FAIL("form %s: sign outside its bytes\n", f->id);
      for (int j = 0; j < nw; j++) any |= sw[j] != 0;
      if (any) {
        buf_printf(&body, "    if (%s) {", within.d);
        for (int j = 0; j < nw; j++) if (sw[j]) { buf_printf(&body, " _fiat_w[%d] ^= ", j); put_u64(&body, sw[j]); buf_puts(&body, ";"); }
        buf_puts(&body, " }\n");
      }
    }
  }
  Carries cs = {0};
  carried(g, &cs, f, args, used, &g->temps);
  g->carry |= cs.n > 0;
  buf_printf(o, "  /* form %lld */\n  if (%s", (long long)f->k, cond.n ? cond.d : cs.n ? "" : "1");
  for (i64 i = 0; i < cs.n; i++) {
    buf_printf(o, "%s_fiat_ok(%s, &_fiat_e, &_fiat_no, ", i || cond.n ? "\n      && " : "", cs.v[i].c.d);
    if (cs.v[i].why) put_cstr(o, cs.v[i].why); else buf_puts(o, "0");
    buf_puts(o, ")");
    free(cs.v[i].c.d);
  }
  free(cs.v);
  buf_puts(o, ") {\n");
  if (needd) buf_puts(o, "    uint64_t _fiat_d;\n");
  if (body.n) buf_put(o, body.d, body.n);
  if (nw) buf_printf(o, "    return _fiat_put(_fiat_out, _fiat_w, %d);\n  }\n", nbytes);
  else buf_puts(o, "    return 0;\n  }\n");
  free(cond.d); free(body.d); free(x.d); free(within.d); free(al.v);
  return true;
fail:
  free(cond.d); free(body.d); free(x.d); free(within.d); free(al.v);
  return false;
}

static bool takes_at(Gen *g, const char *id) {   /* a usable form of the rule has a relative operand */
  for (i64 f = 0; f < g->forms.n; f++) {
    const Form *x = &g->forms.v[f];
    if (strcmp(x->id, id) || !usable(x)) continue;
    for (i64 k = 0; k < x->ops.n; k++) if (x->ops.v[k].rel) return true;
  }
  return false;
}

static const Form *first_form(Gen *g, const char *id) {   /* a rule's first usable form */
  for (i64 f = 0; f < g->forms.n; f++) if (!strcmp(g->forms.v[f].id, id) && usable(&g->forms.v[f])) return &g->forms.v[f];
  return NULL;
}

static bool emit(Gen *g, Buf *o, const char *source) {
  const char **fn = fn_names(g);
  int maxb = 0; bool anyput = false, anyop = false, anyreg = false;   /* which helpers are used */
  for (i64 r = 0; r < g->rules.n; r++) {
    if (!fn[r]) continue;
    for (i64 f = 0; f < g->forms.n; f++) {
      const Form *x = &g->forms.v[f];
      if (!usable(x) || strcmp(x->id, g->rules.v[r].id)) continue;
      if (x->bytes.n > maxb) maxb = x->bytes.n;
      anyput |= x->bytes.n > 0;
    }
    const Form *x = first_form(g, g->rules.v[r].id);
    anyop |= x->ops.n > 0;
    for (i64 k = 0; k < x->ops.n; k++) anyreg |= x->ops.v[k].cls != NULL;
  }
  /* class tags and constants */
  VEC(const char *) tags = {0};
  for (i64 c = 0; c < g->classes.n; c++) {
    Class *k = &g->classes.v[c];
    const char *t = ident_s(g, k->name), *r = t;
    char s[1100];
    for (int q = 2;; q++) {
      bool dupe = false;
      for (i64 j = 0; j < tags.n; j++) dupe |= !strcmp(tags.v[j], r);
      if (!dupe) break;
      snprintf(s, sizeof s, "%s_%d", t, q); r = dup(g, s, strlen(s));
    }
    *VEC_PUSH(tags) = k->tag = r;
    k->isenum = true;
    for (i64 i = 0; i < k->regs.n; i++) {
      bool first = true, last = true;
      for (i64 j = 0; j < i; j++) first &= !!strcmp(k->regs.v[j].name, k->regs.v[i].name);
      for (i64 j = i + 1; j < k->regs.n; j++) last &= !!strcmp(k->regs.v[j].name, k->regs.v[i].name);
      if (last) { *VEC_PUSH(k->uniq) = (int32_t)i; k->isenum &= k->regs.v[i].v >= -2147483647 - 1 && k->regs.v[i].v <= 2147483647; }
      if (first) {
        Buf b = {0};
        buf_puts(&b, r); buf_puts(&b, "_"); ident(&b, k->regs.v[i].name);
        *VEC_PUSH(k->consts) = unique(g, dup(g, b.d, b.n));
        free(b.d);
      }
    }
  }
  free(tags.v);

  buf_puts(o, "/* Encoders generated by fiat-c --emit-encoder from a rule database (docs/ENCODERS.md).\n * Source: ");
  put_comment_text(o, source && *source ? source : "(text)");
  buf_puts(o, ". Do not edit: generate again.\n"
    " *\n"
    " * enum CLASS                          each register class: CLASS_REG = its value\n"
    " * _fiat_lookup_CLASS(name, &value)    a register's value by name: 1 found, 0 not\n"
    " * RULEFN(operands..., out)            one per rule: registers as enum CLASS, numbers as int64_t;\n"
    " *                                     writes the bytes to out (room for _fiat_max_bytes) and\n"
    " *                                     returns their count, or -1 when no form covers the operands\n"
    " * _fiat_why_RULEFN(..., out, &why)    the same; on -1, *why (if why is not null) is the reason\n"
    " *                                     (after int64_t at, the statement's address, when a form of\n"
    " *                                     the rule has a relative operand)\n"
    " * _fiat_encode(id, at, nargs, args, out)  the same by rule identity and address (dropped where\n"
    " *                                     unused), operands as strings (a register by name or value,\n"
    " *                                     a number in decimal); -2: no such rule\n"
    " * _fiat_encode_why(..., out, &why)    the same, with the reason\n"
    " * Needs only <stdint.h> and <string.h>; no mutable state. */\n"
    "#include <stdint.h>\n#include <string.h>\n\n");
  buf_printf(o, "enum { _fiat_max_bytes = %d };\n\n", maxb ? maxb : 1);
  for (i64 c = 0; c < g->classes.n; c++) {
    Class *k = &g->classes.v[c];
    buf_puts(o, "/* class "); put_comment_text(o, k->name); buf_puts(o, " */\n");
    if (k->isenum && !k->consts.n) buf_printf(o, "enum %s { _fiat_empty_%lld };\n", k->tag, (long long)c);   /* C has no empty enum */
    else if (k->isenum) buf_printf(o, "enum %s {\n", k->tag);
    for (i64 i = 0, u = 0; i < k->regs.n; i++) {
      i64 v = 0;
      bool first = true;
      for (i64 j = 0; j < i; j++) first &= !!strcmp(k->regs.v[j].name, k->regs.v[i].name);
      if (!first) continue;
      reg_value(k, k->regs.v[i].name, &v);
      if (k->isenum) { buf_printf(o, "  %s = ", k->consts.v[u]); put_i64(o, v); buf_puts(o, u + 1 < k->consts.n ? ",\n" : "\n"); }
      else { buf_printf(o, "#define %s ((int64_t)", k->consts.v[u]); put_i64(o, v); buf_puts(o, ")\n"); }
      u++;
    }
    if (k->isenum && k->consts.n) buf_puts(o, "};\n");
  }
  /* name tables and lookups */
  buf_puts(o, "\ntypedef struct { const char *name; int64_t value; } _fiat_named;\n");
  if (g->classes.n) buf_puts(o, "\n"
    "static int _fiat_find(const _fiat_named *t, size_t n, const char *s, int64_t *v) {\n"
    "  size_t lo = 0, hi = n;\n"
    "  while (lo < hi) {\n"
    "    size_t m = lo + (hi - lo) / 2;\n"
    "    int c = strcmp(s, t[m].name);\n"
    "    if (!c) { *v = t[m].value; return 1; }\n"
    "    if (c < 0) hi = m; else lo = m + 1;\n"
    "  }\n"
    "  return 0;\n"
    "}\n");
  for (i64 c = 0; c < g->classes.n; c++) {
    Class *k = &g->classes.v[c];
    const Reg **u = grab(&g->a, sizeof *u * (size_t)(k->uniq.n + 1));
    for (i64 i = 0; i < k->uniq.n; i++) u[i] = &k->regs.v[k->uniq.v[i]];
    qsort(u, (size_t)k->uniq.n, sizeof *u, cmp_name);
    buf_printf(o, "\nstatic const _fiat_named _fiat_names_%s[] = {\n", k->tag);
    for (i64 i = 0; i < k->uniq.n; i++) { buf_puts(o, "  {"); put_cstr(o, u[i]->name); buf_puts(o, ", "); put_i64(o, u[i]->v); buf_puts(o, "},\n"); }
    buf_puts(o, "  {0, 0}\n};\n");
    buf_printf(o, "int _fiat_lookup_%s(const char *name, int64_t *value) {\n"
                  "  return _fiat_find(_fiat_names_%s, %lld, name, value);\n}\n", k->tag, k->tag, (long long)k->uniq.n);
  }
  /* rules, written first so that only the helpers they use are written before them */
  Buf rb = {0}, *o0 = o;
  o = &rb;
  i64 nfn = 0;
  for (i64 r = 0; r < g->rules.n; r++) {
    if (!fn[r]) continue;
    nfn++;
    const Rule *ru = &g->rules.v[r];
    const Form *first = first_form(g, ru->id);
    i64 na = first->ops.n;
    const char **args = grab(&g->a, sizeof *args * (size_t)(na + 1));
    Buf params = {0}, pass = {0};
    g->at = takes_at(g, ru->id);
    if (g->at) { buf_puts(&params, "int64_t at, "); buf_puts(&pass, "at, "); }
    for (i64 k = 0; k < na; k++) {
      const Op *op = &first->ops.v[k];
      args[k] = ident_s(g, op->name);
      if (g->at && !strcmp(args[k], "at")) args[k] = "at_";
      const char *base = args[k];
      for (int suffix = 2;; suffix++) {
        i64 j = 0;
        while (j < k && strcmp(args[j], args[k])) j++;
        if (j == k) break;
        Buf name = {0};
        buf_printf(&name, "%s_%d", base, suffix);
        args[k] = dup(g, name.d, name.n);
        free(name.d);
      }
      const Class *c = op->cls ? find_class(g, op->cls) : NULL;
      if (op->cls && !c) { free(params.d); free(pass.d); free(rb.d); BAD("form %s: no class %s\n", first->id, op->cls); }
      if (c && c->isenum) buf_printf(&params, "enum %s %s, ", c->tag, args[k]);
      else buf_printf(&params, "int64_t %s, ", args[k]);
      buf_printf(&pass, "%s, ", args[k]);
    }
    buf_puts(o, "\n/* "); put_comment_text(o, ru->pat); buf_puts(o, "  ("); put_comment_text(o, ru->id);
    buf_puts(o, ", "); put_comment_text(o, ru->where);
    buf_puts(o, "). Bytes into out: their count, or -1 and, if why is not null, *why the reason. */\n");
    buf_printf(o, "int _fiat_why_%s(%suint8_t *_fiat_out, const char **_fiat_why) {\n", fn[r], params.d ? params.d : "");
    for (i64 k = 0; k < na; k++)
      if (first->ops.v[k].cls) buf_printf(o, "  const int64_t _fiat_r_%s = (int64_t)%s;\n", args[k], args[k]);
    bool anybytes = false, *used = grab(&g->a, (size_t)na + 1);
    Buf forms = {0};
    g->carry = false; g->temps = 0;
    for (i64 f = 0; f < g->forms.n; f++) {
      const Form *x = &g->forms.v[f];
      if (strcmp(x->id, ru->id) || !usable(x)) continue;
      if (x->ops.n != na) { free(forms.d); free(params.d); free(pass.d); free(rb.d); BAD("rule %s: forms with different operands\n", ru->id); }
      anybytes |= x->bytes.n > 0;
      if (!emit_form(g, &forms, x, args, used)) { free(forms.d); free(params.d); free(pass.d); free(rb.d); return false; }
    }
    if (g->carry) buf_puts(o, "  const char *_fiat_no = 0, *_fiat_e = 0;\n");
    if (g->temps) buf_printf(o, "  int64_t _fiat_t[%d];\n", g->temps);
    for (i64 k = 0; k < na; k++) if (!first->ops.v[k].cls && !used[k]) buf_printf(o, "  (void)%s;\n", args[k]);
    if (g->at) buf_puts(o, "  (void)at;\n");
    if (forms.n) buf_put(o, forms.d, forms.n);
    free(forms.d);
    if (!anybytes) buf_puts(o, "  (void)_fiat_out;\n");
    buf_printf(o, "  return _fiat_refuse(_fiat_why, %s);\n}\n", g->carry ? "_fiat_no" : "0");
    buf_printf(o, "int %s(%suint8_t *_fiat_out) { return _fiat_why_%s(%s_fiat_out, 0); }\n",
               fn[r], params.d ? params.d : "", fn[r], pass.d ? pass.d : "");
    free(params.d); free(pass.d);
    buf_printf(o, "static int _fiat_s_%s(int64_t _fiat_at, const char *const *_fiat_a, uint8_t *_fiat_o, const char **_fiat_why) {\n", fn[r]);
    if (!g->at) buf_puts(o, "  (void)_fiat_at;\n");
    if (na) {
      buf_puts(o, "  int64_t ");
      for (i64 k = 0; k < na; k++) buf_printf(o, "%s_fiat_v%lld", k ? ", " : "", (long long)k);
      buf_puts(o, ";\n  if (");
      for (i64 k = 0; k < na; k++) {
        const Op *op = &first->ops.v[k];
        if (k) buf_puts(o, " || ");
        if (op->cls) {
          const Class *c = find_class(g, op->cls);
          buf_printf(o, "!_fiat_reg(_fiat_names_%s, %lld, _fiat_a[%lld], &_fiat_v%lld)", c->tag, (long long)c->uniq.n, (long long)k, (long long)k);
        } else buf_printf(o, "!_fiat_num(_fiat_a[%lld], &_fiat_v%lld)", (long long)k, (long long)k);
      }
      buf_puts(o, ") return _fiat_refuse(_fiat_why, 0);\n");
    } else buf_puts(o, "  (void)_fiat_a;\n");
    buf_printf(o, "  return _fiat_why_%s(%s", fn[r], g->at ? "_fiat_at, " : "");
    for (i64 k = 0; k < na; k++) {
      const Op *op = &first->ops.v[k];
      const Class *c = op->cls ? find_class(g, op->cls) : NULL;
      if (c && c->isenum) buf_printf(o, "(enum %s)_fiat_v%lld, ", c->tag, (long long)k);
      else buf_printf(o, "_fiat_v%lld, ", (long long)k);
    }
    buf_puts(o, "_fiat_o, _fiat_why);\n}\n");
  }
  o = o0;
  if (anyop) buf_puts(o,
    "\n/* A decimal number, wrapping to 64 bits: 1, or 0 if s is not one. */\n"
    "static int _fiat_num(const char *s, int64_t *v) {\n"
    "  uint64_t x = 0;\n"
    "  int neg = *s == '-';\n"
    "  if (neg) s++;\n"
    "  if (!*s) return 0;\n"
    "  for (; *s; s++) {\n"
    "    if (*s < '0' || *s > '9') return 0;\n"
    "    x = x * 10 + (uint64_t)(*s - '0');\n"
    "  }\n"
    "  if (neg) x = 0 - x;\n"
    "  *v = x >> 63 ? -(int64_t)(~x) - 1 : (int64_t)x;\n"
    "  return 1;\n"
    "}\n");
  if (anyreg) buf_puts(o, "\n"
    "/* A register operand given as a string: by name, or by a value of the class. */\n"
    "static int _fiat_reg(const _fiat_named *t, size_t n, const char *s, int64_t *v) {\n"
    "  size_t i;\n"
    "  if ((*s >= '0' && *s <= '9') || *s == '-') {\n"
    "    if (!_fiat_num(s, v)) return 0;\n"
    "    for (i = 0; i < n; i++) if (t[i].value == *v) return 1;\n"
    "    return 0;\n"
    "  }\n"
    "  return _fiat_find(t, n, s, v);\n"
    "}\n");
  if (anyput) buf_puts(o,
    "\n/* The first n bytes of little-endian words w into out; n. */\n"
    "static int _fiat_put(uint8_t *out, const uint64_t *w, int n) {\n"
    "  int i;\n"
    "  for (i = 0; i < n; i++) out[i] = (uint8_t)(w[i / 8] >> (i % 8 * 8));\n"
    "  return n;\n"
    "}\n");
  buf_puts(o, "\n"
    "static const char _fiat_none[] = \"no form takes the operands\";\n\n"
    "/* -1, with *why (if why is not null) the reason: no, or with none _fiat_none. */\n"
    "static int _fiat_refuse(const char **why, const char *no) {\n"
    "  if (why) *why = no ? no : _fiat_none;\n"
    "  return -1;\n"
    "}\n");
  if (g->use & USE_OK) buf_puts(o, "\n"
    "/* Carried conditions (SPEC 4 semantics). _fiat_ok: 1 if the condition's value v holds and its\n"
    " * evaluation did not err (*e); else *no, the rule's first reason, becomes the error or why if unset,\n"
    " * and the error is cleared. Errors keep the first; an erring helper returns 0. */\n"
    "static int _fiat_ok(int64_t v, const char **e, const char **no, const char *why) {\n"
    "  if (*e) { why = *e; *e = 0; v = 0; }\n"
    "  if (!v && !*no) *no = why;\n"
    "  return v != 0;\n"
    "}\n");
  if (g->use & USE_I) buf_puts(o,
    "/* A 64-bit pattern as a signed value: the wrap of +, -, *. */\n"
    "static int64_t _fiat_i(uint64_t x) { return x >> 63 ? -(int64_t)~x - 1 : (int64_t)x; }\n");
  if (g->use & USE_B) buf_puts(o,
    "/* A truth value (0 or 1) as a number. */\n"
    "static int64_t _fiat_b(int c) { return c; }\n");
  if (g->use & USE_DIV) buf_puts(o,
    "/* a / b, truncating toward zero; INT64_MIN / -1 wraps. */\n"
    "static int64_t _fiat_div(int64_t a, int64_t b, const char **e) {\n"
    "  uint64_t q;\n"
    "  if (!b) { if (!*e) *e = \"division by zero\"; return 0; }\n"
    "  q = (a < 0 ? 0 - (uint64_t)a : (uint64_t)a) / (b < 0 ? 0 - (uint64_t)b : (uint64_t)b);\n"
    "  return _fiat_i((a < 0) != (b < 0) ? 0 - q : q);\n"
    "}\n");
  if (g->use & USE_MOD) buf_puts(o,
    "/* a % b, with the sign of a; x % -1 is 0. */\n"
    "static int64_t _fiat_mod(int64_t a, int64_t b, const char **e) {\n"
    "  uint64_t r;\n"
    "  if (!b) { if (!*e) *e = \"division by zero\"; return 0; }\n"
    "  r = (a < 0 ? 0 - (uint64_t)a : (uint64_t)a) % (b < 0 ? 0 - (uint64_t)b : (uint64_t)b);\n"
    "  return _fiat_i(a < 0 ? 0 - r : r);\n"
    "}\n");
  if (g->use & USE_SHL) buf_puts(o,
    "static int64_t _fiat_shl(int64_t a, int64_t b, const char **e) {\n"
    "  if (b < 0 || b > 63) { if (!*e) *e = \"shift out of range\"; return 0; }\n"
    "  return _fiat_i((uint64_t)a << b);\n"
    "}\n");
  if (g->use & USE_SAR) buf_puts(o,
    "/* a >> b, arithmetic. */\n"
    "static int64_t _fiat_sar(int64_t a, int64_t b, const char **e) {\n"
    "  if (b < 0 || b > 63) { if (!*e) *e = \"shift out of range\"; return 0; }\n"
    "  return a < 0 ? ~(~a >> b) : a >> b;\n"
    "}\n");
  if (g->use & USE_FITS) buf_puts(o,
    "/* fits(n, v): v is an n-bit signed value (n >= 64: always; n <= 0: never). */\n"
    "static int64_t _fiat_fits(int64_t n, int64_t v) {\n"
    "  return n >= 64 || (n > 0 && v >= -((int64_t)1 << (n - 1)) && v < (int64_t)1 << (n - 1));\n"
    "}\n");
  buf_put(o, rb.d, rb.n);
  free(rb.d);
  /* by identity, sorted bytewise for a binary search */
  const Rule **by = grab(&g->a, sizeof *by * (size_t)(nfn + 1));
  const char **byfn = grab(&g->a, sizeof *byfn * (size_t)(nfn + 1));
  i64 nb = 0;
  for (i64 r = 0; r < g->rules.n; r++) {
    if (!fn[r]) continue;
    i64 q = nb;
    while (q > 0 && strcmp(by[q - 1]->id, g->rules.v[r].id) > 0) { by[q] = by[q - 1]; byfn[q] = byfn[q - 1]; q--; }
    by[q] = &g->rules.v[r]; byfn[q] = fn[r]; nb++;
  }
  buf_puts(o, "\n/* Rule identity to function, sorted by identity (bytewise). */\n"
    "typedef struct { const char *id; int nargs; int (*fn)(int64_t, const char *const *, uint8_t *, const char **); } _fiat_rule;\n"
    "static const _fiat_rule _fiat_by_id[] = {\n");
  for (i64 i = 0; i < nb; i++) {
    const Form *first = first_form(g, by[i]->id);
    buf_puts(o, "  {"); put_cstr(o, by[i]->id); buf_printf(o, ", %lld, _fiat_s_%s},\n", (long long)first->ops.n, byfn[i]);
  }
  buf_puts(o, "  {0, 0, 0}\n};\n\n"
    "/* Encode by rule identity at address at (dropped by rules without a relative form): args[0..nargs)\n"
    " * as strings. The byte count, -1 none (and, if why is not null, *why the reason), -2 no such rule. */\n"
    "int _fiat_encode_why(const char *id, int64_t at, int nargs, const char *const *args, uint8_t *out, const char **why) {\n");
  buf_printf(o, "  size_t lo = 0, hi = %lld;\n", (long long)nb);
  buf_puts(o,
    "  while (lo < hi) {\n"
    "    size_t m = lo + (hi - lo) / 2;\n"
    "    int c = strcmp(id, _fiat_by_id[m].id);\n"
    "    if (!c) return nargs == _fiat_by_id[m].nargs ? _fiat_by_id[m].fn(at, args, out, why) : _fiat_refuse(why, 0);\n"
    "    if (c < 0) hi = m; else lo = m + 1;\n"
    "  }\n"
    "  (void)at; (void)nargs; (void)args; (void)out; (void)why;\n"
    "  return -2;\n"
    "}\n"
    "int _fiat_encode(const char *id, int64_t at, int nargs, const char *const *args, uint8_t *out) {\n"
    "  return _fiat_encode_why(id, at, nargs, args, out, 0);\n"
    "}\n");
  return true;
}

fp_result fp_emit_encoder(const char *text, int64_t n, const char *source) {
  fp_result r; memset(&r, 0, sizeof r);
  Gen g; memset(&g, 0, sizeof g);
  char *t = memcpy(xrealloc(NULL, (size_t)n + 1), text, (size_t)n);
  t[n] = 0;
  Buf o = {0};
  if (memchr(text, 0, (size_t)n)) snprintf(g.err, sizeof g.err, "not a fiat-ruledb 2 file\n");
  else if (read_db(&g, t) && emit(&g, &o, source)) { r.ok = 1; r.data = (uint8_t *)o.d; r.size = (int64_t)o.n; o.d = NULL; }
  if (!r.ok) r.diag = xstrdup(g.err[0] ? g.err : "cannot generate the encoder\n");
  free(o.d); free(t);
  for (i64 c = 0; c < g.classes.n; c++) { free(g.classes.v[c].regs.v); free(g.classes.v[c].consts.v); free(g.classes.v[c].uniq.v); }
  for (i64 f = 0; f < g.forms.n; f++) {
    for (i64 k = 0; k < g.forms.v[f].ops.n; k++) { free(g.forms.v[f].ops.v[k].cols.v); free(g.forms.v[f].ops.v[k].regs.v); }
    free(g.forms.v[f].ops.v);
  }
  for (i64 r = 0; r < g.arms.n; r++) {
    for (i64 m = 0; m < g.arms.v[r].arms.n; m++) free(g.arms.v[r].arms.v[m].body.v);
    free(g.arms.v[r].arms.v);
  }
  free(g.arms.v); free(g.classes.v); free(g.rules.v); free(g.forms.v); free(g.taken.v);
  arena_free(&g.a);
  return r;
}
