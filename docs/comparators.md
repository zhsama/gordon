# 原生性能对照

Linux x86-64 上选用 [Anomaly Blood](https://github.com/anomalyco/blood/tree/v0.0.26) 和 [Anthropic Rattle](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56)。两者都有自举编译器。Rattle 上游提到的 10 倍是相对 Rust 的调试构建目标。下述校验只确认对照程序可用，不能证明 Gordan 已达到性能目标。

## 固定工具链

| 工具 | 获取和核验 |
| --- | --- |
| Blood 0.0.26 | 从[官方发布页](https://github.com/anomalyco/blood/releases/tag/v0.0.26)下载 `blood-0.0.26-linux-x86_64.tar.gz`，按 [SHA256SUMS.txt](https://github.com/anomalyco/blood/releases/download/v0.0.26/SHA256SUMS.txt) 校验。保留同目录的 `std-store/` 和 `share/`。本机 `blood --version` 显示 `#9278c48e`，配合 Clang 和 LLD 19.1.7。 |
| Rattle `3237c1496` | 需要 AVX2。[官方自举流程](https://github.com/anthropics/rattle/blob/3237c1496/rattle/README.md#building-from-source)用 AnTT 构建，估计 12 核、32 GiB、4–6 小时。本机使用[非官方预编译包](https://github.com/CS21B043/rattle-bench/releases/tag/rattle-3237c1496)和同提交的官方标准库源码。解包后 `rattle` 的 SHA-256 与[多次独立构建](https://github.com/anthropics/rattle/issues/13)一致，为 `f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0`。 |
| Rust 1.101.0 | `rustc -vV` 显示 `4fe83d837`，LLVM 23.1.8，目标 `x86_64-unknown-linux-gnu`（本机正式采集直接调用工具链内 `rustc`，SHA-256 `f7e796f38a878f4be6f05a8cea03f77e5eee535c0a0746589d6f93d1a534526b`，不经 `rustup` 代理层；复现时可直接将工具链 `bin/rustc` 置于 `PATH` 前列以排除代理启动开销）。记录实际使用的[代码生成选项](https://doc.rust-lang.org/1.101.0/rustc/codegen-options/index.html)。 |

本机还按 [Blood 编译器工作流](https://github.com/anomalyco/blood/blob/v0.0.26/docs/compiler-workflow.md)从同版源码构建了开发版编译器。在源码根目录运行 `blood load --stage-only .` 和 `blood build --dev blood.drive.main -o "$OUT"` 即可复现。再用 `"$OUT" build --std-store "$DIR"` 在空目录中重建标准库，编译外部项目时设置 `BLOOD_STD_STORE="$DIR"`。两版编译器对同一个整数循环生成了逐字节相同的 ELF。性能对照使用官方发行版。

## 编译可执行文件

Blood 在含 `package.blood` 的目录运行。`BLOOD_TOOLCHAIN=local` 固定当前版本，避免项目自动切换工具链。Rust 和 Rattle 可共用兼容的 [Rust 方言](https://github.com/anthropics/rattle/blob/3237c1496/rattle/tests/dialect/README.md)源码。以下是全程序优化示例。

```sh
BLOOD_TOOLCHAIN=local BLOOD_CPU=x86-64-v3 blood build --offline --release --opt 3 --lto full -o app-blood
rustc --edition 2024 -O -C target-cpu=x86-64-v3 -C overflow-checks=yes \
  -C codegen-units=1 -C lto=fat -C panic=abort -C strip=symbols main.rs -o app-rust
```

Rattle 按[上游说明](https://github.com/anthropics/rattle/blob/3237c1496/rattle/README.md#building-without-proofs)把编译器放在 `rattle/build/rattle`。在仓库的 `rattle/` 子目录下，用 Bazelisk 提供的 `bazel` 预编译标准库一次。

```bash
bazel build --output_groups=code //library/{core,os,access,heap,global,alloc,std}
export PATH="$PWD/build:$PATH" RATTLE_LIB="$PWD/bazel-bin/library"
```

将下列脚本保存为 `PATH` 中的可执行文件 `build-rattle`，为它建立同目录软链接 `build-rattle-dev` 即可另测开发版。

```bash
#!/usr/bin/env bash
set -eu
flags=(-O3 --whole-program --no-fallback)
if [[ ${0##*/} == build-rattle-dev ]]; then flags=(); fi
libs=()
for c in core os access heap global alloc std; do
  libs+=("$c=$RATTLE_LIB/$c/$c.rti")
done
exec rattle build --unproved "${flags[@]}" --crate-name app --output "$2" \
  --library-crates core,os,access,heap,global,alloc,std "${libs[@]}" "app=$1,core,std"
```

`--unproved` 跳过证明，程序没有 Rattle 的安全保证。需要证明时单列默认的 `rattle_binary` 构建，记录证明耗时。[编译器选项](https://github.com/anthropics/rattle/blob/3237c1496/rattle/compiler/cli/src/arguments.rt)中的 `--no-fallback` 可防止优化失败后降级。本机直接用 `interface` 和 `bodies` 生成标准库文件，整数循环的产物与从标准库源码一起编译的产物逐字节相同。

在 Gordan 仓库根目录运行 `python3 bench/run.py --tools blood rattle rust` 可复核三套对照，加入 `gordan` 可一起测量。脚本记录整个进程的耗时，包含启动和 I/O。实际编译参数以输出 JSON 为准：既有 7 套中 `blood` 强制开启 `--release --opt 3 --lto full`、`rattle` 开启 `-O3 --whole-program --no-fallback`，而 `rust` 用 `-C opt-level=3` 且不开 LTO。需做常用默认发布补充对照时，Blood 实际默认发布命令为 `blood build --release --offline`（无 `--lto full`），Rattle 标准发布为 `rattle build --unproved -O3`（无 `--whole-program`）。

各工具实际调试信息能力亦不同（以 `readelf -WS` 与 `readelf --debug-dump=decodedline` 核实）：`gordan` 默认无 DWARF，真实 `gordan build -g` 输出 DWARF 4 行表与 `.symtab`（无变量类型/位置）；`blood --dev` 仅含 `.symtab` 无用户 DWARF，加 `--symbols`（`blood --dev --symbols` / `blood --release --symbols`）输出全量 DWARF；`rattle 3237c1496` 全部模式仅含 `.symtab`/`.strtab`，无 DWARF 选项（在调试对比组中明确保留为不支持）；`rustc` 可按 `-C debuginfo=0`、`line-tables-only` 与 `2` 分别控制无用户 DWARF、行表 DWARF 与全量 DWARF。

### 临时目录、缓存与发布锁

仓库内的基准脚本默认使用系统 `/tmp`（位于仓库检出目录之外），按各文档命令直接运行即可。Blood 0.0.26 在显式设置 `BLOOD_CACHE_DIR` 时会拒绝任何位于 Git 检出树内的路径；若使用外部调度器统一归档，必须将 `TMPDIR` 与 Blood 缓存临时目录放在检出树外的私有目录（例如 `/tmp` 下独立 `0700` 目录）。本轮 17 份正式采集最初曾因外部调度器把 `TMPDIR` 设在检出树内导致首轮 Blood 立即报错退出（未写出任何数据）；改为检出树外私有临时目录（与默认 `/tmp` 同一文件系统）后，全部采集轨道完整通过。

各基准脚本每轮都为 Blood 指定全新空目录 `BLOOD_CACHE_DIR`，所有编译缓存（`objs/`、`v1/ws/`、`toolchain/`、`plan.key`）每轮完全独立，不读写共享 `HOME`。若 `TMPDIR` 指向共享临时目录，Blood 链接发布阶段可能留下零字节 `blood-publish-<uid>/lock.*` 文件——它只是按输出路径哈希创建的 `flock` 发布锁，并非编译缓存；如需对共享工具目录零写入，可将外部 `TMPDIR` 与 `HOME` 一并指向独立私有目录。

## 选题与判定

- 测**运行时间**前，用多组运行时输入校验输出。保持算法、整数位宽、溢出和边界检查、线程数、可用指令集一致。[Blood 发布构建](https://github.com/anomalyco/blood/blob/v0.0.26/docs/guide/perf.md#benchmarks)和 Rattle 的 Rust 方言默认检查溢出，要求回绕时显式使用 `@overflow(wrap)` 和 `wrapping_*`。按[基准方法](https://github.com/anomalyco/blood-benchmarks/blob/0e90979cd3e180ba52350dc0aea21c9154237f90/METHODOLOGY.md)预热并交错执行至少 10 轮，保留原始数据和中位数，分开报告进程启动与核心计算。逐项计算 `对照耗时 / Gordan 耗时`，对 Blood 和 Rattle 均超过 10 才满足该项运行目标。
- **编译时间**从启动编译器计至生成可运行文件，全量、增量、无改动分开。预装标准库，排除下载和编译器自举。Blood 全量构建每轮使用项目外全新的绝对路径 [`BLOOD_CACHE_DIR`](https://github.com/anomalyco/blood/blob/v0.0.26/docs/compiler-workflow.md#the-cache)。开发构建、普通发布构建和全程序优化分别计时，保留 `rustc -O` 基线，避免只对比高成本 LTO。每组按 `对照编译耗时 / Gordan 编译耗时 ≥ 10` 判定。
- 比较**文件体积**时，对功能相同的 ELF 去符号，用 `stat -c %s` 取字节数并列出动态依赖。Rust 另测 `-C opt-level=s` 和 `z`，保留更小结果。对直接使用系统调用的程序另测 Rust `no_std`，仓库的五项固定负载均提供此对照，使用 `--tools gordan rust-s rust-z rust-nostd`。10 倍缩小要求 `Gordan 字节数 ≤ Rust 字节数 / 10`。

[Blood 官方套件](https://github.com/anomalyco/blood-benchmarks/tree/0e90979cd3e180ba52350dc0aea21c9154237f90/benches)含 CLBG 和多规模编译测试，首页展示的是 0.0.17 数据。[Rattle 官方 zlib 基准](https://github.com/anthropics/rattle/tree/3237c1496/rattle/examples/zlib/benchmark)包含经证明的实现。两者的历史成绩均需在同机重测。

## 本机校验

Blood、Rattle 和 Rust 在仓库 `bench/` 的 `echo`、`mix`、`sieve`、`heapsort` 上通过 22 组输出比对，含空字符串、`你好` 和数值边界 0、1。另用社区套件单线程运行[矩阵乘法](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/matmul/SPEC.md) `reordered 128 2` 和[编辑距离](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/levenshtein/SPEC.md) `tworow 24 2`，三者得到相同的校验值 `518001526000` 和 `51326`。这些检查用于确认对照环境可以运行。包含 Gordan 的横向比较见[实测报告](results.md)。
