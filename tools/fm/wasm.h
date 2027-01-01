/* WebAssembly Core 2.0 binary reader and Linux x86-64 runtime. */
#ifndef FIAT_WASM_H
#define FIAT_WASM_H
#define FW_ABI_VERSION 1
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

/* ABI of the C functions and trusted, position-independent entry images. */
unsigned fw_abi_version(void);

/* Check binary structure, including instruction boundaries. Does not check
 * static typing or instantiate code. Return NULL on success, otherwise a
 * static diagnostic and (optionally) the position reached in the input. */
const char *fw_decode(const uint8_t *bytes, size_t size, size_t *offset);
/* Also check Core 2.0 static types, control and module index spaces. */
const char *fw_validate(const uint8_t *bytes, size_t size, size_t *offset);

/* Experimental SysV x86-64 leaf API. Fiat rules are embedded.
 * The result owns its code and signature. Source bytes may be
 * released after compilation. Use fw_free after all concurrent calls end. */
typedef struct fw_program fw_program;
const char *fw_compile(const uint8_t *bytes, size_t size, const uint8_t *field,
                       size_t field_size, fw_program **out);
/* AOT variant. The returned program owns a non-executable image. */
const char *fw_aot(const uint8_t *bytes, size_t size, const uint8_t *field,
                   size_t field_size, fw_program **out);
/* Cross-compile a leaf for "x64", "a64" or "rv64" (RV64GC for floats). */
const char *fw_aot_for(const char *target, const uint8_t *bytes, size_t size,
                       const uint8_t *field, size_t field_size, fw_program **out);
/* Borrow position-independent entry bytes until fw_free. Stateless modes use
 * int entry(uint64_t *slots). Supply *slots zero-initialized words with
 * the arguments in the first words (zero-extend i32). Successful calls
 * place results in signature order starting in word 0. On traps discard the entire frame.
 * Stateful images take a second argument (see fw_entry below). */
const uint8_t *fw_image(const fw_program *, size_t *size, size_t *slots);
/* Argument and result slots hold unsigned bit patterns, i32 in the low
 * half. A v128 takes two consecutive words, least significant first.
 * Return 0 on success, 11 unreachable, 12 divide by zero, 13 integer
 * overflow, 20 invalid conversion to integer. Host errors are -1 invalid
 * arguments, -2 allocation failure, -3 missing SSE4.1 or SSE4.2. Traps leave the
 * result unchanged. */
int fw_call(const fw_program *, const uint64_t *args, size_t nargs, uint64_t *result);
void fw_free(fw_program *);

/* Stateful module API. A module owns its binary and initialization plan.
 * Keep it alive until all derived programs and instances have been freed.
 * Compile once per export. An instance is mutable and not thread-safe. */
typedef struct fw_module fw_module;
typedef struct fw_instance fw_instance;
const char *fw_module_new(const uint8_t *, size_t, fw_module **);
void fw_module_free(fw_module *);
const char *fw_instance_new(const fw_module *, fw_instance **);
void fw_instance_free(fw_instance *);
/* Import callbacks see the argument slots and replace them with result
 * bits. Return zero on success, a positive status to unwind to the host.
 * Nested entries are limited to 32 per thread. Keep call and context alive until release.
 * Module and field are NUL-terminated UTF-8. Types use Core binary tags.
 * Binding counts are Wasm values. Invocation counts are uint64_t words. */
typedef int (*fw_host)(void *context, uint64_t *slots, uint8_t *memory, size_t size);
typedef struct {
    const char *module, *field;
    const uint8_t *params, *results;
    size_t nargs, nresults;
    fw_host call;
    void *context;
} fw_binding;
const char *fw_instance_link(const fw_module *, const fw_binding *, size_t count,
                             fw_instance **out);
/* Keep providers and their modules alive until all consumers are released.
 * Serialize calls across aliases of the same table, memory or mutable global. */
typedef struct { const char *name; fw_instance *instance; } fw_provider;
const char *fw_instance_import(const fw_module *, const fw_provider *, size_t,
                               fw_instance **out);
/* Borrow linear memory until release. Check the current byte size before
 * every access. Growth returns the old page count or -1 on failure. */
