# WebAssembly and WASI Preview 1

`wasm32-wasip1` builds a command-line module (alias `wasm32-wasi`). The default built-in backend writes instructions and the runtime directly to a `.wasm` file without invoking Zig, LLVM, or a JavaScript engine. The module requires a WASI Preview 1 host providing file access, command-line arguments, and standard streams. Browser pages can instead use the [pure computation library](#exporting-pure-computation-libraries) described below.

## Building and Running Command-Line Programs

Run these commands from the repository root. Execution below uses Node.js 24.24.0's [WASI API](https://nodejs.org/docs/latest-v24.x/api/wasi.html); pass `--runner` to select a different [runner](targets.md#running-cross-target-programs-with-runners).

```sh
./gordon build examples/language/events.gd --target wasm32-wasip1 -o build/events.wasm
./gordon run examples/language/events.gd --target wasm32-wasip1
(cd std && ../gordon test --locked --target wasm32-wasip1)
```

The second command prints `waiting`, three scores, and `rounds 3`. The third spawns a separate process per test. When passing program arguments through `run`, place them after `--`.

The built-in Node runner maps the command's working directory to `.` in the guest; workspace tests map each member's own directory. Only run trusted programs—Node's WASI implementation does not provide a security sandbox for untrusted code. The runner does not forward host environment variables to the guest.

The low-level command `bin/gordonc --emit-wasm -o build/events.wasm examples/language/events.gd` emits the identical module. You can also pass `--backend llvm` or `--backend c` to `gordon build` to build for the same target via Zig; both externally linked paths reserve a 4 MiB linear stack for C code. All three paths support `gordon verify -o` and `gordon replay`.

## Exporting Pure Computation Libraries

`gordon export --kind wasm` emits a zero-import module rooted at the selected functions. It runs in browsers, Web Workers, and Node.js without requiring WASI, Zig, or a JavaScript package manager. The command below bundles [sorting and binary search](../std/src/vec.gd) into one module:

```sh
./gordon export std --locked --function vec_sort --function vec_binary_search \
    --kind wasm --verify --timeout-ms 30000 -o build/web-sorted
node examples/interop/sort.mjs build/web-sorted
```

The [Node.js example](../examples/interop/sort.mjs) prints the sorted values `-8 1 5 5 12` and index `2` for the first `5`. Use a fresh output directory on the first export. Drop `--verify --timeout-ms 30000` to generate only the module and bindings. Regular runtime contract checks always remain active.

In a web page or module Worker, place `gordon.mjs` and `gordon.wasm` from the output directory beside the calling module and serve them via your static file server:

```js
import { instantiate } from "./gordon.mjs"

const response = await fetch(new URL("./gordon.wasm", import.meta.url))
if (!response.ok) throw new Error(`HTTP ${response.status}`)
const { functions } = await instantiate(await response.arrayBuffer())
const values = new BigInt64Array([5n, -8n, 1n, 12n, 5n])
functions.vec_sort(values)
console.log(values.join(" "), functions.vec_binary_search(values, 5n))
```

`instantiate` also accepts a compiled `WebAssembly.Module`. Once instantiated, functions are called synchronously by source name, using bracket notation such as `functions["math::scale"]` for namespaced names. The binding reads interface metadata from the module's `gordon.interface` custom section, whose contents match `gordon.json` in the output directory. Preserve this custom section if you run post-processing tools on the `.wasm` file, and only instantiate modules from trusted sources.

| Gordon Type | JavaScript Input | JavaScript Return Value |
| --- | --- | --- |
| `i64` | `bigint` within signed 64-bit range | `bigint` |
| `u64` | `bigint` from `0n` to `0xffffffffffffffffn` | `bigint` in the same range |
| `bool`, `f64` | `boolean`, `number` | `boolean`, `number` |
| `void` | None | `undefined` |
| `str` | String encoded as UTF-8, or a `Uint8Array` directly | Not supported |
| `buf`, `vec32`, `vec`, `vecf` | `Uint8Array`, `Uint32Array`, `BigInt64Array`, `Float64Array` | In-place updates via `modifies` |

- Pass `u64` values as BigInts such as `42n`. Passing a number like `42` throws a `TypeError`; passing `-1n` or `1n << 64n` throws a `RangeError`. The binding validates ranges before calling and interprets returned Wasm `i64` words as unsigned values: an all-ones 64-bit word returns `18446744073709551615n` for `u64` and `-1n` for `i64`.
- The JavaScript binding allocates a separate copy for each array parameter, even when identical or overlapping views are passed. On success, it writes back each array listed in `modifies` in parameter declaration order. If `a` is declared before `b`, `b`'s copy wins on overlapping elements even when written `modifies b, a`.
- On a contract failure, the binding throws `WebAssembly.RuntimeError`, leaves all caller views untouched, and swaps in a fresh instance on the next call. Successful calls reuse the instance and linear memory. Wasm continues to use region allocation internally while the host manages JavaScript objects.
- Export restrictions match the [C interface](interop.md#selecting-exported-functions): exported code cannot declare mutable globals or perform file, clock, command-line, or other host operations. `--verify` checks the selected entry points and their dependencies and requires proving termination. When `staticRequires` is true, the caller must uphold the source's `ghost requires` (in the example above, sorting before calling binary search).
- Other hosts can call the raw `symbol` listed in `gordon.json`. Every parameter and return value is an `i64` word (raw bits for floats, `0` or `1` for booleans, `0` for `void`). Allocate arrays with `gd_array(element_count, element_size)` and pass the returned header address; little-endian element data begins 8 bytes past the header (strings use element size 1). When there are more than 64 explicit parameters, `packed` is true: store all argument words in an array of 8-byte elements and pass only its header address. Both allocation and function calls may grow linear memory. On success, read back parameters with `mutable` set from the current `memory.buffer`, then call `gd_reset(0)` to release the region. On a trap, `gd_error()` returns the address of a NUL-terminated diagnostic (`0` if none), after which the host must discard the instance. Hosts using the low-level interface directly are responsible for supplying valid array headers, lengths, types, and non-overlapping storage.

## Command Module Layout and Calling Convention

- The [module emitter](../compiler/wasm_module.gd) targets the [WebAssembly 1.0 binary format](https://www.w3.org/TR/2019/REC-wasm-core-1-20191205/#binary-modules). It numbers reachable functions in discovery order, preserves runtime function indices, replaces the body of `gd_entry`, and appends application functions. It exports only `memory` and `_start` and imports only from `wasi_snapshot_preview1`.
- [Expressions](../compiler/wasm_expr.gd) push operands in source order. Language values are represented as `i64`, including booleans, raw float bits, and zero-extended references. Array accesses perform an unsigned 64-bit bounds check before narrowing to 32-bit address arithmetic. [Numeric operations](../compiler/wasm_math.gd) guard division and float-to-integer conversions before instructions that would trap in the VM, preserving Gordon's diagnostics and exit codes.
- [Functions](../compiler/wasm_control.gd) pass up to 64 argument words directly, including any optional prior recursion measure. Beyond 64 words, callers pass a single word pointing to a contiguous argument buffer that the callee unpacks and frees on entry. Direct tail recursion rebinds arguments into current locals and jumps to the loop header.
- [Regions and snapshots](../compiler/wasm_effects.gd) pack two 32-bit fields into one 64-bit region mark. `old` snapshots are allocated separately and freed once postcondition checks finish, without occupying space needed for returned values.
- The [runtime](../runtime/wasm.c) reserves a 64 KiB C stack within the module's initial memory pages. User globals and string literals start at the end of those initial pages. On first allocation, the [allocator](../runtime/wasm_alloc.h) starts from the end of the extended pages and requests linear memory in 64 KiB pages. Freed region blocks coalesce, split, and reuse space, though the linear memory high-water mark never shrinks. Normal function parameters, locals, and operand stacks are managed by the Wasm engine, so recursion depth remains bounded by the engine.

## Rebuilding and Verification

Routine builds use the runtime snapshot in [wasm.json](../runtime/wasm.json), which sits in the bootstrap trust base alongside the seed compiler and other [runtime snapshots](seed.md). After modifying [runtime inputs](../runtime/wasm.py), regenerate and verify the snapshot with the pinned Zig version, then bootstrap:

```sh
python3 runtime/wasm.py --update
python3 runtime/wasm.py --check
./build.py
python3 tools/check_targets.py --target wasm32-wasip1 --backend native --bootstrap --verify --require-run
python3 tools/check_abi.py --target wasm32-wasip1 --backend native --require-run
```

`--check` rebuilds the runtime and compares the snapshot byte-for-byte. Normal builds validate input digests, module structure, runtime function signatures, and imported modules. Digests detect stale files but cannot by themselves establish provenance.

The bootstrap check executes the target compiler inside WASI and compares its generated C, LLVM IR, assembly, and Wasm for both the application and itself against the host compiler. Because WASI Preview 1 cannot set Linux executable permission bits, `write_exe` reports a write failure on this target and the check skips the nine Linux ELFs, two Windows PEs, and two macOS Mach-Os. Standalone [backend tests](../tests/test_wasm.py) additionally compare exit codes, raw byte output, numeric edge cases, and error ordering against Linux x86-64 executables.
