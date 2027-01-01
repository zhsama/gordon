<img src="assets/icon.svg" width="64" height="64" alt="">

# Gordon 0.1

Gordon is a statically typed programming language whose compiler is written in Gordon itself. A handwritten frontend drives three backends—native, LLVM, and C—targeting Linux, Windows, macOS, FreeBSD, Android, and WASI. Neither the compiler nor the executables it produces depend on a garbage collector. You can start with ordinary functions, add contracts incrementally to critical code, and verify, test, and package everything with the same `gordon` command.

This is an early self-hosting release. The toolchain includes project management, a standard library, offline and HTTPS package registries, formatting, API documentation, a language server, and a VS Code extension. All 7 official primary benchmark suites and 5 supplementary compilation suites (17 measured records including metadata) were collected natively on **Linux x86-64** (a KVM virtual machine with 8 schedulable logical CPUs, not 8 dedicated physical cores; Rust benchmarks invoke the toolchain's `rustc` `f7e796...` directly). The 7 primary suites use single-CPU affinity with pure `new-output`, while the supplementary compilation suites strictly separate 1 vs. 8 schedulable logical CPUs and `new-output` vs. `overwrite` modes without mixing regimes: runtime performance depends on the workload and does not meet a blanket 10× speedup target (2/6 on primary end-to-end tasks; 4/9 on standalone extended benchmarks—2/3 on matrix multiplication, where the first two tiers differ in ISA and overflow checks and the aligned `optimized` tier falls short of 10×, 0/3 on edit distance where the bit-parallel tier is slower than Blood/Rust, and 2/3 on substring search); compile time depends on flags, CPU count, and output mode—the single-CPU legacy heavy-optimization regime (Blood `--lto full` / Rattle `--whole-program`) is 9/9 and legacy dev (Gordon without DWARF, excluding non-periodic file counting `wc`) is 8/8 (at 8 CPUs with the same legacy parameters: heavy optimization 3/3, legacy dev 2/3), whereas in the fair supplementary single-file homogeneous repeated-function (`scale.py`) tracks, default release (Blood default `--release` / Rattle `-O3`) is 12/12, non-DWARF dev is 3/3 and 3/3 at 1 CPU across both modes but **drops at 8 CPUs to 2/3 (`new-output`) and 2/3 (`overwrite`)**, and the real DWARF debug track cannot be scored against both comparators because Rattle does not support DWARF while `gordon -g` emits only line tables and function names (unlike full DWARF); this single-file homogeneous benchmark excludes multi-file dependency resolution and the CPython cold-start cost of `gordon build --locked`, so it cannot be extrapolated to real multi-file projects, and `--scalar` is a grouped ablation baseline that disables multiple optional optimizations (including `reroll` and others) rather than a dev profile, so its total delta cannot be attributed to `reroll` alone; stripped ELF binary size is 6/6 against standard Rust linked to glibc (lowest ratio 95.23× on `wc`; smaller of `s`/`z` is 5/5 on the five fixed tasks excluding `wc`), 0/5 against static `rust-nostd` (1.61×–4.20×, excluding `wc`; below 10×), and drops to 1.20× vs. Rust at 10k scale under the `--scalar` grouped ablation. Raw samples retain all single-run spikes under the report's outlier thresholds (build `n>3` ≥ 5×, `n≤3` ≥ 2.5×; run ≥ 10×) without removal (e.g., `fair-scaling-8cpu-overwrite/10000` `rattle-dev` at 209.4 ms and `fair-scaling-8cpu-overwrite/100` `rattle-dev` at 44.6 ms, both single-run `rattle-dev` compile spikes); see the [performance report](docs/results.md) for full methodology, debug-section evidence, and boundaries. Cross-target verification: Linux x86-64 is measured natively, other Linux/Android/FreeBSD/WASI targets are executed under QEMU, VMs, or Node, Windows is verified only under Wine 10.0/QEMU (not on native Windows hardware), and macOS is verified only via ad hoc signing and static/offline rebuild checks (not notarized and not run on Darwin); see [platforms and test coverage](docs/targets.md).

## First Run

Extract a [release archive](docs/distribution.md) matching your host, or [build from source](docs/seed.md) on any of the nine supported Linux hosts or x86-64/ARM64 Windows or macOS. Source builds require Python 3.11+ and a GNU C11 compiler such as GCC, Clang, or Zig. Builds never download tools automatically. Contract verification additionally requires the Z3 shared library, which can be installed via `gordon toolchain install z3` or provided by the system.

Run the following from the repository root on Linux or macOS. The first invocation of `./gordon` builds the toolchain automatically and prints the shared digest across three bootstrap stages. On Windows PowerShell, run `python build.py` first, then `.\bin\gordon.exe run examples\language\events.gd`.

```sh
./gordon run examples/language/events.gd
export PATH="$PWD/bin:$PATH"
gordon doctor
gordon help build
printf '7 2 7 -1 2 7\n' | gordon -C examples/frequencies run --locked
```

`gordon doctor` compiles and runs a test program to confirm the environment works; see [installation diagnostics](docs/doctor.md) if any warnings appear. The last command prints each integer and its frequency in order of first appearance:

```text
7 3
2 2
-1 1
```

When using a release archive, extract it and add its `bin/` directory to `PATH`. Keep the extracted directory intact: project tools, editor services, and the standard library are resolved relative to it. On Linux x86-64, Gordon emits standalone ELF executables directly by default and can check, build, and run standalone `.gd` files without Python. For other targets' runtimes and host requirements, see the [platform table](docs/targets.md). To migrate from Gordan 0.1.0 (changes to commands, manifests, environment variables, caches, extensions, and export names), see [renaming and migration notes](docs/distribution.md#renaming-and-migration-from-gordan-010).

## Choosing a Target

Gordon shares a single handwritten frontend across selectable per-target backends. The native backend encodes instructions directly and writes static ELF executables for [9 Linux architectures](docs/linux-abi.md) without an external assembler or linker. [WASI Preview 1](docs/wasm.md) emits `.wasm` directly. [Windows x64 and ARM64](docs/windows.md) emit `.exe` directly. [macOS x86-64 and ARM64](docs/macos.md) emit ad hoc signed Mach-O executables directly. [Android](docs/android.md) supports four ABIs; linking requires a separate Android NDK installation. The LLVM and C backends cover [32 targets](docs/targets.md), and you can [plug in a custom backend](docs/backend-plugins.md).

```sh
gordon targets
gordon build examples/language/events.gd --emit-llvm -o events.ll
gordon build examples/language/events.gd --target aarch64-linux --backend native -o events-arm
gordon build examples/language/events.gd --target riscv64-linux --backend native -o events-rv
gordon build examples/language/events.gd --target riscv32-linux --backend native -o events-rv32
gordon build examples/language/events.gd --target loongarch64-linux -o events-la
gordon build examples/language/events.gd --target wasm32-wasip1 -o events.wasm
gordon build examples/language/events.gd --target x86_64-windows -o events.exe
gordon build examples/language/events.gd --target aarch64-windows -o events-arm.exe
gordon build examples/language/events.gd --target aarch64-macos -o events-mac
gordon toolchain install zig
gordon build examples/language/events.gd --target aarch64-macos --backend llvm -o events-mac-llvm
```

All eight direct-emission examples from Linux through macOS above build before installing Zig. With a WASI-capable Node.js installed, `gordon run examples/language/events.gd --target wasm32-wasip1` runs directly. `toolchain install zig` is an explicit installation step; normal builds never download compilers. For ISAs, calling conventions, system libraries, and which targets have been executed at runtime, see [targets and test coverage](docs/targets.md).

For large arrays, try `gordon build examples/proofs/parallel.gd --workers 4 --stats -o build/limit`. [Automatic parallel loops](docs/parallel.md) support independent element-wise updates and integer sum, product, and bitwise reductions. The worker count includes the calling thread and defaults to 1.

To step through execution on native Linux targets, pass `gordon build --debug`. You can set breakpoints by function name or `.gd` line number; see [debugging with GDB](docs/debugging.md).

## Writing Your First Project

```sh
gordon new hello
cd hello
gordon run
gordon add std
```

Replace `src/main.gd` in the new project with:

```gordon
fn main() {
    let low = -4;
    let high = 10;
    println(int_midpoint(low, high));
}

fn test_round_down() {
    assert(int_midpoint(-3, 0) == -2);
}
```

```sh
gordon fmt
gordon check --locked
gordon lint --locked
gordon test --locked
gordon run --locked
gordon build --locked
./target/gordon/hello
```

The program prints `3`. Functions starting with `test_` are executed individually by `gordon test`. `gordon.toml` declares dependencies, `gordon.lock` pins versions and contents, and `vendor/` stores libraries distributed with the project. To learn from a complete project, follow [Finding the First Equals Sign](docs/tutorial.md): it reads real input, tests examples, diagnoses a bug from a counterexample, and proves that the program locates the first delimiter or reports its absence on every possible input.

When iterating rapidly, run `gordon dev` inside the project directory and type `check`, `test`, or `run` at the prompt (`exit` to quit). [Continuous Development](docs/packages.md#continuous-development) also covers chaining multiple commands and inspecting per-step timings.

## From Tests to Proofs

`gordon test` executes tests dynamically. `gordon verify --tests` statically proves the assertions and call contracts inside tests. You can select a single entry by name—for example, `gordon verify std --tests --function test_parse_i64_errors --total --locked` from the repository root.

Run the following from the repository root. The first command proves that `distance` terminates on all inputs satisfying its preconditions and returns the difference of two integers. The second emits an executable only after verifying the entry point and all reachable callees. The third fails intentionally, producing an input that wraps signed addition.

```sh
gordon verify examples/proofs/recursion.gd --function distance --total
gordon verify examples/proofs/choices.gd -o build/checked
./build/checked
gordon verify examples/proofs/counterexamples.gd --function overflow
```

`gordon verify std --locked --total` verifies declared contracts, access safety, and termination for every function in the standard library; see the [standard library guide](docs/stdlib.md) for proof scope. [Mutual parity](examples/proofs/mutual.gd) shows how to prove termination across mutually recursive functions. [Array updates](examples/proofs/updates.gd) proves that swapping two entries leaves all other positions unchanged. [Two-column prefix swap](examples/proofs/swap_prefix.gd) mutates two arrays at once and proves both tails keep their original values. [Reversal](examples/proofs/permutation.gd) also verifies element multiplicities for duplicates. [Summation](examples/proofs/sum.gd) uses `fold_left` to prove that a loop over any vector matches sequential accumulation. The commands below erase pure contract checks after proof succeeds, then rebuild from source and verify both the proof record and the binary digest. Use a fresh directory for each proof record.

```sh
gordon verify examples/proofs/updates.gd --erase-contracts -o build/updates --emit-smt build/updates-proof
gordon replay build/updates-proof --source examples/proofs/updates.gd --binary build/updates
```

[Pure functions](docs/language.md#pure-functions) let runtime code and contracts share the same predicate, as in [checking decimal strings](examples/proofs/pure.gd). [Proof-only contracts](docs/verification.md#proof-only-contracts) (`ghost ensures` and `ghost invariant`) are omitted from ordinary builds; the standard library uses them to prove element-wise equality after cloning and earliest-match positioning in search. [Inventory transfer](examples/proofs/transfer.gd) uses `ghost let` to record the combined total across two slots and `ghost assert` to prove the total stays constant after transfer.

Proofs cover supported typed code and the stated specifications. The verifier depends on the compiler frontend and Z3; it does not guarantee machine-code generation, resource availability, or that a specification matches domain intent. Ordinary programs can still use I/O, global state, and other features; unmodeled operations cause verification commands to report an error. See [verification scope and counterexamples](docs/verification.md).

## Calling C from Gordon

The [calibration example](examples/interop/calibrate.gd) passes raw bytes and a writable array to a [C function](examples/interop/calibrate.c), then prints each element and the mean. It runs directly when Clang or managed Zig is installed.

```sh
printf '\000\004\010' | gordon run examples/interop/calibrate.gd --link examples/interop/calibrate.c
```

Projects declare C sources and headers under [`[native]`](docs/extern.md#projects-and-verification) so dependencies, packaging, and offline builds carry them along. Builds with C sources or `--link` default to LLVM; you can also choose `--backend c`, or `--backend native` on supported targets to let Gordon lay out register and stack arguments itself. Arrays are borrowed by C for the single call only—C must not retain pointers after returning. See [importing C functions](docs/extern.md) for signatures, platform support, and proof boundaries.

## Calling Gordon from Other Languages

```sh
gordon export examples/proofs/updates.gd --function swap --verify -o build/swap
```

This proves the contracts and termination of array swapping before generating a C header and implementation. Pass `--kind object` or `--kind shared` to also emit an object file or shared library; see [calling a single sort and search implementation from C, Rust, and Python](docs/interop.md). Pass `--kind wasm` to export [pure computation libraries callable from browsers, Workers, and Node.js](docs/wasm.md#exporting-pure-computation-libraries) without WASI.

## Building and Distribution

On an installed toolchain, [`gordon bootstrap`](docs/bootstrap.md) rebuilds the native compiler, checks that it reproduces itself byte-for-byte, and compiles and runs a fresh program. The commands below apply to supported Linux and macOS hosts; full release regression runs on Linux x86-64.

```sh
./build.py                          # Bootstrap from seed and compare three native stages byte-for-byte
./build.py test                     # Rebuild and run toolchain, standard library, and example tests
./build.py dist                     # Generate host archive and SHA-256 checksum after tests pass
./build.py install --prefix "$HOME/.local"                  # Isolated source bootstrap and install (use upgrade to update)
./build.py upgrade --from PATH --prefix "$HOME/.local"      # Upgrade from a prebuilt archive or read-only extracted SDK (no C compiler needed)
```

Re-run `./build.py` after editing the compiler or assembly runtime. `build.py install/upgrade/uninstall` is the unified SDK lifecycle interface: `install` refuses to overwrite an existing installation, while `upgrade` stages and validates the candidate before switching, automatically rolls back on caught failures, and preserves user modifications and unrelated files. See the [distribution guide](docs/distribution.md) for usage, platform limits, and verification steps. On Linux x86-64, `bin/gordonc` inside a release directory can bootstrap again from Gordon source and the bundled `build/runtime.gd` without any C compiler, linker, or Python; see [architecture and bootstrapping](docs/architecture.md).

## Find by Task

| Task | Docs and Examples |
| --- | --- |
| Start with a complete program | [Finding the First Equals Sign](docs/tutorial.md) · [Source & Tests](examples/verified_search) |
| Learn syntax, control flow, and memory management | [Language Reference](docs/language.md) · [Generics](examples/generics) · [Runtime](docs/runtime.md) · [Enums & Match](examples/language/events.gd) · [Unpacking Variants](examples/proofs/bindings.gd) · [File Imports](examples/language/imports.gd) |
| Create libraries, lock dependencies, publish, and install | [Projects & Packages](docs/packages.md) · [Static HTTPS Registry](docs/catalog.md) · [Multi-Package Workspaces](docs/workspaces.md) · [Same-Name Types](examples/names) |
| Process real input | [Standard Library](docs/stdlib.md) · [Endianness I/O](docs/stdlib.md#fixed-width-integers-and-byte-order) · [Byte Writer](docs/stdlib.md#decimal-formatting-and-fixed-capacity-writers) · [UTF-8](docs/utf8.md) · [Word Count](examples/wordcount) · [Median](examples/stats) · [Frequencies](examples/frequencies) |
| Catch common programming errors | [Linting & CI](docs/lint.md) · [GDB Source Debugging](docs/debugging.md) |
| Configure VS Code or Neovim | [Editor & LSP](docs/editor.md) · [Formatting & API Docs](docs/format.md) |
| Write contracts and prove properties | [Verification Guide](docs/verification.md) · [Checked Integer Overflow](docs/checked-math.md) · [Proof Replay](docs/replay.md) · [Quantifiers](examples/proofs/quantified.gd) · [Unsigned Packet Headers](examples/proofs/packet.gd) · [Bit Counting & Reordering](examples/proofs/bitops.gd) · [Float Color Channels](examples/proofs/color.gd) · [Sensor Calibration](examples/proofs/affine.gd) · [Stack Push & Pop](examples/proofs/stack.gd) · [In-Place Insertion](docs/in-place.md) · [Binary Search](docs/binary-search.md) · [Exact Counting & Chunked Reading](docs/verification.md#verified-chunked-reading) · [Proofs & Counterexamples](examples/proofs) |
| Understand the compiler | [Architecture](docs/architecture.md) · [Grayscale & Auto-Vectorization](docs/vectorization.md) · [Parallel Loops](docs/parallel.md) · [Seed Tooling](docs/seed.md) · [Code Generation](docs/backends.md) · [AArch64](docs/arm64.md) · [RV64](docs/riscv64.md) · [LoongArch64](docs/loongarch64.md) · [Linux ABI & Registers](docs/linux-abi.md) · [WebAssembly](docs/wasm.md) |
| Build cross-platform binaries | [Platforms & ABIs](docs/targets.md) · [Android CLI & C Libraries](docs/android.md) · [External Backends](docs/backend-plugins.md) · [Toolchain Management](docs/toolchain.md) · [Multi-Backend Benchmarks](docs/backend-bench.md) |
| Reproduce benchmark numbers | [Performance Report](docs/results.md) · [Fixed Workloads](docs/benchmarks.md) · [External Files](docs/streams.md) · [Scaling](docs/scaling.md) · [Single-Threaded Matmul](docs/matmul.md) · [Edit Distance](docs/edit-distance.md) · [Substring Search](docs/find.md) · [Comparators](docs/comparators.md) |

## Scope and Limitations

Cross-platform support is limited to the target combinations listed by `gordon targets`. Core data types are signed and [unsigned 64-bit integers](docs/language.md#unsigned-integers), [double-precision floats](docs/language.md#floating-point-numbers), booleans, byte strings, fixed-length byte buffers, integer and float vectors, structs, and enums. Functions, structs, and enums support [generics with call-site type inference](docs/language.md#generics), type-checked and monomorphized per concrete type. The standard library provides [`Option` and `Result`](docs/stdlib.md#optional-values-and-error-handling), which can be handled with `match` or [`if let`, `while let`, and early-exit `let … else`](docs/language.md#unpacking-variants). The [foreign function interface](docs/extern.md) supports fixed-width scalars and borrowed arrays; variadic functions and callbacks are not yet supported. Top-level names are shared across packages; disambiguate libraries with qualified names like `metric::Point`, or [import short names with `use`](docs/language.md#names-and-imports) at the top of a file. Package registries default to local directories and optionally accept explicit HTTPS sources; dependencies can select releases by exact version, `^`, or `~`, and builds always use locked local copies. The native Linux x86-64 backend stack-allocates small non-escaping structs, enums, and small fixed-size arrays; for temporaries with statically known lifetimes, the compiler reclaims storage at loop boundaries, tail-recursive iterations, or function returns. Other allocations remain live until process exit at the latest; long-running programs can bound memory usage with `arena` blocks or preallocated containers.
