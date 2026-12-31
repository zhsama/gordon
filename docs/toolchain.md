# 管理 Zig 和 Z3

先运行 `gordon doctor`。交叉编译需要外部链接时可安装 Zig，需要[验证契约](verification.md)或[重放证明](replay.md)时可安装 Z3。如果已有可用的系统库，可以直接开始验证。

```sh
gordon toolchain                  # 等同于 gordon toolchain list
gordon toolchain install z3       # 安装验证器使用的 Z3 4.13.3 共享库
gordon toolchain path z3          # 查看验证器实际加载的库
gordon toolchain install zig      # 从 ziglang.org 下载 Zig 0.17.1
gordon toolchain path zig         # 仅打印选中的可执行文件绝对路径
gordon doctor                     # 检查工具链并试做一次求解
```

只有显式运行 `toolchain install` 才会下载工具。在线下载采用直连 HTTPS（不经代理、不跟随重定向，并依赖当前 Python 环境的系统 TLS 信任库）；在受限网络、代理环境或证书不可用时，请先自行获取官方归档并加上 `--archive PATH` 完全离线安装。普通构建、验证、重放、诊断和查询都不会下载或安装工具。

## 安装位置与迁移

Gordon 会核对归档的字节数和 SHA-256，在临时目录解压并检查 `zig version` 或加载共享库检查 `Z3_get_version`。通过后才将整个版本目录原子移入 `~/.gordon/toolchains`，Windows 默认位于 `%USERPROFILE%\.gordon\toolchains`。不会修改系统库、Python 环境或 `PATH`。

可将 `GORDON_HOME` 设为绝对路径，Gordon 会在其下查找 `toolchains`。迁移到兼容主机时请保留整个版本目录，包括许可证和依赖库。重复安装会检查并复用已有版本。如果目录损坏，确认路径后先移走对应版本目录再重试。从 Gordan 升级时，Gordon 不自动回退读取旧 `~/.gordan` 目录或 `GORDAN_*` 环境变量（原有 `~/.gordan` 保持不动），可通过 `--archive` 离线安装到 `~/.gordon/toolchains`。

## Z3 离线安装与选择规则

