/* Optional Node-API adapter, separate from the TypeScript interpreter. */
#include "../c/include/fiat/compile.h"
#include <node_api.h>
static napi_value compile(napi_env env, napi_callback_info info) {
  size_t argc = 2, n = 0, offset = 0;
  napi_value args[2], buffer, result;
  napi_typedarray_type type;
  void *data;
  int32_t target;
  if (napi_get_cb_info(env, info, &argc, args, NULL, NULL) != napi_ok || argc != 2 ||
      napi_get_typedarray_info(env, args[0], &type, &n, &data, &buffer, &offset) != napi_ok ||
      type != napi_uint8_array || napi_get_value_int32(env, args[1], &target) != napi_ok) {
    napi_throw_type_error(env, NULL, "expected Uint8Array and target");
    return NULL;
  }
  unsigned char *out = malloc(FP_MODULE_BYTES);
  size_t bytes = out ? fp_compile_records(data, n, target, out, FP_MODULE_BYTES) : 0;
  int ok = bytes && napi_create_buffer_copy(env, bytes, out, NULL, &result) == napi_ok;
  free(out);
  if (!ok) {
    napi_throw_error(env, NULL, "invalid meaning or compilation failure");
    return NULL;
  }
  return result;
}
NAPI_MODULE_INIT() {
  (void)exports;
  napi_value fn;
  if (napi_create_function(env, "compile", NAPI_AUTO_LENGTH, compile, NULL, &fn) != napi_ok)
    return NULL;
  return fn;
}
