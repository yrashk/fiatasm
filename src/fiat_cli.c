/* fiat_cli.c – Self-hosted Fiat CLI with full observability over libfiat + DEV_TRACE (#22).
 *
 * Runs the self-hosted Lira assembler (`build/libfiat.a`) and consumes its live
 * `DEV_TRACE` binary event stream to provide:
 *   --with FILE        overlay rules (repeatable)
 *   --trace FILE       JSONL execution trace (SPEC §11)
 *   --why TARGET       expansion chain + @says/@from for a symbol or address
 *   --listing          addresses, hex bytes, and source lines
 *   --provenance FILE  JSON byte-to-source provenance map with SHA-256
 *   --provenance-note  append .note.fiat.provenance ELF64 note section
 *   --dwarf            append DWARF v4 .debug_line/.debug_abbrev/.debug_info
 *   --coverage         overlay rule hit counts and @for staleness
 *   --names FILE       sorted symbol table (`NAME VAL K`)
 *   --stats            rounds, cells, executed, reused
 *   --probe LIB.fi     interactive rule probe protocol for the disassembler (tools/fm/dis.c)
 */
#define _POSIX_C_SOURCE 200809L
#include "../include/fiat.h"
#include "../ports/c/include/fiat/fiat.h"   /* the C port parses rules for their identity (SPEC 11) */
#include <ctype.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>

extern int64_t fiat_build_argv(fiat *f, int argc, const char *const *argv);

typedef uint8_t  u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int64_t  i64;

enum {
  TRACE_ROUND   = 1,
  TRACE_RELOC   = 2,
  TRACE_NAME    = 3,
  TRACE_ENTER   = 4,
  TRACE_LEAVE   = 5,
  TRACE_RULE    = 6,
  TRACE_ANNOT   = 7,
  TRACE_FLOOR_Q = 8
};

/* ---- Growable byte buffer ---- */
typedef struct { u8 *d; size_t n, cap; } Buf;
static void bput(Buf *b, const void *p, size_t n) {
  if (!n) return;
  if (b->n + n + 1 > b->cap) {
    size_t nc = b->cap ? b->cap * 2 : 256;
    while (nc < b->n + n + 1) nc *= 2;
    b->d = realloc(b->d, nc);
    b->cap = nc;
  }
  memcpy(b->d + b->n, p, n);
  b->n += n;
  b->d[b->n] = 0;
}
static void bputs(Buf *b, const char *s) { bput(b, s, strlen(s)); }
static void bputc(Buf *b, char c) { bput(b, &c, 1); }
static void bu16(Buf *b, u32 v) { u8 t[2] = {v & 255, (v >> 8) & 255}; bput(b, t, 2); }
static void bu32(Buf *b, u32 v) { u8 t[4] = {v & 255, (v >> 8) & 255, (v >> 16) & 255, (v >> 24) & 255}; bput(b, t, 4); }
static void bu64(Buf *b, u64 v) { u8 t[8]; for (int i = 0; i < 8; i++) t[i] = (u8)((v >> (i * 8)) & 255); bput(b, t, 8); }
static void buleb(Buf *b, u64 v) { do { u8 c = (u8)(v & 127); v >>= 7; if (v) c |= 128; bput(b, &c, 1); } while (v); }
static void bsleb(Buf *b, i64 v) {
  for (;;) {
    u8 c = (u8)(v & 127); v >>= 7;
    if ((v == 0 && !(c & 64)) || (v == -1 && (c & 64))) { bput(b, &c, 1); break; }
    c |= 128; bput(b, &c, 1);
  }
}
static void bjstr(Buf *b, const char *s, size_t n) {
  bputc(b, '"');
  for (size_t i = 0; i < n; i++) {
    u8 c = (u8)s[i];
    if (c == '"' || c == '\\') { bputc(b, '\\'); bputc(b, (char)c); }
    else if (c == '\n') bputs(b, "\\n");
    else if (c == '\r') bputs(b, "\\r");
    else if (c == '\t') bputs(b, "\\t");
    else if (c < 32) { char h[8]; snprintf(h, sizeof h, "\\u%04x", c); bputs(b, h); }
    else bputc(b, (char)c);
  }
  bputc(b, '"');
}