从 [PyPI 的 z3-solver 4.13.3.0 文件列表](https://pypi.org/project/z3-solver/4.13.3.0/#files) 选择**运行 Gordon 的 Python 解释器**对应的 64 位 wheel。文件名为 `z3_solver-4.13.3.0-py3-none-<平台标签>.whl`。例如，在 Linux x86-64 上运行以下命令。

```sh
gordon toolchain install z3 --archive ./z3_solver-4.13.3.0-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
```

| 主机和最低运行环境 | 平台标签 |
| --- | --- |
| Linux x86-64，glibc 2.17 | `manylinux_2_17_x86_64.manylinux2014_x86_64` |
| Linux AArch64，glibc 2.34 | `manylinux_2_34_aarch64` |
| Windows x86-64 | `win_amd64` |
| macOS 13，Intel | `macosx_13_0_x86_64` |
| macOS 13，Apple Silicon | `macosx_13_0_arm64` |

Linux 还需兼容的 `libstdc++.so.6` 和 `libgcc_s.so.1`。x86-64 的 `libstdc++` 需提供 `GLIBCXX_3.4.19`，AArch64 需提供 `GLIBCXX_3.4.29`。这里的 glibc 要求取决于 Python，和编译目标或 `gordonc` 使用的 libc 无关。使用 musl Python、Windows ARM64 或其他未列出的主机时，可自行安装系统库（例如 Debian 的 `libz3-4`），或指定兼容的 `GORDON_Z3`。

Gordon 从 [Z3 项目发布的 wheel](https://github.com/Z3Prover/z3/releases/tag/z3-4.13.3) 中只取 `libz3` 和 Windows 下所需的三个 MSVC 运行时 DLL，附上 [Z3 的 MIT 许可证](https://github.com/Z3Prover/z3/blob/z3-4.13.3/LICENSE.txt)。无需 pip，也不会安装 Python 绑定或独立的 `z3` 命令。

`verify`、`replay`、`doctor` 和 `toolchain path z3` 按相同顺序在本机查找共享库。

1. 显式设置的 `GORDON_Z3`，建议填写可信共享库的绝对路径。若该值为空或无法加载，查找失败。取消设置可恢复默认顺序。
2. Gordon 为当前主机安装的完整 Z3 4.13.3。
3. 系统 Z3 共享库。保留 Python `ctypes` 的系统查找和各平台的默认库名。

`list` 只列出本地安装状态和选择方式，不会加载 Z3。`path z3` 会检查能否加载库和验证器所需的接口，失败时返回 1。托管库输出绝对路径，系统库可能只返回加载器使用的名称，例如 `libz3.so.4`。要实际运行一次求解，请用 `gordon doctor`。

## Zig 离线安装

从 [Zig 官方下载索引](https://ziglang.org/download/index.json) 的 `0.17.1` 条目中选择**运行 Gordon 的主机**对应的 `tarball`。例如，在 Linux x86-64 上为 Windows 构建程序，仍要下载 Linux x86-64 归档。将归档带到离线机器后运行以下命令。

```sh
gordon toolchain install zig --archive ./zig-x86_64-linux-0.17.1.tar.xz
```

Gordon 为下列主机提供 Zig 安装。Windows 使用 `.zip`，其他系统使用 `.tar.xz`。归档名为 `zig-<索引键>-0.17.1` 加相应后缀。

| 主机 | Zig 索引键 |
| --- | --- |
| Linux x86-64、AArch64、RISC-V 64 | `x86_64-linux`、`aarch64-linux`、`riscv64-linux` |
| Linux LoongArch64（LP64D）、PowerPC64 小端（ELFv2，`ppc64le`）、s390x 大端 | `loongarch64-linux`、`powerpc64le-linux`、`s390x-linux` |
| Linux 32 位 x86（`i686-linux`，需 SSE2） | `x86-linux` |
| Linux 32 位 ARM（`armv7-linux`，`armv7l`，小端 EABI5 硬浮点，VFPv3-D16） | `arm-linux` |
| Windows x86-64、ARM64 | `x86_64-windows`、`aarch64-windows` |
| macOS x86-64、Apple Silicon | `x86_64-macos`、`aarch64-macos` |

表中 ABI 指 Gordon 的可移植包。例如 ARMv7 的 `gordonc` 使用硬浮点 ABI。Zig 官方的 `arm-linux` 工具本身是静态链接的软浮点 ABI 程序，Gordon 为 ARMv7 传入的目标三元组是 `arm-linux-musleabihf`。

运行 `gordon targets` 可查看[编译目标](targets.md)。同一 Linux 主机只需要一份 Zig。RV32 Linux 支持原生直出和自举，目前没有托管的 RV32 主机版 Zig。需要 C 或 LLVM 后端时可自行提供本机编译器。交叉编译 glibc 目标无需为该 ABI 单独安装 Zig，WASI 仅作为编译目标。

## Zig 选择规则

需要 Zig 时，Gordon 按以下顺序查找。`list` 和 `path` 只查询本地路径，均不执行 Zig。

1. 显式设置的 `GORDON_ZIG`，可填可执行文件路径或 `PATH` 中的命令名。设置后若找不到该工具，查找即失败。取消设置可恢复默认顺序。
2. Gordon 为本机安装的 Zig 0.17.1。
3. `PATH` 中的 Zig。查找命令名时仅搜索绝对目录，忽略空项和相对目录。

使用外部 Zig 时请自行确认版本。`gordon toolchain path zig` 找不到可执行文件时向标准错误输出原因并返回 1。

## 使用本机编译器

在 Gordon 已支持的主机上，也可用 `GORDON_CC` 指定本机 C 编译器并选择 `--backend c`，或用 `GORDON_CLANG` 指定能处理 LLVM IR 的 Clang 并选择 `--backend llvm`。变量值是可执行文件路径或命令名。需要额外参数时可指定包装脚本。

Linux 的九种简短目标名都可直接生成无 libc 的静态 PIE。额外的 `x86_64-linux-musl` 主机包使用静态 musl。用系统编译器构建本机程序时，除默认的 `x86_64-linux` 外，驱动会要求静态链接，需备好相应的静态库。系统编译器要自行满足主机 ABI 和浮点要求，例如 32 位 x86 需启用 SSE2 运算。直接生成 [Linux](linux-abi.md)、[Windows x64 或 ARM64](windows.md)、[macOS x86-64 或 ARM64](macos.md)、[WASI](wasm.md) 程序时，无需 Zig。其余交叉构建需要 Zig。
