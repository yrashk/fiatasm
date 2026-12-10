# Cross-ISA static translation (`lib/x64-on-a64.fi`)

The exact same x86-64 source ([`gcd_body.fi`](gcd_body.fi)) assembles to native
x86-64 bytes through `lib/x64.fi` and to native AArch64 bytes through
`lib/x64-on-a64.fi`.

`lib/x64-on-a64.fi` tracks x86-64 flags in compile-time ghost registers, fuses
patterns like `cmp reg, 0; je target` into a single AArch64 `cbz`, and rejects
unsound flag uses (such as relying on flags across a label) at assembly time.

## Build and inspect

```sh
make build/fiat
build/fiat examples/translate/gcd-x64.fi build/gcd-x64.bin
build/fiat examples/translate/gcd-a64.fi build/gcd-a64.bin
wc -c build/gcd-x64.bin build/gcd-a64.bin
```

With `build/fiat`, inspect the lowered AArch64 instructions side by side:

```sh
build/fiat --listing examples/translate/gcd-a64.fi build/gcd-a64.bin
```
