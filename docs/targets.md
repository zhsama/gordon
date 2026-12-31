# 选择后端与目标平台

**主机**是运行 `gordan` 的机器，**目标**是将要运行你写的程序的机器。交叉编译时二者不同。例如在 Linux 笔记本上给 Windows 编译程序，安装 Linux 版工具链，选择 Windows 目标。把 Windows 产物放到对应机器上运行。

## 第一次交叉编译

在发行目录里执行。示例用同一份源码生成四种产物，无需更换项目清单。

```sh
gordan targets
gordan toolchain list
gordan build examples/language/events.gd --target aarch64-linux -o events-arm
gordan build examples/language/events.gd --target wasm32-wasip1 -o events.wasm
gordan build examples/language/events.gd --target x86_64-windows -o events.exe
gordan build examples/language/events.gd --target aarch64-macos -o events-mac
```

上面四种产物都可直接生成。[Android](android.md) 目标单独配置 NDK。其他需要外部工具链的交叉编译可先用 `gordan toolchain install zig` 安装 Zig。普通构建只查本地，不会自动下载。[工具链管理](toolchain.md)介绍固定版本、离线安装与路径选择。

可以把示例文件换成项目。进入 `examples/frequencies` 目录，执行 `gordan build --locked --target aarch64-linux`。在 x86-64 Linux 上，默认得到 `target/gordan/frequencies.aarch64-linux`。再加 `--backend c` 会写到另一个名字。工作区也支持 `gordan build --workspace --locked --target …`。使用 `-o` 指定路径时请自行写上所需后缀。

## 三种后端

`gordan targets` 显示每个目标的规范名、ABI、可用后端、自动选择和别名。ABI 规定了函数如何传递参数、返回值和保存寄存器，也关系到如何与目标系统的运行库链接。

| 选项 | 工作方式 | 适用场合 |
| --- | --- | --- |
| `--backend auto` | `x86_64-linux`、`aarch64-linux`、`riscv32-linux`、`riscv64-linux`、`loongarch64-linux`、`powerpc64le-linux`、`s390x-linux`、`i686-linux`、`armv7-linux`、`x86_64-windows`、`aarch64-windows`、`x86_64-macos`、`aarch64-macos` 和 `wasm32-wasip1` 默认直出。其他组合默认 LLVM，其中本机构建在仅指定 `GORDAN_CC`、未指定 `GORDAN_CLANG` 时改用 C | 日常开发 |
| `--backend native` | Gordan 自己选指令并分配寄存器。[九种 Linux 架构](linux-abi.md)的简短目标名直接写 ELF。[Windows](windows.md) 直接写 PE32+，[macOS](macos.md) 直接写 Mach-O，WASI 直接写 Wasm 字节码。Linux x86-64、AArch64、RISC-V 64 显式指定 libc 时，以及 FreeBSD 和 Android 的 x86-64、AArch64 目标，由外部工具汇编和链接 | 快速直出或检查自建后端 |
| `--backend llvm` | Gordan 直接生成 LLVM IR。Clang 或 Zig 的 Clang 完成优化、选指令、分配寄存器和链接 | 多平台优化构建 |
| `--backend c` | Gordan 生成含运行时的 C11 翻译单元，调用 C 编译器 | 与已有 C 工具链配合、核对其他后端 |

项目使用 `[native]` 或传入 [`--link`](extern.md) 时，`auto` 选择 LLVM。此时显式指定 `--backend native` 使用自建汇编生成器和外部链接器，限 x86-64、AArch64 与 RV64 的 17 个组合。链接外部代码时不能使用 `--debug`、`--sse2`、`--avx2` 等直出选项。

三个后端共用[手写前端、类型检查、区域分析和验证入口](architecture.md)。选择显式后端时，不支持的组合会报错。`gordan bench` 和 `install` 接受 `--backend`，只处理本机程序。`run` 和 `test` 还支持显式运行器。交叉构建使用 `build` 或 `verify -o`。用 [`--backend-plugin`](backend-plugins.md) 可在构建时调用本地代码生成器。

