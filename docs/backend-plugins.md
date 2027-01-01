# External Backend Plugins

`gordon build --backend-plugin PATH` exposes two inputs produced in a **single frontend pass**: the fully bound, type-checked, and monomorphized tree, and the output of the selected built-in backend. A plugin can either regenerate the entire program from the tree or transform the built-in LLVM IR, C, assembly, Wasm, PE, Mach-O, or ELF artifact. Linking and final output handling remain the responsibility of `gordon build`.

## Running a Plugin Written in Gordon

Run these commands from the root of a built Linux x86-64 checkout. Linking LLVM requires a host Clang or [managed Zig](toolchain.md); emitting `.ll` alone needs no linker.

```sh
mkdir -p build
bin/gordon build examples/backends/calls.gd -o build/calls
bin/gordon build examples/language/events.gd --emit-llvm \
  --backend-plugin build/calls -o build/events.ll
bin/gordon build examples/language/events.gd --backend llvm \
  --backend-plugin build/calls -o build/events
build/events
```

The [example plugin](../examples/backends/calls.gd) instruments each generated Gordon function entry with a counter and prints the total to stderr upon normal return. For this example it prints `6` while leaving stdout unchanged. Counting happens before LLVM inlining and excludes runtime functions, the entry wrapper, and self-tail-calls already lowered to jumps. This example relies on the current textual layout of Gordon's LLVM IR.

## Process Interface v1

The driver executes the plugin directly as a native binary with each argument passed as a separate string (Windows plugins require `.exe`). No shell expansion occurs; stdin is closed, and stdout/stderr are inherited from the invoking command.

```text
PATH --gordon-backend-v1 TARGET KIND ENTRY TREE_JSON BASE OUTPUT
```

| Argument | Contract |
| --- | --- |
| `TARGET` | Canonical target name for the final artifact (see `gordon targets`), or `-` when emitting an intermediate file only |
| `KIND` | `llvm`, `c`, `wasm`, or an assembly emit flag name without `--emit-`. Direct ELF outputs use `x86_64-elf`, `arm64-elf`, `riscv32-elf`, `riscv64-elf`, `loongarch64-elf`, `powerpc64le-elf`, `s390x-elf`, `i686-elf`, or `armv7-elf`. Windows binaries use `x86_64-pe` or `arm64-pe`; macOS binaries use `x86_64-macho` or `arm64-macho` |
| `ENTRY` | Source entry function name (`main` by default; overrideable with `--entry` on explicit file builds) |
| `TREE_JSON` | Read-only path to the pre-optimization JSON IR, matching `gordonc --dump-ir` |
| `BASE` | Read-only path to the complete file produced by the built-in backend for the same program and `KIND` |
| `OUTPUT` | Path where the plugin must create a single non-empty regular file in the same format as `BASE`. Do not create symlinks or modify inputs |

`TREE_JSON` currently has `"version": 1` with top-level `functions`, `globals`, `structs`, and `enums`. Functions retain parameters, types, contracts, and source locations. String literals encode raw bytes as code points U+0000 through U+00FF and must be decoded back to single bytes after JSON parsing. Because new AST nodes and built-ins may be added over time, plugins should reject unrecognized constructs rather than guessing. See the [IR serializer](../compiler/ir.gd) for exact fields.

`if let` and `let … else` are already lowered to `match`, with the remaining statements of the enclosing block placed in the success arm of `let … else`. `while let` appears as `while true` whose body matches the current value and executes `break` on mismatch. Wildcard `_` patterns keep their original payload positions and types in `bindings` under synthetic private names such as `$discard178`; do not reference or depend on those numbers. Contracts, bindings, and assertions marked `"ghost":true` exist only for verification and must not emit runtime evaluation or memory accesses.

Imported C functions carry `"extern":"C"` and `"body":null` and remain in the IR even without call sites. Calls to them may mutate passed arrays; see [External C Functions](extern.md). Regular functions always carry a body. `--backend-plugin` cannot be combined with `--link`.

Functions without write permissions omit the `modifies` field. A single writable parameter uses a string such as `"modifies":"x"`; multiple parameters serialize as an array in declaration order, such as `"modifies":["y","x"]`. Backends must check aliasing between all writable arrays and every other array argument at entry and snapshot each parameter referenced by runtime `old`. Plugins supporting only a single writable parameter should fail with a non-zero exit status on array values.

A plugin signals success by exiting with code `0`. When linking is needed, the driver passes `OUTPUT` to the target toolchain. Direct executables have their headers validated for the target; intermediate outputs only undergo basic file-shape validation, deferring syntax and link checks until `gordon link`. If a plugin fails or produces invalid output, the driver aborts without falling back to `BASE`. Temporary paths are valid only for the duration of the invocation.

## Scope and Trust Boundary

- Plugin paths resolve relative to the working directory where the command was invoked. Single-file, project, and workspace builds are supported. Default project build outputs append `.plugin`, and the plugin runs fresh on every build.
- Plugins run only when `--backend-plugin` is passed explicitly; manifests and dependencies cannot enable them. Plugins run with the invoking user's privileges—run only trusted binaries.
- `verify`, `replay`, and install commands never invoke plugins. Frontend type checking guarantees only that the input is well-typed; a plugin can change output behavior arbitrarily, and header validation does not prove program correctness.
- Adding a new binary format or accessing internal compiler structures still requires editing the [built-in backends and target table](backends.md). For standalone experiments, you can also emit intermediate files and link them with [`gordon link`](targets.md).
