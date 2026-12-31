# 用已安装的编译器自举

保留完整的发布包或已构建的工具链目录。在任意目录运行以下命令，需要 Python 3.11 以上和一个允许执行程序的临时目录。安装目录可以只读，无需 Git。

```sh
gordon bootstrap
gordon bootstrap --backend c -o ./gordonc-new
gordon bootstrap --backend llvm
```

默认只报告主机、后端、相同的两个阶段和 SHA-256。要保存编译器，用 `-o` 指定新文件的完整名称，Windows 上写作 `-o .\gordonc-new.exe`。父目录须已存在，文件系统须支持硬链接。检查全部通过后才原子创建文件。已有文件、符号链接、项目清单、锁文件、`.gd` 源码和 `target/gordon` 下的路径都会被拒绝。

## 选择主机后端

`--backend auto` 沿用 `gordon targets` 的主机默认值。[九种 Linux 目标架构](linux-abi.md)直接生成原生 ELF，Windows x64、ARM64 直接生成 PE，macOS x86-64、ARM64 直接生成 Mach-O。这些主机执行默认自举时无需 C 编译器。

- `native` 在上述九种 Linux 主机上直接写出 ELF。在 [Windows](windows.md) 上直接写出 PE32+。在 [macOS](macos.md) 的 x86-64、ARM64 上直接写出 Mach-O。
- `llvm` 使用 Clang，可用 `GORDON_CLANG` 指定。Windows 上选用支持 MinGW 的驱动。
- `c` 使用 C11 编译器，可用 `GORDON_CC` 指定。原生汇编路径也使用这个驱动。

缺少相应驱动时可先[安装托管 Zig](toolchain.md)，或设置 `GORDON_ZIG`。自举不会下载工具。不同后端或工具链生成的摘要可能不同。

## 检查什么

1. 使用安装目录的 `bin/gordonc`（可由 `GORDONC` 指定），按 [build.py](../build.py) 的 `RELEASE_INPUTS["compiler"]` 清单和 `build/runtime.gd` 生成 stage1。未列入清单的本地模块不会参与编译。
2. 用 stage1 编译同一组源码生成 stage2。若两者逐字节不同，再用 stage2 生成 stage3。最后两个阶段仍不一致就失败。
3. 用最后一阶段编译一个读取参数并计算乘积的小程序，运行并检查退出状态和输出。若发现编译器或源码在构建中发生变化，也会停止。

这项检查依赖可信的安装包和编译工具。要从种子构建第一个编译器，或在修改汇编运行时后重新生成常量，在支持的主机上运行 [`python3 build.py`](seed.md)。Windows 使用 `python build.py`。
