<img src="assets/icon.svg" width="64" height="64" alt="">

# Gordon 0.1

Gordon 是一门静态类型语言，编译器用 Gordon 自身编写。手写前端连接自建、LLVM 和 C 三种后端，支持 Linux、Windows、macOS、FreeBSD、Android 和 WASI 目标。编译器和生成的程序都不依赖垃圾回收器。可以从普通函数开始，逐步为关键代码补上契约，再用同一个 `gordon` 命令验证、测试和打包。

当前是可自举的早期版本。工具链包含项目管理、标准库、离线与 HTTPS 版本仓库、格式化、API 文档、语言服务和 VS Code 扩展。现有 7 套官方主基准与 5 套补充编译基准（含元数据共 17 份实测记录）均在 **Linux x86-64 本机**（KVM 虚拟机 8 个可调度逻辑 CPU，非硬件 8 独占核心；Rust 直接调用工具链内 `rustc` `f7e796...`）采集，其中 7 套为单核亲和纯 `new-output`，补充编译按 1/8 可调度逻辑 CPU 与 `new-output`/`overwrite` 严格分轨且不跨口径混算：运行性能取决于工作负载，未达到全面快 10 倍的目标（主端到端 2/6；独立扩展 4/9，即矩阵乘法 2/3 但前两档含 ISA 与溢出检查差异且对齐的 `optimized` 档未达 10 倍、编辑距离 0/3 且位并行档慢于 Blood/Rust、子串查找 2/3）；编译耗时须按标志、核数与输出模式区分——单核旧口径重优化（Blood `--lto full` / Rattle `--whole-program`）为 9/9、旧开发（Gordon 无 DWARF，不含非周期文件计数 `wc`）为 8/8（8 CPU 同参数旧口径为重优化 3/3、旧开发 2/3），而单文件同构重复函数 `scale.py` 公平补充轨中常用默认发布（Blood 默认 `--release` / Rattle `-O3`）为 12/12，无 DWARF 开发档在 1 CPU 两轨为 3/3 与 3/3、**在 8 CPU 下两轨均回落至新建 2/3 与覆盖 2/3**，真实 DWARF 调试档因 Rattle 不支持 DWARF 无法计入双目标达标率且 `gordon -g` 仅含行表与函数名（区别于全量 DWARF）；该单文件同构对照不含多文件工程的依赖解析与 `gordon build --locked` 的 CPython 工程冷启动成本，不可外推至实际多文件工程，且 `--scalar` 是关闭多项可选优化（含 `reroll` 等）的整组消融参照而非 dev 档，不能将其全部差异归因于单项 `reroll`；去符号 ELF 体积相对链接 glibc 的常规 Rust 为 6/6（最低为文件计数 95.23×；五项固定任务 `s`/`z` 较小者 5/5，不含 `wc`），相对同样无动态依赖的静态 `rust-nostd` 为 0/5（1.61×–4.20×，不含 `wc`，未达 10 倍），且 10k 规模在 `--scalar` 整组消融下相对 Rust 体积比回落至 1.20×。原始样本按报告离群阈值（构建 `n>3` ≥ 5×、`n≤3` ≥ 2.5×，运行 ≥ 10×）保留全部单轮尖峰（如 `fair-scaling-8cpu-overwrite/10000` `rattle-dev` 209.4 毫秒、`fair-scaling-8cpu-overwrite/100` `rattle-dev` 44.6 毫秒，均为 `rattle-dev` 单轮编译波动）未作剔除，详细口径、调试节证据与边界见[性能报告](docs/results.md)。跨目标验证：Linux x86-64 为本机实测，其余 Linux/Android/FreeBSD/WASI 经 QEMU、虚拟机或 Node 实跑，Windows 仅经 Wine 10.0/QEMU 验证（未测真机），macOS 仅 ad hoc 签名与静态/离线重建核查（未公证、未在 Darwin 运行），详见[平台与测试范围](docs/targets.md)。