uint8_t *fw_instance_memory(fw_instance *, size_t *size);
int fw_instance_grow(fw_instance *, uint32_t delta);
/* Read the current bits of an exported scalar global, including a mutable
 * global changed by an earlier call. Names may contain embedded NUL bytes. */
const char *fw_global_get(const fw_instance *, const uint8_t *name, size_t length,
                          uint64_t *value);
/* Read a scalar or vector export. Capacity is in uint64_t words. */
const char *fw_global_read(const fw_instance *, const uint8_t *name, size_t length,
                           uint64_t *value, size_t capacity);
const char *fw_export(const fw_module *, const uint8_t *field, size_t field_size,
                      fw_program **out);
/* The AOT version of fw_export uses an explicit instance argument.
 * Link the fw_image bytes as an fw_entry symbol and call fw_linked with
 * the corresponding program. Only pass trusted, matching native code. */
typedef int (*fw_entry)(uint64_t *slots, uint64_t *state);
const char *fw_export_aot_for(const fw_module *, const char *target,
                              const uint8_t *field, size_t field_size, fw_program **out);
/* Reconstruct frame and type metadata for a trusted linked export from
 * its original module. Works in a FW_RUNTIME_ONLY build without libfiat.
 * Pass the matching symbol to fw_linked or fw_invoke_many. */
const char *fw_attach(const fw_module *, const uint8_t *field, size_t field_size,
                      fw_program **out);
const char *fw_export_aot(const fw_module *, const uint8_t *field, size_t field_size,
                          fw_program **out);
/* Modules with a start function require an explicit start program. Compile
 * once (executable = 1 for JIT, 0 for AOT) and supply it at instantiation.
 * Failure releases the partial instance and reports the call status in trap. */
const char *fw_start(const fw_module *, int executable, fw_program **);
const char *fw_start_aot_for(const fw_module *, const char *target, fw_program **);
const char *fw_attach_start(const fw_module *, fw_program **);
const char *fw_instance_start(const fw_module *, const fw_binding *, size_t count,
                              const fw_program *start, fw_entry linked,
                              int *trap, fw_instance **out);
/* Combine host functions, shared resources and optional start code. */
const char *fw_instance_bind(const fw_module *, const fw_binding *, size_t,
                             const fw_provider *, size_t, const fw_program *,
                             fw_entry, int *trap, fw_instance **out);
/* Like fw_instance_bind, but also return the instance on segment or start
 * traps. Keep it alive if a shared table can still refer to its functions.
 * Always free a non-null output, even when this function reports an error. */
const char *fw_instance_bind_keep(const fw_module *, const fw_binding *, size_t,
                             const fw_provider *, size_t, const fw_program *,
                             fw_entry, int *trap, fw_instance **out);
/* Compile a function by index, including a non-exported table target.
 * Register its trusted code in a caller that can receive its reference.
 * The provider, program and linked entry must remain live during use. */
const char *fw_function(const fw_module *, uint32_t index, int executable, fw_program **);
const char *fw_function_aot_for(const fw_module *, const char *target,
                                uint32_t index, fw_program **);
const char *fw_attach_function(const fw_module *, uint32_t index, fw_program **);
const char *fw_register(fw_instance *caller, fw_instance *provider,
                        const fw_program *, fw_entry);
/* Pass NULL for a JIT entry or the matching trusted linked symbol for AOT.
 * Capacity is in 64-bit slots. Insufficient space fails before execution.
 * On success, results appear in signature order. */
int fw_invoke_many(fw_instance *, const fw_program *, fw_entry, const uint64_t *,
                   size_t nargs, uint64_t *results, size_t capacity);
int fw_linked(fw_instance *, const fw_program *, fw_entry,
              const uint64_t *, size_t, uint64_t *);
/* Same statuses as fw_call, plus 14 for out-of-bounds memory access
 * and 15 for call stack exhaustion. Table traps are 16 out of bounds,
 * 17 undefined element, 18 uninitialized element, 19 indirect call type
 * mismatch. References are opaque words, zero for null. Function references
 * retain their defining instance when transferred through tables or globals.
 * Trap effects on instance state are retained. Void results leave the
 * result pointer untouched. */
int fw_invoke(fw_instance *, const fw_program *, const uint64_t *, size_t, uint64_t *);

#ifdef __cplusplus
}
#endif
#endif
