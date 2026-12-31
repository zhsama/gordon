# 从源码构建第一个编译器

在源码根目录运行 `python3 build.py`。Windows 使用 `python build.py`。不需要已有的 `gordon`、`gordonc` 或 `build/runtime.gd`。脚本会用 Python 3.11+ 将编译器自身的源码翻译成 GNU C11，生成本机的种子编译器。随后三次编译都由 Gordon 自己完成。三个本机可执行文件的格式必须正确，内容必须逐字节相同，才会更新 `bin/`。

| 主机 | 本机产物 | 建议的种子编译器 |
| --- | --- | --- |
| Linux x86-64、AArch64、RV32、RV64、LoongArch64、PowerPC64LE、s390x、i686、ARMv7 | ELF | GCC、Clang 或 Zig。RV32 主机请自备本机 GNU C11 编译器 |
| Windows x64、ARM64 | PE32+ | LLVM-MinGW 或 Zig |
| macOS x86-64、ARM64 | Mach-O | Apple Clang 或 Zig |

`CC` 可指定一个可执行文件的路径，不附带参数。未设置时遵循[本机 C 驱动的选择规则](targets.md#选择外部工具)，支持 `GORDON_CC`、`GORDON_ZIG`、系统 `cc` 和已安装的 Zig。使用本机驱动时需安装目标系统开发头文件及链接器。Windows 使用 MinGW 接口，要求 `shell32`，普通 MSVC 驱动不能处理种子所需的 GNU 扩展。命令行路径含空格时依照 shell 规则加引号。全部步骤离线运行，Python 无需额外包。

Linux x86-64 有 GNU binutils 时默认重新汇编运行时。缺少这些工具或在其他主机上构建时，改用随源码提供的 [x86.json](../runtime/x86.json)。可以显式使用 `python3 build.py --frozen-x86`。这个快照只提供目标运行时的机器码、分段、入口和重定位表，不含编译器。脚本先校验汇编输入及生成器摘要，再校验布局和引用。源码树需要保留 LF 换行。

## 单独复现种子

在 Linux x86-64 上，用以下步骤检查第一阶段。没有 GNU binutils 时为 `runtime/embed.py` 添加 `--frozen-x86`。`bootstrap/seed.h` 提供运行时函数，Windows 的宽字符参数和文件操作在 [seed_windows.h](../bootstrap/seed_windows.h) 中。
```sh
mkdir -p build
python3 runtime/embed.py build/runtime.gd
python3 bootstrap/seed.py compiler/*.gd build/runtime.gd > build/seed.c
gcc -std=gnu11 -O1 -ffp-contract=off -fno-fast-math -Ibootstrap build/seed.c -lm -o build/stage0
build/stage0 --check compiler/*.gd build/runtime.gd
```

`runtime/embed.py` 把汇编运行时的机器码和入口偏移写成 Gordon 常量。翻译器按字节保留 `RT_IMAGE`，包括内嵌的零字节。编译器生成目标程序时才使用这份机器码。生成文件还包含字面量使用的十进制舍入函数，以及可按需编译进用户程序的浮点输入输出源码。

## 重建跨架构运行时

在 Linux x86-64 上用 `python3 runtime/x86.py --check` 重新组装并对照快照，修改汇编后用 `--update` 刷新。快照可用 GNU binutils 2.44 复现。仓库还带有 [linux.json](../runtime/linux.json)。它包含 AArch64、RV32、RV64、LoongArch64、PowerPC64LE、s390x、i686 和 ARMv7 的机器码、入口和符号偏移。八份镜像都来自 [direct.c](../runtime/direct.c)、[链接脚本](../runtime/direct.ld)和公共运行时代码。普通构建校验输入源码摘要，将快照作为受信任的构建输入。摘要检测源码和快照是否过期，不能证明镜像的来源。三个 ELF32 模板还静态链接了 Zig 0.17.1 的部分 compiler-rt 算术辅助函数，随包提供 [Zig 许可文本](../runtime/LICENSE-Zig)。

要独立核对镜像，使用固定的 Zig 0.17.1。以下步骤在仓库根目录运行。已安装相同版本时省略首行。

```sh
bin/gordon toolchain install zig
python3 runtime/freeze.py --check
```

`--check` 从源码构建八份镜像，检查 ELF 布局、入口、符号和重定位，再与仓库中整个文件逐字节比较。修改 [freeze.py](../runtime/freeze.py) 的 `SOURCES` 中列出的输入后，用 `python3 runtime/freeze.py --update` 重新生成快照，再运行 `./build.py`。日常生成用户程序或用已安装的编译器自举都不会执行这个步骤。

[Windows PE 运行时](windows.md#从运行时源码重建)、[macOS Mach-O 运行时](macos.md#重建与复核)和 [WebAssembly 的两份运行时](wasm.md#重建与复核)也有独立的源码摘要和快照。用 `python3 runtime/windows.py --check`、`python3 runtime/macos.py --check` 和 `python3 runtime/wasm.py --check` 核对。修改共用的 C 头文件或 `llvm.c` 后要重建 Linux、Windows、macOS 和 WebAssembly 快照。

## 检查其他主机

`python3 tools/check_seed.py --all` 用 Zig 把种子编译到每种主机，配有运行器时用该主机真正执行种子和下一阶段。它对照本机编译器为同一目标生成的参考文件，并运行浮点常量和应用用例。使用 `--target armv7-linux i686-linux --require-run` 可让缺少运行器成为错误。GNU C 种子、机器码直出和安装后的 [`gordon bootstrap`](bootstrap.md) 是三个可分别检查的环节。

已通过 Linux x86-64 本机、异构 Linux 的 QEMU 以及两种 Windows 的 Wine 测试，包含 ARM64 Windows 的 QEMU。Windows x64 还用 Windows 版 Python 和 LLVM-MinGW 运行了完整源码构建、打包、安装与卸载。验证 Z3 时让 Wine 优先使用包内的微软 C++ 运行库。macOS 在 Linux 上检查交叉编译与链接，尚未在 Darwin 上实际启动。

## 支持范围

翻译器复用 `tools/gordon/lex.py`，没有第三方 Python 依赖。它只处理编译器自身使用的语言子集，不执行完整的类型检查、可变性检查或控制流检查。请用生成的编译器检查普通程序。不要把不受信任的源码直接交给种子翻译器和 GCC。

- 支持 `i64`、`f64`、`bool`、`str`、`buf`、`vec32`、`vec` 及无返回值的函数。函数最多有六个参数，入口为无参数的 `main`，返回 `i64` 或 `void`。
- 全局常量和变量可用字面量、常量引用初始化。全局缓冲区和向量可用 `buf(n)`、`vec32(n)`、`vec(n)` 初始化。函数内支持局部绑定、赋值、下标、调用、条件、循环及跳转。
- `arena` 保留块作用域，种子进程统一在退出时回收内存。种子只实现编译器常量求值用到的浮点运算、转换和按位表示，编译器自身通过 `f64_from_bits` 构造浮点常量。种子不解析浮点字面量，也不支持结构体、`for` 或契约语法。

## 自举时需要保持的语义

翻译器按名称排序并先输出声明，允许跨文件前向引用。全局初始化按依赖拓扑顺序执行，遇到环时停止翻译。输入文件顺序和路径不会写入生成的 C 文件。

GNU C 的语句表达式和 `__auto_type` 临时变量依次保存操作数和实参。下标赋值先确定目标地址，再求右值。即使右侧调用替换了全局向量，写入仍落到先前选定的向量上。`&&` 和 `||` 保持短路求值。`if` 表达式只计算被选中的分支，选出布尔值时保留其类型，打印结果仍是 `true` 或 `false`。

加减乘和左移使用无符号运算实现 64 位回绕，移位量只取低六位。除法和取余单独处理零除数以及最小整数除以 −1 的情况。字符串以字节计长，`text` 复制可变缓冲区前缀，`slice` 可以共享不可变数据。分配的对象保留到编译器进程结束。

## 独立验证

```sh
python3 -m unittest discover -s tests -p 'test_seed*.py'
```

测试会在临时目录中翻译样例并调用 GCC 编译和运行，覆盖输入顺序、跨文件初始化、12 KiB 二进制常量、求值顺序、整数边界、运行时错误和可执行文件替换。无需先构建完整编译器。
