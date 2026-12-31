# RV64GC Linux 原生后端

使用 `--backend native --target riscv64-linux` 可直接得到小端 RV64GC、LP64D 的静态 PIE。Gordon 自行编码指令、回填地址并写入 ELF，无需外部汇编器、链接器或 libc。简短目标名 `riscv64-linux` 在交叉编译时也默认直出，指定 `--backend llvm` 可改用 LLVM。

32 位 RISC-V 使用 `--target riscv32-linux`。它也能直接写出静态 PIE，使用 ELF32、ILP32D 和[成对寄存器](linux-abi.md#三种-32-位目标)。下面的汇编输出和寄存器说明只适用于 RV64。

## 构建与运行

在已构建的源码树根目录执行。第二次构建用空 `PATH` 直接调用编译器。`cmp` 应无输出，表明两个文件逐字节相同。`readelf` 和 QEMU 只用于检查和运行。

```sh
src=examples/language/events.gd
./gordon build --backend native --target riscv64-linux "$src" -o events-rv
PATH= bin/gordonc --emit-riscv64-elf "$src" -o events-rv.elf
cmp events-rv events-rv.elf
readelf -hl events-rv
qemu-riscv64 ./events-rv
```

应看到 `RISC-V`、`DYN`、入口 `0x100` 和 `Flags: 0x5, RVC, double-float ABI`，没有 `INTERP` 或 `DYNAMIC` 段。程序输出五行，从 `waiting` 到 `rounds 3`。在兼容的 RV64GC Linux 实机上可直接运行 `./events-rv`。

[目标表](../tools/gordon/targets.py)把 `riscv64-linux-musl` 和 `riscv64-linux-gnu` 都映射到 `--emit-riscv64`。此选项只写汇编，驱动还会调用工具链编译[公共运行时](../runtime/llvm.c)并链接。下面先用 [Zig](toolchain.md) 手动生成静态 musl 程序，再演示驱动的两种目标。

```sh
src=examples/language/events.gd
bin/gordonc --emit-riscv64 "$src" -o events-rv.s
zig cc -target riscv64-linux-musl -static -O2 events-rv.s runtime/llvm.c -lm -o rv-static
qemu-riscv64 ./rv-static
./gordon build --backend native --target riscv64-linux-musl "$src" -o rv-musl
./gordon build --backend native --target riscv64-linux-gnu "$src" -o rv-gnu
```

`rv-gnu` 动态链接 glibc。用 QEMU 执行时，`-L` 应指向含 `/lib/ld-linux-riscv64-lp64d.so.1` 和目标库的根目录。直出和静态 musl 程序无需该目录。

## 从类型树到机器码

[编译器入口](../compiler/main.gd)对两条路径都执行 `optimize(true)`，共享[栈帧和寄存器分配](../compiler/asm.gd)、[表达式求值](../compiler/asm_expr.gd)和[控制流](../compiler/asm_control.gd)。[指令分发](../compiler/asm_ops.gd)在直出时调用 [RV64 编码器](../compiler/rv64_encode.gd)和[算术编码器](../compiler/rv64_arith.gd)，在文本路径调用 [riscv64.gd](../compiler/riscv64.gd) 和 [riscv64_math.gd](../compiler/riscv64_math.gd)。

直出编码器将操作码、寄存器号和立即数拼成小端 32 位标量指令。内嵌运行时还使用压缩指令，调用其中的函数时需支持只按 2 字节对齐的目标地址。ELF 的 `e_flags = 5` 同时标明 RVC 和双精度浮点 ABI，见 [RISC-V psABI](https://riscv-non-isa.github.io/riscv-elf-psabi-doc/)。

| 操作 | 直出指令及边界 |
| --- | --- |
| 常量 | 有符号 12 位用 `ADDI`，有符号 32 位用 `LUI` 并按需接 `ADDIW`，更宽的常量递归构造高位，再用 `SLLI` 和 `ADDI` 拼接。低 12 位按有符号数解释 |
| 大偏移 | `LD/SD` 的字节偏移范围是 `[-2048, 2047]`。超出时用 `t2` 构造高位并加上基址，访存指令仍带有符号低 12 位。例如偏移 2048 拆成 4096 和 −2048。即使 `t0` 和 `t1` 同时用作数据与基址，也不会覆盖它们 |
| 数组 | 跳过 8 字节长度后按元素宽度寻址。`buf` 和 `vec32` 用 `LBU`、`LWU` 零扩展，八字节元素用 `LD`。下标写入先检查边界并保存目标地址，再求右值 |
| 整数 | `DIV/REM` 前检查零除数。检查乘法溢出时比较 `MULH` 与低半积的符号扩展。带检查的加减法用有符号比较和 `XOR` 检测溢出 |
| 浮点 | `FMV.D.X`、`FMV.X.D` 原样搬移位型，取负只翻转符号位。算术和整数转浮点显式选最近偶数舍入。转整数先检查有序区间 `[-2^63, 2^63)`，再用 `FCVT.L.D` 向零取整 |

立即数和浮点指令语义见 RISC-V 官方的 [RV64I](https://docs.riscv.org/reference/isa/v20260120/unpriv/rv64.html) 和 [D 扩展](https://docs.riscv.org/reference/isa/v20260120/unpriv/d-st-ext.html)规范。

## 分支、地址和映像

[条件分支](https://docs.riscv.org/reference/isa/v20260120/unpriv/rv32.html)的 B 型位移以 2 字节为单位，范围是 −4096 到 4094 字节。后端只用它跳过相邻的失败路径或无条件跳转。跨基本块的跳转可以越过大于 1 MiB 的循环体，不受单条 `JAL` 的范围限制。

- 直出时，跳转和调用都预留 8 字节。`AUIPC` 在 `t1` 中形成 PC 相对基址，`JALR` 补上低位。调用把返回地址写入 `ra`，普通跳转指定 `x0` 丢弃返回地址。字符串和全局变量地址用 `AUIPC + ADDI`。两种指令对的位移都从 `AUIPC` 的地址算起，计算高位前要减去带符号的低 12 位。
- 文本汇编用 `tail`、`call` 和 `lla`，由外部工具链展开伪指令并处理重定位。

[映像生成器](../compiler/machine.gd)记录待解析的函数、标签、字符串和全局槽位引用，地址确定后在原位回填。编译器已嵌入[预构建运行时](../runtime/linux.json)，[Linux 平台层](../runtime/direct.c)通过 `a7` 传系统调用号并执行 `ecall`。[重新生成或核对这份运行时映像](../runtime/freeze.py)需要 Zig，直出程序时直接复用映像。

[ELF 头](../compiler/elf.gd)描述两个按 64 KiB 对齐的加载段。可读可执行段存放运行时、程序和字符串。可读写段由内核清零，前 128 字节留给运行时，其后是全局槽位。直出映像的虚拟地址范围必须小于 1 GiB，计算时包括对齐和零填充区。

## 调用约定和栈帧

Gordon 和运行时之间传递 64 位字或指针。`f64` 参数和返回值传原始位型，计算时才使用 `ft0`、`ft1`。直接调用接收 C `double` 的函数还需遵循 LP64D 的浮点参数分类。

- `a0` 至 `a7` 传前八个字，结果在 `a0`，`void` 正常返回零。实参从左到右求值，必要时先暂存再装入寄存器。可执行的 `decreases` 在末尾追加上次的度量，首次传入 64 位全一的值。
- `s0` 指向入口 `sp`，第九个字在 `0(s0)`，后续每个字占 8 字节。旧 `s0` 在 `-16(s0)`，返回地址 `ra` 在 `-8(s0)`。退出时直接从 `s0` 恢复到帧记录，大帧也不需要重新构造帧大小。
- [局部变量按循环深度加权](backends.md#共享寄存器和栈槽)，优先分配 `s1` 至 `s11`，被调用方按需保存和恢复这些寄存器。固定帧从低地址到高地址依次为寄存器保存区、结果槽、参数和局部槽、对齐填充、帧记录。调用暂存区和每个活动 `arena` 的 16 字节标记在固定帧下方。栈指针始终按 16 字节对齐。

## 验证范围

在 x86-64 Linux 上用 `qemu-riscv64` 执行了直出 ELF、musl 和 glibc 程序，三种目标各通过 7 组 [ABI 用例](../tools/check_abi.py)。直出的 RV64 编译器重编自身，结果逐字节相同。未在 RV64 实机上运行。

[直出测试](../tests/test_direct.py)覆盖超过 1 MiB 的循环、超过 32 KiB 的活跃局部槽和全局寻址。[汇编测试](../tests/test_riscv64.py)还检查求值顺序、浮点边界和自举。独立编码测试中，1184 组编码与 Zig 0.17.1 汇编结果逐字节相同。另用相距 1 GiB 的稀疏映射测试了双向跳转和调用，以及只按 2 字节对齐的入口。该间距只用于测试编码器。

在 x86-64 Linux 上复跑直出测试。`--require-run` 会在缺少目标执行器时报错，避免误把格式检查当成运行通过。

```sh
python3 -B -m unittest discover -s tests -p test_direct.py -v
python3 tools/check_abi.py --backend native --target riscv64-linux --require-run
```
