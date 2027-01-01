# Building Windows Console Programs

`x86_64-windows` and `aarch64-windows` use Gordon's built-in backend by default, emitting PE32+ executables directly. Generated programs depend only on Windows' built-in `KERNEL32.dll` and `SHELL32.dll`, requiring no redistributed runtime libraries, Zig, or Python. Python used for project management and the LSP is a development-time tool only.

## Building and Inspecting

From a built source directory, neither command below requires an external assembler, linker, or Windows SDK:

```sh
gordon build examples/language/events.gd --target x86_64-windows -o events-x64.exe
gordon build examples/language/events.gd --target aarch64-windows -o events-arm64.exe
```

The low-level compiler flags are `gordonc --emit-x86_64-pe` and `gordonc --emit-arm64-pe`. To rebuild the compiler with itself on Windows, run `gordon bootstrap` from an extracted toolchain. Save the result under a new filename, as Windows may lock a running executable.

Select `--backend llvm` when you want LLVM optimizations. To inspect assembly emitted by the built-in backend and link it separately, run the two steps below (the second step requires Zig when cross-building on Linux):

```sh
gordon build examples/language/events.gd --emit-x86_64-windows -o events.s
gordon link events.s --target x86_64-windows -o via-asm.exe
```

## Calling Conventions and Stack Frames

Internal calls pass every value as a 64-bit word, including raw floating-point bits and recursion termination measures. To expose functions to other languages, use [C ABI exports](interop.md) to generate declarations and wrappers.

- The [x64 encoder](../compiler/x64_encode.gd) passes the first four words in `RCX`, `RDX`, `R8`, and `R9`, with the caller reserving 32 bytes of shadow space for the callee. Large frames probe stack pages before adjusting `RSP`. `RBP` holds a fixed frame pointer so expression evaluation may temporarily adjust stack depth. See Microsoft's [x64 calling convention](https://learn.microsoft.com/en-us/cpp/build/x64-calling-convention?view=msvc-170) and [unwind data](https://learn.microsoft.com/en-us/cpp/build/exception-handling-x64?view=msvc-170).
- The [ARM64 encoder](../compiler/a64_frame.gd) passes the first eight words in `x0` through `x7`, leaves the platform-reserved `x18` untouched, and stores the frame record in `x29`. Functions exceeding the length of a single unwind record are split on instruction boundaries while keeping epilogs intact. See Microsoft's [ARM64 ABI conventions](https://learn.microsoft.com/en-us/cpp/build/arm64-windows-abi-conventions?view=msvc-170) and [exception handling](https://learn.microsoft.com/en-us/cpp/build/arm64-exception-handling?view=msvc-170).
- Both architectures maintain 16-byte stack alignment at call sites. Executables use wide-character command lines and file paths while exposing UTF-8 paths at the language level. Standard input and output operate on raw bytes.

## Rebuilding from Runtime Source

The [Windows startup code](../runtime/windows.c) reuses Gordon's common scalar operations, allocator, and I/O interfaces. The [rebuild script](../runtime/windows.py) uses pinned Zig 0.17.1 to generate runtimes for both architectures and writes them to [windows.json](../runtime/windows.json). Seed builds only verify source digests, layout, and symbols. To check that the snapshot matches the runtime source on Linux x86-64, run:

```sh
python3 runtime/windows.py --check
```

After modifying the runtime, maintainers regenerate the snapshot with `--update` and run `./build.py`. The [PE writer](../compiler/pe.gd) lays out instructions, read-only data, and zero-initialized globals in separate sections per the [Microsoft PE format](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format) and merges runtime and user unwind tables. File alignment is 512 bytes and memory alignment is 4096 bytes. ARM64 page-relative addressing computes offsets from loaded addresses.

[Regression tests](../tests/test_pe.py) check section boundaries and full unwind coverage. On Linux, set `GORDON_WINE` and `GORDON_WINE_ARM64` to the Wine entry points for each architecture before running the regression tests or the [target matrix](targets.md#how-to-verify) (the target matrix also accepts explicit `--wine`, `--wine-arm64`, or `--runner` overrides). Validation used Wine 10.0 (x64) and QEMU + Wine 10.0 (ARM64) to test direct native emission, the unified installer, non-ASCII (Chinese) paths and multi-package workspaces, the LSP, Z3 proof replay, and—using Windows Clang 23.1.8 on both architectures—`--backend llvm`, `--backend c`, and three-backend bootstrapping. Wine and QEMU are compatibility and emulation layers rather than native Windows hardware (NTFS reparse-point and file-locking semantics, Defender/SmartScreen, and the native Windows console have not been tested on real Windows machines). In addition, standalone invocation of x64 `zig.exe cc` under Wine 10.0 fails on its own during cache and system library lookup (a Wine compatibility limitation rather than native Windows behavior); Zig was not tested on ARM64.
