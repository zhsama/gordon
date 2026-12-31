# AArch64 原生后端

要直接生成 AArch64 Linux 可执行文件，选 `--backend native --target aarch64-linux`。简短目标名 `aarch64-linux` 在交叉编译时也默认直出，指定 `--backend llvm` 可改用 LLVM。[目标表](../tools/gordan/targets.py)按完整目标名选择输出方式。

| `native` 目标 | `gordanc` 选项 | 生成方式 |
| --- | --- | --- |
| `aarch64-linux` | `--emit-arm64-elf` | Gordan 编码指令、回填地址并写静态 PIE，无需外部汇编器、链接器或 libc |
| `aarch64-linux-musl`、`aarch64-linux-gnu` | `--emit-arm64` | Gordan 输出 Linux 汇编，工具链分别链接静态 musl 或动态 glibc |
| `aarch64-windows` | `--emit-arm64-pe` | Gordan 编码指令，生成 [ARM64 PE32+](windows.md) 和栈展开表，无需外部链接器 |
| `aarch64-macos` | `--emit-arm64-macho` | Gordan 直接生成 [ARM64 Mach-O](macos.md) 和 ad hoc 签名 |

## 构建与运行

在已构建的源码树根目录执行。第二次构建用空 `PATH` 直接调用编译器。`cmp` 应无输出，表明两个文件逐字节相同。`readelf` 和 QEMU 仅用于检查和运行。

```sh
src=examples/language/events.gd
./gordan build --backend native --target aarch64-linux "$src" -o events-arm
PATH= bin/gordanc --emit-arm64-elf "$src" -o events-arm.elf
cmp events-arm events-arm.elf
readelf -hl events-arm
qemu-aarch64 ./events-arm
```

应看到 `AArch64`、`DYN`、入口 `0x100`，没有 `INTERP` 或 `DYNAMIC` 段。程序输出五行，从 `waiting` 到 `rounds 3`。在 AArch64 Linux 实机上可直接运行 `./events-arm`。

`--emit-arm64` 只写汇编。下面先用 [Zig](toolchain.md) 编译[公共运行时](../runtime/llvm.c)并链接静态 musl 程序，再演示如何让驱动完成汇编和链接。

```sh
src=examples/language/events.gd
bin/gordanc --emit-arm64 "$src" -o events-arm.s
zig cc -target aarch64-linux-musl -static -O2 events-arm.s runtime/llvm.c -lm -o arm-static
qemu-aarch64 ./arm-static
./gordan build --backend native --target aarch64-linux-musl "$src" -o arm-musl
./gordan build --backend native --target aarch64-linux-gnu "$src" -o arm-gnu
```

运行 `arm-gnu` 需要目标 glibc 和 `/lib/ld-linux-aarch64.so.1`。在 QEMU 下用 `-L` 指向含该路径的目标根目录。Windows 默认直出，也可用 `--emit-arm64-windows` 单独查看汇编。macOS 同样默认直出，用 `--emit-arm64-macos` 可单独查看平台汇编。

```sh
src=examples/language/events.gd
./gordan build --backend native --target aarch64-windows "$src" -o events-arm.exe
./gordan build --backend native --target aarch64-macos "$src" -o events-mac
file events-arm.exe events-mac
```

## Linux 机器码与 ELF

[编译器入口](../compiler/main.gd)对这些目标执行 `optimize(true)`。机器码和文本汇编共用[寄存器分配](../compiler/asm.gd)、[表达式求值](../compiler/asm_expr.gd)和[控制流](../compiler/asm_control.gd)。[指令分发](../compiler/asm_ops.gd)在直出时调用 [A64 编码器](../compiler/a64_encode.gd)和[算术编码器](../compiler/a64_arith.gd)，直接写入小端 32 位指令字。文本路径使用 [arm64.gd](../compiler/arm64.gd) 和 [arm64_math.gd](../compiler/arm64_math.gd)。

