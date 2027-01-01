# Bootstrapping with an Installed Compiler

Keep an intact release package or built toolchain directory. Run the commands below from any working directory using Python 3.11+ and a temporary directory that allows executing binaries. The installation directory may be read-only, and Git is not required.

```sh
gordon bootstrap
gordon bootstrap --backend c -o ./gordonc-new
gordon bootstrap --backend llvm
```

By default, `gordon bootstrap` reports only the host, backend, matching stages, and SHA-256 digest. To save the rebuilt compiler, pass a full new filename with `-o` (`-o .\gordonc-new.exe` on Windows). The parent directory must already exist and reside on a filesystem supporting hard links; the file is created atomically only after all checks pass. Existing files, symlinks, project manifests, lockfiles, `.gd` sources, and paths under `target/gordon` are rejected.

## Choosing the Host Backend

`--backend auto` uses the host default from `gordon targets`: direct native ELF on all [nine Linux target architectures](linux-abi.md), PE on Windows x64 and ARM64, and Mach-O on macOS x86-64 and ARM64. Default bootstrapping on these hosts requires no C compiler.

- `native` emits ELF directly on all nine Linux hosts, PE32+ on [Windows](windows.md), and Mach-O on [macOS](macos.md) x86-64 and ARM64.
- `llvm` invokes Clang (overridable via `GORDON_CLANG`; Windows requires a MinGW-capable driver).
- `c` invokes a C11 compiler (overridable via `GORDON_CC`, also used by the native assembly path).

If no host driver is installed, install [managed Zig](toolchain.md) beforehand or set `GORDON_ZIG`; `gordon bootstrap` never downloads tools. Digests may differ across backends or toolchains.

## What Gets Verified

1. Invokes the installed `bin/gordonc` (overridable via `GORDONC`) on the `RELEASE_INPUTS["compiler"]` list in [build.py](../build.py) and `build/runtime.gd` to produce `stage1`. Unlisted local modules are excluded.
2. Compiles the same source set with `stage1` to produce `stage2`. If `stage1` and `stage2` differ byte for byte, builds `stage3` with `stage2`; the check fails if the final two stages still do not match.
3. Compiles and runs a small program that reads arguments and computes a product using the final stage, verifying exit status and output. The run also aborts if the compiler or source tree changes during the build.

This check trusts the installed toolchain and host compiler. To build the first compiler from the seed—or regenerate runtime constants after editing assembly—run [`python3 build.py`](seed.md) on a supported host (`python build.py` on Windows).
