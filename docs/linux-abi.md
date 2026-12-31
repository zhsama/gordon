# Linux 直出后端与调用约定

选用下列九个简短目标名时，`gordon build` 直接写出静态、位置无关的 ELF。构建不需要 Zig、系统汇编器、链接器或目标系统的 libc。使用 `--backend llvm` 或 `--backend c` 时，外部工具链负责优化和链接。需要链接到特定 libc 时请看[完整目标表](targets.md)。

## 同一份源码在不同机器上的表示

Gordon 的整数和浮点数各占 64 位。内部函数用一个 64 位字传递每个实参，浮点数保持原始位模式。32 位指针在进入这样的字时零扩展。下面列出从寄存器和栈中读取这些字的方式。栈偏移以被调函数刚刚取得控制权时的栈指针为起点。

| 目标 | 代码生成基线 | 参数与栈 | 返回值 |
| --- | --- | --- | --- |
| [`x86_64-linux`](backends.md) | x86-64，SSE2 | 使用[内部寄存器约定](../compiler/calls.gd)并在栈上传递多出的参数 | `rax` |
| [`aarch64-linux`](arm64.md) | AArch64，AAPCS64 | `x0..x7`，第九个字在栈偏移 0 | `x0` |
| `riscv32-linux` | RV32GC，ILP32D | 四对 `a0/a1` 至 `a6/a7`，第五个字在栈偏移 0 | `a0/a1` |
| [`riscv64-linux`](riscv64.md) | RV64GC，LP64D | `a0..a7`，第九个字在栈偏移 0 | `a0` |
| [`loongarch64-linux`](loongarch64.md) | LoongArch64，LP64D | `a0..a7`，第九个字在栈偏移 0 | `a0` |
| `powerpc64le-linux` | POWER8，ELFv2 小端 | `r3..r10`，第九个字在栈偏移 96 | `r3` |
| `s390x-linux` | IBM z10，大端 | `r2..r6`，第六个字在栈偏移 160 | `r2` |
| `i686-linux` | SysV i386，SSE2 | 全部参数从栈偏移 4 开始，紧接返回地址 | `edx:eax` |
| `armv7-linux` | ARMv7-A，A32，VFPv3-D16 | 前两个字用 `r0/r1` 和 `r2/r3`，第三个字在栈偏移 0 | `r0/r1` |

这是编译器内部的约定。对外给 C、Rust 或 Python 调用时，应该使用 [`gordon export`](interop.md) 生成的接口。内部函数可以有隐藏参数。例如自递归函数有 `decreases` 时，上一次度量值会随实参传入。实现按从左到右的顺序求值，先保存具有副作用的结果，再按目标 ABI 排列寄存器与栈槽。

## PowerPC64LE 和 s390x

[PowerPC64LE 编码器](../compiler/ppc64_encode.gd)按 [OpenPOWER ELFv2](https://openpowerfoundation.org/specifications/64bitelfabi/) 使用 `r1` 作为栈指针，`r31` 保存调用方的栈指针。栈帧预留 32 字节链接区和八个 8 字节参数槽。调用者用 `r12` 给运行时的全局入口提供函数地址。`r2` 指向共享的 TOC 基址，映像整体移动后相对偏移不变。[远跳转](../compiler/ppc64_link.gd)由计数寄存器 CTR 中转，可跨过普通相对分支的 32 MiB 范围。[系统调用](https://docs.kernel.org/arch/powerpc/syscall64-abi.html)通过 `sc` 进行。

[s390x 编码器](../compiler/s390x_encode.gd)按 [IBM s390x ELF ABI](https://ibm.github.io/s390x-abi/lzsabi_s390x.pdf) 保存 `r6..r15`。`r6` 既传递第五个字又必须恢复。调用前对齐到 8 字节，五个寄存器实参只占 40 字节，不能舍掉下一槽。`r13` 记录传入的栈指针，因而临时值入栈时固定槽的基址不变。[分支和寻址](../compiler/s390x_link.gd)的位移单位是半字。ELF 头、指令和字符串长度都使用大端，字符串内容仍按原始字节顺序存放。

## 三种 32 位目标

- [i686](../compiler/x32_encode.gd) 在 XMM 寄存器低 64 位中保存表达式结果。所有 XMM 寄存器均可能被调用覆盖，跨调用存活的局部变量放到栈上。遵循 [Intel386 System V ABI](https://www.uclibc.org/docs/psABI-i386.pdf) 的调用点对齐，`call` 前栈指针是 16 的倍数。
- [ARMv7](../compiler/a32_encode.gd) 使用 [AAPCS32](https://github.com/ARM-software/abi-aa/blob/main/aapcs32/aapcs32.rst) 的成对核心寄存器传递 64 位整数，`d8..d15` 可保存跨调用的局部变量，保持 8 字节栈对齐。[ELF 标志](https://github.com/ARM-software/abi-aa/blob/main/aaelf32/aaelf32.rst) 表明使用 EABI5 硬浮点。无需 NEON 或硬件整数除法。超出近跳转范围时，[链接代码](../compiler/elf32.gd)通过 `MOVW`、`MOVT` 和 PC 计算目标地址，再间接跳转。
- [RV32](../compiler/rv32_encode.gd) 按 [RISC-V 调用约定](https://riscv-non-isa.github.io/riscv-elf-psabi-doc/#risc-v-calling-conventions)把每个 64 位字的低半部放在编号较小的寄存器中。`s2..s11` 构成五对跨调用保存的局部变量寄存器。`s0` 保存入栈时的栈指针，调用时栈按 16 字节对齐。浮点运算通过对齐的临时槽在整数寄存器对与 D 扩展寄存器之间传递位模式。
- 三者都要在窄寄存器上处理完整的 [64 位算术](language.md#运算与求值顺序)。[运行时](../runtime/direct.c)为有符号除法、取余、带检查的乘法、乘法范围测试和两种数值转换提供六个入口。32 位运行时需要 `statx` 和 `clock_gettime64`，建议 Linux 5.1 以上。过大的数组会被拒绝，程序能获得的内存还受进程地址空间限制。

## 在 Linux x86-64 上复查

从已构建的仓库根目录运行。前两条命令调用同一个编译器。`cmp` 逐字节核对输出。最后两条测试需要相应的 QEMU 用户态运行器，验证还需要 Z3。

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

[自举检查](../tools/check_targets.py)分别让主机编译器与目标编译器生成应用和编译器本身，比较它们的输出。[直出回归测试](../tests/test_direct.py)另外检查文件段权限、宽栈、全局量、浮点无序比较、区域回收和文件操作。模拟器测试能发现可观察行为的差异，无法给出实际硬件上的性能保证。
