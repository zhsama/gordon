# RV64GC Linux Native Backend

Pass `--backend native --target riscv64-linux` to emit a little-endian RV64GC LP64D static PIE directly. Gordon encodes instructions, patches addresses, and writes the ELF binary without an external assembler, linker, or libc. The short target `riscv64-linux` also defaults to direct emission when cross-compiling; pass `--backend llvm` to use LLVM instead.

For 32-bit RISC-V, pass `--target riscv32-linux`, which likewise emits a static PIE directly using ELF32, ILP32D, and [register pairs](linux-abi.md#three-32-bit-targets). The assembly and register details below apply to RV64 only.

## Building and Running

Run from the root of a built source tree. The second command invokes `gordonc` with an empty `PATH`; `cmp` should produce no output, confirming byte-identical binaries. `readelf` and QEMU are used only for inspection and execution.

```sh
src=examples/language/events.gd
./gordon build --backend native --target riscv64-linux "$src" -o events-rv
PATH= bin/gordonc --emit-riscv64-elf "$src" -o events-rv.elf
cmp events-rv events-rv.elf
readelf -hl events-rv
qemu-riscv64 ./events-rv
```

`readelf` should report `RISC-V`, `DYN`, entry point `0x100`, `Flags: 0x5, RVC, double-float ABI`, and no `INTERP` or `DYNAMIC` segment. The binary outputs five lines from `waiting` to `rounds 3` and runs natively on compatible RV64GC Linux hardware.

The [target table](../tools/gordon/targets.py) maps both `riscv64-linux-musl` and `riscv64-linux-gnu` to `--emit-riscv64`, emitting textual assembly that the driver compiles and links with the [shared runtime](../runtime/llvm.c). Below, [Zig](toolchain.md) first builds a static musl binary manually, followed by both driver-managed libc targets:

```sh
src=examples/language/events.gd
bin/gordonc --emit-riscv64 "$src" -o events-rv.s
zig cc -target riscv64-linux-musl -static -O2 events-rv.s runtime/llvm.c -lm -o rv-static
qemu-riscv64 ./rv-static
./gordon build --backend native --target riscv64-linux-musl "$src" -o rv-musl
./gordon build --backend native --target riscv64-linux-gnu "$src" -o rv-gnu
```

`rv-gnu` links glibc dynamically; under QEMU, pass `-L` pointing to a sysroot containing `/lib/ld-linux-riscv64-lp64d.so.1` and target libraries. Direct and static musl binaries need no sysroot.

## From Typed Tree to Machine Code

The [compiler entry](../compiler/main.gd) runs `optimize(true)` for both paths, sharing [frame and register allocation](../compiler/asm.gd), [expression lowering](../compiler/asm_expr.gd), and [control flow](../compiler/asm_control.gd). [Instruction dispatch](../compiler/asm_ops.gd) invokes the [RV64 encoder](../compiler/rv64_encode.gd) and [arithmetic encoder](../compiler/rv64_arith.gd) for direct emission, and [riscv64.gd](../compiler/riscv64.gd) / [riscv64_math.gd](../compiler/riscv64_math.gd) for textual assembly.

The direct encoder packs opcodes, registers, and immediates into little-endian 32-bit scalar instructions. Because the embedded runtime also contains compressed instructions, calls into it support 2-byte-aligned target addresses. `e_flags = 5` declares RVC and the double-float ABI per the [RISC-V psABI](https://riscv-non-isa.github.io/riscv-elf-psabi-doc/).

| Operation | Direct Instruction Selection and Bounds |
| --- | --- |
| Constants | Signed 12-bit values use `ADDI`; signed 32-bit values use `LUI` with `ADDIW` as needed; wider constants materialize high bits recursively and combine with `SLLI` and `ADDI`, accounting for sign extension of the low 12 bits |
| Large offsets | `LD`/`SD` accept byte offsets in `[-2048, 2047]`. Out-of-range offsets build the high part in `t2` and add the base while keeping the signed low 12 bits on the load/store (e.g., `2048` splits into `4096` and `−2048`), avoiding clobbering `t0` and `t1` even when both hold data and base |
| Arrays | Skip the 8-byte length prefix and index by element width: `LBU` for `buf`, `LWU` for `vec32` (both zero-extending), and `LD` for 8-byte elements. Indexed writes bounds-check and save the element address before evaluating the right-hand side |
| Integers | Zero-divisor check precedes `DIV`/`REM`. Checked multiplication compares `MULH` against the sign extension of the low product. Checked add/sub detect overflow via signed comparison and `XOR` |
| Floating point | `FMV.D.X` and `FMV.X.D` move raw bit patterns; negation flips only the sign bit. Arithmetic and integer-to-float conversions explicitly select round-to-nearest-even (`RNE`). Float-to-int checks the ordered interval `[-2^63, 2^63)` before truncating toward zero with `FCVT.L.D` |

See the official RISC-V [RV64I](https://docs.riscv.org/reference/isa/v20260120/unpriv/rv64.html) and [D extension](https://docs.riscv.org/reference/isa/v20260120/unpriv/d-st-ext.html) specifications for immediate and floating-point semantics.

## Branches, Addressing, and Image Layout

B-type [conditional branches](https://docs.riscv.org/reference/isa/v20260120/unpriv/rv32.html) use 2-byte scaled displacements spanning `−4096` to `4094` bytes. The backend uses them only to hop past an adjacent trap path or unconditional jump, so inter-block jumps easily span loop bodies exceeding 1 MiB without hitting single-`JAL` range limits.

- Direct emission reserves 8 bytes for every jump or call: `AUIPC` forms the PC-relative high base in `t1` and `JALR` adds the low 12 bits, writing the return address to `ra` for calls or `x0` for jumps. Strings and globals use `AUIPC` + `ADDI`. Both pairs measure displacements from `AUIPC`, compensating for the signed low 12-bit immediate before encoding the upper 20 bits.
- Textual assembly emits `tail`, `call`, and `lla`, letting the external toolchain expand pseudo-instructions and relocations.

The [image emitter](../compiler/machine.gd) tracks unresolved function, label, string, and global references and backpatches them in place once addresses are known. The embedded [prebuilt runtime](../runtime/linux.json) passes Linux syscall numbers in `a7` and invokes `ecall` via [direct.c](../runtime/direct.c). [Rebuilding or checking the snapshot](../runtime/freeze.py) requires Zig; direct compilation reuses it directly.

The [ELF header](../compiler/elf.gd) declares two 64 KiB-aligned loadable segments: a readable/executable segment for runtime code, program code, and strings, and a kernel-zeroed readable/writable segment containing the 128-byte runtime state area followed by globals. The total virtual address span (including alignment and zero-filled space) must remain under 1 GiB.

## Calling Convention and Stack Frames

Gordon and its runtime exchange 64-bit words or pointers. `f64` parameters and return values pass raw bit patterns and move into `ft0`/`ft1` only for computation; calling C functions taking `double` directly still requires LP64D floating-point register classification.

- `a0`–`a7` carry the first eight words; results return in `a0` (`0` for `void`). Arguments evaluate left to right and stage to the stack when necessary. Executable `decreases` appends the prior metric as a trailing hidden argument (`UINT64_MAX` on initial entry).
- `s0` holds entry `sp`, placing the ninth word at `0(s0)` and subsequent words every 8 bytes upward, with old `s0` at `-16(s0)` and return address `ra` at `-8(s0)`. Function epilogues restore directly from `s0`, avoiding reconstructing large frame sizes.
- [Local variables are weighted by loop depth](backends.md#shared-registers-and-stack-slots) and allocated preferentially to callee-saved `s1`–`s11`, saved and restored as used. From low to high address, the fixed frame holds saved registers, the return slot, parameter and local slots, alignment padding, and the frame record. Call staging and each active `arena`'s 16-byte mark sit below the fixed frame. `sp` stays 16-byte aligned.

## Verification Coverage

Direct ELF, musl, and glibc binaries have run under `qemu-riscv64` on Linux x86-64, each passing all 7 [ABI test cases](../tools/check_abi.py). The direct RV64 compiler self-hosts byte-identically. Native RV64 hardware has not been tested.

[Direct tests](../tests/test_direct.py) cover loops exceeding 1 MiB, live local frames exceeding 32 KiB, and global addressing; [assembly tests](../tests/test_riscv64.py) additionally cover evaluation order, float edge cases, and bootstrapping. Standalone encoder tests match Zig 0.17.1 assembly byte for byte across 1,184 encodings, and a 1 GiB sparse test mapping verifies bidirectional jumps, calls, and 2-byte-aligned entry points (used solely for testing the encoder).

Rerun the direct tests on Linux x86-64 (`--require-run` fails if no runner is present, preventing format-only checks from passing silently):

```sh
python3 -B -m unittest discover -s tests -p test_direct.py -v
python3 tools/check_abi.py --backend native --target riscv64-linux --require-run
```
