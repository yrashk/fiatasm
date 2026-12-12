/* lex.c – the lexer (SPEC 2, port level L0): one source line to tokens.
 *
 * Tokens live in the world's perm arena. Numbers wrap to 64 bits (decimal, 0x, 0b, `_` separators,
 * 'c' character literals); names are interned; strings point into the loaded source bytes, which
 * also live in perm. `;` starts a comment. Two-character operators are the comparisons and shifts
 * ("=>", "==", "<=", ...); anything else is one character, or "bad character". */
#include "fp_internal.h"

static bool is_name_char(int c) {
  return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '.';
}

static int digit_value(int c) {   /* 99: not a digit in any base */
  return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : 99;
}

static const uint8_t *lex_number(const uint8_t *s, const uint8_t *e, fp_tok *t) {
  int base = 10;
  const uint8_t *d = s;
  if (s[0] == '0' && s + 2 < e && (s[1] | 32) == 'x' && (digit_value(s[2]) < 16 || s[2] == '_')) base = 16, d = s + 2;
  else if (s[0] == '0' && s + 2 < e && (s[1] | 32) == 'b' && (s[2] == '0' || s[2] == '1' || s[2] == '_')) base = 2, d = s + 2;
  u64 v = 0;
  for (; d < e && (*d == '_' || digit_value(*d) < base); d++)
    if (*d != '_') v = v * (u64)base + (u64)digit_value(*d);
  t->k = FP_NUM; t->v = (i64)v;
  return d;
}

/* The longest operator at s: two characters only for "=x", "<x", ">x" and "!x" pairs. */
static const char *lex_op(const uint8_t *s, const uint8_t *e, int *len) {
  const char *op = s + 1 < e ? op_lookup((const char *)s, 2) : NULL;
  if (op && (op[0] == '=' || op[0] == '<' || op[0] == '>' || op[0] == '!') && strlen(op) == 2) { *len = 2; return op; }
  *len = 1;
  return op_lookup((const char *)s, 1);
}

fp_span lex(World *w, const uint8_t *s, const uint8_t *e, fp_where at) {
  fp_tok *out = grab(&w->perm, sizeof *out * (size_t)(e - s + 1));
  i64 n = 0;
  while (s < e) {
    int c = *s;
    if (c == ' ' || c == '\t' || c == '\r') { s++; continue; }
    if (c == ';') break;
    fp_tok t;
    memset(&t, 0, sizeof t);
    const uint8_t *b = s;
    if (c >= '0' && c <= '9') s = lex_number(s, e, &t);
    else if (is_name_char(c)) {
      while (s < e && is_name_char(*s)) s++;
      t.k = FP_ID; t.sym = intern(w, (const char *)b, (int)(s - b));
    } else if (c == '"') {
      for (s++; s < e && *s != '"'; s++) {}
      if (s == e) die(w, at, "bad character '\"'");
      t.k = FP_STR; t.p = b + 1; t.n = s - b - 1; s++;
    } else if (c == '\'' && s + 2 < e && s[1] != '\'' && s[2] == '\'') {
      t.k = FP_NUM; t.v = s[1]; s += 3;
    } else {
      int len;
      const char *op = lex_op(s, e, &len);
      if (!op) die(w, at, "bad character");
      t.k = FP_OP; t.op = op; s += len;
    }
    out[n++] = t;
  }
  fp_span r = {out, n};
  return r;
}