/* ---- SHA-256 (FIPS 180-4) ---- */
static const u32 SHA_K[64] = {
  0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
  0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
  0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
  0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
  0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
  0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
  0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
  0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
};
static u32 ror32(u32 x, u32 n) { return (x >> n) | (x << (32 - n)); }
static void sha256_hex(const u8 *data, size_t len, char out[65]) {
  u32 h[8] = {0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
  size_t blocks = (len + 9 + 63) / 64, total = blocks * 64;
  u8 *m = calloc(total, 1);
  if (len) memcpy(m, data, len);
  m[len] = 0x80;
  u64 bits = (u64)len * 8;
  for (int i = 0; i < 8; i++) m[total - 1 - i] = (u8)((bits >> (i * 8)) & 255);
  for (size_t b = 0; b < total; b += 64) {
    u32 w[64];
    for (int i = 0; i < 16; i++)
      w[i] = ((u32)m[b + i*4] << 24) | ((u32)m[b + i*4 + 1] << 16) | ((u32)m[b + i*4 + 2] << 8) | m[b + i*4 + 3];
    for (int i = 16; i < 64; i++) {
      u32 s0 = ror32(w[i-15], 7) ^ ror32(w[i-15], 18) ^ (w[i-15] >> 3);
      u32 s1 = ror32(w[i-2], 17) ^ ror32(w[i-2], 19) ^ (w[i-2] >> 10);
      w[i] = w[i-16] + s0 + w[i-7] + s1;
    }
    u32 a=h[0],c=h[1],d=h[2],e=h[3],f=h[4],g=h[5],j=h[6],k=h[7];
    for (int i = 0; i < 64; i++) {
      u32 S1 = ror32(f, 6) ^ ror32(f, 11) ^ ror32(f, 25);
      u32 ch = (f & g) ^ ((~f) & j);
      u32 t1 = k + S1 + ch + SHA_K[i] + w[i];
      u32 S0 = ror32(a, 2) ^ ror32(a, 13) ^ ror32(a, 22);
      u32 maj = (a & c) ^ (a & d) ^ (c & d);
      u32 t2 = S0 + maj;
      k=j; j=g; g=f; f=e+t1; e=d; d=c; c=a; a=t1+t2;
    }
    h[0]+=a; h[1]+=c; h[2]+=d; h[3]+=e; h[4]+=f; h[5]+=g; h[6]+=j; h[7]+=k;
  }
  free(m);
  for (int i = 0; i < 8; i++) snprintf(out + i * 8, 9, "%08x", h[i]);
}

/* ---- Input file cache (for source lines + provenance SHA-256) ---- */
typedef struct {
  char *path;
  u8 *data;
  size_t len;
  char sha[65];
  char **lines;
  int nlines;
} SrcFile;

static SrcFile *g_files = NULL;
static int g_nfiles = 0, g_fcap = 0;

static SrcFile *load_src_file(const char *path) {
  if (!path || !*path) return NULL;
  for (int i = 0; i < g_nfiles; i++)
    if (strcmp(g_files[i].path, path) == 0) return &g_files[i];
  FILE *fp = fopen(path, "rb");
  if (!fp) return NULL;
  fseek(fp, 0, SEEK_END);
  long sz = ftell(fp);
  fseek(fp, 0, SEEK_SET);
  if (sz < 0) { fclose(fp); return NULL; }
  u8 *buf = malloc((size_t)sz + 1);
  if (sz && fread(buf, 1, (size_t)sz, fp) != (size_t)sz) { free(buf); fclose(fp); return NULL; }
  buf[sz] = 0;
  fclose(fp);
  if (g_nfiles == g_fcap) {
    g_fcap = g_fcap ? g_fcap * 2 : 16;
    g_files = realloc(g_files, (size_t)g_fcap * sizeof(SrcFile));
  }
  SrcFile *sf = &g_files[g_nfiles++];
  memset(sf, 0, sizeof *sf);
  sf->path = strdup(path);
  sf->data = buf;
  sf->len = (size_t)sz;
  sha256_hex(buf, (size_t)sz, sf->sha);
  /* Split lines */
  int cap = 64;
  sf->lines = malloc((size_t)cap * sizeof(char *));
  char *p = (char *)buf;
  while (*p) {
    char *q = p;
    while (*q && *q != '\n') q++;
    if (sf->nlines == cap) { cap *= 2; sf->lines = realloc(sf->lines, (size_t)cap * sizeof(char *)); }
    size_t l = (size_t)(q - p);
    if (l && p[l - 1] == '\r') l--;
    char *s = malloc(l + 1);
    memcpy(s, p, l); s[l] = 0;
    sf->lines[sf->nlines++] = s;
    p = *q ? q + 1 : q;
  }
  return sf;
}

static const char *get_src_line(const char *path, int line) {
  SrcFile *sf = load_src_file(path);
  if (!sf || line < 1 || line > sf->nlines) return "";
  const char *s = sf->lines[line - 1];
  while (*s == ' ' || *s == '\t') s++;
  return s;
}

/* ---- Captured DEV_TRACE state ---- */
typedef struct {
  char *file;
  int line;
  char *key;
  char *val;
} AnnotRec;

typedef struct {
  u64 ptr;
  char *head;
  char *file;
  int line;
  int is_over;
  int is_shape;   /* the core registers a shape under head "shape"; its id is the model's */
  char id[128];
  char *says;
  char *from;
  char *for_id;
  char *proven;
  char *tested;
  int applied;
} RuleRec;

typedef struct {
  int id;
  int parent;
  int round;
  int kind;     /* 0 = cell, 1 = rule */
  i64 at;
  i64 out_off;
  i64 out_len;
  char *file;
  int line;
  u64 rule_ptr;
  int arm;
  int na;
  char *dyn_path;
} Event;

static AnnotRec *g_annots = NULL; static int g_nannots = 0, g_acap = 0;
static RuleRec  *g_rules  = NULL; static int g_nrules  = 0, g_rcap = 0;
static Event    *g_evs    = NULL; static int g_nevs    = 0, g_ecap = 0;
static int       g_stack[512];    static int g_sp = 0;
static int       g_cur_round = 0, g_max_round = 0;
static int       g_capture_events = 0;

/* Probe floor overrides */
typedef struct { char path[128]; int floor; } ProbeFloor;
static ProbeFloor g_pfloors[64];
static int g_npfloors = 0;
static int g_probe_active = 0;
static Buf g_probe_sig = {0};

static void reset_trace_state(void) {
  for (int i = 0; i < g_nannots; i++) { free(g_annots[i].file); free(g_annots[i].key); free(g_annots[i].val); }
  g_nannots = 0;
  for (int i = 0; i < g_nrules; i++) {
    free(g_rules[i].head); free(g_rules[i].file);
    free(g_rules[i].says); free(g_rules[i].from); free(g_rules[i].for_id);
    free(g_rules[i].proven); free(g_rules[i].tested);
  }
  g_nrules = 0;
  for (int i = 0; i < g_nevs; i++) { free(g_evs[i].file); free(g_evs[i].dyn_path); }
  g_nevs = 0;
  g_sp = 0;
  g_cur_round = g_max_round = 0;
}

static RuleRec *find_rule(u64 ptr) {
  for (int i = g_nrules - 1; i >= 0; i--)
    if (g_rules[i].ptr == ptr) return &g_rules[i];
  return NULL;
}

/* Identity is head@hash of the rule's pattern, guards and bodies, without location
   (SPEC 11, docs/MODEL.md). Until assign_rule_ids runs, a rule's id is unknown. */
static void compute_rule_id(RuleRec *rr) {
  snprintf(rr->id, sizeof rr->id, "%s@unknown", rr->head ? rr->head : "?");
}

/* Fill ids from canonical model dumps of the C port: first the program with its
   overlays, then, for rules not in it (units), the rule's own file. A rule found in
   neither keeps head@unknown rather than a hash of something else. */
static int ids_from_dump(const char *path, int nover, char **overs) {
  fp_result r = fp_dump_model(path, nover, overs, NULL, NULL);
  int got = 0;
  if (r.ok) {
    const char *p = (const char *)r.data, *e = p + r.size;
    while (p < e) {
      const char *nl = memchr(p, '\n', (size_t)(e - p)); if (!nl) nl = e;
      const char *q = p; while (q < nl && *q == ' ') q++;
      int kw = (size_t)(nl - q) > 5 && !memcmp(q, "rule ", 5) ? 5 : (size_t)(nl - q) > 6 && !memcmp(q, "shape ", 6) ? 6 : 0;
      if (kw) {   /* rule HEAD@ID FILE:LINE, or shape HEAD@ID FILE:LINE */
        const char *id = q + kw, *sp = memchr(id, ' ', (size_t)(nl - id));
        const char *colon = NULL;
        for (const char *c = nl - 1; sp && c > sp; c--) if (*c == ':') { colon = c; break; }
        if (sp && colon) {
          int line = atoi(colon + 1);
          for (int i = 0; i < g_nrules; i++) {
            RuleRec *rr = &g_rules[i];
            if (rr->line == line && strlen(rr->file) == (size_t)(colon - sp - 1) && !memcmp(rr->file, sp + 1, (size_t)(colon - sp - 1)) &&
                (size_t)(sp - id) < sizeof rr->id && strstr(rr->id, "@unknown")) {
              memcpy(rr->id, id, (size_t)(sp - id)); rr->id[sp - id] = 0; got++;
            }
          }
        }
      }
      p = nl + 1;
    }
  }
  fp_result_free(&r);
  return got;
}
static void assign_rule_ids(const char *in_path, int nwith, char **withs) {
  ids_from_dump(in_path, nwith, withs);
  for (int i = 0; i < g_nrules; i++) {
    if (!strstr(g_rules[i].id, "@unknown") || !g_rules[i].file[0]) continue;
    int tried = 0;   /* each file once */
    for (int j = 0; j < i && !tried; j++) tried = !strcmp(g_rules[j].file, g_rules[i].file);
    if (!tried) ids_from_dump(g_rules[i].file, 0, NULL);
  }
}

static int64_t cli_trace_cb(const void *record, int64_t n) {
  if (!record || n < 16) return 0;
  const int64_t *r = (const int64_t *)record;
  int64_t tag = r[0];

  if (tag == TRACE_FLOOR_Q) {
    if (!g_probe_active || g_npfloors == 0) return 0;
    const char *p = (const char *)(intptr_t)r[1];
    if (!p) return 0;
    for (int i = 0; i < g_npfloors; i++)
      if (strcmp(g_pfloors[i].path, p) == 0) return (int64_t)g_pfloors[i].floor + 1;
    return 0;
  }
  if (tag == TRACE_ROUND && n >= 24) {
    g_cur_round = (int)r[1];
    if (g_cur_round > g_max_round) g_max_round = g_cur_round;
    g_sp = 0;
    /* Reset overlay applied counts and probe sig for the newest round */
    for (int i = 0; i < g_nrules; i++) g_rules[i].applied = 0;
    g_probe_sig.n = 0;
    return 0;
  }
  if (tag == TRACE_ANNOT && n >= 48) {
    if (!g_capture_events) return 0;
    const char *fp = (const char *)(intptr_t)r[1];
    int ln = (int)r[2];
    const char *kp = (const char *)(intptr_t)r[3];
    const char *vp = (const char *)(intptr_t)r[4];
    size_t vl = (size_t)r[5];
    if (g_nannots == g_acap) { g_acap = g_acap ? g_acap * 2 : 64; g_annots = realloc(g_annots, (size_t)g_acap * sizeof(AnnotRec)); }
    AnnotRec *a = &g_annots[g_nannots++];
    a->file = strdup(fp ? fp : "");
    a->line = ln;
    a->key  = strdup(kp ? kp : "");
    a->val  = malloc(vl + 1);
    if (vp && vl) memcpy(a->val, vp, vl);
    a->val[vl] = 0;
    return 0;
  }
  if (tag == TRACE_RULE && n >= 48) {
    if (!g_capture_events) return 0;
    u64 ptr = (u64)r[1];
    if (find_rule(ptr)) return 0; /* already registered in an earlier round */
    const char *hp = (const char *)(intptr_t)r[2];
    const char *fp = (const char *)(intptr_t)r[3];
    int ln = (int)r[4];
    int is_over = (int)r[5];
    if (g_nrules == g_rcap) { g_rcap = g_rcap ? g_rcap * 2 : 64; g_rules = realloc(g_rules, (size_t)g_rcap * sizeof(RuleRec)); }
    RuleRec *rr = &g_rules[g_nrules++];
    memset(rr, 0, sizeof *rr);
    rr->ptr = ptr;
    rr->head = strdup(hp ? hp : "");
    rr->file = strdup(fp ? fp : "");
    rr->line = ln;
    rr->is_over = is_over;
    rr->is_shape = hp && !strcmp(hp, "shape");
    compute_rule_id(rr);
    /* Attach consecutive @ annotations immediately preceding this rule line in same file */
    int expect_ln = ln - 1;
    for (int i = g_nannots - 1; i >= 0; i--) {
      if (strcmp(g_annots[i].file, rr->file) == 0 && g_annots[i].line == expect_ln) {
        if (strcmp(g_annots[i].key, "says") == 0 && !rr->says) rr->says = strdup(g_annots[i].val);
        else if (strcmp(g_annots[i].key, "from") == 0 && !rr->from) rr->from = strdup(g_annots[i].val);
        else if (strcmp(g_annots[i].key, "for") == 0 && !rr->for_id) rr->for_id = strdup(g_annots[i].val);
        else if (strcmp(g_annots[i].key, "proven") == 0 && !rr->proven) rr->proven = strdup(g_annots[i].val);
        else if (strcmp(g_annots[i].key, "tested") == 0 && !rr->tested) rr->tested = strdup(g_annots[i].val);
        expect_ln--;
      }
    }
    return 0;
  }
  if (tag == TRACE_ENTER && n >= 80) {
    int kind = (int)r[1];
    u64 ptr = (u64)r[6];
    int arm = (int)r[7];
    int na  = (int)r[8];
    const char *dp = (const char *)(intptr_t)r[9];
    if (g_probe_active && kind == 1 && dp && na > 0) {
      if (g_probe_sig.n) bputc(&g_probe_sig, ';');
      char sbuf[192];
      snprintf(sbuf, sizeof sbuf, "%s:%d:%d", dp, arm, na);
      bputs(&g_probe_sig, sbuf);
    }
    if (!g_capture_events) return 0;
    if (kind == 1) {
      RuleRec *rr = find_rule(ptr);
      if (rr && rr->is_over) rr->applied++;
    }
    if (g_nevs == g_ecap) { g_ecap = g_ecap ? g_ecap * 2 : 256; g_evs = realloc(g_evs, (size_t)g_ecap * sizeof(Event)); }
    int eid = g_nevs + 1; /* 1-based */
    Event *e = &g_evs[g_nevs++];
    e->id = eid;
    e->parent = g_sp > 0 ? g_stack[g_sp - 1] : 0;
    e->round = g_cur_round;
    e->kind = kind;
    e->at = r[2];
    e->out_off = r[3];
    e->out_len = 0;
    const char *fp = (const char *)(intptr_t)r[4];
    e->file = strdup(fp ? fp : "");
    e->line = (int)r[5];
    e->rule_ptr = ptr;
    e->arm = arm;
    e->na = na;
    e->dyn_path = strdup(dp ? dp : "");
    if (fp && *fp) load_src_file(fp);
    if (g_sp < 512) g_stack[g_sp++] = eid;
    return 0;
  }
  if (tag == TRACE_LEAVE && n >= 24) {
    if (!g_capture_events) return 0;
    if (g_sp > 0) {
      int eid = g_stack[--g_sp];
      Event *e = &g_evs[eid - 1];
      e->out_len = r[1] - e->out_off;
    }
    return 0;
  }
  return 0;
}

/* ---- Output writers: --trace, --why, --listing, --provenance, --coverage ---- */

static void write_trace_jsonl(const char *path) {
  FILE *fp = fopen(path, "wb");
  if (!fp) { fprintf(stderr, "fiat: cannot write trace %s\n", path); exit(1); }
  Buf b = {0};
  for (int i = 0; i < g_nevs; i++) {
    Event *e = &g_evs[i];
    b.n = 0;
    bputs(&b, "{\"id\":");
    char num[64];
    snprintf(num, sizeof num, "%d,\"parent\":%d,\"round\":%d,\"kind\":", e->id, e->parent, e->round);
    bputs(&b, num);
    bputs(&b, e->kind == 0 ? "\"cell\"" : "\"rule\"");
    snprintf(num, sizeof num, ",\"at\":%lld,\"offset\":%lld,\"size\":%lld,\"file\":",
             (long long)e->at, (long long)e->out_off, (long long)e->out_len);
    bputs(&b, num);
    bjstr(&b, e->file, strlen(e->file));
    snprintf(num, sizeof num, ",\"line\":%d", e->line);
    bputs(&b, num);
    const char *src = get_src_line(e->file, e->line);
    bputs(&b, ",\"source\":");
    bjstr(&b, src, strlen(src));
    if (e->kind == 1) {
      RuleRec *rr = find_rule(e->rule_ptr);
      if (rr) {
        bputs(&b, ",\"rule\":"); bjstr(&b, rr->id, strlen(rr->id));
        bputs(&b, rr->is_shape ? ",\"kind\":\"shape\"" : ",\"kind\":\"rule\"");
        if (rr->is_over) bputs(&b, ",\"overlay\":true");
        if (rr->says) { bputs(&b, ",\"says\":"); bjstr(&b, rr->says, strlen(rr->says)); }
        if (rr->from) { bputs(&b, ",\"from\":"); bjstr(&b, rr->from, strlen(rr->from)); }
        if (rr->proven) { bputs(&b, ",\"proven\":"); bjstr(&b, rr->proven, strlen(rr->proven)); }
        if (rr->tested) { bputs(&b, ",\"tested\":"); bjstr(&b, rr->tested, strlen(rr->tested)); }
      }
      snprintf(num, sizeof num, ",\"arm\":%d", e->arm);
      bputs(&b, num);
    }
    bputs(&b, "}\n");
    fwrite(b.d, 1, b.n, fp);
  }
  free(b.d);
  fclose(fp);
}

static void print_why(const char *target, fiat_bytes names) {
  i64 addr = 0;
  int found = 0;
  /* Check symbol table first */
  if (names.data && names.size > 0) {
    const char *p = (const char *)names.data;
    const char *end = p + names.size;
    while (p < end) {
      const char *nl = memchr(p, '\n', (size_t)(end - p));
      if (!nl) nl = end;
      char nm[256]; long long val = 0;
      if (sscanf(p, "%255s %lld", nm, &val) == 2 && strcmp(nm, target) == 0) {
        addr = (i64)val; found = 1; break;
      }
      p = nl < end ? nl + 1 : end;
    }
  }
  if (!found) {
    char *ep = NULL;
    addr = (i64)strtoull(target, &ep, 0);
    if (ep && *ep == 0) found = 1;
  }
  if (!found) { fprintf(stderr, "fiat: --why: unknown target %s\n", target); return; }

  int depth = 0;
  for (int i = 0; i < g_nevs; i++) {
    Event *e = &g_evs[i];
    if (e->round != g_max_round || e->out_len <= 0) continue;
    if (addr >= e->at && addr < e->at + e->out_len) {
      for (int k = 0; k < depth; k++) printf("  ");
      const char *src = get_src_line(e->file, e->line);
      RuleRec *rr = e->kind == 1 ? find_rule(e->rule_ptr) : NULL;
      if (rr)
        printf("0x%llx +%lld  %s    <- %s:%d  [%s]%s\n",
               (unsigned long long)e->at, (long long)e->out_len, src, e->file, e->line, rr->id,
               rr->is_over ? " (overlay)" : "");
      else
        printf("0x%llx +%lld  %s    <- %s:%d\n",
               (unsigned long long)e->at, (long long)e->out_len, src, e->file, e->line);
      if (rr && rr->says) { for (int k = 0; k <= depth; k++) printf("  "); printf("@says %s\n", rr->says); }
      if (rr && rr->from) { for (int k = 0; k <= depth; k++) printf("  "); printf("@from %s\n", rr->from); }
      if (rr && rr->proven) { for (int k = 0; k <= depth; k++) printf("  "); printf("@proven %s\n", rr->proven); }
      if (rr && rr->tested) { for (int k = 0; k <= depth; k++) printf("  "); printf("@tested %s\n", rr->tested); }
      depth++;
    }
  }
}

static void print_listing(fiat_bytes out) {
  for (int i = 0; i < g_nevs; i++) {
    Event *e = &g_evs[i];
    if (e->round != g_max_round || e->kind != 0 || e->out_len <= 0) continue;
    printf("%08llx  ", (unsigned long long)e->at);
    i64 show = e->out_len > 8 ? 8 : e->out_len;
    for (i64 j = 0; j < show; j++) printf("%02x", out.data[e->out_off + j]);
    for (i64 j = show; j < 8; j++) printf("  ");
    printf("  %s\n", get_src_line(e->file, e->line));
  }
}

static void build_provenance_json(Buf *b, fiat_bytes out) {
  char out_sha[65];
  sha256_hex(out.data, (size_t)out.size, out_sha);
  bputs(b, "{\"format\":\"fiat.provenance\",\"version\":1,\"output\":{\"size\":");
  char num[160];
  snprintf(num, sizeof num, "%lld,\"sha256\":\"%s\"},\"inputs\":{", (long long)out.size, out_sha);
  bputs(b, num);
  for (int i = 0; i < g_nfiles; i++) {
    if (i) bputc(b, ',');
    bjstr(b, g_files[i].path, strlen(g_files[i].path));
    bputs(b, ":\""); bputs(b, g_files[i].sha); bputc(b, '"');
  }
  bputs(b, "},\"overlays\":[");
  {
    int first_ov = 1;
    for (int i = 0; i < g_nrules; i++) {
      if (!g_rules[i].is_over || !g_rules[i].file[0]) continue;
      int dup = 0;
      for (int j = 0; j < i; j++)
        if (g_rules[j].is_over && strcmp(g_rules[j].file, g_rules[i].file) == 0) { dup = 1; break; }
      if (dup) continue;
      if (!first_ov) bputc(b, ',');
      first_ov = 0;
      bjstr(b, g_rules[i].file, strlen(g_rules[i].file));
    }
  }
  bputs(b, "],\"bytes\":[");
  int first = 1;
  i64 cursor = 0;
  for (int i = 0; i < g_nevs; i++) {
    Event *e = &g_evs[i];
    if (e->round != g_max_round || e->kind != 0 || e->out_len <= 0) continue;
    if (e->out_off > cursor) {
      if (!first) bputc(b, ',');
      first = 0;
      snprintf(num, sizeof num, "{\"offset\":%lld,\"size\":%lld,\"file\":\"\",\"line\":0}",
               (long long)cursor, (long long)(e->out_off - cursor));
      bputs(b, num);
    }
    if (!first) bputc(b, ',');
    first = 0;
    snprintf(num, sizeof num, "{\"offset\":%lld,\"size\":%lld,\"at\":%lld,\"file\":",
             (long long)e->out_off, (long long)e->out_len, (long long)e->at);
    bputs(b, num);
    bjstr(b, e->file, strlen(e->file));
    snprintf(num, sizeof num, ",\"line\":%d,\"rules\":[", e->line);
    bputs(b, num);
    int first_r = 1;
    for (int j = i + 1; j < g_nevs && g_evs[j].round == g_max_round && g_evs[j].kind == 1; j++) {
      Event *re = &g_evs[j];
      RuleRec *rr = find_rule(re->rule_ptr);
      if (!rr) continue;
      if (re->out_len <= 0 && !rr->is_over) continue;
      if (!first_r) bputc(b, ',');
      first_r = 0;
      bputs(b, "{\"id\":"); bjstr(b, rr->id, strlen(rr->id));
      bputs(b, rr->is_shape ? ",\"kind\":\"shape\"" : ",\"kind\":\"rule\"");
      bputs(b, ",\"file\":"); bjstr(b, rr->file, strlen(rr->file));
      snprintf(num, sizeof num, ",\"line\":%d,\"overlay\":%s,\"offset\":%lld,\"size\":%lld",
               rr->line, rr->is_over ? "true" : "false",
               (long long)re->out_off, (long long)re->out_len);
      bputs(b, num);
      if (rr->says) { bputs(b, ",\"says\":"); bjstr(b, rr->says, strlen(rr->says)); }
      if (rr->from) { bputs(b, ",\"from\":"); bjstr(b, rr->from, strlen(rr->from)); }
      if (rr->proven) { bputs(b, ",\"proven\":"); bjstr(b, rr->proven, strlen(rr->proven)); }
      if (rr->tested) { bputs(b, ",\"tested\":"); bjstr(b, rr->tested, strlen(rr->tested)); }
      bputc(b, '}');
    }
    bputs(b, "]}");
    cursor = e->out_off + e->out_len;
  }
  if (cursor < out.size) {
    if (!first) bputc(b, ',');
    snprintf(num, sizeof num, "{\"offset\":%lld,\"size\":%lld,\"file\":\"\",\"line\":0}",
             (long long)cursor, (long long)(out.size - cursor));
    bputs(b, num);
  }
  bputs(b, "]}\n");
}

static void print_coverage(void) {
  for (int i = 0; i < g_nrules; i++) {
    RuleRec *rr = &g_rules[i];
    if (!rr->is_over) continue;
    printf("%s:%d: %s: applied %d", rr->file, rr->line, rr->head, rr->applied);
    if (rr->for_id) {
      int matched = 0;
      for (int j = 0; j < g_nrules; j++)
        if (!g_rules[j].is_over && strcmp(g_rules[j].id, rr->for_id) == 0) { matched = 1; break; }
      if (!matched) printf("; stale, written for %s", rr->for_id);
    }
    printf("\n");
  }
}

/* ---- ELF64 section appender (--provenance-note and --dwarf) ---- */

static u16 rd16(const u8 *p) { return (u16)(p[0] | ((u16)p[1] << 8)); }
static u64 rd64(const u8 *p) { u64 v = 0; for (int i = 0; i < 8; i++) v |= ((u64)p[i] << (i * 8)); return v; }
static void wr16(u8 *p, u16 v) { p[0] = v & 255; p[1] = (v >> 8) & 255; }
static void wr32(u8 *p, u32 v) { for (int i = 0; i < 4; i++) p[i] = (u8)((v >> (i * 8)) & 255); }
static void wr64(u8 *p, u64 v) { for (int i = 0; i < 8; i++) p[i] = (u8)((v >> (i * 8)) & 255); }

static void append_elf_section(Buf *img, const char *sec_name, u32 sh_type, u64 sh_flags, u64 sh_align,
                               const u8 *sec_data, size_t sec_len) {
  if (img->n < 64 || memcmp(img->d, "\x7f""ELF", 4) != 0 || img->d[4] != 2) return;
  u64 e_shoff = rd64(img->d + 40);
  u16 e_shentsize = rd16(img->d + 58);
  u16 e_shnum = rd16(img->d + 60);
  u16 e_shstrndx = rd16(img->d + 62);
  size_t name_len = strlen(sec_name) + 1;

  if (e_shnum == 0 || e_shoff == 0) {
    while (img->n & 7) bputc(img, 0);
    u64 data_off = img->n;
    bput(img, sec_data, sec_len);
    while (img->n & 7) bputc(img, 0);
    u64 str_off = img->n;
    const char *shstr_name = ".shstrtab";
    bputc(img, 0);
    u32 sec_name_off = 1;
    bput(img, sec_name, name_len);
    u32 shstr_name_off = (u32)(1 + name_len);
    bput(img, shstr_name, strlen(shstr_name) + 1);
    u64 str_size = 1 + name_len + strlen(shstr_name) + 1;
    while (img->n & 7) bputc(img, 0);
    u64 new_shoff = img->n;
    u8 sh[64];
    memset(sh, 0, 64); bput(img, sh, 64);
    memset(sh, 0, 64);
    wr32(sh + 0, sec_name_off); wr32(sh + 4, sh_type); wr64(sh + 8, sh_flags);
    wr64(sh + 24, data_off); wr64(sh + 32, sec_len); wr64(sh + 48, sh_align);
    bput(img, sh, 64);
    memset(sh, 0, 64);
    wr32(sh + 0, shstr_name_off); wr32(sh + 4, 3);
    wr64(sh + 24, str_off); wr64(sh + 32, str_size); wr64(sh + 48, 1);
    bput(img, sh, 64);
    wr64(img->d + 40, new_shoff); wr16(img->d + 58, 64); wr16(img->d + 60, 3); wr16(img->d + 62, 2);
  } else {
    if (e_shentsize != 64 || e_shstrndx >= e_shnum) return;
    if (e_shoff + (u64)e_shnum * 64 > img->n) return;
    u8 *sh_table = malloc((size_t)e_shnum * 64);
    memcpy(sh_table, img->d + e_shoff, (size_t)e_shnum * 64);
    u8 *str_sh = sh_table + (size_t)e_shstrndx * 64;
    u64 old_str_off = rd64(str_sh + 24), old_str_sz = rd64(str_sh + 32);
    if (old_str_off + old_str_sz > img->n) { free(sh_table); return; }
    u8 *new_str = malloc((size_t)old_str_sz + name_len);
    memcpy(new_str, img->d + old_str_off, (size_t)old_str_sz);
    u32 sec_name_off = (u32)old_str_sz;
    memcpy(new_str + old_str_sz, sec_name, name_len);
    u64 new_str_sz = old_str_sz + name_len;
    while (img->n & 7) bputc(img, 0);
    u64 data_off = img->n;
    bput(img, sec_data, sec_len);
    while (img->n & 7) bputc(img, 0);
    u64 new_str_off = img->n;
    bput(img, new_str, (size_t)new_str_sz);
    free(new_str);
    while (img->n & 7) bputc(img, 0);
    u64 new_shoff = img->n;
    wr64(str_sh + 24, new_str_off); wr64(str_sh + 32, new_str_sz);
    bput(img, sh_table, (size_t)e_shnum * 64);
    free(sh_table);
    u8 sh[64]; memset(sh, 0, 64);
    wr32(sh + 0, sec_name_off); wr32(sh + 4, sh_type); wr64(sh + 8, sh_flags);
    wr64(sh + 24, data_off); wr64(sh + 32, sec_len); wr64(sh + 48, sh_align);
    bput(img, sh, 64);
    wr64(img->d + 40, new_shoff); wr16(img->d + 60, (u16)(e_shnum + 1));
  }
}

static void append_provenance_note(Buf *img, fiat_bytes orig_out) {
  Buf prov = {0};
  build_provenance_json(&prov, orig_out);
  Buf note = {0};
  const char *nname = "FIAT";
  bu32(&note, 5); bu32(&note, (u32)prov.n); bu32(&note, 1);
  bput(&note, nname, 5);
  while (note.n & 3) bputc(&note, 0);
  bput(&note, prov.d, prov.n);
  while (note.n & 3) bputc(&note, 0);
  append_elf_section(img, ".note.fiat.provenance", 7 /* SHT_NOTE */, 0, 4, note.d, note.n);
  free(prov.d); free(note.d);
}

static void append_dwarf_sections(Buf *img, const char *root_src) {
  if (img->n < 64 || memcmp(img->d, "\x7f""ELF", 4) != 0 || img->d[4] != 2) return;
  /* Collect distinct files and cell rows from final round */
  const char *dfiles[256];
  int ndfiles = 0;
  u64 lo_pc = (u64)-1, hi_pc = 0;
  for (int i = 0; i < g_nevs; i++) {
    Event *e = &g_evs[i];
    if (e->round != g_max_round || e->kind != 0 || e->out_len <= 0 || !e->file[0]) continue;
    int fi = -1;
    for (int j = 0; j < ndfiles; j++) if (strcmp(dfiles[j], e->file) == 0) { fi = j; break; }
    if (fi < 0 && ndfiles < 256) dfiles[ndfiles++] = e->file;
    u64 a0 = (u64)e->at, a1 = (u64)(e->at + e->out_len);
    if (a0 < lo_pc) lo_pc = a0;
    if (a1 > hi_pc) hi_pc = a1;
  }
  if (ndfiles == 0 || lo_pc >= hi_pc) return;

  Buf hdr = {0};
  bputc(&hdr, 1); bputc(&hdr, 1); bputc(&hdr, 1); bputc(&hdr, (char)-5); bputc(&hdr, 14); bputc(&hdr, 13);
  static const u8 std_lens[12] = {0,1,1,1,1,0,0,0,1,0,0,1};
  bput(&hdr, std_lens, 12);
  bputc(&hdr, 0); /* include_directories */
  for (int i = 0; i < ndfiles; i++) {
    bput(&hdr, dfiles[i], strlen(dfiles[i]) + 1);
    buleb(&hdr, 0); buleb(&hdr, 0); buleb(&hdr, 0);
  }
  bputc(&hdr, 0); /* file_names terminator */

  Buf prog = {0};
  int cur_file = 1, cur_line = 1;
  for (int i = 0; i < g_nevs; i++) {
    Event *e = &g_evs[i];
    if (e->round != g_max_round || e->kind != 0 || e->out_len <= 0 || !e->file[0]) continue;
    int fi = 1;
    for (int j = 0; j < ndfiles; j++) if (strcmp(dfiles[j], e->file) == 0) { fi = j + 1; break; }
    if (fi != cur_file) { bputc(&prog, 4); buleb(&prog, (u64)fi); cur_file = fi; }
    if (e->line != cur_line) { bputc(&prog, 3); bsleb(&prog, (i64)e->line - (i64)cur_line); cur_line = e->line; }
    bputc(&prog, 0); buleb(&prog, 9); bputc(&prog, 2); bu64(&prog, (u64)e->at);
    bputc(&prog, 1); /* DW_LNS_copy */
  }
  bputc(&prog, 0); buleb(&prog, 9); bputc(&prog, 2); bu64(&prog, hi_pc);
  bputc(&prog, 0); buleb(&prog, 1); bputc(&prog, 1); /* DW_LNE_end_sequence */

  Buf dline = {0};
  bu32(&dline, (u32)(2 + 4 + hdr.n + prog.n));
  bu16(&dline, 4);
  bu32(&dline, (u32)hdr.n);
  bput(&dline, hdr.d, hdr.n);
  bput(&dline, prog.d, prog.n);
  free(hdr.d); free(prog.d);

  Buf dabbrev = {0};
  buleb(&dabbrev, 1); buleb(&dabbrev, 0x11); bputc(&dabbrev, 0);
  buleb(&dabbrev, 0x25); buleb(&dabbrev, 0x08);
  buleb(&dabbrev, 0x03); buleb(&dabbrev, 0x08);
  buleb(&dabbrev, 0x11); buleb(&dabbrev, 0x01);
  buleb(&dabbrev, 0x12); buleb(&dabbrev, 0x01);
  buleb(&dabbrev, 0x10); buleb(&dabbrev, 0x17);
  buleb(&dabbrev, 0); buleb(&dabbrev, 0); buleb(&dabbrev, 0);

  Buf cu = {0};
  buleb(&cu, 1);
  bput(&cu, "fiat", 5);
  const char *rname = root_src ? root_src : dfiles[0];
  bput(&cu, rname, strlen(rname) + 1);
  bu64(&cu, lo_pc); bu64(&cu, hi_pc); bu32(&cu, 0);
  Buf dinfo = {0};
  bu32(&dinfo, (u32)(2 + 4 + 1 + cu.n));
  bu16(&dinfo, 4); bu32(&dinfo, 0); bputc(&dinfo, 8);
  bput(&dinfo, cu.d, cu.n);
  free(cu.d);

  append_elf_section(img, ".debug_line",   1, 0, 1, dline.d,   dline.n);
  append_elf_section(img, ".debug_abbrev", 1, 0, 1, dabbrev.d, dabbrev.n);
  append_elf_section(img, ".debug_info",   1, 0, 1, dinfo.d,   dinfo.n);
  free(dline.d); free(dabbrev.d); free(dinfo.d);
}

/* ---- --probe LIB.fi mode for the disassembler, tools/fm/dis.c (runs self-hosted libfiat) ---- */

static int64_t cli_open(const char *path, int64_t flags) {
  int fd = open(path, flags == 0 ? O_RDONLY : (O_WRONLY | O_CREAT | O_TRUNC), 0755);
  if (fd < 0) return -1;
  if (flags == 0 && g_capture_events) load_src_file(path);
  return (int64_t)fd;
}
static int64_t cli_read(int64_t h, void *buf, int64_t n) {
  ssize_t r = read((int)h, buf, (size_t)n);
  return r < 0 ? -3 : (int64_t)r;
}
static int64_t cli_close(int64_t h) { return close((int)h) == 0 ? 0 : -3; }

static int run_probe_mode(const char *lib_path) {
  fiat_dev dev = {0};
  dev.open = cli_open; dev.read = cli_read; dev.close = cli_close;
  dev.trace = cli_trace_cb;
  fiat *f = fiat_new(&dev);
  if (!f) { fprintf(stderr, "fiat: fiat_new failed\n"); return 1; }

  /* Parse LIB.fi to print REG/RULE descriptors and split into base_lib + per-head rule blocks */
  SrcFile *sf = load_src_file(lib_path);
  if (!sf) { fprintf(stderr, "fiat: cannot read %s\n", lib_path); fiat_free(f); return 1; }
  typedef struct { char head[64]; char *text; size_t len; } ProbeRule;
  ProbeRule *prules = NULL; int npr = 0, prcap = 0;
  Buf base_lib = {0};

  for (int i = 0; i < sf->nlines; i++) {
    const char *raw = sf->lines[i];
    const char *s = raw;
    while (*s == ' ' || *s == '\t') s++;
    char line[512];
    size_t l = 0;
    while (s[l] && s[l] != ';' && l + 1 < sizeof line) { line[l] = s[l]; l++; }
    line[l] = 0;
    while (l > 0 && (line[l-1] == ' ' || line[l-1] == '\t')) line[--l] = 0;
    if (!l || line[0] == '@') continue;

    /* SPEC 15: meanings and state declarations are exported verbatim, one MEANS/STATE record per line.
       An attached meaning directly follows its RULE record. */
    {
      size_t wl = 0;
      while (isalnum((unsigned char)line[wl]) || line[wl] == '_' || line[wl] == '.') wl++;
      const char *rest = line + wl;
      while (*rest == ' ' || *rest == '\t') rest++;
      int is_label = *rest == ':' && rest[1] == 0;
      if (!is_label && (wl == 5 && (!strncmp(line, "state", 5) || !strncmp(line, "slice", 5)))) {
        printf("STATE %s\n", line);
        continue;
      }
      if (!is_label && wl == 5 && !strncmp(line, "means", 5)) {
        printf("MEANS %s\n", line);
        int block = !*rest || (l >= 2 && line[l-2] == '=' && line[l-1] == '>');
        int depth = block;
        while (depth > 0 && i + 1 < sf->nlines) {
          const char *r2 = sf->lines[++i];
          while (*r2 == ' ' || *r2 == '\t') r2++;
          char ml[512]; size_t k = 0;
          while (r2[k] && r2[k] != ';' && k + 1 < sizeof ml) { ml[k] = r2[k]; k++; }
          while (k > 0 && (ml[k-1] == ' ' || ml[k-1] == '\t')) k--;
          ml[k] = 0;
          if (!k) continue;
          if (!strncmp(ml, "if", 2) && (ml[2] == 0 || ml[2] == ' ' || ml[2] == '\t' || ml[2] == '(')) depth++;
          else if (!strcmp(ml, "end")) depth--;
          printf("MEANS %s\n", ml);
        }
        continue;
      }
    }
    /* A shape rule (`rule` alone; patterns on the following lines): the whole block goes to base_lib, so the
       `let`s in its body are not read as top-level declarations. */
    if (strcmp(line, "rule") == 0) {
      bputs(&base_lib, raw); bputc(&base_lib, '\n');
      int depth = 1;
      while (i + 1 < sf->nlines && depth > 0) {
        const char *r2 = sf->lines[++i];
        bputs(&base_lib, r2); bputc(&base_lib, '\n');
        const char *t2 = r2;
        while (*t2 == ' ' || *t2 == '\t') t2++;
        if ((strncmp(t2, "if ", 3) == 0 || strncmp(t2, "rule ", 5) == 0) && !strstr(t2, "=>")) depth++;
        else if (strncmp(t2, "end", 3) == 0 && (t2[3] == 0 || t2[3] == ' ' || t2[3] == '\t' || t2[3] == ';')) depth--;
      }
      continue;
    }
    /* let NAME : CLS = NUM */
    if (strncmp(line, "let ", 4) == 0) {
      bputs(&base_lib, raw); bputc(&base_lib, '\n');
      char nm[64], cls[64], val_s[64];
      if (sscanf(line + 4, "%63s : %63s = %63s", nm, cls, val_s) == 3) {
        char *ep = NULL;
        long long v = strtoll(val_s, &ep, 0);
        if (ep && *ep == 0) printf("REG %s %lld %s\n", cls, v, nm);
      }
      continue;
    }
    /* rule HEAD PAT... [=> ...] */
    if (strncmp(line, "rule ", 5) == 0) {
      /* Capture full rule block text */
      Buf rb = {0};
      bputs(&rb, raw); bputc(&rb, '\n');
      int is_one = (strstr(line + 5, "=>") != NULL);
      if (!is_one) {
        int depth = 1;
        while (i + 1 < sf->nlines && depth > 0) {
          i++;
          const char *r2 = sf->lines[i];
          bputs(&rb, r2); bputc(&rb, '\n');
          const char *t2 = r2;
          while (*t2 == ' ' || *t2 == '\t') t2++;
          if ((strncmp(t2, "if ", 3) == 0 || strncmp(t2, "rule ", 5) == 0) && !strstr(t2, "=>")) depth++;
          else if (strncmp(t2, "end", 3) == 0 && (t2[3] == 0 || t2[3] == ' ' || t2[3] == '\t' || t2[3] == ';')) depth--;
        }
      }
      char hdr[512];
      strncpy(hdr, line + 5, sizeof hdr - 1); hdr[sizeof hdr - 1] = 0;
      char *arrow = strstr(hdr, "=>");
      if (arrow) *arrow = 0;
      char toks[64][64];
      int nt = 0;
      const char *p = hdr;
      while (*p && nt < 64) {
        while (*p == ' ' || *p == '\t') p++;
        if (!*p) break;
        if (isalnum((unsigned char)*p) || *p == '_' || *p == '.') {
          int k = 0;
          while ((isalnum((unsigned char)*p) || *p == '_' || *p == '.') && k < 63) toks[nt][k++] = *p++;
          toks[nt][k] = 0; nt++;
        } else {
          toks[nt][0] = *p++; toks[nt][1] = 0; nt++;
        }
      }
      if (nt < 1) { free(rb.d); continue; }
      /* Always include helper rules (containing '.') and core primitives in base_lib */
      if (strchr(toks[0], '.') != NULL ||
          strcmp(toks[0], "orr") == 0 || strcmp(toks[0], "movz") == 0 ||
          strcmp(toks[0], "movn") == 0 || strcmp(toks[0], "movk") == 0 ||
          strcmp(toks[0], "subs") == 0 || strcmp(toks[0], "adds") == 0 ||
          strcmp(toks[0], "madd") == 0) {
        bput(&base_lib, rb.d, rb.n);
      } else {
        if (npr == prcap) { prcap = prcap ? prcap * 2 : 64; prules = realloc(prules, (size_t)prcap * sizeof(ProbeRule)); }
        strncpy(prules[npr].head, toks[0], 63); prules[npr].head[63] = 0;
        prules[npr].text = (char *)rb.d; prules[npr].len = rb.n;
        rb.d = NULL;
        npr++;
      }
      free(rb.d);
      /* Convert tokens into L:/C:/W: pattern items */
      char items[64][128];
      int np = 0;
      snprintf(items[np++], 128, "L:%s", toks[0]);
      for (int j = 1; j < nt; j++) {
        if (j + 2 < nt && strcmp(toks[j + 1], ":") == 0) {
          snprintf(items[np++], 128, "C:%s:%s", toks[j], toks[j + 2]);
          j += 2;
        } else if (j + 2 < nt && strcmp(toks[j], "\"") == 0 && strcmp(toks[j + 2], "\"") == 0) {
          snprintf(items[np++], 128, "L:%s", toks[j + 1]);   /* "word" matches the word literally (SPEC 5) */
          j += 2;
        } else if (isalpha((unsigned char)toks[j][0]) || toks[j][0] == '_') {
          snprintf(items[np++], 128, "W:%s", toks[j]);
        } else {
          snprintf(items[np++], 128, "L:%s", toks[j]);
        }
      }
      printf("RULE %s %d", toks[0], np);
      for (int j = 0; j < np; j++) printf(" %s", items[j]);
      printf("\n");
    }
  }
  printf("READY\n");
  fflush(stdout);

  g_probe_active = 1;
  g_capture_events = 0;
  char last_head[64] = "";

  char qline[4096];
  while (fgets(qline, sizeof qline, stdin)) {
    size_t ql = strlen(qline);
    while (ql > 0 && (qline[ql - 1] == '\n' || qline[ql - 1] == '\r')) qline[--ql] = 0;
    /* Batch, bytes only: "*N [FLOORS]" then N lines "POS\tSTMT". One build of the whole library with every
       statement at its own org between two labels; output bytes are concatenated (SPEC 2), the labels give each
       statement's length. Reply "OK HEX..." (one field per statement, "-" for none) or "ERR" when any statement
       fails, "ERR K" when the diagnostic names a line of statement K (from 0): the caller checks that one alone and
       asks again without it, or splits the batch. Loading the library is most of a build, so N statements cost
       about one. */
    if (qline[0] == '*') {
      char *bend = NULL;
      long nb = strtol(qline + 1, &bend, 10);
      /* optional floors for the whole batch, as for one statement: " PATH=FLOOR,..." (the trace answers them) */
      g_npfloors = 0;
      char *fp = bend && *bend == ' ' ? bend + 1 : NULL;
      while (fp && *fp && g_npfloors < 64) {
        char *cm = strchr(fp, ',');
        if (cm) *cm = 0;
        char *eq = strchr(fp, '=');
        if (eq) {
          *eq = 0;
          strncpy(g_pfloors[g_npfloors].path, fp, 127);
          g_pfloors[g_npfloors].path[127] = 0;
          g_pfloors[g_npfloors].floor = atoi(eq + 1);
          g_npfloors++;
        }
        fp = cm ? cm + 1 : NULL;
      }
      if (nb < 1 || nb > 65536) { printf("ERR\n"); fflush(stdout); continue; }
      Buf src = {0};
      bputs(&src, "include \""); bputs(&src, lib_path); bputs(&src, "\"\n");
      int bad = 0;
      long *first = calloc((size_t)nb + 1, sizeof *first), at_line = 2;   /* line of each statement's text */
      for (long k = 0; k < nb; k++) {
        if (!fgets(qline, sizeof qline, stdin)) { bad = 1; break; }
        size_t bl = strlen(qline);
        while (bl > 0 && (qline[bl - 1] == '\n' || qline[bl - 1] == '\r')) qline[--bl] = 0;
        char *bt = strchr(qline, '\t');
        if (!bt) { bad = 1; continue; }
        *bt = 0;
        char hdr[96];
        snprintf(hdr, sizeof hdr, "org %lld\nfiat_probe_a%ld:\n", (long long)strtoll(qline, NULL, 0), k);
        bputs(&src, hdr); bputs(&src, bt + 1);
        snprintf(hdr, sizeof hdr, "\nfiat_probe_b%ld:\n", k);
        bputs(&src, hdr);
        first[k] = at_line + 2;
        at_line += 4;
        for (const char *c = bt + 1; *c; c++) at_line += *c == '\n';
      }
      first[nb] = at_line + 2;
      if (bad) { free(src.d); free(first); printf("ERR\n"); fflush(stdout); continue; }
      if (strcmp(last_head, "*") != 0) { fiat_put(f, lib_path, sf->data, (int64_t)sf->len); strcpy(last_head, "*"); }
      fiat_put(f, "<probe.fi>", src.d, (int64_t)src.n);
      free(src.d);
      g_probe_sig.n = 0;
      if (!g_npfloors) dev.trace = NULL;        /* bytes only: no signature, and no floors to answer */
      int64_t brc = fiat_build(f, "<probe.fi>");
      dev.trace = cli_trace_cb;
      if (brc != 0) {
        /* "<probe.fi>:LINE:" in the diagnostic: the statement whose lines hold LINE */
        fiat_bytes diag = fiat_diag(f);
        const char *where = diag.data ? strstr((const char *)diag.data, "<probe.fi>:") : NULL;
        long line = where ? strtol(where + 11, NULL, 10) : 0, culprit = -1;
        for (long k = 0; k < nb && line > 0; k++) if (first[k] <= line && line <= first[k + 1] - 4) culprit = k;
        free(first);
        if (culprit >= 0) printf("ERR %ld\n", culprit); else printf("ERR\n");
        fflush(stdout);
        continue;
      }
      free(first);
      int64_t *len = calloc((size_t)nb * 2, sizeof *len);
      fiat_bytes nm = fiat_names(f);
      for (const char *p = (const char *)nm.data, *e = p + nm.size; p < e;) {
        const char *nl = memchr(p, '\n', (size_t)(e - p));
        if (!nl) nl = e;
        long k; long long v; char ab;
        if (sscanf(p, "fiat_probe_%c%ld %lld", &ab, &k, &v) == 3 && k >= 0 && k < nb && (ab == 'a' || ab == 'b'))
          len[2 * k + (ab == 'b')] = v;
        p = nl + 1;
      }
      fiat_bytes out = fiat_out(f);
      int64_t at = 0, sum = 0;
      for (long k = 0; k < nb && sum >= 0; k++) {
        int64_t n = len[2 * k + 1] - len[2 * k];
        sum = n < 0 ? -1 : sum + n;
      }
      if (sum != out.size) { free(len); printf("ERR\n"); fflush(stdout); continue; }   /* lengths must tile the image */
      printf("OK");
      for (long k = 0; k < nb; k++) {
        int64_t n = len[2 * k + 1] - len[2 * k];
        putchar(' ');
        if (!n) putchar('-');
        for (int64_t i = 0; i < n; i++) printf("%02x", out.data[at + i]);
        at += n;
      }
      printf("\n");
      free(len);
      fflush(stdout);
      continue;
    }
    char *tab = strchr(qline, '\t');
    if (!tab) { printf("ERR\n"); fflush(stdout); continue; }
    *tab = 0;
    const char *stmt = tab + 1;
    i64 pos = 0;
    g_npfloors = 0;
    char *sp = strchr(qline, ' ');
    if (sp) {
      *sp = 0;
      pos = (i64)strtoll(qline, NULL, 0);
      char *fp = sp + 1;
      while (*fp && g_npfloors < 64) {
        char *cm = strchr(fp, ',');
        if (cm) *cm = 0;
        char *eq = strchr(fp, '=');
        if (eq) {
          *eq = 0;
          strncpy(g_pfloors[g_npfloors].path, fp, 127);
          g_pfloors[g_npfloors].path[127] = 0;
          g_pfloors[g_npfloors].floor = atoi(eq + 1);
          g_npfloors++;
        }
        if (!cm) break;
        fp = cm + 1;
      }
    } else {
      pos = (i64)strtoll(qline, NULL, 0);
    }

    /* Extract head word of stmt and stage filtered LIB.fi if head changed */
    char head[64] = "";
    {
      const char *p = stmt;
      while (*p == ' ' || *p == '\t') p++;
      int k = 0;
      while (*p && (isalnum((unsigned char)*p) || *p == '_' || *p == '.') && k < 63) head[k++] = *p++;
      head[k] = 0;
    }
    if (strcmp(head, last_head) != 0) {
      Buf flib = {0};
      bput(&flib, base_lib.d, base_lib.n);
      for (int j = 0; j < npr; j++)
        if (strcmp(prules[j].head, head) == 0) bput(&flib, prules[j].text, prules[j].len);
      fiat_put(f, lib_path, flib.d, (int64_t)flib.n);
      free(flib.d);
      memcpy(last_head, head, sizeof last_head);
    }

    char vsrc[8192];
    int vn = snprintf(vsrc, sizeof vsrc, "include \"%s\"\norg %lld\n%s\n", lib_path, (long long)pos, stmt);
    fiat_put(f, "<probe.fi>", vsrc, (int64_t)vn);
    g_probe_sig.n = 0;
    int64_t rc = fiat_build(f, "<probe.fi>");
    if (rc != 0) {
      /* Fallback once to full library in case rule called another non-dot rule */
      fiat_bytes diag = fiat_diag(f);
      if (diag.data && strstr((const char *)diag.data, "no rule")) {
        fiat_put(f, lib_path, sf->data, (int64_t)sf->len);
        last_head[0] = 0;
        g_probe_sig.n = 0;
        rc = fiat_build(f, "<probe.fi>");
      }
    }
    if (rc != 0) {
      printf("ERR\n");
    } else {
      fiat_bytes out = fiat_out(f);
      printf("OK ");
      for (int64_t i = 0; i < out.size; i++) printf("%02x", out.data[i]);
      if (g_probe_sig.n > 0) printf(" %s", (const char *)g_probe_sig.d);
      printf("\n");
    }
    fflush(stdout);
  }
  for (int j = 0; j < npr; j++) free(prules[j].text);
  free(prules); free(base_lib.d);
  fiat_free(f);
  return 0;
}

/* ---- Resident --session mode (SPEC §10.1 over self-hosted src/memo.fi) ---- */

extern void fiat_memo_enable(fiat *f, int on);
extern void fiat_memo_reset(fiat *f);
extern void fiat_memo_maxage(fiat *f, int64_t max_age);
extern int64_t fiat_memo_count(fiat *f);
extern void fiat_last_counts(fiat *f, int64_t *rounds, int64_t *cells, int64_t *executed, int64_t *reused);

static int run_session_mode(void) {
  fiat_dev dev = {0};
  dev.open = cli_open; dev.read = cli_read; dev.close = cli_close;
  fiat *f = fiat_new(&dev);
  if (!f) { fprintf(stderr, "fiat: fiat_new failed\n"); return 1; }
  fiat_memo_enable(f, 1);

  char line[1024];
  while (fgets(line, sizeof line, stdin)) {
    size_t ll = strlen(line);
    while (ll > 0 && (line[ll - 1] == '\n' || line[ll - 1] == '\r')) line[--ll] = 0;
    if (!strncmp(line, "PUT ", 4)) {
      char *sp = strrchr(line + 4, ' ');
      if (!sp) continue;
      *sp = 0;
      const char *path = line + 4;
      size_t len = (size_t)strtoull(sp + 1, NULL, 10);
      char *buf = malloc(len + 1);
      if (!buf) break;
      if (len && fread(buf, 1, len, stdin) != len) { free(buf); break; }
      buf[len] = 0;
      fiat_put(f, path, buf, (int64_t)len);
      free(buf);
    } else if (!strcmp(line, "RESET")) {
      fiat_memo_reset(f);
    } else if (!strncmp(line, "MAXAGE ", 7)) {
      fiat_memo_maxage(f, strtoll(line + 7, NULL, 10));
    } else if (!strcmp(line, "MEMO_COUNT")) {
      printf("MEMO %lld\n", (long long)fiat_memo_count(f));
      fflush(stdout);
    } else if (!strncmp(line, "BUILD ", 6)) {
      const char *root = line + 6;
      int64_t rc = fiat_build(f, root);
      int64_t rounds = 0, cells = 0, executed = 0, reused = 0;
      fiat_last_counts(f, &rounds, &cells, &executed, &reused);
      if (rc != 0) {
        fiat_bytes diag = fiat_diag(f);
        const uint8_t *dp = diag.data;
        int64_t dn = diag.size;
        if (dn >= 6 && !memcmp(dp, "fiat: ", 6)) { dp += 6; dn -= 6; }
        printf("ERR %lld %lld %lld %lld %lld\n",
               (long long)rounds, (long long)cells, (long long)executed, (long long)reused, (long long)dn);
        if (dn > 0) fwrite(dp, 1, (size_t)dn, stdout);
      } else {
        fiat_bytes out = fiat_out(f);
        printf("OK %lld %lld %lld %lld %lld\n",
               (long long)rounds, (long long)cells, (long long)executed, (long long)reused, (long long)out.size);
        if (out.size > 0) fwrite(out.data, 1, (size_t)out.size, stdout);
      }
      fflush(stdout);
    }
  }
  fiat_free(f);
  return 0;
}

/* ---- Main CLI ---- */

int main(int argc, char **argv) {
  /* Compact overlay paths into the already consumed option slots. */
  char **withs = argv + 1;
  int nwith = 0;
  const char *trace_out = NULL, *why_tgt = NULL, *prov_out = NULL, *names_out = NULL, *probe_lib = NULL;
  int opt_listing = 0, opt_prov_note = 0, opt_dwarf = 0, opt_cov = 0, opt_stats = 0, opt_session = 0;
  int i = 1;
  while (i < argc && argv[i][0] == '-') {
    if (strcmp(argv[i], "--with") == 0 && i + 1 < argc) {
      withs[nwith++] = argv[i + 1];
      i += 2;
    }
    else if (strcmp(argv[i], "--trace") == 0 && i + 1 < argc) { trace_out = argv[++i]; i++; }
    else if (strcmp(argv[i], "--why") == 0 && i + 1 < argc) { why_tgt = argv[++i]; i++; }
    else if (strcmp(argv[i], "--provenance") == 0 && i + 1 < argc) { prov_out = argv[++i]; i++; }
    else if (strcmp(argv[i], "--names") == 0 && i + 1 < argc) { names_out = argv[++i]; i++; }
    else if (strcmp(argv[i], "--probe") == 0 && i + 1 < argc) { probe_lib = argv[++i]; i++; }
    else if (strcmp(argv[i], "--session") == 0) { opt_session = 1; i++; }
    else if (strcmp(argv[i], "--listing") == 0) { opt_listing = 1; i++; }
    else if (strcmp(argv[i], "--provenance-note") == 0) { opt_prov_note = 1; i++; }
    else if (strcmp(argv[i], "--dwarf") == 0) { opt_dwarf = 1; i++; }
    else if (strcmp(argv[i], "--coverage") == 0) { opt_cov = 1; i++; }
    else if (strcmp(argv[i], "--stats") == 0) { opt_stats = 1; i++; }
    else { fprintf(stderr, "fiat: unknown option %s\n", argv[i]); return 2; }
  }
  if (opt_session) return run_session_mode();
  if (probe_lib) return run_probe_mode(probe_lib);
  if (i + 2 > argc) {
    fprintf(stderr, "usage: fiat [OPTION...] IN.fi OUT [ARG...]\n");
    return 2;
  }
  const char *in_path = argv[i++];
  const char *out_path = argv[i++];

  g_capture_events = (trace_out || why_tgt || opt_listing || prov_out || opt_prov_note || opt_dwarf || opt_cov);
  reset_trace_state();

  fiat_dev dev = {0};
  dev.open = cli_open; dev.read = cli_read; dev.close = cli_close;
  dev.trace = cli_trace_cb;
  fiat *f = fiat_new(&dev);
  if (!f) { fprintf(stderr, "fiat: fiat_new failed\n"); return 1; }

  /* Repacking removes observability options and never increases argc. */
  const char **av = calloc((size_t)argc, sizeof *av);
  if (!av) { perror("fiat: arguments"); fiat_free(f); return 1; }
  int ac = 0;
  av[ac++] = "fiat";
  for (int w = 0; w < nwith; w++) { av[ac++] = "--with"; av[ac++] = withs[w]; }
  av[ac++] = in_path;
  av[ac++] = "<fiat:out>";
  while (i < argc) av[ac++] = argv[i++];

  int64_t rc = fiat_build_argv(f, ac, av);
  free(av);
  if (rc != 0) {
    fiat_bytes diag = fiat_diag(f);
    if (diag.size) fwrite(diag.data, 1, (size_t)diag.size, stderr);
    fiat_free(f);
    return 1;
  }

  if (g_capture_events) assign_rule_ids(in_path, nwith, withs);
  fiat_bytes out = fiat_out(f);
  fiat_bytes names = fiat_names(f);
  fiat_bytes stats = fiat_stats(f);

  if (names_out) {
    FILE *fp = fopen(names_out, "wb");
    if (!fp) { fprintf(stderr, "fiat: cannot write %s\n", names_out); fiat_free(f); return 1; }
    if (names.size) fwrite(names.data, 1, (size_t)names.size, fp);
    fclose(fp);
  }
  if (opt_stats && stats.size) {
    /* Print single-line summary matching semantics.py (`rounds N cells N executed N reused N`) */
    for (int64_t k = 0; k < stats.size; k++) putchar(stats.data[k] == '\n' ? (k + 1 == stats.size ? '\n' : ' ') : stats.data[k]);
  }
  if (trace_out) write_trace_jsonl(trace_out);
  if (why_tgt) print_why(why_tgt, names);
  if (opt_listing) print_listing(out);
  if (prov_out) {
    Buf pb = {0};
    build_provenance_json(&pb, out);
    FILE *fp = fopen(prov_out, "wb");
    if (!fp) { fprintf(stderr, "fiat: cannot write %s\n", prov_out); free(pb.d); fiat_free(f); return 1; }
    fwrite(pb.d, 1, pb.n, fp);
    fclose(fp);
    free(pb.d);
  }
  if (opt_cov) print_coverage();

  /* Final output buffer (with optional --provenance-note and/or --dwarf ELF64 sections) */
  Buf final_img = {0};
  bput(&final_img, out.data, (size_t)out.size);
  if (opt_prov_note) append_provenance_note(&final_img, out);
  if (opt_dwarf) append_dwarf_sections(&final_img, in_path);

  FILE *ofp = fopen(out_path, "wb");
  if (!ofp) { fprintf(stderr, "fiat: cannot write %s\n", out_path); free(final_img.d); fiat_free(f); return 1; }
  if (final_img.n) fwrite(final_img.d, 1, final_img.n, ofp);
  fclose(ofp);
  chmod(out_path, 0755);

  free(final_img.d);
  fiat_free(f);
  return 0;
}
