# Backends and Target Platforms

The **host** is the machine running `gordon`; the **target** is the machine that will run your compiled program. During cross-compilation, the two differ. For example, to build a Windows executable on a Linux laptop, install the Linux toolchain, select a Windows target, and copy the resulting binary to a Windows machine to run it.

## First Cross-Compilation

Run the following commands from the release directory. The same source file builds for four targets without changing any project manifest.

```sh
gordon targets
gordon toolchain list
gordon build examples/language/events.gd --target aarch64-linux -o events-arm
gordon build examples/language/events.gd --target wasm32-wasip1 -o events.wasm
gordon build examples/language/events.gd --target x86_64-windows -o events.exe
gordon build examples/language/events.gd --target aarch64-macos -o events-mac
```

All four outputs build directly without external tools. [Android](android.md) targets configure the NDK separately. For other cross-compilation targets that require an external toolchain, install Zig first with `gordon toolchain install zig`. Normal builds inspect local tools only and never download anything automatically. See [Managing Zig and Z3](toolchain.md) for pinned versions, offline installation, and path resolution.

You can substitute a project for the single example file. Enter `examples/frequencies` and run `gordon build --locked --target aarch64-linux`. On x86-64 Linux, the default output path is `target/gordon/frequencies.aarch64-linux`. Adding `--backend c` writes to a separate filename. Workspaces also support `gordon build --workspace --locked --target ...`. When specifying an output path with `-o`, include any required file extension yourself.

## Three Backends

`gordon targets` lists each target's canonical name, ABI, supported backends, automatic backend choice, and aliases. An ABI specifies how functions pass arguments, return values, and preserve registers, and determines how binaries link with the target system's runtime libraries.

| Option | How It Works | When to Use |
| --- | --- | --- |
| `--backend auto` | Emits directly by default for `x86_64-linux`, `aarch64-linux`, `riscv32-linux`, `riscv64-linux`, `loongarch64-linux`, `powerpc64le-linux`, `s390x-linux`, `i686-linux`, `armv7-linux`, `x86_64-windows`, `aarch64-windows`, `x86_64-macos`, `aarch64-macos`, and `wasm32-wasip1`. All other combinations default to LLVM, except native host builds that set `GORDON_CC` without `GORDON_CLANG` fall back to C. | Everyday development |
| `--backend native` | Gordon selects instructions and allocates registers itself. Short target names for the [nine Linux architectures](linux-abi.md) emit ELF directly. [Windows](windows.md) emits PE32+ directly, [macOS](macos.md) emits Mach-O directly, and WASI emits Wasm bytecode directly. Linux x86-64, AArch64, and RISC-V 64 with an explicit libc, as well as FreeBSD and Android on x86-64 and AArch64, are assembled and linked by external tools. | Fast direct emission or inspecting the built-in backend |
| `--backend llvm` | Gordon emits LLVM IR directly. Clang or Zig's Clang performs optimization, instruction selection, register allocation, and linking. | Optimized multi-platform builds |
| `--backend c` | Gordon emits a C11 translation unit with the runtime included and invokes a C compiler. | Integration with existing C toolchains, cross-checking other backends |

When a project uses `[native]` or passes [`--link`](extern.md), `auto` selects LLVM. Explicitly selecting `--backend native` in that case uses Gordon's assembly emitter with an external linker, supported on 17 x86-64, AArch64, and RV64 target combinations. Direct-emission options such as `--debug`, `--sse2`, and `--avx2` cannot be used when linking external code.

All three backends share the [handwritten frontend, type checker, region analysis, and verification entry point](architecture.md). Requesting an unsupported explicit backend fails with an error. `gordon bench` and `install` accept `--backend` and handle host-native programs only. `run` and `test` additionally support an explicit runner. Cross-builds use `build` or `verify -o`. Use [`--backend-plugin`](backend-plugins.md) to invoke a local code generator during builds.

To inspect intermediate outputs without invoking an assembler or linker, choose one emission form per command and do not combine it with `--target` or `--backend`:

```sh
gordon build examples/language/events.gd --emit-llvm -o events.ll
gordon build examples/language/events.gd --emit-c -o events.c
gordon build examples/language/events.gd --emit-x86_64 -o events.x86_64.s
gordon build examples/language/events.gd --emit-arm64 -o events.s
gordon build examples/language/events.gd --emit-riscv64 -o events.riscv64.s
gordon build examples/language/events.gd --emit-x86_64-windows -o events.win.s
gordon build examples/language/events.gd --emit-arm64-macos -o events.mac.s
gordon build examples/language/events.gd --dump-ir > events.json
```

When you already have an intermediate file, `gordon link` completes the remaining assembly and link steps. It selects the pipeline by file extension; `.s` files must match the target's ISA and ABI. You can run a standalone optimizer on LLVM IR between the two steps and write the result back to a self-contained `.ll` file, provided you preserve the program entry point, runtime declarations, data layout requirements, and Gordon's numeric semantics.

