# AArch64 Native Backend

Pass `--backend native --target aarch64-linux` to emit an AArch64 Linux executable directly. The short target `aarch64-linux` also defaults to direct emission when cross-compiling; pass `--backend llvm` to use LLVM instead. The [target table](../tools/gordon/targets.py) selects the output pipeline by full target name.

| `native` Target | `gordonc` Flag | Output Pipeline |
| --- | --- | --- |
| `aarch64-linux` | `--emit-arm64-elf` | Gordon encodes instructions, patches addresses, and writes a static PIE with no external assembler, linker, or libc |
| `aarch64-linux-musl`, `aarch64-linux-gnu` | `--emit-arm64` | Gordon emits Linux assembly; the toolchain links static musl or dynamic glibc |
| `aarch64-windows` | `--emit-arm64-pe` | Gordon encodes instructions and emits [ARM64 PE32+](windows.md) with unwind tables and no external linker |
| `aarch64-macos` | `--emit-arm64-macho` | Gordon emits [ARM64 Mach-O](macos.md) directly with an ad hoc signature |

## Building and Running

Run from the root of a built source tree. The second build invokes `gordonc` with an empty `PATH`; `cmp` should stay silent, confirming byte-identical output. `readelf` and QEMU are used only for inspection and execution.

```sh
src=examples/language/events.gd
./gordon build --backend native --target aarch64-linux "$src" -o events-arm
PATH= bin/gordonc --emit-arm64-elf "$src" -o events-arm.elf
cmp events-arm events-arm.elf
readelf -hl events-arm
qemu-aarch64 ./events-arm
```

`readelf` should report `AArch64`, `DYN`, entry point `0x100`, and no `INTERP` or `DYNAMIC` segment. The binary prints five lines from `waiting` to `rounds 3` and runs natively on AArch64 Linux hardware.

`--emit-arm64` writes assembly only. The commands below first link a static musl binary manually with [Zig](toolchain.md) and the [shared runtime](../runtime/llvm.c), then let the driver assemble and link both libc targets:

```sh
src=examples/language/events.gd
bin/gordonc --emit-arm64 "$src" -o events-arm.s
zig cc -target aarch64-linux-musl -static -O2 events-arm.s runtime/llvm.c -lm -o arm-static
qemu-aarch64 ./arm-static
./gordon build --backend native --target aarch64-linux-musl "$src" -o arm-musl
./gordon build --backend native --target aarch64-linux-gnu "$src" -o arm-gnu
```

Running `arm-gnu` requires target glibc and `/lib/ld-linux-aarch64.so.1`; pass `-L` to QEMU pointing at a sysroot containing it. Windows and macOS default to direct emission, while `--emit-arm64-windows` and `--emit-arm64-macos` emit standalone platform assembly:

```sh
src=examples/language/events.gd
./gordon build --backend native --target aarch64-windows "$src" -o events-arm.exe
./gordon build --backend native --target aarch64-macos "$src" -o events-mac
file events-arm.exe events-mac
```

## Linux Machine Code and ELF

The [compiler entry](../compiler/main.gd) runs `optimize(true)` for these targets. Direct machine code and textual assembly share [register allocation](../compiler/asm.gd), [expression lowering](../compiler/asm_expr.gd), and [control flow](../compiler/asm_control.gd). [Instruction dispatch](../compiler/asm_ops.gd) calls the [A64 encoder](../compiler/a64_encode.gd) and [arithmetic encoder](../compiler/a64_arith.gd) for direct emission—writing little-endian 32-bit instruction words—and [arm64.gd](../compiler/arm64.gd) / [arm64_math.gd](../compiler/arm64_math.gd) for textual assembly.

