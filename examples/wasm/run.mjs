#!/usr/bin/env node
// Host runner for examples/wasm/{fib,memory_sum}.wasm.
// Usage: node examples/wasm/run.mjs build/fib.wasm build/memory_sum.wasm
import fs from "node:fs";
import assert from "node:assert/strict";

const [fibPath, memPath] = process.argv.slice(2);
if (!fibPath || !memPath) {
  console.error("usage: node examples/wasm/run.mjs <fib.wasm> <memory_sum.wasm>");
  process.exit(2);
}

// 1. Validate & run fib.wasm
const fibBytes = fs.readFileSync(fibPath);
assert.equal(WebAssembly.validate(fibBytes), true, "fib.wasm invalid");
const { instance: fibInst } = await WebAssembly.instantiate(fibBytes);
const fib10 = fibInst.exports.fib(10);
const fib20 = fibInst.exports.fib(20);
assert.equal(fib10, 55);
assert.equal(fib20, 6765);

// 2. Validate & run memory_sum.wasm with a JS host import
const memBytes = fs.readFileSync(memPath);
assert.equal(WebAssembly.validate(memBytes), true, "memory_sum.wasm invalid");
const { instance: memInst } = await WebAssembly.instantiate(memBytes, {
  env: { scale: (x) => x * 3 },
});
const view = new Int32Array(memInst.exports.mem.buffer, 0, 5);
view.set([10, 20, 30, 40, 50]);
const sum = memInst.exports.sum_scaled(0, 5);
assert.equal(sum, 450n);

console.log(`wasm ok: fib(10)=${fib10}, fib(20)=${fib20}, sum_scaled=${sum}`);