只看中间结果时，下面的命令都不调用汇编器或链接器。每次选择一种输出形式，不与 `--target` 或 `--backend` 混用。

```sh
gordan build examples/language/events.gd --emit-llvm -o events.ll
gordan build examples/language/events.gd --emit-c -o events.c
gordan build examples/language/events.gd --emit-x86_64 -o events.x86_64.s
gordan build examples/language/events.gd --emit-arm64 -o events.s
gordan build examples/language/events.gd --emit-riscv64 -o events.riscv64.s
gordan build examples/language/events.gd --emit-x86_64-windows -o events.win.s
gordan build examples/language/events.gd --emit-arm64-macos -o events.mac.s
gordan build examples/language/events.gd --dump-ir > events.json
```

已经有中间文件时，`gordan link` 可以直接完成后半段。它按后缀选择生成方式，`.s` 需要与目标的指令集和 ABI 相符。可以在这两步之间用独立优化器处理 LLVM IR，再把结果写回自包含的 `.ll` 文件。应保留程序入口、运行时声明、数据布局要求和语言的数值语义。

```sh
gordan link events.ll --target x86_64-windows -o from-ir.exe
gordan link events.c --target aarch64-macos -o from-c
gordan link events.s --target aarch64-linux -o from-arm
gordan link events.riscv64.s --target riscv64-linux -o from-rv
gordan link events.win.s --target x86_64-windows -o from-win.exe
gordan link events.mac.s --target aarch64-macos -o from-mac
```

