/* run_cpu.c – C host runner verifying tensor_axpy, matmul_4x4, and dynamic matmul_dyn CPU objects. */
#include <math.h>
#include <stdint.h>
#include <stdio.h>

extern void tensor_axpy(const float *x, const float *y, const float *alpha, float *out, long n);
extern void matmul_4x4(const float *a, const float *b, float *c, long n);
extern void matmul_dyn(const float *a, const float *b, float *c, const uint32_t *dims, long n);

static int check_close(const char *name, const float *got, const float *want, int n) {
    for (int i = 0; i < n; i++) {
        if (fabsf(got[i] - want[i]) > 1e-4f) {
            fprintf(stderr, "%s[%d]: got %f, want %f\n", name, i, got[i], want[i]);
            return 1;
        }
    }
    return 0;
}

int main(void) {
    /* 1. AXPY: out[i] = 2.5 * x[i] + y[i] */
    const float x[8] = {1.0f, 2.0f, 3.0f, 4.0f, -1.0f, 0.5f, 8.0f, -3.5f};
    const float y[8] = {10.0f, 20.0f, 30.0f, 40.0f, 5.0f, 1.25f, -4.0f, 0.75f};
    const float alpha = 2.5f;
    float out_axpy[8] = {0};
    float ref_axpy[8];
    for (int i = 0; i < 8; i++) ref_axpy[i] = alpha * x[i] + y[i];

    tensor_axpy(x, y, &alpha, out_axpy, 8);
    if (check_close("tensor_axpy", out_axpy, ref_axpy, 8)) return 1;

    /* 2. Static 4x4 Matrix multiply: C = A * B */
    const float a[16] = {
         1.0f,  2.0f,  3.0f,  4.0f,
         5.0f,  6.0f,  7.0f,  8.0f,
         9.0f, 10.0f, 11.0f, 12.0f,
        13.0f, 14.0f, 15.0f, 16.0f
    };
    const float b[16] = {
         0.5f,  1.0f,  0.0f, -1.0f,
         2.0f,  0.5f,  1.0f,  0.0f,
        -1.0f,  2.0f,  0.5f,  1.0f,
         0.0f, -1.0f,  2.0f,  0.5f
    };
    float c[16] = {0};
    float ref_c[16] = {0};
    for (int r = 0; r < 4; r++) {
        for (int col = 0; col < 4; col++) {
            float sum = 0.0f;
            for (int k = 0; k < 4; k++) sum += a[r * 4 + k] * b[k * 4 + col];
            ref_c[r * 4 + col] = sum;
        }
    }

    matmul_4x4(a, b, c, 16);
    if (check_close("matmul_4x4", c, ref_c, 16)) return 1;

    /* 3. Dynamic non-square 3x5 * 5x4 = 3x4 matmul with overdispatch (16 threads for 12 outputs) */
    const uint32_t dims[3] = {3, 5, 4};
    const float da[15] = {
         1.0f, -2.0f,  3.0f,  0.5f,  4.0f,
        -1.5f,  2.5f,  0.0f,  1.0f, -3.0f,
         2.0f,  1.0f, -1.0f,  3.5f,  0.25f
    };
    const float db[20] = {
         0.5f,  1.0f, -0.5f,  2.0f,
         1.5f, -1.0f,  2.0f,  0.0f,
        -2.0f,  0.5f,  1.0f, -1.5f,
         0.0f,  2.0f, -1.0f,  0.5f,
         1.0f,  0.25f, 0.5f,  1.0f
    };
    const float sentinel = -999.0f;
    float dc[16];
    float ref_dc[16];
    for (int i = 0; i < 16; i++) dc[i] = ref_dc[i] = sentinel;
    for (int r = 0; r < 3; r++) {
        for (int col = 0; col < 4; col++) {
            float sum = 0.0f;
            for (int k = 0; k < 5; k++) sum += da[r * 5 + k] * db[k * 4 + col];
            ref_dc[r * 4 + col] = sum;
        }
    }

    matmul_dyn(da, db, dc, dims, 16);
    if (check_close("matmul_dyn", dc, ref_dc, 16)) return 1;

    printf("tensor-cpu ok: axpy(8) + matmul_4x4(16) + matmul_dyn(3x5x4) matched reference\n");
    return 0;
}