- Constants initialize a register with `MOVZ` or `MOVN` and fill remaining 16-bit chunks with `MOVK`. 64-bit slots prefer 8-byte scaled `LDR`/`STR` offsets (`0`–`32760`) or signed unscaled `LDUR`/`STUR` offsets (`−256`–`255`). Larger or unscalable offsets materialize in `x16` (or `x15` if `x16` conflicts with an operand). Stack pointer adjustments with magnitude up to `0xffffff` split into high and low immediate `ADD`/`SUB` instructions.
- Conditional `B.cond` only skips adjacent jumps or trap paths. Every unconditional jump or call reserves 12 bytes: displacements in `[-128 MiB, 128 MiB)` emit `B`/`BL` plus two `NOP`s, while out-of-range targets materialize the address in `x17` with `ADRP` + `ADD` followed by `BR`/`BLR` for **far jumps and calls**. Global and string addresses need only the first two instructions. Page deltas are relative to `ADRP`'s own 4 KiB page per the [Arm ELF64 relocation specification](https://github.com/ARM-software/abi-aa/blob/main/aaelf64/aaelf64.rst).
- **Integer division** checks for zero before `SDIV` and computes remainders with `MSUB`. Checked multiplication verifies `SMULH` matches the sign extension of the low product. Floating-point arithmetic canonicalizes NaNs while bit casts and negation preserve payloads. `FCVTZS` is guarded by an ordered check against `[-2^63, 2^63)`.
- **Array access** skips the 8-byte length prefix and indexes by 1, 4, or 8 bytes. `buf` and `vec32` zero-extend via `ldrb w0, [x0, #8]` and `ldr w0, [x0, #8]`. Indexed stores bounds-check and save the element address before evaluating the right-hand side.

