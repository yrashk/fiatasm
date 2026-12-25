/*
 * Optional Lean 4 C FFI shim for `fp_compile_records` in `libmeaning.so`.
 * Uses `dlopen`/`dlsym` at runtime so `fiat-lean` has no link-time dependency
 * on `libmeaning.so`. Respects `FIAT_MEANING_LIB` if set, otherwise searches
 * `build/libmeaning.so`, `./build/libmeaning.so`, and `libmeaning.so`.
 */
#include <lean/lean.h>
#include <stddef.h>
#include <stdint.h>

#if defined(__has_include) && __has_include(<dlfcn.h>)
#include <dlfcn.h>
#else
#define RTLD_LAZY 0x00001
#define RTLD_LOCAL 0
extern void *dlopen(const char *filename, int flags);
extern void *dlsym(void *handle, const char *symbol);
extern int dlclose(void *handle);
#endif

#if defined(__has_include) && __has_include(<stdlib.h>)
#include <stdlib.h>
#else
extern char *getenv(const char *name);
extern void *malloc(size_t size);
extern void free(void *ptr);
#endif

#if defined(__has_include) && __has_include(<string.h>)
#include <string.h>
#else
extern void *memcpy(void *dst, const void *src, size_t n);
#endif

enum { FIAT_FP_MODULE_BYTES = 16 * (128 * 256 + 32) };

typedef size_t (*fp_compile_records_fn)(const unsigned char *data, size_t length, int target,
                                        unsigned char *out, size_t capacity);

static fp_compile_records_fn load_fp_compile_records(void) {
  static fp_compile_records_fn cached = NULL;
  if (cached != NULL) {
    return cached;
  }
  const char *env_path = getenv("FIAT_MEANING_LIB");
  const char *candidates[4];
  size_t count = 0;
  if (env_path != NULL && env_path[0] != '\0') {
    candidates[count++] = env_path;
  } else {
    candidates[count++] = "build/libmeaning.so";
    candidates[count++] = "./build/libmeaning.so";
    candidates[count++] = "libmeaning.so";
  }
  for (size_t i = 0; i < count; i++) {
    void *handle = dlopen(candidates[i], RTLD_LAZY | RTLD_LOCAL);
    if (handle != NULL) {
      void *sym = dlsym(handle, "fp_compile_records");
      if (sym != NULL) {
        cached = (fp_compile_records_fn)sym;
        return cached;
      }
      dlclose(handle);
    }
  }
  return NULL;
}

static lean_obj_res mk_option_none(void) {
  return lean_box(0);
}

static lean_obj_res mk_option_some(lean_obj_arg val) {
  lean_object *o = lean_alloc_ctor(1, 1, 0);
  lean_ctor_set(o, 0, val);
  return o;
}

LEAN_EXPORT lean_obj_res fiat_lean_compile_records(b_lean_obj_arg records, uint32_t target,
                                                   lean_obj_arg world) {
  (void)world;
  fp_compile_records_fn fn = load_fp_compile_records();
  if (fn == NULL) {
    return lean_io_result_mk_ok(mk_option_none());
  }
  const unsigned char *data = (const unsigned char *)lean_sarray_cptr(records);
  size_t len = lean_sarray_size(records);
  unsigned char *out = (unsigned char *)malloc(FIAT_FP_MODULE_BYTES);
  if (out == NULL) {
    return lean_io_result_mk_ok(mk_option_none());
  }
  size_t n = fn(data, len, (int)target, out, FIAT_FP_MODULE_BYTES);
  if (n == 0 || n > FIAT_FP_MODULE_BYTES) {
    free(out);
    return lean_io_result_mk_ok(mk_option_none());
  }
  lean_object *arr = lean_alloc_sarray(1, n, n);
  memcpy(lean_sarray_cptr(arr), out, n);
  free(out);
  return lean_io_result_mk_ok(mk_option_some(arr));
}
