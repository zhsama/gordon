# Building macOS Command-Line Programs

`x86_64-macos` and `aarch64-macos` use Gordon's built-in backend by default. Gordon emits machine instructions, writes Mach-O executables directly, and computes ad hoc code signatures without Xcode, Zig, or an external linker. Outputs are distributed per architecture and link against the system `libSystem`.

```sh
gordon build examples/language/events.gd --target x86_64-macos -o events-intel
gordon build examples/language/events.gd --target aarch64-macos -o events-arm
```

The low-level compiler flags are `gordonc --emit-x86_64-macho` and `gordonc --emit-arm64-macho`. To inspect generated assembly or invoke an external toolchain, use [assembly emission and standalone linking](targets.md) or select `--backend llvm`. Direct-emitted binaries declare macOS 11.0 as their minimum OS version; external toolchains may select a higher deployment target.

## Calling Conventions and Loading

- The [x86-64 encoder](../compiler/x64_encode.gd) passes arguments in System V order (`RDI`, `RSI`, `RDX`, `RCX`, `R8`, `R9`), spilling remaining arguments to the stack. The [ARM64 encoder](../compiler/a64_frame.gd) uses `x0` through `x7`, reserves `x18`, and maintains frame records in `x29`. Both architectures maintain 16-byte stack alignment at call sites. See Apple's [ARM64 calling conventions](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms).
- Internal compiler calls pass every value as a 64-bit word, including raw floating-point bits and termination-check arguments. Other languages should call public functions through [C ABI exports](interop.md).
- The [Mach-O writer](../compiler/macho.gd) places application instructions and literals ahead of runtime code. As an application grows, runtime code and data shift by an equal number of pages to preserve relative references. Global variables reside in a zero-initialized section, shifting `__LINKEDIT` separately as needed. Entry points, symbols, relocations, exports, and signatures are written at their final offsets. See Apple's [Mach-O loader definitions](https://github.com/apple-oss-distributions/cctools/blob/main/include/mach-o/loader.h).
- The [runtime build script](../runtime/macos.py) verifies each import stub offset against the dynamic bind table. The pinned Zig version leaves duplicate zero offsets when generating the ARM64 template, which the script repairs while producing the snapshot so [lazy-binding loaders](https://github.com/apple-oss-distributions/dyld/blob/dyld-852.2/src/ImageLoaderMachOCompressed.cpp#L1641-L1669) can distinguish imported symbols.

The [code-signing implementation](../compiler/codesign.gd) computes SHA-256 digests over 4096-byte pages and writes a `CodeDirectory` referenced by `LC_CODE_SIGNATURE`. Its layout corresponds to the [XNU definitions](https://github.com/apple-oss-distributions/xnu/blob/main/osfmk/kern/cs_blobs.h) and [LLD 19.1.7](https://github.com/llvm/llvm-project/blob/llvmorg-19.1.7/lld/MachO/SyntheticSections.cpp). Ad hoc signatures verify content integrity only and do not establish publisher identity. The toolchain does not perform Developer ID signing or Apple notarization; public distribution must still satisfy target system security policies.

## Rebuilding and Verification

Normal builds read the prebuilt [runtime snapshots for both architectures](../runtime/macos.json). After modifying the shared runtime, maintainers regenerate them with pinned Zig 0.17.1 using `python3 runtime/macos.py --update`, followed by `./build.py`. On Linux x86-64, run the following checks:

```sh
python3 runtime/macos.py --check
python3 tools/check_targets.py --backend native --targets x86_64-macos aarch64-macos --bootstrap --verify
python3 tools/check_abi.py --backend native --target x86_64-macos aarch64-macos
```

[Standalone format tests](../tests/test_macho.py) verify load commands, cross-page addressing, imports and exports, global storage, and code signatures for both architectures. On Linux, the target matrix builds applications and compilers for both architectures and verifies file structure, but cannot run macOS `dyld`. Loading, system calls, and bootstrapping have not yet been verified on physical macOS hardware. After extracting a release archive on a matching macOS host, run `python3 tools/check_host.py --verify` to verify applications, the toolchain, and bootstrapping.
