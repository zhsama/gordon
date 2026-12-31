import { readFile } from "node:fs/promises"
import { resolve } from "node:path"
import { pathToFileURL } from "node:url"

const dir = process.argv[2]
if (!dir) throw new Error("usage: node sort.mjs DIRECTORY")
const { instantiate } = await import(pathToFileURL(resolve(dir, "gordan.mjs")).href)
const { functions } = await instantiate(await readFile(resolve(dir, "gordan.wasm")))
const values = new BigInt64Array([5n, -8n, 1n, 12n, 5n])
functions.vec_sort(values)
console.log(values.join(" "))
console.log(String(functions.vec_binary_search(values, 5n)))
