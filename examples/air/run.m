// Dispatch a packaged AIR example and compare its output with the reference.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>

#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    const void *data;
    size_t size;
} Input;

typedef struct {
    const char *name;
    Input inputs[3];
    NSUInteger input_count;
    const void *initial_output;
    const void *expected;
    size_t output_size;
    NSUInteger threads;
} Example;

static const float a[] = {1.0f, -2.5f, 9.0f, 0.5f};
static const float b[] = {12.0f, 1.5f, -6.0f, 0.25f};
static const float alpha[] = {2.0f};
static const float sum[] = {13.0f, -1.0f, 3.0f, 0.75f};
static const float scaled_sum[] = {14.0f, -3.5f, 12.0f, 1.25f};
static const uint32_t pixels[] = {0, 127, 128, 240, 0x80000000};
static const uint32_t length = sizeof pixels / sizeof pixels[0];
static const uint32_t untouched = 0xdeadbeef;
static const uint32_t initial[] = {
    untouched, untouched, untouched, untouched, untouched, untouched, untouched, untouched,
};
static const uint32_t thresholded[] = {0, 0, 255, 255, 255, untouched, untouched, untouched};

static const Example examples[] = {
    {"vector_add", {{a, sizeof a}, {b, sizeof b}}, 2, NULL, sum, sizeof sum, 4},
    {"axpy", {{a, sizeof a}, {b, sizeof b}, {alpha, sizeof alpha}},
     3, NULL, scaled_sum, sizeof scaled_sum, 4},
    {"threshold", {{pixels, sizeof pixels}, {&length, sizeof length}},
     2, initial, thresholded, sizeof thresholded, sizeof thresholded / sizeof thresholded[0]},
};

int main(int argc, char **argv) {
    @autoreleasepool {
        const Example *example = NULL;
        if (argc == 3) {
            for (size_t i = 0; i < sizeof examples / sizeof examples[0]; ++i) {
                if (strcmp(examples[i].name, argv[1]) == 0) example = &examples[i];
            }
        }
        if (!example) {
            fputs("usage: run-air-example kernel path.metallib\n", stderr);
            return 2;
        }

        id<MTLDevice> gpu = MTLCreateSystemDefaultDevice();
        if (!gpu) {
            fputs("AIR: no Metal device available\n", stderr);
            return 1;
        }
        NSError *error = nil;
        NSURL *url = [NSURL fileURLWithPath:@(argv[2])];
        id<MTLLibrary> library = [gpu newLibraryWithURL:url error:&error];
        if (!library) {
            NSLog(@"AIR library load failed: %@", error);
            return 1;
        }
        id<MTLFunction> function = [library newFunctionWithName:@(example->name)];
        if (!function) {
            fprintf(stderr, "AIR: missing %s entry\n", example->name);
            return 1;
        }
        id<MTLComputePipelineState> pipeline =
            [gpu newComputePipelineStateWithFunction:function error:&error];
        if (!pipeline) {
            NSLog(@"AIR compute pipeline failed: %@", error);
            return 1;
        }

        MTLResourceOptions storage = MTLResourceStorageModeShared;
        id<MTLBuffer> inputs[3];
        for (NSUInteger i = 0; i < example->input_count; ++i) {
            Input input = example->inputs[i];
            inputs[i] = [gpu newBufferWithBytes:input.data length:input.size options:storage];
            if (!inputs[i]) return 1;
        }
        id<MTLBuffer> output = [gpu newBufferWithLength:example->output_size options:storage];
        if (!output) return 1;
        if (example->initial_output) {
            memcpy(output.contents, example->initial_output, example->output_size);
        }

        id<MTLCommandQueue> queue = [gpu newCommandQueue];
        id<MTLCommandBuffer> command = [queue commandBuffer];
        id<MTLComputeCommandEncoder> encoder = [command computeCommandEncoder];
        if (!encoder) return 1;
        [encoder setComputePipelineState:pipeline];
        for (NSUInteger i = 0; i < example->input_count; ++i) {
            [encoder setBuffer:inputs[i] offset:0 atIndex:i];
        }
        [encoder setBuffer:output offset:0 atIndex:example->input_count];
        NSUInteger group = MIN(example->threads, pipeline.threadExecutionWidth);
        [encoder dispatchThreads:MTLSizeMake(example->threads, 1, 1)
            threadsPerThreadgroup:MTLSizeMake(group, 1, 1)];
        [encoder endEncoding];
        [command commit];
        [command waitUntilCompleted];
        if (command.status != MTLCommandBufferStatusCompleted) {
            NSLog(@"AIR dispatch failed: %@", command.error);
            return 1;
        }
        if (memcmp(output.contents, example->expected, example->output_size)) {
            fprintf(stderr, "AIR: %s output differs from the CPU reference\n", example->name);
            return 1;
        }
        printf("AIR: %s matches the CPU reference on %s\n", example->name, gpu.name.UTF8String);
        return 0;
    }
}
