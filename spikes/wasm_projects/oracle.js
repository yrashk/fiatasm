// Invoke the individual kernels in Node, independently of the batch loop.
const fs = require("fs");
const [wasm, inputs, entry, rows, stride, width, offset] = process.argv.slice(2);
const guest = new WebAssembly.Instance(new WebAssembly.Module(fs.readFileSync(wasm))).exports;
const start = guest.memory.grow(4) * 65536;
const bytes = Buffer.from(guest.memory.buffer, start);
fs.readFileSync(inputs).copy(bytes);
for (let i = 0; i < +rows; ++i) {
    if (guest[entry](start + i * stride, start + Number(offset) + i * width) !== 1)
        throw Error(entry + " failed on record " + i);
}
process.stdout.write(bytes.subarray(+offset, Number(offset) + rows * width));