For [array loops](vectorization.md) with independent iterations, direct ELF, PE, and Mach-O emission use [NEON](../compiler/neon.gd), processing 2×64-bit or 4×32-bit lanes per iteration. [Array loads and stores](../compiler/neon_data.gd) access exactly the batch width, leaving short tails to the scalar loop. [64-bit integer multiplication](../compiler/neon_arith.gd) computes the low 64 bits from 32-bit cross products, and floating-point ops round step by step per source semantics. Following [AAPCS64](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst) and [Windows ARM64 ABI conventions](https://learn.microsoft.com/en-us/cpp/build/arm64-windows-abi-conventions?view=msvc-170), vectorized loops use only caller-saved vector registers—avoiding `v8..v15` and reserving `v28..v31` for scratch values and NaN constants—falling back to scalar if more than 20 vector value registers are needed.

[Contiguous sums and byte counts](../compiler/neon_reduce.gd) share [loop recognition](../compiler/reductions.gd) with Linux x86-64. The NEON kernel reads 32 bytes per iteration, widens bytes and unsigned 32-bit values before accumulating in 64-bit lanes, and negates reduced `0`/`−1` equality masks for match counts. Vector execution runs only after full-range validation, with the original loop handling the tail and preserving the final cursor. Inspect `vector_loops` with `gordon build bench/scan/main.gd --target aarch64-linux --stats -o build/scan-arm`.

[NEON search](../compiler/neon_search.gd) compares 16 bytes per iteration, screening a single byte, two offset bytes jointly, or two equal-width contiguous slices. Runtime checks validate both readable ranges before locating the first candidate; short tails and side-effecting trailing conditions stay on the original loop. See [Reading Compiler Statistics](vectorization.md#reading-compiler-statistics) for eligibility and fallback rules.

The [image emitter](../compiler/machine.gd) chains unresolved references in the output buffer and patches them once function, label, string, and global addresses are finalized. The compiler embeds a [prebuilt runtime](../runtime/linux.json) whose [Linux platform layer](../runtime/direct.c) passes syscall numbers in `x8` and invokes `svc #0`. [Rebuilding or checking the snapshot](../runtime/freeze.py) requires Zig; direct compilation reuses it without external tools.

The [ELF header](../compiler/elf.gd) defines two 64 KiB-aligned loadable segments: a readable/executable segment for runtime code, program code, and strings, and a kernel-zeroed readable/writable segment holding the 128-byte runtime state block followed by global slots. The image's total virtual address span (including alignment padding and zero-filled data) must remain under 1 GiB.

## Calling Convention and Stack Frames

Gordon passes every 64-bit word using the integer/pointer rules of [AAPCS64](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst): references pass addresses and `f64` passes raw bit patterns (which does not match C functions taking `double`). `x0`–`x7` hold the first eight words, and the ninth starts at `[sp]` on call. Results return in `x0` (`0` for `void`), and `d0`/`d1` execute floating-point ops.

Arguments evaluate left to right, staging to the stack when needed before loading argument registers. Executable `decreases` appends the previous metric as a trailing hidden argument (`UINT64_MAX` on initial entry); with eight explicit arguments, the metric becomes the first stack argument. [Local variables are weighted by loop depth](backends.md#shared-registers-and-stack-slots) and allocated preferentially to callee-saved `x19`–`x28`. `sp` remains 16-byte aligned at all times.

| Slot | Linux | Windows and macOS |
| --- | --- | --- |
| Frame record at `x29` | Bottom of fixed frame, storing old `x29`, `x30` | Directly below entry `sp`, storing old `x29`, `x30` |
| 9th word | `[x29 + fixed_frame_size]` | `[x29, #16]` |
| Other fixed slots | Saved registers, return slot, parameter slots, and local slots ascending from the frame record | Return slot, parameter slots, and local slots ascending from frame bottom; saved register pairs sit below the frame record |

In direct Linux codegen, frames smaller than 512 bytes save and restore the frame record using pre/post-indexed `STP`/`LDP`; at 512 bytes or larger, the restore offset no longer fits in the immediate field, so `sp` is adjusted separately.

Call staging areas and each active `arena`'s 16-byte mark sit below the fixed frame. Multi-level exits restore the outermost exited mark. `continue` runs the backedge check while `break` skips it. `modifies` checks aliasing at entry, and `old` snapshots live until postconditions complete. Direct self-tail-recursion reuses the frame when no `ensures`, `modifies`, or inner arenas remain, reclaiming the function arena before jumping back only when every reference argument originates safely.

## Windows and Darwin Assembly

Both targets avoid the platform-reserved `x18`, link the frame chain before allocating fixed slots, and probe every 4 KiB page downward (plus any final partial page) when allocating fixed slots or call staging areas so nested evaluations cannot skip guard pages. See the [Windows ARM64 stack conventions](https://learn.microsoft.com/en-us/cpp/build/arm64-windows-abi-conventions?view=msvc-170#stack) and [Apple ARM64 ABI](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms).

- **Windows** exports `gd_entry`, places globals in `.bss` and strings in `.rdata`, uses [COFF page relocations](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format) for `ADRP`/`ADD`, and emits `.seh_*` directives producing `.pdata` and full `.xdata`. Even with no saved register pairs, an unwind-annotated `NOP` preserves frame-pointer restoration for dynamic stack allocations per [ARM64 exception handling](https://learn.microsoft.com/en-us/cpp/build/arm64-exception-handling?view=msvc-170).
- **macOS** exports `_gd_entry`, places globals in `__DATA,__bss` and strings in `__TEXT,__const`, uses [`@PAGE` and `@PAGEOFF`](https://github.com/apple-oss-distributions/cctools/blob/main/include/mach-o/arm64/reloc.h), and emits `.cfi_*` directives for DWARF unwinding in assembly (direct Mach-O retains the frame-pointer chain).

## Verification Coverage

Direct ELF, musl, and glibc outputs have all run under `qemu-aarch64` on Linux x86-64, each passing all 7 [ABI test cases](../tools/check_abi.py). The direct AArch64 compiler also self-hosts byte-identically. [Direct tests](../tests/test_direct.py) cover loops exceeding 1 MiB and live local frames exceeding 32 KiB, and [Linux assembly tests](../tests/test_arm64.py) additionally test implicit ninth arguments and tail recursion. Standalone encoder tests match Zig 0.17.1 assembly across 1,126 instruction encodings and validate bidirectional far jumps and calls across a 1 GiB sparse test mapping (used solely for testing the encoder).

[Platform tests](../tests/test_arm_platforms.py) validate Windows and macOS relocations, stack probes, and unwind metadata. Direct Windows ARM64 PE binaries also run through QEMU + ARM64 Wine, passing the same 7 ABI cases. macOS undergoes cross-linking and static inspection only; Linux tests reusing the instruction stream do not execute Mach-O binaries. Native ARM64 hardware verification—including OS unwinders and guard-page faults—remains untested.

Rerun the direct checks on Linux x86-64 (`--require-run` fails if no runner is present, preventing format-only checks from passing silently):

```sh
python3 -B -m unittest discover -s tests -p test_direct.py -v
python3 tools/check_abi.py --backend native --target aarch64-linux --require-run
```
