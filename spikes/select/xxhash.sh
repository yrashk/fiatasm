#!/bin/sh
# Compare the original and selected XXH64 functions on Linux, without a target libc.
set -eu
target=$1
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
case "$target" in
    riscv64) entry='call compare; li a7, 93; ecall' ;;
    aarch64) entry='bl compare; mov x8, #93; svc #0' ;;
    x86_64) entry='call compare; mov %eax, %edi; mov $60, %eax; syscall' ;;
    *) exit 2 ;;
esac
cc() { clang --target="$target-linux-gnu" -O2 -ffunction-sections -c "$@"; }
printf '.globl _start\n_start: %s\n' "$entry" > "$dir/start.s"
cc "$dir/start.s" -o "$dir/start.o"
cat > "$dir/test.c" <<'C'
typedef unsigned long U;
extern U XXH64(void *, U, U), selected(void *, U, U);
int compare(void) {
    static unsigned char buf[520];
    for (unsigned i = 0; i < sizeof buf; i++) buf[i] = i * 37 + (i >> 3);
    for (U off = 0; off < 8; off++)
        for (U n = 0; n <= 512; n++) {
            U seed = (n + off) * 0x123456789abcdefUL;
            if (XXH64(buf + off, n, seed) != selected(buf + off, n, seed)) return 1;
        }
    return 0;
}
C
cc -ffreestanding "$dir/test.c" -o "$dir/test.o"
# Extract just these functions so the two modules cannot share helpers.
llvm-extract --func=XXH64 -S "$2" -o "$dir/before.ll"
llvm-extract --func=XXH64 -S "$3" -o "$dir/after.ll"
grep -q 'asm ".byte ' "$dir/after.ll"
sed 's/@XXH64(/@selected(/g' "$dir/after.ll" > "$dir/selected.ll"
cc "$dir/before.ll" -o "$dir/before.o"
cc "$dir/selected.ll" -o "$dir/selected.o"
ld.lld --gc-sections -static "$dir"/*.o -o "$dir/test"
"qemu-$target" "$dir/test"
echo "$target XXH64 passed 4104 comparisons"
