#ifndef FM_FUNCTION_H
#define FM_FUNCTION_H
#include "../../ports/common/meaning.h"
enum MTarget { MX, MA, MR };
/* Longest expansion is two eleven-word RV literals, a branch or ALU op and a spill. */
enum { M_BYTES = 128 * M_CODE + 32, M_MODULE_BYTES = M_FUNCTIONS * M_BYTES };
/* Input must be an unmodified successful m_parse result. out holds M_BYTES. */
enum MRank { MF_SPEED, MF_SIZE, MF_BALANCED, MF_LATENCY, MF_THROUGHPUT };
size_t fm_emit_ranked(const MProgram *f, enum MTarget target, unsigned char *out, FILE *trace,
                      enum MRank mode);
size_t fm_emit_function(const MProgram *f, enum MTarget target, unsigned char *out, FILE *trace);
/* Separate switches for deterministic policy comparisons. */
enum {
  MF_INLINE = 1,
  MF_ALLOCATE = 2,
  MF_DIAMOND = 4,
  MF_SELECT = 8,
  MF_LATCH = 16,
  MF_FACTOR = 32,
  MF_PAIR = 64,
  MF_FORCE_PAIR = 128,
  MF_LEAF = 256,
  MF_CHAIN = 512
};
size_t fm_emit_module_opts(const MModule *m, enum MTarget target, unsigned char *out, FILE *trace,
                           enum MRank mode, unsigned options);
/* Unmodified m_parse_module result. Entry at byte zero, out holds M_MODULE_BYTES. */
size_t fm_emit_module(const MModule *m, enum MTarget target, unsigned char *out, FILE *trace,
                      enum MRank mode);
int fm_dag_main(int argc, char **argv);
int fm_function_main(int argc, char **argv);
#endif
