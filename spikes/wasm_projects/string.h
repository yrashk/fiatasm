// Clang emits Wasm bulk memory operations for variable-size copies.
#include <stddef.h>
#define memcpy __builtin_memcpy
#define memset __builtin_memset
#define memmove __builtin_memmove
