# Building the First Compiler from Source

Run `python3 build.py` from the repository root (`python build.py` on Windows). No preinstalled `gordon`, `gordonc`, or `build/runtime.gd` is required. The script uses Python 3.11+ to translate the compiler's own source into GNU C11 and build a native seed compiler (`stage0`), then runs three self-hosted builds using Gordon itself. All three native executables must pass binary format checks and match byte for byte before `bin/` is updated.

| Host | Native Artifact | Recommended Seed Compiler |
| --- | --- | --- |
| Linux x86-64, AArch64, RV32, RV64, LoongArch64, PowerPC64LE, s390x, i686, ARMv7 | ELF | GCC, Clang, or Zig (RV32 hosts require a native GNU C11 compiler) |
| Windows x64, ARM64 | PE32+ | LLVM-MinGW or Zig |
| macOS x86-64, ARM64 | Mach-O | Apple Clang or Zig |

`CC` may point to a single compiler executable with no extra arguments. When unset, the script follows the [native C driver selection rules](targets.md#selecting-external-tools) (`GORDON_CC`, `GORDON_ZIG`, system `cc`, and managed Zig). Using a host compiler requires target development headers and a linker. Windows uses the MinGW interface and requires `shell32`; standard MSVC cannot compile the GNU C extensions used by the seed translator. Quote paths containing spaces per your shell's rules. The entire bootstrap runs offline with no third-party Python packages.

On Linux x86-64, the build reassembles the runtime whenever GNU binutils are present. Without binutils—or on any other host—it uses the repository's frozen [x86.json](../runtime/x86.json) snapshot (also selectable explicitly via `python3 build.py --frozen-x86`). This snapshot contains only target runtime machine code, section chunks, entry points, and relocation tables—not the compiler itself. The build validates source and generator digests before checking image layout and references. The source tree must keep LF line endings.

## Reproducing the Seed Standalone

On Linux x86-64, inspect stage 0 directly with the commands below (pass `--frozen-x86` to `runtime/embed.py` if GNU binutils are unavailable). Runtime helpers live in `bootstrap/seed.h`, with Windows wide-character arguments and file I/O in [seed_windows.h](../bootstrap/seed_windows.h).

```sh
mkdir -p build
python3 runtime/embed.py build/runtime.gd
python3 bootstrap/seed.py compiler/*.gd build/runtime.gd > build/seed.c
gcc -std=gnu11 -O1 -ffp-contract=off -fno-fast-math -Ibootstrap build/seed.c -lm -o build/stage0
build/stage0 --check compiler/*.gd build/runtime.gd
```

`runtime/embed.py` writes the assembled runtime machine code and entry offsets as Gordon constants. The translator preserves `RT_IMAGE` byte for byte, including embedded NUL bytes; the compiler uses that machine code only when emitting target binaries. The generated file also includes the decimal rounding routine used for float literals and the embedded float I/O source compiled into user programs on demand.

## Rebuilding Cross-Architecture Runtimes

On Linux x86-64, verify the x86-64 snapshot with `python3 runtime/x86.py --check`, or regenerate it after editing assembly with `--update` (reproducible with GNU binutils 2.44). The repository also ships [linux.json](../runtime/linux.json), containing machine code, entry points, and symbol offsets for AArch64, RV32, RV64, LoongArch64, PowerPC64LE, s390x, i686, and ARMv7—all built from [direct.c](../runtime/direct.c), the [linker script](../runtime/direct.ld), and the shared runtime headers. Regular builds check input source digests and treat the snapshot as a trusted build input; digests catch staleness between source and snapshot but do not prove provenance. The three ELF32 templates also statically link selected compiler-rt arithmetic helpers from Zig 0.17.1; see [LICENSE-Zig](../runtime/LICENSE-Zig).

To verify all eight images independently from source, use the pinned Zig 0.17.1 toolchain from the repository root (omit the first line if that version is already installed):

```sh
bin/gordon toolchain install zig
python3 runtime/freeze.py --check
```

`--check` rebuilds all eight images from source, validates ELF layout, entry points, symbols, and relocations, and compares the entire file byte for byte against the repository. After modifying any file listed in `SOURCES` in [freeze.py](../runtime/freeze.py), run `python3 runtime/freeze.py --update` and then `./build.py`. Routine user builds and self-hosting with an installed compiler never run this step.

The [Windows PE runtime](windows.md#rebuilding-from-runtime-source), [macOS Mach-O runtime](macos.md#rebuilding-and-verification), and [both WebAssembly runtimes](wasm.md#rebuilding-and-verification) maintain separate source digests and snapshots, verifiable via `python3 runtime/windows.py --check`, `python3 runtime/macos.py --check`, and `python3 runtime/wasm.py --check`. Changes to shared C headers or `llvm.c` require rebuilding the Linux, Windows, macOS, and WebAssembly snapshots.

## Testing Other Hosts

`python3 tools/check_seed.py --all` cross-compiles the seed for every host with Zig and, when a runner is available, executes both the seed and the next stage on that host, comparing against reference binaries from the host compiler and running float-constant and application tests. Passing `--target armv7-linux i686-linux --require-run` turns missing runners into failures. The GNU C seed, direct machine-code emission, and installed [`gordon bootstrap`](bootstrap.md) can each be verified independently.

Verification covers native Linux x86-64, foreign Linux architectures under QEMU, and both Windows targets under Wine (including ARM64 Windows under QEMU). Windows x64 has also completed a full source build, packaging, install, and uninstall using Windows Python and LLVM-MinGW; Z3 verification under Wine prioritizes the bundled Microsoft C++ runtime. macOS is cross-compiled and linked on Linux but has not yet been executed on Darwin hardware.

## Supported Language Subset

The seed translator reuses `tools/gordon/lex.py` with no third-party Python dependencies. It handles only the subset used by the compiler itself and omits full type checking, mutability checking, and control-flow analysis. Always compile user programs with the built Gordon compiler; never feed untrusted source directly to the seed translator and GCC.

- Supports `i64`, `f64`, `bool`, `str`, `buf`, `vec32`, `vec`, and `void` functions. Functions accept at most six parameters; the entry point is a zero-argument `main` returning `i64` or `void`.
- Global constants and variables accept literal and constant-reference initializers; global buffers and vectors accept `buf(n)`, `vec32(n)`, and `vec(n)`. Function bodies support local bindings, assignments, indexing, calls, conditionals, loops, and jumps.
- `arena` preserves block scoping while deferring memory reclamation to process exit. Float support covers only the arithmetic, conversions, and bitwise operations needed for compiler constant folding—the compiler constructs float constants via `f64_from_bits`. Float literals, structs, `for` loops, and contracts are not supported by the seed.

## Semantics Preserved During Bootstrap

The translator sorts definitions by name and emits forward declarations first so cross-file references work. Global initializers run in topological dependency order, rejecting cycles. Neither input file ordering nor file paths are written into the generated C file.

GNU C statement expressions and `__auto_type` temporaries evaluate operands and arguments in strict left-to-right order. Indexed assignment resolves the target address before evaluating the right-hand side so mutating a global vector on the right still writes to the originally selected vector. `&&` and `||` short-circuit, and `if` evaluates only the taken arm while preserving boolean type so printing yields `true` or `false`.

Addition, subtraction, multiplication, and left shifts execute in unsigned arithmetic for 64-bit wraparound with shift counts masked to the low 6 bits. Division and remainder explicitly handle divide-by-zero and `MIN / -1`. Strings track byte length, `text` copies a prefix of a mutable buffer, `slice` may share immutable backing storage, and allocated objects live until the compiler exits.

## Standalone Seed Tests

```sh
python3 -m unittest discover -s tests -p 'test_seed*.py'
```

These tests translate samples in a temporary directory and compile and run them with GCC, covering input ordering, cross-file initialization, 12 KiB binary constants, evaluation order, integer boundaries, runtime traps, and executable replacement without requiring a prebuilt Gordon compiler.
