// Run the individual kernel in Node, without calling the batch wrapper.
const fs = require("fs");
const [wasm, inputs, entry, pages, offset, width] = process.argv.slice(2);
const guest = new WebAssembly.Instance(new WebAssembly.Module(fs.readFileSync(wasm))).exports;
const start = guest.memory.grow(+pages) * 65536;
const bytes = Buffer.from(guest.memory.buffer, start);
fs.readFileSync(inputs).copy(bytes);
if (guest[entry](start, start + Number(offset)) !== 1)
    throw Error(entry + " failed");
process.stdout.write(bytes.subarray(+offset, Number(offset) + Number(width)));
