// Dispatch packaged tensor AIR kernels (tensor_axpy, matmul_4x4) on Metal GPU
// and compare results with the same CPU reference vectors used in run_cpu.c.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>

#include <math.h>
#include <stdio.h>
#include <string.h>

static int dispatch_and_check(
    id<MTLDevice> gpu,
    const char *kernel_name,
    const char *metallib_path,
    const void *const *in_ptrs,
    const size_t *in_sizes,
    NSUInteger in_count,
    const float *expected,
    NSUInteger out_count
) {
    NSError *error = nil;
    NSURL *url = [NSURL fileURLWithPath:@(metallib_path)];
    id<MTLLibrary> lib = [gpu newLibraryWithURL:url error:&error];
    if (!lib) { NSLog(@"Metal library load failed: %@", error); return 1; }
    id<MTLFunction> fn = [lib newFunctionWithName:@(kernel_name)];
    if (!fn) { fprintf(stderr, "Metal: missing %s entry\n", kernel_name); return 1; }
    id<MTLComputePipelineState> pso = [gpu newComputePipelineStateWithFunction:fn error:&error];
    if (!pso) { NSLog(@"Metal pipeline failed: %@", error); return 1; }

    MTLResourceOptions opts = MTLResourceStorageModeShared;
    id<MTLBuffer> in_bufs[4];
    for (NSUInteger i = 0; i < in_count; i++) {
        in_bufs[i] = [gpu newBufferWithBytes:in_ptrs[i] length:in_sizes[i] options:opts];
        if (!in_bufs[i]) return 1;
    }
    id<MTLBuffer> out_buf = [gpu newBufferWithLength:out_count * sizeof(float) options:opts];
    if (!out_buf) return 1;

    id<MTLCommandQueue> q = [gpu newCommandQueue];
    id<MTLCommandBuffer> cmd = [q commandBuffer];
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    [enc setComputePipelineState:pso];
    for (NSUInteger i = 0; i < in_count; i++) [enc setBuffer:in_bufs[i] offset:0 atIndex:i];
    [enc setBuffer:out_buf offset:0 atIndex:in_count];
    NSUInteger tg = MIN(out_count, pso.threadExecutionWidth);
    [enc dispatchThreads:MTLSizeMake(out_count, 1, 1)
        threadsPerThreadgroup:MTLSizeMake(tg, 1, 1)];
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    if (cmd.status != MTLCommandBufferStatusCompleted) {
        NSLog(@"Metal dispatch failed: %@", cmd.error);
        return 1;
    }

    const float *got = (const float *)out_buf.contents;
    for (NSUInteger i = 0; i < out_count; i++) {
        if (fabsf(got[i] - expected[i]) > 1e-4f) {
            fprintf(stderr, "%s[%lu]: got %f, want %f\n",
                    kernel_name, (unsigned long)i, got[i], expected[i]);
            return 1;
        }
    }
    printf("tensor-metal ok: %s(%lu) matched reference on %s\n",
           kernel_name, (unsigned long)out_count, gpu.name.UTF8String);
    return 0;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc != 3) {
            fputs("usage: run-tensor-metal <tensor_axpy|matmul_4x4> <path.metallib>\n", stderr);
            return 2;
        }
        id<MTLDevice> gpu = MTLCreateSystemDefaultDevice();
        if (!gpu) { fputs("Metal: no GPU device available\n", stderr); return 1; }

        if (strcmp(argv[1], "tensor_axpy") == 0) {
            const float x[8] = {1.0f, 2.0f, 3.0f, 4.0f, -1.0f, 0.5f, 8.0f, -3.5f};
            const float y[8] = {10.0f, 20.0f, 30.0f, 40.0f, 5.0f, 1.25f, -4.0f, 0.75f};
            const float alpha = 2.5f;
            float ref[8];
            for (int i = 0; i < 8; i++) ref[i] = alpha * x[i] + y[i];
            const void *ptrs[] = {x, y, &alpha};
            const size_t sizes[] = {sizeof x, sizeof y, sizeof alpha};
            return dispatch_and_check(gpu, "tensor_axpy", argv[2], ptrs, sizes, 3, ref, 8);
        }
        if (strcmp(argv[1], "matmul_4x4") == 0) {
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
            float ref[16] = {0};
            for (int r = 0; r < 4; r++) {
                for (int col = 0; col < 4; col++) {
                    float sum = 0.0f;
                    for (int k = 0; k < 4; k++) sum += a[r * 4 + k] * b[k * 4 + col];
                    ref[r * 4 + col] = sum;
                }
            }
            const void *ptrs[] = {a, b};
            const size_t sizes[] = {sizeof a, sizeof b};
            return dispatch_and_check(gpu, "matmul_4x4", argv[2], ptrs, sizes, 2, ref, 16);
        }
        if (strcmp(argv[1], "matmul_dyn") == 0) {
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
            float ref[12] = {0};
            for (int r = 0; r < 3; r++) {
                for (int col = 0; col < 4; col++) {
                    float sum = 0.0f;
                    for (int k = 0; k < 5; k++) sum += da[r * 5 + k] * db[k * 4 + col];
                    ref[r * 4 + col] = sum;
                }
            }
            /* Note: matmul_dyn binds a=0, b=1, c=2, dims=3; dispatch 12 threads */
            NSError *error = nil;
            NSURL *url = [NSURL fileURLWithPath:@(argv[2])];
            id<MTLLibrary> lib = [gpu newLibraryWithURL:url error:&error];
            if (!lib) { NSLog(@"Metal library load failed: %@", error); return 1; }
            id<MTLFunction> fn = [lib newFunctionWithName:@"matmul_dyn"];
            if (!fn) { fputs("Metal: missing matmul_dyn entry\n", stderr); return 1; }
            id<MTLComputePipelineState> pso = [gpu newComputePipelineStateWithFunction:fn error:&error];
            if (!pso) { NSLog(@"Metal pipeline failed: %@", error); return 1; }
            MTLResourceOptions opts = MTLResourceStorageModeShared;
            id<MTLBuffer> ba = [gpu newBufferWithBytes:da length:sizeof da options:opts];
            id<MTLBuffer> bb = [gpu newBufferWithBytes:db length:sizeof db options:opts];
            id<MTLBuffer> bc = [gpu newBufferWithLength:16 * sizeof(float) options:opts];
            id<MTLBuffer> bd = [gpu newBufferWithBytes:dims length:sizeof dims options:opts];
            float *cptr = (float *)bc.contents;
            for (int i = 0; i < 16; i++) cptr[i] = -999.0f;
            id<MTLCommandQueue> q = [gpu newCommandQueue];
            id<MTLCommandBuffer> cmd = [q commandBuffer];
            id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
            [enc setComputePipelineState:pso];
            [enc setBuffer:ba offset:0 atIndex:0];
            [enc setBuffer:bb offset:0 atIndex:1];
            [enc setBuffer:bc offset:0 atIndex:2];
            [enc setBuffer:bd offset:0 atIndex:3];
            NSUInteger tg = MIN((NSUInteger)16, pso.threadExecutionWidth);
            [enc dispatchThreads:MTLSizeMake(16, 1, 1) threadsPerThreadgroup:MTLSizeMake(tg, 1, 1)];
            [enc endEncoding];
            [cmd commit];
            [cmd waitUntilCompleted];
            if (cmd.status != MTLCommandBufferStatusCompleted) {
                NSLog(@"Metal dispatch failed: %@", cmd.error); return 1;
            }
            for (int i = 0; i < 16; i++) {
                float want = (i < 12) ? ref[i] : -999.0f;
                if (fabsf(cptr[i] - want) > 1e-4f) {
                    fprintf(stderr, "matmul_dyn[%d]: got %f, want %f\n", i, cptr[i], want);
                    return 1;
                }
            }
            printf("tensor-metal ok: matmul_dyn(3x5x4) matched reference on %s\n", gpu.name.UTF8String);
            return 0;
        }
        fputs("unknown kernel (expected tensor_axpy, matmul_4x4, or matmul_dyn)\n", stderr);
        return 2;
    }
}