```sh
gordon link events.ll --target x86_64-windows -o from-ir.exe
gordon link events.c --target aarch64-macos -o from-c
gordon link events.s --target aarch64-linux -o from-arm
gordon link events.riscv64.s --target riscv64-linux -o from-rv
gordon link events.win.s --target x86_64-windows -o from-win.exe
gordon link events.mac.s --target aarch64-macos -o from-mac
```

`link` does not invoke `gordonc`, performs no type or contract checks, and does not inherit proofs from an earlier program. Only pass trusted, self-contained compilation units. To bind proofs to final build artifacts, use [`gordon verify -o`](verification.md#binding-proofs-to-build-artifacts).

On Linux, when `link` handles a `.s` file without `--link`, it maps the three short Linux target names that support assembly output (x86-64, AArch64, and RV64) to their corresponding `-musl` link configurations. Specify `-gnu` explicitly to link against glibc. Re-linked assembly outputs can be compared against a single-step build using the same toolchain and the same `-musl` or `-gnu` configuration. Direct-emitted Linux ELF binaries use a separate runtime and layout.

The JSON output is the typed AST used by the verifier. Both LLVM IR and native assembly must be linked against [runtime/llvm.c](../runtime/llvm.c) for the same target. Emitted C files already include the runtime. For backend interfaces, calling conventions, and bounds-check examples, see [backends.md](backends.md).

## Running Cross-Target Programs with Runners

On Linux x86-64 with QEMU user-mode emulators installed, the following commands require no Zig. Replace the paths with your installed runners.

```sh
gordon run examples/language/events.gd --target aarch64-linux \
  --backend native --runner /usr/bin/qemu-aarch64
(
  cd std
  gordon test --locked --target riscv64-linux --backend native \
    --runner /usr/bin/qemu-riscv64
)
```

[WASI](wasm.md) runs via Node.js on `PATH` by default, so `gordon run examples/language/events.gd --target wasm32-wasip1` works without extra flags. Pass `--runner` to select a different engine.

`--runner` specifies an explicit host executable resolved relative to the working directory at invocation time. It receives all `--runner-arg=VALUE` arguments, followed by the compiled binary path, followed by any program arguments given after `--` to `run`. For example, `--runner-arg=-L --runner-arg=/opt/aarch64-sysroot` passes a target sysroot to QEMU. Each argument is passed separately without invoking a shell. Except for WASI, executing a non-host target requires an explicit runner (`test --list` only lists test names and may omit it). Host matching is determined by target name, so an explicit runner is still required even if the current kernel can directly execute another ABI.

## Instruction Sets, ABIs, and Runtime Environments

The matrix below is cross-built from Linux x86-64. Android uses Clang with Bionic system headers and libraries; all other targets requiring external linking use Zig 0.17.1. LLVM and C support all 32 targets in the table. The built-in backend covers 24 of them: 9 direct Linux ELF targets, 6 explicit-libc Linux combinations, 4 Windows and macOS targets, 2 FreeBSD and 2 Android assembly targets, and WASI. The Execution Check column reflects the current test method: Linux QEMU is user-mode emulation, Wine is a Windows compatibility layer, and Node is a WASI runtime. These environments are not equivalent to physical devices or native operating systems.

| Target | Format and Conventions | Execution Check |
| --- | --- | --- |
| `x86_64-linux` | ELF64; direct native output is libc-free static PIE, minimum SSE2 | Native host |
| `x86_64-linux-musl` | ELF64, SysV AMD64, static musl | Native host |
| `aarch64-linux` | ELF64, AAPCS64; direct native output is libc-free static PIE | QEMU |
| `riscv64-linux` | ELF64, RV64GC, LP64D; direct native output is libc-free static PIE | QEMU |
| `aarch64-linux-musl` | ELF64, AAPCS64, static musl | QEMU |
| `riscv32-linux` | ELF32, RV32GC, ILP32D; direct native output is libc-free static PIE | QEMU |
| `riscv32-linux-musl` | ELF32, RV32GC ILP32D, static musl, LLVM or C | QEMU |
| `riscv64-linux-musl` | ELF64, RV64GC, LP64D, static musl | QEMU |
| `loongarch64-linux` | ELF64, LoongArch LP64D; direct native output is libc-free static PIE | QEMU |
| `loongarch64-linux-musl` | ELF64, LoongArch LP64D, static musl, LLVM or C | QEMU |
| `powerpc64le-linux` | ELF64, little-endian ELFv2; direct native baseline is POWER8 | QEMU |
| `powerpc64le-linux-musl` | ELF64, little-endian ELFv2, static musl, LLVM or C | QEMU |
| `s390x-linux` | ELF64, big-endian System V; direct native baseline is z10 | QEMU |
| `s390x-linux-musl` | ELF64, big-endian, static musl, LLVM or C | QEMU |
| `i686-linux` | ELF32, SysV i386, requires SSE2 | QEMU, native 32-bit compat mode |
| `i686-linux-musl` | ELF32, SSE2, static musl, LLVM or C | QEMU |
| `armv7-linux` | ELF32, little-endian EABI5 hard-float, VFPv3-D16 | QEMU with NEON and high FP registers disabled |
| `armv7-linux-musleabihf` | ELF32, EABI5 hard-float, static musl, LLVM or C | QEMU |
| `x86_64-linux-gnu` | ELF64, SysV AMD64, dynamic glibc | Native host |
| `aarch64-linux-gnu` | ELF64, AAPCS64, dynamic glibc | QEMU with target sysroot libraries |
| `riscv64-linux-gnu` | ELF64, LP64D, dynamic glibc | QEMU with target sysroot libraries |
| `aarch64-linux-android` | ELF64, arm64-v8a, Bionic API 21, dynamic PIE | Android 14 Bionic, QEMU user |
| `armv7-linux-androideabi` | ELF32, armeabi-v7a, softfp, Bionic API 21, LLVM or C | Android 14 Bionic, QEMU user |
| `x86_64-linux-android` | ELF64, Android x86_64, Bionic API 21, dynamic PIE | Android 14 Bionic, host CPU |
| `i686-linux-android` | ELF32, Android x86, Bionic API 21, LLVM or C | Android 14 Bionic, host CPU |
| `x86_64-freebsd` | ELF64, SysV AMD64, dynamic libc | FreeBSD 14.5 full-system emulation |
| `aarch64-freebsd` | ELF64, AAPCS64, dynamic libc | FreeBSD 14.5 full-system emulation |
| `x86_64-windows` | PE32+ console, Win64, direct emission by default | Wine |
| `aarch64-windows` | PE32+ console, Windows ARM64, direct emission by default | QEMU and Wine ARM64 |
| `x86_64-macos` | Mach-O, Darwin x86-64 | Compilation, linking, and format checks |
| `aarch64-macos` | Mach-O, Darwin ARM64 | Compilation, linking, and format checks |
| `wasm32-wasip1` | [WebAssembly command module](wasm.md), WASI Preview 1, direct native output or Zig link | Node |

Short Linux target names default to static musl when cross-linking C or LLVM with Zig. Host-native C or LLVM builds for `x86_64-linux` can use the system libc. Use the suffixed target names to request static musl or dynamic glibc explicitly. Cross-built glibc programs require a matching dynamic loader and runtime libraries on the target system. PE and Mach-O binaries also depend on system libraries. Direct macOS output includes an ad hoc signature; Developer ID signing, notarization, and store distribution remain the publisher's responsibility.

FreeBSD defaults to LLVM. `--backend native` emits assembly and links with system tools or Zig. Zig 0.17.1 targets FreeBSD 14.0 as its baseline, so outputs require `/libexec/ld-elf.so.1` and `libc.so.7`. All three backends ran applications, ABI suites, and the compiler inside [FreeBSD 14.5](https://www.freebsd.org/releases/14.5R/announce/) amd64 and arm64 guests, with final re-linking performed on Linux. Linux user-mode QEMU cannot substitute for the FreeBSD kernel.

The [Windows](windows.md) x64 and ARM64 release archives were verified under Wine 10.0 and QEMU + Wine 10.0 for direct native emission, the unified installer, Z3 proof replay, C/LLVM backends driven by Windows Clang 23.1.8, and three-backend bootstrapping, without native Windows hardware testing; under Wine 10.0, standalone x64 `zig.exe cc` fails on its own, and Zig was not tested on ARM64. The [macOS](macos.md) x64 and ARM64 targets have only undergone static format, ad hoc signature digest, and offline rebuild checks, without Developer ID signing, Apple notarization, or execution on Darwin hardware.

The [RISC-V ELF specification](https://docs.riscv.org/reference/abi/v1.0/riscv-elf-object-files.html) uses the same ELF machine number for RV32 and RV64; link validation also checks the ELF class, double-precision floating-point ABI, and RVE flags. `riscv32gc-unknown-linux-musl` is accepted as an alias for `riscv32-linux-musl`.

Gordon's `i64` and `f64` remain 64-bit on all targets. 32-bit targets check beforehand whether an object fits in the address space. The three direct-emitted Linux ELF32 runtimes use `statx` and `clock_gettime64`, so Linux 5.1 or newer is recommended. Maximum allocation size is also constrained by the runtime environment. WASI requires a host providing standard streams and file access; its `write_exe` cannot set executable permissions and reports a write failure when called. Use preopened directories and trusted programs. On Windows, running executables may be locked, so write the next bootstrap stage to a different path.

To call Gordon functions from existing programs, use [`gordon export`](interop.md) to generate a C interface, object file, or shared library. C ABI exports follow the target platform's public calling convention, allowing Gordon's internal parameter and register layouts to evolve independently.

## Selecting External Tools

- The nine direct Linux targets, two direct Windows targets, two direct macOS targets, and direct WASI emit binaries without calling external tools. [Android targets](android.md) require NDK Clang with the matching system libraries. Other cross-compilation targets that need linking invoke `zig cc -target ...`. The mapping from canonical names to target triples lives in [targets.py](../tools/gordon/targets.py); unknown combinations are rejected. Gordon never treats an MSVC triple as MinGW.
- Host LLVM prefers `GORDON_CLANG`, then searches for `clang` or `clang-19`. Host C and assembly prefer `GORDON_CC`, then search for `cc`. Each variable holds a single executable name or path with no extra command-line arguments.
- When no host driver is found, Gordon falls back to Zig. Setting `GORDON_ZIG` skips automatic discovery of host drivers, while explicitly set `GORDON_CC` and `GORDON_CLANG` still take precedence. On Windows, a host toolchain must support GNU-style flags and provide the corresponding SDK and system libraries.
- The built-in `native`, `c`, and `llvm` backends all support `gordon build --stats` for compiler statistics and [`--workers`](parallel.md) for multithreaded independent loops. `--scalar` disables optional optimizations in `native`. Direct ARM64 ELF, Mach-O, and PE emission supports [NEON vectorized loops](vectorization.md).
- On Linux x86-64, the native backend accepts `--sse2` or `--avx2` to cap emitted vector instructions. By default, optional vector paths probe CPU and OS support at runtime. These flags do not control LLVM CPU features.

## How to Verify

Run from a built Linux x86-64 source directory. The scripts auto-discover Zig and runners by default, falling back to format checks when a runner is missing. Pass `--require-run` to require every selected target to execute, and `--targets` to require building specific targets. Use `--wine` and `--wine-arm64` to specify host launchers for Windows x64 and ARM64 binaries. Non-host `-gnu` targets can use `aarch64-linux-gnu/` or `riscv64-linux-gnu/` sysroots under `--sysroots <dir>`.

```sh
python3 tools/check_targets.py --backend llvm --bootstrap --verify
python3 tools/check_targets.py --backend c --bootstrap --verify
python3 tools/check_targets.py --backend native --bootstrap --verify
python3 tools/check_abi.py --backend llvm c --target armv7-linux i686-linux s390x-linux
python3 tools/check_abi.py --parallel --backend native c llvm --target x86_64-linux aarch64-linux
python3 tools/check_abi.py --backend native --target x86_64-linux aarch64-linux riscv32-linux riscv64-linux loongarch64-linux powerpc64le-linux s390x-linux i686-linux armv7-linux
```

When no NDK is configured, default checks explicitly skip Android. Explicitly requesting an Android target without the required tools fails with an error. For custom execution environments, pass `--runner <target>=<program>` to any of the three cross-platform check scripts. The runner receives the target binary path and its command-line arguments, and must forward the working directory, standard streams, and exit status. Runners can be set per target.

The first group of scripts builds both applications and the compiler, checking normal output, binary input, file operations, and error exits. On executable targets, `--bootstrap` runs the target compiler to recompile the application and its own source, comparing the emitted C, LLVM IR, platform assembly, Wasm, two Windows PEs, two macOS Mach-Os, and nine Linux ELFs byte-for-byte against the host compiler's output. WASI skips PE, Mach-O, and ELF outputs that require writing executable files. The script passes the target compiler's intermediate files back through the same target toolchain to re-link the application and compiler, requiring both stages for the same target to be byte-for-byte identical. Direct-emitted ELF, PE, Mach-O, and Wasm outputs are compared directly.

`--verify` requires Z3 on the host. The script verifies [color.gd](../examples/proofs/color.gd), strips proven pure contracts, builds an executable for the selected backend and target, replays the proof from source, rebuilds, and verifies the binary digest. When a runner is available, it also executes the binary and checks the results `0`, `128`, and `255`. These checks validate source properties and sample behavior; they do not prove that the generated machine code matches source semantics for all inputs.

The [ABI test](../tests/abi.gd) covers stack-passed arguments beyond register capacity, extra recursion measures, floating-point bit patterns, and return values. The [parallel test](../tests/abi_parallel.gd) additionally checks multi-type arguments, aliasing, short ranges, and out-of-bounds handling across slices, verifying the full-array checksum after all threads finish. Before publishing an external linker's output, the [binary checker](../tools/gordon/binary.py) validates file format, architecture, and selected ABI flags. These checks catch misconfigured toolchains, but do not replace running and testing on the target system.
