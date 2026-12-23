/* Host API and generator example in C99 (docs/HOST_API.md).
 *
 * Demonstrates:
 *   1. Normal engine API (fp_assemble) with an in-memory fp_read_fn.
 *   2. Generated model (--emit-code) with fp_append_source and fp_run.
 *   3. Generated encoder (--emit-encoder) with enum gpr, registered blocks,
 *      higher-level instruction helpers, and refusal reason inspection.
 */
#include <fiat/fiat.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "isa_enc.c"

fp_program *fiat_gen_program(fp_read_fn read, void *user, char **diag);

static const char *const BODY_SRC =
    "entry:\n"
    "    prolog\n"
    "    ldi r0, 10\n"
    "    ldi r1, 0\n"
    "loop:\n"
    "    bz r0, done\n"
    "    add_imm r1, r2, 3\n"
    "    add_imm r0, r2, -1\n"
    "    jr loop\n"
    "done:\n"
    "    mov r0, r1\n"
    "    epilog\n";

typedef struct { const char *src; size_t len; } MemFile;

static uint8_t *read_virtual(void *user, const char *path, int64_t *n) {
  MemFile *m = user;
  if (strcmp(path, "main.fi") == 0) {
    uint8_t *buf = malloc(m->len + 1);
    if (!buf) return NULL;
    memcpy(buf, m->src, m->len);
    *n = (int64_t)m->len;
    return buf;
  }
  FILE *f = fopen(path, "rb");
  if (!f) return NULL;
  if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return NULL; }
  long sz = ftell(f);
  if (sz < 0 || fseek(f, 0, SEEK_SET) != 0) { fclose(f); return NULL; }
  uint8_t *buf = malloc((size_t)sz + 1);
  if (!buf) { fclose(f); return NULL; }
  if (sz > 0 && fread(buf, 1, (size_t)sz, f) != (size_t)sz) { free(buf); fclose(f); return NULL; }
  fclose(f);
  *n = (int64_t)sz;
  return buf;
}

typedef enum { OP_PROLOG, OP_EPILOG, OP_LDI, OP_MOV, OP_ADD_IMM, OP_BZ, OP_JR } OpKind;
typedef struct {
  OpKind kind;
  enum gpr d, s;
  int64_t imm;
  int target;
} Op;

typedef struct {
  const char *name;
  Op ops[16];
  int nops;
} Block;

typedef struct {
  Block blocks[8];
  int nblocks;
} BlockAssembler;

static int add_block(BlockAssembler *a, const char *name) {
  int id = a->nblocks++;
  a->blocks[id].name = name;
  a->blocks[id].nops = 0;
  return id;
}

static void emit_op(BlockAssembler *a, int blk, Op op) {
  Block *b = &a->blocks[blk];
  b->ops[b->nops++] = op;
}

static int assemble_blocks(const BlockAssembler *a, uint8_t *out, int cap) {
  int64_t labels[8] = {0};
  for (int round = 0; round < 16; round++) {
    int64_t next[8] = {0};
    int pos = 0;
    for (int i = 0; i < a->nblocks; i++) {
      next[i] = pos;
      const Block *b = &a->blocks[i];
      for (int j = 0; j < b->nops; j++) {
        uint8_t tmp[16];
        int n = 0;
        const Op *op = &b->ops[j];
        switch (op->kind) {
          case OP_PROLOG: n = prolog(tmp); break;
          case OP_EPILOG: n = epilog(tmp); break;
          case OP_LDI:    n = ldi_gpr_n(op->d, op->imm, tmp); break;
          case OP_MOV:    n = mov_gpr_gpr(op->d, op->s, tmp); break;
          case OP_ADD_IMM: {
            int n1 = ldi_gpr_n(op->s, op->imm, tmp);
            int n2 = n1 >= 0 ? add_gpr_gpr(op->d, op->s, tmp + n1) : -1;
            n = (n1 >= 0 && n2 >= 0) ? n1 + n2 : -1;
            break;
          }
          case OP_BZ:     n = bz_gpr_n(pos, op->d, labels[op->target], tmp); break;
          case OP_JR:     n = jr_n(pos, labels[op->target], tmp); break;
        }
        if (n < 0 || pos + n > cap) return -1;
        memcpy(out + pos, tmp, (size_t)n);
        pos += n;
      }
    }
    int same = 1;
    for (int i = 0; i < a->nblocks; i++) if (next[i] != labels[i]) same = 0;
    if (same) return pos;
    memcpy(labels, next, sizeof labels);
  }
  return -1;
}

static void print_hex(const char *tag, const uint8_t *data, int64_t n) {
  printf("%s:", tag);
  for (int64_t i = 0; i < n; i++) printf("%02x", data[i]);
  putchar('\n');
}

int main(int argc, char **argv) {
  if (argc < 2) { fprintf(stderr, "usage: example <isa.fi>\n"); return 2; }

  char full_src[4096];
  int flen = snprintf(full_src, sizeof full_src, "include \"%s\"\n%s", argv[1], BODY_SRC);
  MemFile mf = {full_src, (size_t)flen};
  fp_result api = fp_assemble("main.fi", 0, NULL, 0, NULL, read_virtual, &mf);
  if (!api.ok) { fprintf(stderr, "api: %s\n", api.diag ? api.diag : "failed"); return 1; }
  print_hex("api", api.data, api.size);
  fp_result_free(&api);

  char *diag = NULL;
  fp_program *p = fiat_gen_program(NULL, NULL, &diag);
  if (!p) { fprintf(stderr, "build: %s\n", diag ? diag : "failed"); return 1; }
  if (!fp_append_source(p, "main.fi", BODY_SRC, (int64_t)strlen(BODY_SRC), &diag)) {
    fprintf(stderr, "append: %s\n", diag ? diag : "failed");
    return 1;
  }
  fp_result model = fp_run(p, 0, NULL);
  fp_program_free(p);
  if (!model.ok) { fprintf(stderr, "model: %s\n", model.diag ? model.diag : "failed"); return 1; }
  print_hex("model", model.data, model.size);
  fp_result_free(&model);

  BlockAssembler a = {0};
  int entry = add_block(&a, "entry");
  int loop  = add_block(&a, "loop");
  int done  = add_block(&a, "done");
  emit_op(&a, entry, (Op){OP_PROLOG, 0, 0, 0, 0});
  emit_op(&a, entry, (Op){OP_LDI, gpr_r0, 0, 10, 0});
  emit_op(&a, entry, (Op){OP_LDI, gpr_r1, 0, 0, 0});
  emit_op(&a, loop,  (Op){OP_BZ, gpr_r0, 0, 0, done});
  emit_op(&a, loop,  (Op){OP_ADD_IMM, gpr_r1, gpr_r2, 3, 0});
  emit_op(&a, loop,  (Op){OP_ADD_IMM, gpr_r0, gpr_r2, -1, 0});
  emit_op(&a, loop,  (Op){OP_JR, 0, 0, 0, loop});
  emit_op(&a, done,  (Op){OP_MOV, gpr_r0, gpr_r1, 0, 0});
  emit_op(&a, done,  (Op){OP_EPILOG, 0, 0, 0, 0});

  uint8_t enc[256];
  int enc_len = assemble_blocks(&a, enc, (int)sizeof enc);
  if (enc_len < 0) { fprintf(stderr, "encoder failed\n"); return 1; }
  print_hex("encoder", enc, enc_len);

  uint8_t scratch[_fiat_max_bytes];
  const char *why = NULL;
  if (_fiat_why_push_gpr(gpr_sp, scratch, &why) >= 0) return 1;
  printf("why:%s\n", why ? why : "");
  return 0;
}
