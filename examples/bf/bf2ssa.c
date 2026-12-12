/* bf2ssa.c – compile Brainfuck to Fiat's portable SSA language (docs/SSA.md).
 *
 * An external front end: it knows nothing of Fiat's internals, only the SSA text
 * format. Its output assembles for x86-64, AArch64, RISC-V 64 and WebAssembly with
 * lib/ssa.fi and any Lira host.
 *
 * Usage: bf2ssa IN.bf > OUT.ssa
 *
 * Output: an SSA function `main: func () : i64` that runs the program on a 30000-cell
 * byte tape and returns 0. `.` writes the cell through DEV_WRITE; `,` reads one byte
 * through DEV_READ and leaves the cell unchanged at end of input.
 *
 * Lowering: the data pointer is an SSA value of type ptr. Runs of + - fold into one
 * add, and runs of > < into a constant offset on the next load8/store8, so the pointer
 * changes only where control flow needs it. Each loop is three blocks: a head that
 * tests the cell, a body and an exit, with the pointer passed as a block argument.
 */
#include <stdio.h>
#include <stdlib.h>

static int nv;                              /* values defined so far */
static char cur[32];                        /* the pointer value now */
static long off;                            /* pending pointer offset */

static void flush_off(void)
{
    if (off) {
        printf("    def .v%d = add %s, %ld\n", nv, cur, off);
        sprintf(cur, ".v%d", nv++);
        off = 0;
    }
}

int main(int argc, char **argv)
{
    FILE *f;
    int c, depth = 0, nloop = 0, stack[1024];
    if (argc != 2 || !(f = fopen(argv[1], "r"))) {
        fprintf(stderr, "usage: bf2ssa IN.bf > OUT.ssa\n");
        return 2;
    }
    printf("; Compiled from %s by examples/bf/bf2ssa.c.\n; expect: 0\n", argv[1]);
    printf("main:\nfunc () : i64\n    def .t = addr .tape\n    br .b(.t)\nblock .b(.q : ptr)\n");
    sprintf(cur, ".q");
    c = getc(f);
    while (c != EOF) {
        int next = getc(f);
        if (c == '+' || c == '-') {
            long d = c == '+' ? 1 : -1;
            while (next == '+' || next == '-') {
                d += next == '+' ? 1 : -1;
                next = getc(f);
            }
            if (d & 255) {
                printf("    def .v%d = load8 %s, %ld\n", nv, cur, off);
                printf("    def .v%d = add .v%d, %ld\n", nv + 1, nv, d);
                printf("    store8 %s, %ld, .v%d\n", cur, off, nv + 1);
                nv += 2;
            }
        } else if (c == '>' || c == '<') {
            off += c == '>' ? 1 : -1;
        } else if (c == '.' || c == ',') {
            flush_off();
            printf("    do dev %s(%d, %s, 1)\n", c == '.' ? "DEV_WRITE" : "DEV_READ", c == '.', cur);
        } else if (c == '[') {
            if (depth == 1024) {
                fprintf(stderr, "bf2ssa: loops nest too deep\n");
                return 1;
            }
            flush_off();
            stack[depth++] = nloop;
            printf("    br .h%d(%s)\nblock .h%d(.hp%d : ptr)\n", nloop, cur, nloop, nloop);
            printf("    def .c%d = load8 .hp%d\n", nloop, nloop);
            printf("    brif .c%d, .l%d(.hp%d), .x%d(.hp%d)\n", nloop, nloop, nloop, nloop, nloop);
            printf("block .l%d(.lp%d : ptr)\n", nloop, nloop);
            sprintf(cur, ".lp%d", nloop++);
        } else if (c == ']') {
            int k;
            if (!depth) {
                fprintf(stderr, "bf2ssa: unmatched ]\n");
                return 1;
            }
            flush_off();
            k = stack[--depth];
            printf("    br .h%d(%s)\nblock .x%d(.xp%d : ptr)\n", k, cur, k, k);
            sprintf(cur, ".xp%d", k);
        }
        c = next;
    }
    if (depth) {
        fprintf(stderr, "bf2ssa: unmatched [\n");
        return 1;
    }
    printf("    ret 0\nendf\n.tape:\n    fill 30000\n    align 8\n");
    return 0;
}
