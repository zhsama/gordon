# Debugging Native Programs with GDB

Run the two commands below from the repository root. `--debug` (or `-g`) writes function names, source files, line numbers, and column numbers into Linux executables while keeping default optimizations enabled.

```sh
bin/gordon build --debug examples/proofs/mutual.gd -o build/parity
gdb build/parity
```

Step through execution in GDB. `tbreak` sets one-shot breakpoints so recursive calls do not stop repeatedly at the same site:

```text
tbreak even
run
list
tbreak mutual.gd:11
continue
info line *$pc
continue
```

With GNU GDB 16.3 on Linux x86-64, the first stop lands on the precondition of `even`, where the initial call receives `0` and returns immediately. During the later `even(42)` call, the second breakpoint stops at `return odd(n - 1);`. The final `continue` runs the remaining assertions and exits normally.

## Debugging Projects

```sh
bin/gordon -C examples/frequencies build --debug --locked
gdb examples/frequencies/target/gordon/frequencies
```

Regular and debug builds write to the same output path; switching modes triggers a rebuild. Moving the project or renaming source files also requires rebuilding the debug binary. `gordon run --debug` runs the debug-instrumented binary without launching a debugger. `build` and `run` inside `gordon dev` accept the same flags.

`gordon` passes absolute source paths to the compiler so debuggers can locate sources from any working directory. Keep in mind that those paths are embedded if you distribute debug binaries. Invoking `gordonc` directly records filenames verbatim as supplied on the command line; if relative paths were used, launch GDB from the build directory or run `directory /path/to/build-directory` inside GDB.

On Linux x86-64, explicit single-file or contiguous multi-file `gordon build -g` invocations with canonical paths (creating a new output or atomically replacing an existing single-hard-link regular output file) are handled directly by the native launcher to avoid spawning Python—provided that for paths requiring in-memory staging snapshots (such as `-g` or explicit target/backend/emit options), there are at most 512 `.gd` files, the **combined input size** of the compiler binary plus all source files does not exceed `min(host total RAM / 16, RLIMIT_AS / 4, 16 MiB)`, sufficient free file descriptors are available, and anonymous memory mapping succeeds. (The 16 MiB conservative cap preserves dynamic resource limits while keeping concurrent parent/child memory usage from regressing past Python and buffering against `sysinfo` not reflecting container `memory.max` limits.) Direct passthrough builds that do not need a staging snapshot (such as `-o` placed before multiple source files—tested with 600 files—and interleaved flags after leading source files) are not subject to the 512-file or 16 MiB snapshot limits. Project builds (`gordon.toml`/`gordon.lock`/`--locked`), staged-snapshot invocations exceeding 512 files, flags placed between multiple source files, non-canonical/symlink/multi-hard-link/directory/special targets, combined inputs exceeding the budget (or constrained by tight `RLIMIT_AS`, `RLIMIT_DATA`, or low available FDs), and other host platforms all fall back automatically to the Python CLI with identical semantics. If two concurrent builds target the same output path, the one finishing later may report that the target file changed during compilation and ask you to retry; a brief race window between the final stat check and replacement cannot be completely eliminated.

## What Is Available

- Supported on all [nine direct Linux native targets](linux-abi.md), including big-endian s390x and all three 32-bit targets. For cross-compiled binaries, use a matching debugger and execution environment. Windows, macOS, WASI, external backends, and targets explicitly selecting libc do not support `--debug` yet.
- Set breakpoints by source file and line number or by reachable function name. Wrap namespaced or concrete generic instance names in single quotes, such as `break 'choice::select[i64]'`. Generated code may omit standalone entry points for inlined functions, and statements merged into a single instruction sequence may not each have distinct stopping points. Add `--scalar` to `gordon build` to disable optional optimizations.
- Local variable locations, type layouts, and dedicated unwind information are not emitted yet. Whether the debugger reconstructs a full call stack depends on architecture, optimizations, and stack frame layout. Internal runtime instructions carry no synthetic source line numbers.

The [source line table](../compiler/debug.gd) is encoded per [DWARF 4](https://dwarfstd.org/doc/DWARF4.pdf) Section 6.2, matching target address width and endianness. The [ELF emitter](../compiler/debug_elf.gd) appends symbol and debug sections after existing loadable segments, leaving program headers and machine code unchanged. Inspect address-to-line mappings with `readelf --debug-dump=decodedline build/parity` and validate debug info with `llvm-dwarfdump --verify build/parity`. For position-independent executables, runtime absolute addresses include the load base—query them directly in GDB with `info line *$pc`.
