/* synth.h – `fiatm synth`: instruction selection/synthesis from meanings (issue #150).
 *
 * Tier 1: single-instruction selection with concrete filtering, encodability probing, and Z3 proof.
 * Tier 2: short sequences (length 2..max) via bottom-up observational-equivalence pruning + CEGIS. */
#ifndef FM_SYNTH_H
#define FM_SYNTH_H

int fm_synth_main(int argc, char **argv);
#endif
