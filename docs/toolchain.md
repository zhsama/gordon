# Managing Zig and Z3

Start by running `gordon doctor`. Install Zig when cross-compilation requires external linking, and install Z3 when you want to [verify contracts](verification.md) or [replay proofs](replay.md). If a compatible system Z3 library is already installed, you can verify immediately.

```sh
gordon toolchain                  # Equivalent to gordon toolchain list
gordon toolchain install z3       # Install the Z3 4.13.3 shared library used by the verifier
gordon toolchain path z3          # Show the library actually loaded by the verifier
gordon toolchain install zig      # Download Zig 0.17.1 from ziglang.org
gordon toolchain path zig         # Print only the absolute path of the selected executable
gordon doctor                     # Check the toolchain and run a test solver query
```

Only an explicit `toolchain install` downloads tools. Online downloads use direct HTTPS (no proxies, no redirects, relying on the current Python environment's system TLS trust store). In restricted networks, behind proxies, or when system certificates are unavailable, fetch the official archive separately and pass `--archive PATH` for a fully offline installation. Routine builds, verification, replay, diagnostics, and queries never download or install tools.

## Install Location and Migration

Gordon verifies each archive's byte size and SHA-256 digest, unpacks it in a temporary directory, and checks `zig version` or loads the shared library to check `Z3_get_version`. Only after passing those checks is the version directory moved atomically into `~/.gordon/toolchains` (`%USERPROFILE%\.gordon\toolchains` on Windows). System libraries, the Python environment, and `PATH` are never modified.

Set `GORDON_HOME` to an absolute path to look for `toolchains` under that directory instead. When migrating to a compatible host, keep the entire version directory intact, including its license and supporting libraries. Re-running install validates and reuses an existing installation. If a directory becomes corrupted, verify its path, move that version directory aside, and retry. When upgrading from Gordan, Gordon does not automatically fall back to legacy `~/.gordan` directories or `GORDAN_*` environment variables (leaving `~/.gordan` untouched); use `--archive` to install offline into `~/.gordon/toolchains`.

## Z3 Offline Installation and Resolution

From the [PyPI z3-solver 4.13.3.0 files list](https://pypi.org/project/z3-solver/4.13.3.0/#files), download the 64-bit wheel matching the **Python interpreter running Gordon**. Filenames follow `z3_solver-4.13.3.0-py3-none-<platform-tag>.whl`. For example, on Linux x86-64:

```sh
gordon toolchain install z3 --archive ./z3_solver-4.13.3.0-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
```

| Host and Minimum Runtime | Platform Tag |
| --- | --- |
| Linux x86-64, glibc 2.17 | `manylinux_2_17_x86_64.manylinux2014_x86_64` |
| Linux AArch64, glibc 2.34 | `manylinux_2_34_aarch64` |
| Windows x86-64 | `win_amd64` |
| macOS 13, Intel | `macosx_13_0_x86_64` |
| macOS 13, Apple Silicon | `macosx_13_0_arm64` |

Linux also requires compatible `libstdc++.so.6` and `libgcc_s.so.1` libraries (`GLIBCXX_3.4.19` on x86-64, `GLIBCXX_3.4.29` on AArch64). This glibc requirement is tied to the host Python interpreter, independent of your compilation target or the libc used by `gordonc`. On musl Python, Windows ARM64, or other unlisted hosts, install a system Z3 library (such as `libz3-4` on Debian) or point `GORDON_Z3` to a compatible library.

From the [official Z3 release wheel](https://github.com/Z3Prover/z3/releases/tag/z3-4.13.3), Gordon extracts only `libz3` (plus the three required MSVC runtime DLLs on Windows) alongside [Z3's MIT license](https://github.com/Z3Prover/z3/blob/z3-4.13.3/LICENSE.txt). It requires no `pip` and installs neither Python bindings nor a standalone `z3` executable.

`verify`, `replay`, `doctor`, and `toolchain path z3` resolve the shared library in the same order:

1. An explicit `GORDON_Z3` setting (preferably an absolute path to a trusted shared library). If set to an empty value or an unloadable library, lookup fails; unset it to restore default resolution.
2. Gordon's managed Z3 4.13.3 installation for the current host.
3. System Z3 shared libraries, using Python `ctypes` search behavior and platform default library names.

`list` reports only local installation status and resolution mode without loading Z3. `path z3` verifies that the library and required verifier symbols can be loaded, exiting with status 1 on failure. It prints an absolute path for managed libraries, while system libraries may print only the loader name such as `libz3.so.4`. Run `gordon doctor` to execute a real solver query.

## Zig Offline Installation

From the `0.17.1` entry in the [official Zig download index](https://ziglang.org/download/index.json), download the `tarball` for the **host running Gordon**. For example, cross-compiling for Windows from Linux x86-64 still requires the Linux x86-64 archive. Copy the archive to the offline machine and run:

```sh
gordon toolchain install zig --archive ./zig-x86_64-linux-0.17.1.tar.xz
```

Gordon manages Zig installations for the hosts below. Windows uses `.zip`; other operating systems use `.tar.xz`. Archive names follow `zig-<index-key>-0.17.1` plus the platform extension.

| Host | Zig Index Key |
| --- | --- |
| Linux x86-64, AArch64, RISC-V 64 | `x86_64-linux`, `aarch64-linux`, `riscv64-linux` |
| Linux LoongArch64 (LP64D), PowerPC64 little-endian (ELFv2, `ppc64le`), s390x big-endian | `loongarch64-linux`, `powerpc64le-linux`, `s390x-linux` |
| Linux 32-bit x86 (`i686-linux`, requires SSE2) | `x86-linux` |
| Linux 32-bit ARM (`armv7-linux`, `armv7l`, little-endian EABI5 hard-float, VFPv3-D16) | `arm-linux` |
| Windows x86-64, ARM64 | `x86_64-windows`, `aarch64-windows` |
| macOS x86-64, Apple Silicon | `x86_64-macos`, `aarch64-macos` |

The ABIs in the table describe Gordon's portable host packages. For instance, Gordon's ARMv7 `gordonc` uses the hard-float ABI; Zig's official `arm-linux` binary is itself statically linked with the soft-float ABI, while Gordon passes `arm-linux-musleabihf` as the target triple for ARMv7 builds.

Run `gordon targets` to see all [compilation targets](targets.md). One Zig installation serves all cross-compilation targets on a given Linux host. RV32 Linux supports direct emission and bootstrapping but has no managed RV32 host Zig package; supply a host compiler if you need the C or LLVM backends. Cross-compiling glibc targets does not require a separate Zig installation, and WASI is a compilation target only.

## Zig Resolution Order

Whenever Zig is needed, Gordon searches in the following order. Both `list` and `path` inspect local paths only without executing Zig.

1. An explicit `GORDON_ZIG` setting (an executable path or command name on `PATH`). If set and not found, lookup fails; unset it to restore default resolution.
2. Gordon's managed Zig 0.17.1 installation for the host.
3. `zig` on `PATH`. Command-name lookup searches absolute directories only, ignoring empty and relative entries.

When using an external Zig installation, verify its version yourself. `gordon toolchain path zig` prints the reason to stderr and exits with status 1 if no executable is found.

## Using Native Host Compilers

On supported hosts, you can also set `GORDON_CC` to a host C compiler for `--backend c`, or `GORDON_CLANG` to a Clang that accepts LLVM IR for `--backend llvm`. Each variable takes an executable path or command name; use a wrapper script if extra flags are needed.

All nine short Linux target names emit libc-free static PIEs directly. The extra `x86_64-linux-musl` host package uses static musl. When building host binaries with a system compiler, the driver requests static linking for targets other than default `x86_64-linux`, so the matching static libraries must be installed. System compilers must also satisfy the host's ABI and floating-point requirements—for example, SSE2 math on 32-bit x86. Direct emission for [Linux](linux-abi.md), [Windows x64 or ARM64](windows.md), [macOS x86-64 or ARM64](macos.md), and [WASI](wasm.md) requires no Zig; all other cross-builds require Zig.
