# Calling Gordon Functions from Existing Projects

`gordon export` exposes selected Gordon functions through a C interface by default. For browsers, Web Workers, or Node.js, export a [WASI-free WebAssembly library](wasm.md#exporting-pure-computation-libraries) instead. Callers can be written in C, C++, Rust, or any language that speaks the C ABI. Below, three programs share one library to sort five integers and find the first `5`.

If your entry point is in Gordon and you want to call an existing C library, see [Calling C from Gordon](extern.md). Imports borrow arrays directly, whereas exports copy inputs in and write results back as described below.

## Trying a Single Function

Run from the repository root after adding the built toolchain's `bin/` directory to `PATH`. Use a fresh output directory for each export. By default, `export` generates only a standalone C11 implementation and header, requiring no C compiler.

```sh
export PATH="$PWD/bin:$PATH"
gordon export examples/proofs/updates.gd --function swap -o build/swap
cat build/swap/gordon.h
```

The [source function](../examples/proofs/updates.gd) requires both indices to be in bounds. The generated header declares:

```c
const char *gordon_swap(int64_t *x_values, size_t n_values, int64_t x_i, int64_t x_j);
```

Pass the array pointer, element count, and both indices. **A `NULL` return value indicates success**, at which point the caller's array has been updated. An out-of-bounds index returns an error string while leaving the caller's array unchanged. The error string is owned by the library and must not be freed; the caller can log it and continue using the library.

## Sharing One Source-Verified Implementation Across C, Rust, and Python

The commands below apply to Linux x86-64 and require a host `cc` and [Z3](toolchain.md). Rust and Python are needed only to run their respective demos. Proving sort takes longer than a plain export; omit `--verify --timeout-ms 30000` when testing only the interface.

```sh
gordon export std --locked --function vec_sort --function vec_binary_search \
    --kind shared --verify --timeout-ms 30000 -o build/sorted
lib="$PWD/build/sorted"
export LD_LIBRARY_PATH="$lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
cc -std=c11 -I "$lib" examples/interop/sort.c "$lib/gordon.so" -o build/c-demo
rustc --edition=2024 examples/interop/sort.rs -C link-arg="$lib/gordon.so" -o build/rust-demo
build/c-demo
build/rust-demo
python3 examples/interop/sort.py "$lib/gordon.so"
```

The [C](../examples/interop/sort.c), [Rust](../examples/interop/sort.rs), and [Python](../examples/interop/sort.py) clients each print the same two lines. Indexing is zero-based, and the duplicate `5` first appears at index 2:

```text
-8 1 5 5 12
2
```

The postcondition of `vec_sort` guarantees sorted order and preserved element counts. Binary search carries a `ghost requires` demanding sorted input; the example sorts before searching, and callers must ensure the data is not modified in between. The generated header annotates functions that carry such requirements. See the [standard library source](../std/src/vec.gd) for the exact contracts.

## Selecting Exported Functions

- Input may be a project directory or a list of `.gd` files, defaulting to the current project. Projects support `--locked`. Exported libraries do not require a `main`; if `main` is present, only the selected functions and their reachable dependencies are emitted.
- Each `--function` selects one non-generic function. Exported C symbols carry the `gordon_` prefix, with `::` replaced by `_` (for example, `math::scale` becomes `gordon_math_scale`). Name collisions after mangling fail with an error. To export a generic function, write a concrete wrapper function first.
- Library input files cannot declare mutable globals. Code reachable from exported entry points cannot access files, standard streams, process arguments, system clocks, or `exit`, and libraries never invoke host callbacks. Each call gets its own allocation region and snapshots, reclaimed when the call returns or reports an error. Different threads may call exported functions concurrently, but calls are not reentrant from signal handlers.
- C parameters expand in declaration order. Functions returning `void` take input parameters only; all other functions take a non-null output pointer as the final parameter, written only on success. Boolean inputs treat any non-zero value as true, and outputs write `0` or `1`.

| Gordon | C Input Parameters | C Output Slot |
| --- | --- | --- |
| `i64` | `int64_t` | `int64_t *` |
| `u64` | `uint64_t` | `uint64_t *` |
| `f64` | `double` | `double *` |
| `bool` | `uint8_t` | `uint8_t *` |
| `str` | `const char *, size_t` (byte length; embedded NUL allowed) | Not supported |
| `buf`, `vec32`, `vec`, `vecf` | Element pointer and `size_t` element count (`uint8_t`, `uint32_t`, `int64_t`, `double`) | In-place updates via `modifies` |

The library makes an independent copy of every string and array argument, even when identical or overlapping buffers are passed. Only arrays listed in `modifies` take writable pointers; all other input pointers are `const`. On success, the library writes back each writable array in parameter declaration order. If `a` is declared before `b`, `b`'s copy wins on overlapping regions even if written `modifies b, a`. On failure, all caller buffers and output slots remain unmodified.

A `NULL` pointer is permitted when the length is zero. Callers must provide valid buffers, accurate lengths, and an output slot that does not overlap any writable buffer. Because copying time and temporary memory grow with input size, batch large workloads into fewer calls.

Runtime check failures return a non-null error string pointer. Literal `panic` messages are preserved; dynamic messages return `"panic"`. Error strings are read as NUL-terminated C strings, so embedded NUL bytes truncate them. The library cannot recover from invalid host pointers, stack exhaustion, or OS-level termination.

## Compiling and Distributing

Every C export produces `gordon.h` and `gordon.c`. `--kind object` additionally emits a linkable `gordon.o` (link `-lm` as needed). `--kind shared` additionally emits `gordon.so` on Linux, `gordon.dylib` on macOS, or `gordon.dll` and the import library `gordon.lib` on Windows. Linux and macOS callers must configure the dynamic library search path.

```sh
gordon export std --function int_midpoint --kind object --target aarch64-linux -o build/arm-math
gordon export std --function int_midpoint --kind shared --target x86_64-windows -o build/win-math
```

Object files and shared libraries are built with the [target platform's C toolchain](targets.md#selecting-external-tools): the host C compiler by default, NDK Clang for [Android](android.md#calling-c-libraries), and installed Zig for other cross-targets. Zig's static musl targets produce object files; to cross-build a Linux shared library, select the corresponding `-linux-gnu` target. WASI Preview 1 lacks the `setjmp` and `longjmp` primitives used here to recover from failed calls; see [WebAssembly](wasm.md) for WASI command modules.

When compiling `gordon.c` yourself, use C11, `-ffp-contract=off -fno-fast-math -fno-strict-aliasing`, and the default floating-point rounding environment. 32-bit x86 also requires SSE2 floating-point math. Define `GORDON_SHARED` when building a Windows DLL. The header may be included from C++, while `gordon.c` must be compiled as C.

## Verification Scope and Checking

`--verify` verifies all selected entry points and their dependencies in the same frontend pass and requires proving termination. Add `-j 4` to [verify independent call groups in parallel](verification.md#parallel-verification). If any entry fails, times out, or inputs change during the build, the output directory is not published. Regular runtime contract checks always remain enabled for exported calls. Static proofs cover Gordon code whose preconditions hold, not host code, caller-supplied pointers, the C compiler, or generated machine code.

From a built Linux x86-64 source directory, run `python3 tools/check_exports.py --verify --require-run` to test the host interface with real C callers. Pass `--all` to cover every supported target (Android is skipped when no NDK is configured). Runner flags match the [target verification scripts](targets.md#how-to-verify). The script proves one source once and checks that every target exports a byte-for-byte identical `gordon.h` and `gordon.c`. Without a runner it checks only linking and binary format, failing if `--require-run` is specified.
