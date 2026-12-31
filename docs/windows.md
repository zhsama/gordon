# 生成 Windows 控制台程序

`x86_64-windows` 和 `aarch64-windows` 默认使用 Gordon 自建后端。编译器直接写出 PE32+ 可执行文件。生成的程序使用 Windows 自带的 `KERNEL32.dll` 和 `SHELL32.dll`，无需单独分发运行库、Zig 或 Python。项目管理与 LSP 使用的 Python 属于开发工具。

## 构建与检查

在已构建的源码目录里，以下两条命令都不需要外部汇编器、链接器或 Windows SDK。

```sh
gordon build examples/language/events.gd --target x86_64-windows -o events-x64.exe
gordon build examples/language/events.gd --target aarch64-windows -o events-arm64.exe
```

低层编译器选项分别是 `gordonc --emit-x86_64-pe` 和 `gordonc --emit-arm64-pe`。要在 Windows 上用现有编译器重建它自己，请在解压后的工具链中执行 `gordon bootstrap`。使用新文件名保存结果，系统可能会锁定正在运行的程序。

需要 LLVM 优化时请选 `--backend llvm`。要检查自建后端输出的汇编并独立链接，可执行以下两步。后一条在 Linux 交叉构建时需要 Zig。

```sh
gordon build examples/language/events.gd --emit-x86_64-windows -o events.s
gordon link events.s --target x86_64-windows -o via-asm.exe
```

## 调用与栈帧

内部调用把每个值放在一个 64 位字里，包括浮点数的原始位和递归终止性检查参数。对外部语言公开函数时，请用 [C ABI 导出](interop.md)生成签名和包装函数。

- [x64 编码器](../compiler/x64_encode.gd)使用 RCX、RDX、R8、R9 传递前四个字，调用方留出 32 字节供被调用函数保存参数。大帧先逐页探测，再调整 RSP。RBP 指向固定帧，计算表达式时可以临时改变栈深度。参见微软的 [x64 调用约定](https://learn.microsoft.com/en-us/cpp/build/x64-calling-convention?view=msvc-170)和[展开信息](https://learn.microsoft.com/en-us/cpp/build/exception-handling-x64?view=msvc-170)。
- [ARM64 编码器](../compiler/a64_frame.gd)用 x0 至 x7 传递前八个字，不使用平台保留的 x18。x29 指向保存的帧记录。超过单条展开记录长度的函数按指令边界分段，保持尾声完整。参见微软的 [ARM64 调用约定](https://learn.microsoft.com/en-us/cpp/build/arm64-windows-abi-conventions?view=msvc-170)和[展开信息](https://learn.microsoft.com/en-us/cpp/build/arm64-exception-handling?view=msvc-170)。
- 两种架构均在调用点保持 16 字节栈对齐。程序使用宽字符命令行与文件路径，语言层以 UTF-8 表示路径。标准输入输出按字节读写。

## 从运行时源码重建

[Windows 启动代码](../runtime/windows.c)复用公共的标量运算、分配和 I/O 接口。[重建脚本](../runtime/windows.py)使用固定 Zig 0.17.1 生成两种架构的运行时，保存到 [windows.json](../runtime/windows.json)。从种子构建时只需校验源码摘要、文件布局和符号。要自行核对快照与源码是否一致，请在 Linux x86-64 上执行以下命令。

```sh
python3 runtime/windows.py --check
```

维护者修改运行时后用 `--update` 重新生成快照，再执行 `./build.py`。[PE 写出器](../compiler/pe.gd)按[微软 PE 格式](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format)分开安排指令、只读数据和零初始化的变量，合并运行时和用户函数的展开表。文件按 512 字节对齐，内存按 4096 字节对齐。ARM64 页相对寻址使用装载后的地址。

[回归测试](../tests/test_pe.py)核对节边界和完整展开范围。在 Linux 上可为 `GORDON_WINE` 和 `GORDON_WINE_ARM64` 分别指定两个架构的 Wine 入口，再运行回归测试或[平台矩阵](targets.md#如何复查)（平台矩阵中也可用 `--wine`、`--wine-arm64` 或 `--runner` 显式覆盖）。本次使用 Wine 10.0（x64）及 QEMU + Wine 10.0（ARM64）运行了原生直出、统一安装器、中文路径与多包工作区、LSP、Z3 验证回放，并以 Windows Clang 23.1.8 在双架构跑通了 `--backend llvm`/`--backend c` 与三后端自举。Wine 与 QEMU 属于兼容/模拟环境，不等同于原生 Windows 真机（未在 Windows 真机测试 NTFS 重解析点/文件锁语义、Defender/SmartScreen 或原生控制台）。另据实测，在 Wine 10.0 下 x64 `zig.exe cc` 独立调用自身即因缓存与系统库查询报错（属 Wine 兼容层限制，不代表真机 Windows 行为），ARM64 侧未测 Zig。
