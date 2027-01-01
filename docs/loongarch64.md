# LoongArch64 Linux Native Backend

`loongarch64-linux` defaults to emitting little-endian LoongArch64 LP64D executables directly. Gordon performs instruction selection, register allocation, encoding, and static PIE emission internally, calling the Linux kernel directly without a target libc or dynamic loader.

## Building and Running

Run from a built repository root. The first two builds must produce byte-identical binaries. Executables run natively on LoongArch64 Linux hosts or under QEMU on other architectures.

```sh
src=examples/language/events.gd
bin/gordon build "$src" --target loongarch64-linux -o events-la
PATH= bin/gordonc --emit-loongarch64-elf "$src" -o events-la.elf
cmp events-la events-la.elf
readelf -hl events-la
qemu-loongarch64 ./events-la
```

To link static musl instead, use `--target loongarch64-linux-musl` (aliased as `loongarch64-unknown-linux-musl`), supported via the LLVM and C backends. The built-in encoder writes ELF executables directly and does not emit textual LoongArch assembly.

## Arguments, Registers, and Stack

The [encoder](../compiler/la64_encode.gd) preserves thread pointer `r2` and platform register `r21` per the [LoongArch ELF ABI 2.01](https://loongson.github.io/LoongArch-Documentation/LoongArch-ELF-ABI-EN.html). Internal arguments and return values pass as 64-bit words, carrying raw bits for `f64`, and runtime entry points likewise take words or pointers. Functions exposed to other languages use the [separate C ABI wrapper](interop.md).

- `a0`–`a7` carry the first eight arguments; additional arguments pass on the stack, with any recursion metric appended last. The stack stays 16-byte aligned at calls.
- `fp` records entry `sp` so even large frames index the ninth argument directly. The frame saves old `fp`, return address, and any used callee-saved `s0`–`s8`. The [shared allocator](../compiler/asm.gd) assigns locals by scope and frequency, spilling the rest to fixed stack slots.
- [Arithmetic lowering](../compiler/la64_arith.gd) handles signed division/remainder, overflow checks, and binary64 operations. Checked multiplication verifies the high signed product matches the sign extension of the low half. Float-to-int checks range before conversion, and float comparisons preserve unordered NaN semantics.
- The [ELF emitter](../compiler/machine.gd) reserves two instructions each for cross-function jumps and global addresses: `PCADDU12I` computes the PC-relative upper part, followed by `JIRL` (4-byte instruction units) or `ADDI.D` (byte units) for the low offset. See the [LoongArch Architecture Reference Manual](https://loongson.github.io/LoongArch-Documentation/LoongArch-Vol1-EN.html) for encodings.

## Verification

`readelf` should report ELF64, `DYN`, machine `258`, flags `0x43` (v1, LP64D), and no `INTERP` or `DYNAMIC` segment, with code and writable segments separated on 64 KiB boundaries. The embedded runtime comes from the [rebuildable snapshot](seed.md#rebuilding-cross-architecture-runtimes). On Linux x86-64, the commands below require QEMU, and `--verify` also requires Z3:

```sh
python3 tools/check_targets.py --targets loongarch64-linux --backend native --bootstrap --verify --require-run
python3 tools/check_abi.py --target loongarch64-linux --backend native --require-run
```

The first command rebuilds an application and the compiler itself using the target compiler, compares outputs byte for byte, and tests verified build and replay. The second checks calling conventions and numeric behavior. QEMU runs verify semantics but do not measure Loongson hardware performance.
