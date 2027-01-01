# Checking Your Gordon Installation

Run `gordon doctor` in any directory. Once you see `Ready to build and run.`, your installation is ready. The command performs local checks only—it never accesses the network, installs software, reads the current project, or modifies lockfiles.

If any check reports `[FAIL]`, follow the message on that line and run `gordon doctor` again:

- Use a [release archive](distribution.md) matching your CPU and operating system, with Python 3.11 or newer available. POSIX systems look up `python3` on `PATH` (ignoring `GORDON_PYTHON`); Windows looks up `python.exe` on `PATH` or uses `GORDON_PYTHON`.
- Verify the compiler path and version. By default, `gordon` uses the `gordonc` placed alongside it. If an incorrect override was set earlier, run `unset GORDONC` and retry.
- Every host supported by a release archive can emit native executables directly. Explicit LLVM or C backends additionally require external linking tools. Run `gordon targets` to confirm the default backend, and follow the [target guide](targets.md) to configure Clang, a C compiler, or managed Zig.
- `doctor` compiles a small program in a temporary directory, verifies that it prints `42` and exits cleanly, and removes the temporary files. On permission errors, point `TMPDIR` to a writable directory that allows executing binaries.

`[warn]` indicates that an optional capability is unavailable without blocking regular builds or execution.

| Needed Capability | Resolution |
| --- | --- |
| `gordon add std` | Restore the complete `std/` directory from the matching release archive. |
| [Contract verification](verification.md) | `gordon verify` requires the Z3 shared library. Install it with [`gordon toolchain install z3`](toolchain.md) or provide a compatible system library. |
| [Rebuilding the compiler from seed](seed.md) | Install a GNU C11 compiler or Zig. The report shows the discovered driver and how the x86 runtime will be embedded without rebuilding the compiler during diagnostics. |

Scripts can run `gordon doctor --json`. Top-level `ok` reports whether all required checks passed, and `version` gives the Gordon tool version. `checks` lists executed checks by name, each with `ok`, `required`, and `message`. Exit codes are `0` on success, `1` when a required check fails, and `2` on invalid arguments.