`link` 不调用 `gordanc`，不进行类型或契约检查，也不继承先前程序的证明。只应处理可信的、自包含的编译单元。需要把证明和最终产物一起记录时，用 [`gordan verify -o`](verification.md#将证明和产物绑定)。

在 Linux 上，`link` 处理 `.s` 且未传入 `--link` 时会把能输出汇编的 x86-64、AArch64 和 RV64 三个简短目标名映射到对应的 `-musl` 链接配置。若需要使用 glibc，请明确指定 `-gnu`。汇编重链接的结果可与同一工具链、同一 `-musl` 或 `-gnu` 配置的单次构建比较。Linux 直出 ELF 使用独立的运行时和布局。

JSON 是证明使用的类型化树。LLVM IR 以及原生汇编都要和 [runtime/llvm.c](../runtime/llvm.c) 按同一目标链接。C 文件已包含运行时。后端接口、调用约定和下标检查示例见[从类型树到机器码](backends.md)。

## 用运行器执行跨目标程序

例如在 Linux x86-64 安装 QEMU 用户态模拟器后，以下命令不需要 Zig。请将路径改成已安装的运行器。

```sh
gordan run examples/language/events.gd --target aarch64-linux \
  --backend native --runner /usr/bin/qemu-aarch64
(
  cd std
  gordan test --locked --target riscv64-linux --backend native \
    --runner /usr/bin/qemu-riscv64
)
```

[WASI](wasm.md) 默认通过 `PATH` 中的 Node.js 执行，可直接用 `gordan run examples/language/events.gd --target wasm32-wasip1`。`--runner` 可改用其他引擎。

`--runner` 是显式指定的本机可执行文件，路径相对于调用时的目录解析。它收到所有 `--runner-arg=VALUE`，然后是编译出的程序路径，最后是 `run` 中 `--` 之后的程序参数。例如 `--runner-arg=-L --runner-arg=/opt/aarch64-sysroot` 可给 QEMU 传入目标库根目录。每个值单独传递，不经过 shell。除 WASI 外，构建非本机目标并执行时必须给出运行器，`test --list` 只列名称，可省略。按目标名判断是否为本机，所以即使当前内核能直接运行另一 ABI，也需显式选择运行器。

## 指令集、ABI 和运行环境

下表从 Linux x86-64 交叉构建。Android 使用带 Bionic 系统头和链接库的 Clang，其他需要外部链接的组合使用 Zig 0.17.1。LLVM 和 C 均支持表中 32 个目标。自建后端覆盖其中 24 个，包括九种 Linux 直出、六个显式指定 libc 的 Linux 组合、四个 Windows 和 macOS 组合、两种 FreeBSD 和两种 Android 汇编输出，以及 WASI。执行列区分当前测试方式。Linux QEMU 为用户态模拟，Wine 为 Windows 兼容环境，Node 为 WASI 运行环境。这些测试不等同于物理设备或原操作系统上的测试。

| 目标 | 文件与约定 | 执行检查 |
| --- | --- | --- |
| `x86_64-linux` | ELF64，原生直出为无 libc 的静态 PIE，最低 SSE2 | 本机 |
| `x86_64-linux-musl` | ELF64，SysV AMD64，静态 musl | 本机 |
| `aarch64-linux` | ELF64，AAPCS64，原生直出为无 libc 的静态 PIE | QEMU |
| `riscv64-linux` | ELF64，RV64GC，LP64D，原生直出为无 libc 的静态 PIE | QEMU |
| `aarch64-linux-musl` | ELF64，AAPCS64，静态 musl | QEMU |
| `riscv32-linux` | ELF32，RV32GC，ILP32D，原生直出为无 libc 的静态 PIE | QEMU |
| `riscv32-linux-musl` | ELF32，RV32GC ILP32D，静态 musl，使用 LLVM 或 C | QEMU |
| `riscv64-linux-musl` | ELF64，RV64GC，LP64D，静态 musl | QEMU |
| `loongarch64-linux` | ELF64，LoongArch LP64D，原生直出为无 libc 的静态 PIE | QEMU |
| `loongarch64-linux-musl` | ELF64，LoongArch LP64D，静态 musl，使用 LLVM 或 C | QEMU |
| `powerpc64le-linux` | ELF64，小端 ELFv2，原生直出基线为 POWER8 | QEMU |
| `powerpc64le-linux-musl` | ELF64，小端 ELFv2，静态 musl，使用 LLVM 或 C | QEMU |
| `s390x-linux` | ELF64，大端 System V，原生直出基线为 z10 | QEMU |
| `s390x-linux-musl` | ELF64，大端，静态 musl，使用 LLVM 或 C | QEMU |
| `i686-linux` | ELF32，SysV i386，要求 SSE2 | QEMU、本机 32 位兼容模式 |
| `i686-linux-musl` | ELF32，SSE2，静态 musl，使用 LLVM 或 C | QEMU |
| `armv7-linux` | ELF32，小端 EABI5 硬浮点，VFPv3-D16 | QEMU，关闭 NEON 与高位浮点寄存器 |
| `armv7-linux-musleabihf` | ELF32，EABI5 硬浮点，静态 musl，使用 LLVM 或 C | QEMU |
| `x86_64-linux-gnu` | ELF64，SysV AMD64，动态 glibc | 本机 |
| `aarch64-linux-gnu` | ELF64，AAPCS64，动态 glibc | QEMU，带目标系统库 |
| `riscv64-linux-gnu` | ELF64，LP64D，动态 glibc | QEMU，带目标系统库 |
| `aarch64-linux-android` | ELF64，arm64-v8a，Bionic API 21，动态 PIE | Android 14 Bionic，QEMU user |
| `armv7-linux-androideabi` | ELF32，armeabi-v7a，softfp，Bionic API 21，LLVM 或 C | Android 14 Bionic，QEMU user |
| `x86_64-linux-android` | ELF64，Android x86_64，Bionic API 21，动态 PIE | Android 14 Bionic，宿主 CPU |
| `i686-linux-android` | ELF32，Android x86，Bionic API 21，LLVM 或 C | Android 14 Bionic，宿主 CPU |
| `x86_64-freebsd` | ELF64，SysV AMD64，动态 libc | FreeBSD 14.5 整机模拟 |
| `aarch64-freebsd` | ELF64，AAPCS64，动态 libc | FreeBSD 14.5 整机模拟 |
| `x86_64-windows` | PE32+ 控制台，Win64，默认直出 | Wine |
| `aarch64-windows` | PE32+ 控制台，Windows ARM64，默认直出 | QEMU 与 Wine ARM64 |
| `x86_64-macos` | Mach-O，Darwin x86-64 | 编译、链接和格式检查 |
| `aarch64-macos` | Mach-O，Darwin ARM64 | 编译、链接和格式检查 |
| `wasm32-wasip1` | [WebAssembly 命令模块](wasm.md)，WASI Preview 1，原生直出或 Zig 链接 | Node |

Linux 简短目标名使用 Zig 交叉链接 C 或 LLVM 时默认静态 musl。`x86_64-linux` 的本机 C 或 LLVM 构建可以使用系统 libc。要指定静态 musl 或动态 glibc，请用带后缀的对应目标。交叉构建的 glibc 程序需要目标系统提供匹配的动态加载器和运行库。PE 和 Mach-O 文件也依赖系统库。macOS 直出包含 ad hoc 签名。开发者身份签名、公证和商店发行需自行完成。

FreeBSD 默认用 LLVM。`--backend native` 发出汇编并用系统工具或 Zig 链接。Zig 0.17.1 选用的基线是 FreeBSD 14.0，生成物需要 `/libexec/ld-elf.so.1` 和 `libc.so.7`。三个后端都在 [FreeBSD 14.5](https://www.freebsd.org/releases/14.5R/announce/) 的 amd64 和 arm64 来宾中运行了应用、ABI 样例与编译器，最终重链接在 Linux 上完成。Linux 的用户态 QEMU 不能代替 FreeBSD 内核。

[Windows](windows.md) x64 与 ARM64 发行包在 Wine 10.0 / QEMU + Wine 10.0 中完成了原生直出、统一安装器、Z3 验证回放及使用 Windows Clang 23.1.8 驱动的 C/LLVM 后端与三后端自举验证，未在原生 Windows 真机测试；Wine 10.0 下 x64 `zig.exe cc` 独立调用即自身报错，ARM64 未测 Zig。[macOS](macos.md) x64 与 ARM64 仅完成静态格式、ad hoc 签名摘要与离线重建核查，未经 Developer ID 签名或 Apple 公证，尚未在 Darwin 真机运行。

[RISC-V ELF 规范](https://docs.riscv.org/reference/abi/v1.0/riscv-elf-object-files.html)为 RV32 与 RV64 使用同一机器号，链接检查同时核对 ELF 类别、双精度浮点 ABI 和 RVE 标志。`riscv32gc-unknown-linux-musl` 可作为 `riscv32-linux-musl` 的别名。

Gordan 的 `i64` 与 `f64` 在所有目标上仍是 64 位。32 位目标会先检查对象能否放进地址空间。三个 Linux ELF32 直出运行时使用 `statx` 和 `clock_gettime64`，建议使用提供这些系统调用的 Linux 5.1 或更高版本。可分配的大小还受运行环境限制。WASI 需要能提供标准流和文件访问权限的宿主。其 `write_exe` 无法设置可执行权限，调用时报告写入失败。请使用预开放目录和可信程序。Windows 上正在运行的文件可能被锁定，自举时将下一阶段写到不同路径。

需要让已有程序调用 Gordan 函数时，用 [`gordan export`](interop.md) 生成 C 接口、目标文件或共享库。C ABI 接口用目标平台的公开调用约定，Gordan 内部函数的参数和寄存器布局可以独立演进。

## 选择外部工具

- 九种 Linux 直出、两种 Windows 直出、两种 macOS 直出和 WASI 直出都不调用外部工具。[Android 目标](android.md)需要带有对应系统库的 NDK Clang。其他需要链接的交叉编译使用 `zig cc -target …`。规范名与实际三元组的映射在[目标表](../tools/gordan/targets.py)中，未知组合会被拒绝。Gordan 不会把 MSVC 三元组当作 MinGW 使用。
- 本机 LLVM 首选 `GORDAN_CLANG`，再查找 `clang` 或 `clang-19`。本机 C 和汇编首选 `GORDAN_CC`，再查找 `cc`。路径变量只填一个可执行文件名或路径，不包含额外命令行参数。
- 没有本机驱动时使用 Zig。指定 `GORDAN_ZIG` 会跳过自动查找本机驱动，显式指定的 `GORDAN_CC` 和 `GORDAN_CLANG` 仍优先。在 Windows 上本机工具链应支持 GNU 风格选项及相应的 SDK 与系统库。
- 内置的 `native`、`c`、`llvm` 后端都能用 `gordan build --stats` 查看 Gordan 编译统计，用 [`--workers`](parallel.md) 为独立循环启用多线程。`native` 的 `--scalar` 可以关闭可选优化。ARM64 的 ELF、Mach-O 和 PE 直出支持 [NEON 向量循环](vectorization.md)。
- Linux x86-64 的原生后端可用 `--sse2` 或 `--avx2` 限制向量指令上限。默认的可选向量路径会先检查 CPU 与操作系统支持。该开关不控制 LLVM 的 CPU 特性。

## 如何复查

在构建好的 Linux x86-64 源码目录运行。默认自动查找 Zig 和各运行器。缺少运行器时只做文件格式检查。加 `--require-run` 可要求选中的每个目标都能执行。指定 `--targets` 可要求构建给定目标。可用 `--wine` 和 `--wine-arm64` 分别给出运行 Windows x64、ARM64 程序的本机启动文件。带 `-gnu` 的非本机目标可通过 `--sysroots 目录` 使用其下的 `aarch64-linux-gnu/` 或 `riscv64-linux-gnu/` 系统库。

```sh
python3 tools/check_targets.py --backend llvm --bootstrap --verify
python3 tools/check_targets.py --backend c --bootstrap --verify
python3 tools/check_targets.py --backend native --bootstrap --verify
python3 tools/check_abi.py --backend llvm c --target armv7-linux i686-linux s390x-linux
python3 tools/check_abi.py --parallel --backend native c llvm --target x86_64-linux aarch64-linux
python3 tools/check_abi.py --backend native --target x86_64-linux aarch64-linux riscv32-linux riscv64-linux loongarch64-linux powerpc64le-linux s390x-linux i686-linux armv7-linux
```

未配置 NDK 时，默认检查会明确跳过 Android。显式指定 Android 目标时，缺少对应工具会报错。需要额外的执行环境时，可为三个跨平台检查脚本传入 `--runner 目标名=程序路径`。该程序接收目标文件路径及其命令行参数，须转发工作目录、标准流和退出状态。每个目标可单独指定运行器。

第一组脚本分别构建应用与编译器，核对正常输出、二进制输入、文件和错误退出。在可以执行的目标上，`--bootstrap` 还会让目标编译器重新处理应用和自身源码，把生成的 C、LLVM IR、各平台汇编、Wasm、两种 Windows PE、两种 macOS Mach-O 和九种 Linux ELF 与本机编译器的输出逐字节比较。WASI 跳过需要写入可执行文件的 PE、Mach-O 和 ELF。脚本将目标编译器写出的对应中间文件交回同一套目标工具链，重新链接应用和编译器，要求同一目标的两个阶段逐字节相同。直出时就地比较 ELF、PE、Mach-O 或 Wasm。

`--verify` 需要主机上的 Z3。脚本会验证[颜色转换程序](../examples/proofs/color.gd)，移除已证明的纯合约，按选定后端和目标生成可执行文件，再从源码重放证明并重新构建，核对文件摘要。如果有运行器，还会执行程序并检查结果 `0`、`128`、`255`。这两步分别检查源码性质和样例行为，无法证明机器码对所有输入都符合源码语义。

[ABI 测试](../tests/abi.gd)覆盖参数占满寄存器后的栈传递、额外的递归度量、浮点位型和返回值。[并行用例](../tests/abi_parallel.gd)还会核对分段时的多类型参数、别名、短区间和越界处理，检查所有线程结束后的完整数组校验值。[驱动](../tools/gordan/binary.py)在发布外部链接器的产物前还会检查格式、架构与部分 ABI 标志。这些检查可以发现误选工具链，无法代替实际运行和测试。
