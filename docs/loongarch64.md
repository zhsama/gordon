# LoongArch64 Linux 原生后端

`loongarch64-linux` 默认直接生成小端 LoongArch64 LP64D 可执行文件。编译器自行选指令、分配寄存器、编码并写入静态 PIE。应用通过 Linux 系统调用访问操作系统，无需目标机上的 libc 或动态加载器。

## 编译与运行

在构建好的源码目录中执行。前两条构建命令应得到逐字节相同的文件。Linux LoongArch64 主机可以直接运行程序，其他架构可以使用 QEMU。

```sh
src=examples/language/events.gd
bin/gordon build "$src" --target loongarch64-linux -o events-la
PATH= bin/gordonc --emit-loongarch64-elf "$src" -o events-la.elf
cmp events-la events-la.elf
readelf -hl events-la
qemu-loongarch64 ./events-la
```

要链接静态 musl，请用 `--target loongarch64-linux-musl`。驱动支持 LLVM 和 C 两条路径。`loongarch64-unknown-linux-musl` 是同一目标的别名。当前自建编码器只写可执行文件，未提供 LoongArch 文本汇编输出。

## 参数、寄存器与栈

[编码器](../compiler/la64_encode.gd)按 [LoongArch ELF ABI 2.01](https://loongson.github.io/LoongArch-Documentation/LoongArch-ELF-ABI-EN.html)保留线程指针 `r2` 与平台寄存器 `r21`。Gordon 的内部参数和返回值按 64 位字传递，浮点值跨函数边界时传原始位。程序使用的运行时入口也只传递字或指针。公开给其他语言的函数使用[独立的 C ABI 包装](interop.md)。

- 前八个参数用 `a0` 至 `a7`。其他参数由调用方放在栈上，递归度量按最后一个附加参数处理。函数调用时栈按 16 字节对齐。
- `fp` 指向入栈时的 `sp`，因此较大的函数也能直接定位第九个参数。栈帧保存旧 `fp`、返回地址以及实际使用的 `s0` 至 `s8`。局部变量由[共享分配器](../compiler/asm.gd)按作用域与使用频率分配，溢出后写到固定栈槽。
- [算术指令](../compiler/la64_arith.gd)实现带符号除余、溢出检查和双精度运算。乘法用有符号积的高半部核对低半部符号扩展。浮点转换到整数前检查范围，比较保留 NaN 的无序语义。
- [ELF 写出器](../compiler/machine.gd)为跨函数跳转和全局地址各留两个指令位置。先用 `PCADDU12I` 处理相对地址的高位，再由 `JIRL` 或 `ADDI.D` 处理低位。两条路径的单位分别是四字节指令和字节。编码可对照[龙芯架构参考手册](https://loongson.github.io/LoongArch-Documentation/LoongArch-Vol1-EN.html)。

## 复核

`readelf` 应显示 ELF64、`DYN`、机器号 258、标志 `0x43`（v1、LP64D），没有 `INTERP` 或 `DYNAMIC` 段。可写区和代码区按 64 KiB 边界隔开。运行时来自[可重建快照](seed.md#重建跨架构运行时)。以下命令在 Linux x86-64 上要求可用的 QEMU，证明步骤还需要 Z3。

```sh
python3 tools/check_targets.py --targets loongarch64-linux --backend native --bootstrap --verify --require-run
python3 tools/check_abi.py --target loongarch64-linux --backend native --require-run
```

第一项让目标编译器重新编译应用和自身，逐字节对照各输出，并检查已验证程序的构建与重放。第二项核对调用约定和数值行为。QEMU 测试不覆盖龙芯硬件的实际性能。
