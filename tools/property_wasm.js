// Execute one traced instruction in a fresh Wasm instance. Use linear memory
// for exact bit patterns, including v128 values that JS cannot pass directly.
const fs = require('node:fs');
const [hex, signature] = process.argv.slice(2);
const [out, ...args] = signature.split(',');
const load = {f32:[0x2a],f64:[0x2b],32:[0x28],64:[0x29],128:[0xfd,0]};
const store = {f32:[0x38],f64:[0x39],32:[0x36],64:[0x37],128:[0xfd,11]};
const body = [0, 0x41,32];  // no locals, result address
for (const [i, width] of args.entries())
    body.push(0x41, i*16, ...load[width], 0,0);
body.push(...Buffer.from(hex,'hex'), ...store[out], 0,0, 0x0b);
// Each section and function body fits in a one-byte ULEB.
const bytes = Uint8Array.from([
    0,97,115,109,1,0,0,0,
    1,4,1,0x60,0,0,
    3,2,1,0,
    5,3,1,0,1,
    7,9,2,1,109,2,0,1,102,0,0,
    10,body.length+2,1,body.length,...body
]);
const {m, f} = new WebAssembly.Instance(new WebAssembly.Module(bytes)).exports;
const input = fs.readFileSync(0);
const mem = Buffer.from(m.buffer);
for (let i = 0; i < input.length; i += 32) {
    input.copy(mem, 0, i, i+32);
    mem.fill(0,32,49);
    try {
        f();
    } catch (e) {
        if (!(e instanceof WebAssembly.RuntimeError)) throw e;
        mem[48] = 1;
    }
    process.stdout.write(Buffer.from(mem.subarray(32,49)));
}