- 构造常量时，用 `MOVZ` 或 `MOVN` 初始化寄存器，再用 `MOVK` 按 16 位补齐。64 位槽位优先用 `LDR/STR` 的 8 字节缩放偏移（0 到 32760），也可用 `LDUR/STUR` 的有符号字节偏移（−256 到 255）。大偏移或无法缩放的偏移放入 `x16`，与操作数冲突时改用 `x15`。调整栈指针时，绝对值不超过 `0xffffff` 的位移可拆为高、低两段 `ADD/SUB` 立即数。
- 条件分支 `B.cond` 只跨过相邻的跳转或失败路径。每个普通跳转或调用预留 12 字节，位移在 `[-128 MiB, 128 MiB)` 内用 `B/BL` 加两条 `NOP`，超出则用 `ADRP`、`ADD` 在 `x17` 中形成地址，再用 `BR/BLR` 实现**远跳转或调用**。全局变量和字符串地址只需前两条指令。页差以 `ADRP` 自身所在的 4 KiB 页为准，见 [Arm ELF64 重定位规范](https://github.com/ARM-software/abi-aa/blob/main/aaelf64/aaelf64.rst)。
- **整数除法**在 `SDIV` 前检查零除数，余数用 `MSUB` 计算。检查乘法溢出时，`SMULH` 的结果须等于低半积的符号扩展。浮点算术规范化 NaN，按位转换和取负保留载荷。`FCVTZS` 前先检查有序区间 `[-2^63, 2^63)`。
- **数组访问**跳过 8 字节长度，按 1、4 或 8 字节寻址。`buf` 和 `vec32` 分别用 `ldrb w0, [x0, #8]` 和 `ldr w0, [x0, #8]` 零扩展。下标写入先检查边界并保存目标地址，再求右值。

对能证明各次迭代互不干扰的[数组循环](vectorization.md)，ELF、PE 和 Mach-O 直出路径使用 [NEON](../compiler/neon.gd)。每批处理 2 个 64 位数或 4 个 32 位数。[数组读写](../compiler/neon_data.gd)精确访问这一批的宽度，短尾交给原循环。[双字整数乘法](../compiler/neon_arith.gd)利用 32 位交叉乘积构造结果的低 64 位。浮点运算按源码逐次舍入。按 [AAPCS64](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst) 和 [Windows ARM64 约定](https://learn.microsoft.com/en-us/cpp/build/arm64-windows-abi-conventions?view=msvc-170)，生成的循环仅使用调用者保存的向量寄存器，避开 `v8..v15`，并预留 `v28..v31` 作临时值和 NaN 常量。需要超过 20 个向量值寄存器时退回标量循环。

[连续求和和字节计数](../compiler/neon_reduce.gd)与 Linux x86-64 后端共用[循环识别规则](../compiler/reductions.gd)。NEON 内核每轮读 32 字节，先把字节和 32 位无符号值扩宽，再用 64 位累加器求和。匹配计数把相等掩码解释为 0 或 −1，归并后取负得到命中次数。只有整个范围都有效才进入向量循环。原循环处理尾部，保留调用方可见的最终游标。可用 `gordan build bench/scan/main.gd --target aarch64-linux --stats -o build/scan-arm` 检查 `vector_loops`。

[NEON 查找](../compiler/neon_search.gd)每轮比较 16 字节。它可以筛选一个字节、联合筛选两个偏移位置的字节，或比较两组相同宽度的连续元素。运行时先检查两个区间是否都能读取，再定位首个候选。短尾部和可能触发副作用的后续条件仍由原循环处理。详见[查找规则与回退条件](vectorization.md#读懂编译统计)。

[映像生成器](../compiler/machine.gd)把尚未解析的引用串在输出缓冲区里，确定函数、标签、字符串和全局槽位地址后逐一回填。编译器已嵌入[预构建运行时](../runtime/linux.json)，其 [Linux 平台层](../runtime/direct.c)用 `x8` 指定系统调用号并执行 `svc #0`。[重新生成或核对这份运行时映像](../runtime/freeze.py)需要 Zig，直出程序时直接复用映像。

[ELF 头](../compiler/elf.gd)描述两个按 64 KiB 对齐的加载段。运行时、标量代码和字符串在可读可执行段，128 字节运行时状态区和全局槽位在内核清零的可读写段。直出映像的虚拟地址范围必须小于 1 GiB，计算时包括对齐和零填充区。

## 调用和栈帧

Gordan 按 [AAPCS64](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst) 的整数或指针规则传递每个 64 位字。引用传地址，`f64` 传原始位型，不能据此直接调用接收 C `double` 的函数。`x0` 至 `x7` 传前八个字，第九个从调用时的 `[sp]` 开始。结果在 `x0`，`void` 正常返回零。`d0`、`d1` 用于浮点运算。

实参从左到右求值，必要时先暂存再装入参数寄存器。可执行的 `decreases` 在末尾追加上次的度量，初次传入 64 位全一的值。有八个显式参数时，度量就是第一个栈参数。[局部变量按循环深度加权](backends.md#共享寄存器和栈槽)，优先使用被调用方保存的 `x19` 至 `x28`。栈指针始终按 16 字节对齐。

| 位置 | Linux | Windows 和 macOS |
| --- | --- | --- |
| `x29` 指向的帧记录 | 固定帧低端，依次为旧 `x29`、`x30` | 紧贴入口 `sp` 下方，同样保存旧 `x29`、`x30` |
| 第九个字 | `[x29 + 固定帧大小]` | `[x29, #16]` |
| 其他固定槽位 | 从帧记录向高地址排列保存的寄存器、结果、参数和局部槽 | 从帧底向高地址排列结果、参数和局部槽，成对保存的寄存器在帧记录下方 |

Linux 直出时，小于 512 字节的帧用带写回的 `STP/LDP` 保存和恢复帧记录。帧大小达到 512 字节时，恢复所需的正偏移已无法编码，须单独调整 `sp`。

临时参数区和每个活动 `arena` 的 16 字节标记在固定帧下方。跨层退出恢复所离开的最外层标记。`continue` 执行回边检查，`break` 跳过检查。`modifies` 在入口检查别名，`old` 快照保留到后置条件检查完毕。没有待处理的 `ensures`、`modifies` 和内层区域时，直接尾递归可以复用帧。只有引用实参的来源允许时，才在回跳前回收函数区域。

## Windows 与 Darwin 汇编

两条路径都不使用平台保留的 `x18`，先建立帧链，再分配固定槽位。固定槽位和调用暂存区每下移 4 KiB 都写一次新栈顶，余下不足一页也写一次，避免嵌套求值时跳过保护页。参见 [Windows ARM64 栈约定](https://learn.microsoft.com/en-us/cpp/build/arm64-windows-abi-conventions?view=msvc-170#stack) 和 [Apple ARM64 ABI](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms)。

- **Windows** 对外定义 `gd_entry`，全局变量放在 `.bss`，字符串放在 `.rdata`。`ADRP` 与 `ADD` 使用 [COFF 页重定位](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format)。`.seh_*` 描述序言和尾声，生成 `.pdata` 和完整的 `.xdata`。即使没有局部寄存器对，也用带展开注解的 `NOP` 保留从帧指针恢复动态栈的[展开信息](https://learn.microsoft.com/en-us/cpp/build/arm64-exception-handling?view=msvc-170)。
- **macOS** 对外定义 `_gd_entry`，使用 `__DATA,__bss` 和 `__TEXT,__const`。地址使用 [`@PAGE` 和 `@PAGEOFF`](https://github.com/apple-oss-distributions/cctools/blob/main/include/mach-o/arm64/reloc.h)，汇编路径用 `.cfi_*` 描述 DWARF 帧展开规则。直出路径保留帧指针链。

## 验证范围

在 x86-64 Linux 上用 `qemu-aarch64` 执行了直出 ELF、musl 和 glibc 程序，三种目标各通过 7 组 [ABI 用例](../tools/check_abi.py)。直出的 AArch64 编译器重编自身，结果逐字节相同。[直出测试](../tests/test_direct.py)覆盖超过 1 MiB 的循环和超过 32 KiB 的活跃局部槽，[Linux 汇编测试](../tests/test_arm64.py)还覆盖隐式第九个参数和尾递归。独立编码测试中，1126 组编码与 Zig 0.17.1 的汇编结果一致，间隔 1 GiB 的稀疏映射验证了双向远跳转和调用。这个间距只用于测试编码器。

[平台测试](../tests/test_arm_platforms.py)检查 Windows 和 macOS 的重定位、栈探测和展开记录。Windows ARM64 的 PE 程序另经 QEMU 和 ARM64 Wine 执行，通过同样的 7 组用例。macOS 只做了交叉链接和静态检查，Linux 上复用指令流的测试不执行 Mach-O。未在上述平台的 ARM64 实机上验证，系统展开器和保护页异常行为仍待实机核验。

在 x86-64 Linux 上复跑直出测试。`--require-run` 会在缺少目标执行器时报错，避免误把格式检查当成运行通过。

```sh
python3 -B -m unittest discover -s tests -p test_direct.py -v
python3 tools/check_abi.py --backend native --target aarch64-linux --require-run
```
