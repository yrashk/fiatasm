/* sim.h – the simulator (sim.c) and the repository root the tools find libraries under. */
#ifndef FM_SIM_H
#define FM_SIM_H
#include "vm.h"

const char *fm_root(void);           /* the repository: the parent of the directory holding the fiatm binary */
#define FM_ROOT fm_root()

typedef struct fm_sim fm_sim;
fm_sim *fm_sim_new(const char *elf, const char *lib, int undef_given, int undef_stop, u64 undef_val);
int fm_sim_run(fm_sim *, int argc, char **argv);   /* argv[0] is the ELF; 0: exited (fm_sim_exit), -1: fault */
const char *fm_sim_fault(fm_sim *);
u64 fm_sim_steps(fm_sim *);
size_t fm_sim_blocks(fm_sim *);
int fm_sim_exit(fm_sim *);
int fm_sim_main(int argc, char **argv);            /* the `sim` command */
int fm_lift_main(int argc, char **argv);           /* the `lift` command (lift.c) */
#endif
