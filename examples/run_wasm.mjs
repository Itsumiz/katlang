// Run an Kat .wasm module: node run_wasm.mjs program.wasm
// The module imports env.kat_write(ptr, len) and exports main + memory.
import { readFileSync } from "node:fs";

const bytes = readFileSync(process.argv[2]);
let memory;
const { instance } = await WebAssembly.instantiate(bytes, {
  env: {
    kat_write(ptr, len) {
      const buf = new Uint8Array(memory.buffer, ptr, len);
      process.stdout.write(Buffer.from(buf));
    },
  },
});
memory = instance.exports.memory;
const code = instance.exports.main();
process.exit(code ?? 0);