## 第一次运行

可以解压匹配主机的[发行包](docs/distribution.md)，也可以在九种 Linux 主机和 x86-64、ARM64 的 Windows 或 macOS 上[从源码构建](docs/seed.md)。源码构建需要 Python 3.11+ 和支持 GNU C11 的编译器，例如 GCC、Clang 或 Zig。构建不会自动下载工具。验证契约另需 Z3 共享库，可用 `gordon toolchain install z3` 安装或使用系统库。

在 Linux 或 macOS 的仓库根目录执行。第一次调用 `./gordon` 会自动构建工具链，输出三次自举结果的共同摘要。Windows 在 PowerShell 中先运行 `python build.py`，再用 `.\bin\gordon.exe run examples\language\events.gd`。

```sh
./gordon run examples/language/events.gd
export PATH="$PWD/bin:$PATH"
gordon doctor
gordon help build
printf '7 2 7 -1 2 7\n' | gordon -C examples/frequencies run --locked
```

`gordon doctor` 会实际编译并运行一个程序，确认环境可用，遇到警告可查[安装诊断](docs/doctor.md)。最后一条命令按首次出现的顺序打印每个整数及其出现次数。

```text
7 3
2 2
-1 1
```

使用发布包时，解压后把其中的 `bin/` 加入 `PATH` 即可。请保留整个解压目录，项目工具、编辑器服务和标准库按相对位置查找。Linux x86-64 默认直接写出一个独立 ELF 程序，在没有 Python 的环境中也能检查、构建和运行独立 `.gd` 文件。其他目标的运行库和主机要求见[平台表](docs/targets.md)。从旧版 Gordan 0.1.0 迁移（命令、项目清单、环境变量、缓存、扩展与导出命名变化）见[改名与迁移说明](docs/distribution.md#从-gordan-010-改名与迁移说明)。

## 选择平台

Gordon 共用一个手写前端，后端可按目标切换。自建后端能为 [9 种 Linux 架构](docs/linux-abi.md)直接编码指令并写出静态 ELF，无需外部汇编器或链接器。[WASI Preview 1](docs/wasm.md) 也可以直接生成 `.wasm`。[Windows x64 和 ARM64](docs/windows.md) 由 Gordon 直接写出 `.exe`。[macOS x86-64 和 ARM64](docs/macos.md) 直接写出带 ad hoc 签名的 Mach-O。[Android](docs/android.md) 支持四种 ABI，链接需要单独配置 Android NDK。LLVM 和 C 后端覆盖 [32 个目标](docs/targets.md)，也可以[接入自己的后端](docs/backend-plugins.md)。

```sh
gordon targets
gordon build examples/language/events.gd --emit-llvm -o events.ll
gordon build examples/language/events.gd --target aarch64-linux --backend native -o events-arm
gordon build examples/language/events.gd --target riscv64-linux --backend native -o events-rv
gordon build examples/language/events.gd --target riscv32-linux --backend native -o events-rv32
gordon build examples/language/events.gd --target loongarch64-linux -o events-la
gordon build examples/language/events.gd --target wasm32-wasip1 -o events.wasm
gordon build examples/language/events.gd --target x86_64-windows -o events.exe
gordon build examples/language/events.gd --target aarch64-windows -o events-arm.exe
gordon build examples/language/events.gd --target aarch64-macos -o events-mac
gordon toolchain install zig
gordon build examples/language/events.gd --target aarch64-macos --backend llvm -o events-mac-llvm
```

上面从 Linux 到 macOS 的八个直出示例都能在安装 Zig 前构建。装有支持 WASI 的 Node.js 时，运行 `gordon run examples/language/events.gd --target wasm32-wasip1` 可直接看到结果。`toolchain install zig` 是显式安装步骤，普通构建不会下载编译器。需要区分指令集、调用约定、系统库或了解哪些目标已实际运行时，请看[目标和测试范围](docs/targets.md)。

处理大数组时，试试 `gordon build examples/proofs/parallel.gd --workers 4 --stats -o build/limit`。[自动并行循环](docs/parallel.md)支持独立的逐元素更新和整数求和、乘积、按位归约。并行度包含调用线程，默认值为 1。

需要跟踪程序执行时，在 Linux 原生目标上使用 `gordon build --debug`。可以按函数名或 `.gd` 文件行号设断点，详见[用 GDB 调试](docs/debugging.md)。

## 写第一个项目

```sh
gordon new hello
cd hello
gordon run
gordon add std
```

把新项目的 `src/main.gd` 换成以下内容。

```gordon
fn main() {
    let low = -4;
    let high = 10;
    println(int_midpoint(low, high));
}

fn test_round_down() {
    assert(int_midpoint(-3, 0) == -2);
}
```

```sh
gordon fmt
gordon check --locked
gordon lint --locked
gordon test --locked
gordon run --locked
gordon build --locked
./target/gordon/hello
```

程序打印 `3`。`test_` 开头的函数由测试命令单独运行。项目清单 `gordon.toml` 记录依赖，`gordon.lock` 锁定版本和内容，`vendor/` 保存随项目分发的库。想从一个完整项目学起，可以跟着[第一个等号](docs/tutorial.md)读取真实输入、用测试检查示例、通过反例定位错误，并证明程序对任意输入都能正确判断第一个分隔符的位置或报告它不存在。

反复改代码时，可以在项目目录里运行 `gordon dev`，然后在提示符下直接输入 `check`、`test` 或 `run`。输入 `exit` 退出。[连续开发指南](docs/packages.md#连续开发)还介绍了如何一次执行多条命令并查看每步耗时。

## 从测试走到证明

`gordon test` 会实际运行测试。`gordon verify --tests` 会静态证明测试里的断言和调用契约。可以按名字选择一个入口，例如在仓库根目录运行 `gordon verify std --tests --function test_parse_i64_errors --total --locked`。

在仓库根目录运行下面的命令。第一条验证 `distance` 在所有满足前置条件的输入上都能终止，且返回两个整数之差。第二条在验证入口和全部可达调用后才发布可执行文件。最后一条故意失败，会给出一个能让加法回绕的输入。

```sh
gordon verify examples/proofs/recursion.gd --function distance --total
gordon verify examples/proofs/choices.gd -o build/checked
./build/checked
gordon verify examples/proofs/counterexamples.gd --function overflow
```

`gordon verify std --locked --total` 可以验证标准库所有函数的已声明契约、访问安全和终止性。各项证明范围见[标准库说明](docs/stdlib.md)。[奇偶判定](examples/proofs/mutual.gd)演示两个函数互相调用时怎样证明终止。[数组示例](examples/proofs/updates.gd)证明交换两个值后其余位置保持不变。[两列数据的前缀交换](examples/proofs/swap_prefix.gd)同时修改两个数组，证明每一列余下的元素都保持原值。[反转示例](examples/proofs/permutation.gd)还会验证重复元素的出现次数。[求和示例](examples/proofs/sum.gd)用 `fold_left` 证明任意长度向量的循环结果符合逐项累加的规则。下面的命令在证明成功后省去纯契约检查，再从源码重建程序，复核证明和程序摘要。每次生成记录时用一个新目录。

```sh
gordon verify examples/proofs/updates.gd --erase-contracts -o build/updates --emit-smt build/updates-proof
gordon replay build/updates-proof --source examples/proofs/updates.gd --binary build/updates
```

通过[纯函数](docs/language.md#纯函数)可以在程序和契约中复用同一条件，例如[判断十进制字符串](examples/proofs/pure.gd)。[只用于证明的契约](docs/verification.md#只用于证明的契约)可以写成 `ghost ensures` 或 `ghost invariant`，在普通构建中不执行。标准库用它们证明复制后的每一个元素相等，以及查找返回最早的匹配位置。[库存调拨](examples/proofs/transfer.gd)用 `ghost let` 记住两个货位的总量，再用 `ghost assert` 证明调拨后总量不变。

证明覆盖受支持的类型化程序和写出的性质。验证器依赖编译器前端和 Z3，无法保证机器码生成、资源供应或业务规格本身正确。一般程序仍可使用 I/O、全局状态等功能，未建模的操作会让证明命令报错。详见[验证范围与反例](docs/verification.md)。

## 从 Gordon 调用 C

[校准示例](examples/interop/calibrate.gd)把原始字节和一个可写数组传给 [C 函数](examples/interop/calibrate.c)，再打印各项和平均数。装有 Clang 或托管 Zig 时可以直接运行。

```sh
printf '\000\004\010' | gordon run examples/interop/calibrate.gd --link examples/interop/calibrate.c
```

在项目里可以用 [`[native]`](docs/extern.md#项目和验证) 声明 C 源码和头文件，依赖、打包和离线构建会一起带上它们。含 C 源码或加 `--link` 的构建默认走 LLVM。也可以选择 `--backend c`，或在支持的目标上用 `--backend native` 让 Gordon 自己安排寄存器与栈参数。数组只借给 C 一次，调用结束后 C 不能继续使用指针。签名、平台和证明边界见[导入 C 函数](docs/extern.md)。

## 从别的语言调用 Gordon

```sh
gordon export examples/proofs/updates.gd --function swap --verify -o build/swap
```

这会先证明数组交换的契约和终止性，再生成 C 头文件和实现。用 `--kind object` 或 `--kind shared` 可同时生成目标文件或共享库。见[从 C、Rust、Python 调用同一份排序和查找实现](docs/interop.md)。用 `--kind wasm` 可导出[浏览器、Worker 和 Node.js 都能调用的函数库](docs/wasm.md#导出纯计算库)，无须 WASI。

## 构建和交付

在已安装的工具链上，用 [`gordon bootstrap`](docs/bootstrap.md) 重建本机编译器，检查它能否逐字节重现自身并编译运行新程序。下列命令适用于支持的 Linux 与 macOS 主机，完整发行回归在 Linux x86-64 上运行。

```sh
./build.py                          # 从种子启动，逐字节比较三个原生阶段
./build.py test                     # 重建，运行工具链、标准库和示例测试
./build.py dist                     # 测试通过后生成本机归档和 SHA-256
./build.py install --prefix "$HOME/.local"                  # 从源码隔离自举并安装（更新改用 upgrade）
./build.py upgrade --from PATH --prefix "$HOME/.local"      # 从预构建归档或已解压只读 SDK 升级（无需 C 编译器）
```

修改编译器或汇编运行时后请重新运行 `./build.py`。`build.py install/upgrade/uninstall` 为统一的 SDK 生命周期入口：安装拒绝覆盖既有版本，升级先暂存验证候选再切换且捕获失败时自动回滚，并保护用户改动与无关文件；详细用法、平台限制与校验步骤见[分发指南](docs/distribution.md)。Linux x86-64 发布目录内的 `bin/gordonc` 可以在没有编译器、链接器或 Python 的环境中用 Gordon 源码和随包的 `build/runtime.gd` 再次自举，步骤见[架构与自举](docs/architecture.md)。

## 按任务查找

| 要做的事 | 文档和示例 |
| --- | --- |
| 用完整程序入门 | [找到第一个等号](docs/tutorial.md) · [源码与测试](examples/verified_search) |
| 学习语法、控制流和内存管理 | [语言参考](docs/language.md) · [泛型](examples/generics) · [运行时](docs/runtime.md) · [枚举与匹配](examples/language/events.gd) · [按变体解包](examples/proofs/bindings.gd) · [文件内导入](examples/language/imports.gd) |
| 创建库、锁定依赖、发布和安装 | [项目与包管理](docs/packages.md) · [静态 HTTPS 仓库](docs/catalog.md) · [多包工作区](docs/workspaces.md) · [同名类型](examples/names) |
| 处理真实输入 | [标准库](docs/stdlib.md) · [大小端读写](docs/stdlib.md#定宽整数与字节序) · [字节写入器](docs/stdlib.md#十进制格式化和固定容量写入器) · [UTF-8](docs/utf8.md) · [词数统计](examples/wordcount) · [中位数](examples/stats) · [频次](examples/frequencies) |
| 检查常见编程错误 | [静态检查与持续集成](docs/lint.md) · [GDB 源码调试](docs/debugging.md) |
| 配置 VS Code 或 Neovim | [编辑器和 LSP](docs/editor.md) · [格式化和 API 文档](docs/format.md) |
| 写契约并证明 | [验证指南](docs/verification.md) · [检查整数溢出](docs/checked-math.md) · [重放](docs/replay.md) · [量词](examples/proofs/quantified.gd) · [无符号包头](examples/proofs/packet.gd) · [位计数和重排](examples/proofs/bitops.gd) · [浮点颜色通道](examples/proofs/color.gd) · [传感器校正](examples/proofs/affine.gd) · [栈的压入和弹出](examples/proofs/stack.gd) · [原地插入](docs/in-place.md) · [二分查找](docs/binary-search.md) · [精确计数与分块读取](docs/verification.md#验证后分块读取) · [正反例](examples/proofs) |
| 理解编译器 | [架构](docs/architecture.md) · [灰度转换与自动向量化](docs/vectorization.md) · [多核循环](docs/parallel.md) · [种子工具](docs/seed.md) · [代码生成](docs/backends.md) · [AArch64](docs/arm64.md) · [RV64](docs/riscv64.md) · [LoongArch64](docs/loongarch64.md) · [Linux ABI 与寄存器](docs/linux-abi.md) · [WebAssembly](docs/wasm.md) |
| 构建跨平台程序 | [平台与 ABI](docs/targets.md) · [Android 命令行程序和 C 库](docs/android.md) · [外部后端](docs/backend-plugins.md) · [工具链管理](docs/toolchain.md) · [多后端基准](docs/backend-bench.md) |
| 复现性能数字 | [实测报告](docs/results.md) · [固定工作负载](docs/benchmarks.md) · [外部文件](docs/streams.md) · [规模测试](docs/scaling.md) · [单线程矩阵乘法](docs/matmul.md) · [编辑距离](docs/edit-distance.md) · [子串查找](docs/find.md) · [对照工具链](docs/comparators.md) |

## 适用边界

跨平台支持限于 `gordon targets` 列出的组合。主要数据类型是有符号和[无符号 64 位整数](docs/language.md#无符号整数)、[双精度浮点数](docs/language.md#浮点数)、布尔值、字节串、定长字节缓冲区、整数与浮点向量、结构体与枚举。函数、结构体和枚举支持[泛型与调用时类型推断](docs/language.md#泛型)，按具体类型检查并生成代码。标准库提供 [`Option` 和 `Result`](docs/stdlib.md#可选值和错误处理)，可以用 `match` 或 [`if let`、`while let` 和提前退出的 `let … else`](docs/language.md#按变体解包)处理缺失值和错误。[外部函数接口](docs/extern.md)支持定宽标量与借用数组，暂不支持可变参数和回调。顶层名称跨包共享，可用 `metric::Point` 这样的限定名区分库，也可在文件开头[用 `use` 引入短名](docs/language.md#名称与导入)。版本仓库默认使用本地目录，也可以显式指定 HTTPS 源。支持按精确版本、`^` 和 `~` 选择发布包，构建使用锁定的本地副本。Linux x86-64 直出后端可将不会逃逸的小结构体、枚举和小型定长数组放在栈上。对可确定生命周期的临时对象，编译器会在循环结束、尾递归进入下一轮或函数返回时回收空间。其余分配最晚保留到进程退出，长期运行的程序可用 `arena` 或预分配容器控制内存上界。
