/* serve.h – `fiatm serve` (serve.c) and its machine requests (mach.c). */
#ifndef FM_SERVE_H
#define FM_SERVE_H
#include <stdio.h>
#include "vm.h"

typedef struct fm_serve_state { fm_lib *L; void *codes; } fm_serve_state;
int fm_serve_main(int argc, char **argv);
void fm_serve_mach(fm_serve_state *, char **f, int nf, FILE *o);
/* Parse a bound IR in the Python literal notation of means.h (as fm_ir_repr prints it). NULL on error. */
fm_body *fm_ir_parse(const char *s);
#endif
