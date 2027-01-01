# Direct Linux Backends and Calling Conventions

Selecting any of the nine short target names below makes `gordon build` emit a static, position-independent ELF directly without Zig, a system assembler, a linker, or target libc. With `--backend llvm` or `--backend c`, an external toolchain handles optimization and linking. See the [full target table](targets.md) when linking against a specific libc.

## Representation Across Architectures

Gordon integers and floats are 64 bits wide. Internal functions pass every argument as one 64-bit word—keeping raw IEEE 754 bit patterns for `f64` and zero-extending 32-bit pointers on entry. Stack offsets below are measured from the stack pointer upon entry to the callee.

| Target | Codegen Baseline | Arguments and Stack | Return Value |
| --- | --- | --- | --- |
| [`x86_64-linux`](backends.md) | x86-64, SSE2 | [Internal register convention](../compiler/calls.gd) with stack spillover | `rax` |
| [`aarch64-linux`](arm64.md) | AArch64, AAPCS64 | `x0..x7`; 9th word at stack offset 0 | `x0` |
| `riscv32-linux` | RV32GC, ILP32D | Four pairs `a0/a1`–`a6/a7`; 5th word at stack offset 0 | `a0/a1` |
| [`riscv64-linux`](riscv64.md) | RV64GC, LP64D | `a0..a7`; 9th word at stack offset 0 | `a0` |
| [`loongarch64-linux`](loongarch64.md) | LoongArch64, LP64D | `a0..a7`; 9th word at stack offset 0 | `a0` |
| `powerpc64le-linux` | POWER8, ELFv2 little-endian | `r3..r10`; 9th word at stack offset 96 | `r3` |
| `s390x-linux` | IBM z10, big-endian | `r2..r6`; 6th word at stack offset 160 | `r2` |
| `i686-linux` | SysV i386, SSE2 | All arguments starting at stack offset 4, right after the return address | `edx:eax` |
| `armv7-linux` | ARMv7-A, A32, VFPv3-D16 | First two words in `r0/r1` and `r2/r3`; 3rd word at stack offset 0 | `r0/r1` |

These rules are compiler-internal. For interop with C, Rust, or Python, export a C ABI via [`gordon export`](interop.md). Internal functions may carry hidden parameters—such as the previous `decreases` metric for recursive functions. Calls evaluate arguments left to right, staging side-effecting results before arranging target registers and stack slots.

## PowerPC64LE and s390x

The [PowerPC64LE encoder](../compiler/ppc64_encode.gd) follows [OpenPOWER ELFv2](https://openpowerfoundation.org/specifications/64bitelfabi/), using `r1` as the stack pointer and `r31` to save the caller's stack pointer. Frames reserve a 32-byte linkage area plus eight 8-byte parameter slots. Callers pass global runtime entry addresses in `r12`, while `r2` holds the shared TOC base whose relative offsets survive whole-image relocation. [Far branches](../compiler/ppc64_link.gd) route through `CTR` to exceed the 32 MiB relative branch range. [Syscalls](https://docs.kernel.org/arch/powerpc/syscall64-abi.html) execute via `sc`.

The [s390x encoder](../compiler/s390x_encode.gd) saves `r6..r15` per the [IBM s390x ELF ABI](https://ibm.github.io/s390x-abi/lzsabi_s390x.pdf)—`r6` both passes the fifth word and must be preserved. Call sites align to 8 bytes; the five register arguments span 40 bytes without skipping the next slot. `r13` saves entry `sp` so fixed slot bases stay constant while temporaries push onto the stack. [Branches and addressing](../compiler/s390x_link.gd) use halfword displacements. ELF headers, instructions, and string length prefixes are big-endian, while string bytes keep their original order.

## Three 32-Bit Targets

- [i686](../compiler/x32_encode.gd) holds expression results in the low 64 bits of XMM registers. Because all XMM registers are caller-saved, locals live across calls stay on the stack. Call sites maintain 16-byte stack alignment before `call` per the [Intel386 System V ABI](https://www.uclibc.org/docs/psABI-i386.pdf).
- [ARMv7](../compiler/a32_encode.gd) passes 64-bit values in core register pairs per [AAPCS32](https://github.com/ARM-software/abi-aa/blob/main/aapcs32/aapcs32.rst), uses `d8..d15` for callee-saved locals, and maintains 8-byte stack alignment. [ELF flags](https://github.com/ARM-software/abi-aa/blob/main/aaelf32/aaelf32.rst) mark EABI5 hard-float; neither NEON nor hardware integer division is required. Beyond near-branch range, the [linker](../compiler/elf32.gd) forms the target address from `MOVW`, `MOVT`, and `PC` and jumps indirectly.
- [RV32](../compiler/rv32_encode.gd) places the low half of each 64-bit word in the lower-numbered register per the [RISC-V calling convention](https://riscv-non-isa.github.io/riscv-elf-psabi-doc/#risc-v-calling-conventions). `s2..s11` form five callee-saved local register pairs, `s0` holds entry `sp`, and calls maintain 16-byte stack alignment. Floating-point operations move bit patterns between integer pairs and D-extension registers through an aligned scratch slot.
- All three targets implement full [64-bit arithmetic](language.md#operations-and-evaluation-order) on 32-bit registers. The [runtime](../runtime/direct.c) provides six helpers covering signed division, signed remainder, checked multiplication, multiplication-fits tests, and two numeric conversions. The 32-bit runtime requires `statx` and `clock_gettime64` (Linux 5.1+ recommended). Oversized arrays are rejected, and total allocation remains bounded by the 32-bit address space.

## Verification on Linux x86-64

Run from a built repository root. The first two commands invoke the same compiler and `cmp` checks byte-for-byte identity. The final two test commands require the corresponding QEMU user-mode runners, and `--verify` additionally requires Z3:

```sh
src=examples/language/events.gd
bin/gordon build "$src" --target armv7-linux -o build/events-armv7
PATH= bin/gordonc --emit-armv7-elf "$src" -o build/direct-armv7
cmp build/events-armv7 build/direct-armv7
readelf -hlW build/events-armv7
qemu-arm -cpu cortex-a8,neon=off,vfp-d32=off build/events-armv7

targets="riscv32-linux powerpc64le-linux s390x-linux i686-linux armv7-linux"
python3 tools/check_abi.py --target $targets --backend native --require-run
python3 tools/check_targets.py --targets $targets --backend native --bootstrap --verify --require-run
```

[Target bootstrap checks](../tools/check_targets.py) compile both an application and the compiler itself with host and target compilers and compare outputs. [Direct regression tests](../tests/test_direct.py) additionally verify segment permissions, wide frames, globals, unordered float comparisons, arena reclamation, and file I/O. Emulated runs catch observable behavioral differences but cannot predict real hardware performance.
