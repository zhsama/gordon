# Linux x86-64 后端对照

[后端基准](../bench/backends.py)对同一份 Gordon 源码分别测量默认自研后端、LLVM IR 和 C11 的构建耗时、完整进程耗时与可执行文件字节数。每个任务保留三条结果。自研后端另测一次显式选择后端的构建路径，便于区分启动器开销。原始数据独立保存，不并入[跨语言基准](benchmarks.md)的成绩。

## 复现

在 Linux x86-64 上准备 Python 3.11 或更新版本、GNU `readelf` 和 `strip`、本仓库的 `bin/gordon` 与 `bin/gordonc`，以及允许执行程序的临时目录。LLVM 和 C 都要求 Zig 0.17.1。脚本通过 `bin/gordon toolchain path zig` 查找已安装的 Zig，支持 `GORDON_ZIG` 和显式的 `--zig PATH`，后者优先。脚本不会安装工具或跳过缺失的后端。

```sh
# 仅验收命令和产物。复用已有的 Zig 全局缓存可省去首次准备 musl 的时间。
ZIG_GLOBAL_CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/zig" \
python3 bench/backends.py --workloads echo --builds 1 --warmups 0 --runs 1 \
  --output /tmp/gordon-backends-smoke.json

# 默认六项。使用全新的 Zig 缓存目录，保留预构建后的缓存。
env -u ZIG_GLOBAL_CACHE_DIR python3 bench/backends.py \
  --builds 3 --warmups 1 --runs 11 --output build/backends.json
```

`--output` 必填。`--workloads` 接受空格分隔的任务子集，默认按 [oracle.py](../bench/oracle.py) 的五项顺序，再做文件计数。单次试跑只验证流程。正式比较时应在空闲机器上复测，查看各轮样本的波动。

## 读懂构建时间

| JSON 键 | 发行版命令 | 计入的工作 |
| --- | --- | --- |
| `native.median_build_ns` | `bin/gordon build FILE.gd -o OUT` | [启动器](../bootstrap/launcher.c)直接调用相邻的编译器，生成静态 ELF |
| `native.median_explicit_build_ns` | `bin/gordon build --backend native --target x86_64-linux FILE.gd -o OUT` | 启动器检查输入、显式后端和输出路径，并调用同一自研编译器。每轮核对与默认路径的产物摘要一致 |
| `llvm.median_build_ns` | `bin/gordon build --backend llvm --target x86_64-linux FILE.gd -o OUT` | 启动器、Python CLI、生成 LLVM IR、编译 [C 运行时](../runtime/llvm.c) 并链接 |
| `c.median_build_ns` | `bin/gordon build --backend c --target x86_64-linux FILE.gd -o OUT` | 启动器、Python CLI、生成含运行时的 C11、编译并链接 |

比较用户常用命令时看表中第一、三、四行。要比较显式选择后端的命令，使用第二、三、四行。显式选择后端/目标或 `-g` 的暂存快照构建在规范路径、连续单/多文件（至多 512 个 `.gd` 文件）、合并输入不超过动态 16 MiB 快照上限时可直接由启动器处理（含原子替换已有单硬链接常规输出）；普通 `-o` 前置直通与源文件在前的交错参数直通保留无快照直通语义（不受 512 文件/16 MiB 限制）；项目构建、路径不明确、超上限输入或其他平台仍交给 Python CLI。两种口径都包含启动新进程和写出最终文件的成本。两条 native 路径产物相同，只运行默认产物计时。

脚本清除 `GORDONC`、`GORDON_CLANG` 和 `GORDON_CC` 覆盖，让两条外部路径使用同一个 Zig。[目标驱动](../tools/gordon/targets.py)自动调用 `zig cc -target x86_64-linux-musl`，保留发行配置的 `-O2`、浮点语义、`-s`、`-static` 和链接时的节回收。自研后端直接使用 Linux 系统调用，另外两条路径静态链接 musl。运行时、指令选择和链接方式都可能影响结果，不能据此单独归因于寄存器分配或 LLVM 优化器。

## 输入和验收

| 任务 | 使用原始源码的计时输入 |
| --- | --- |
| [scan](../bench/scan/main.gd) | 2,097,155 字节，64 次计数查询 |
| [echo](../bench/echo/main.gd) | 单个参数 `hello world`，含空格 |
| [mix](../bench/mix/main.gd) | 24,000,000 次整数依赖运算 |
| [sieve](../bench/sieve/main.gd) | 筛至 10,000,000，含上界 |
| [heapsort](../bench/heapsort/main.gd) | 400,000 个元素 |
| [wc](../bench/streams/main.gd) | [文件计数](streams.md)的固定 16 MiB 输入，使用相同种子和字节映射 |

前五项复用 [run.py](../bench/run.py) 的参考值和边界参数。`wc` 直接复用 [measure.py](../bench/streams/measure.py) 的文件生成器和独立参考结果，所有程序读同一批只读文件。每次构建都检查 x86-64 ELF 格式、无解释器和无动态库依赖。对主输入和边界输入逐次要求退出码为零、标准错误为空且标准输出逐字节符合参考值。另检查一次失败路径，回显缺参数、数字任务传入 `invalid`、文件计数打开不存在的 `missing`。这三类错误都要求退出码为 101、标准输出为空且诊断逐字节一致。失败时停止，不发布本次样本。

保留各后端的默认优化。周期扫描可以利用生成公式的周期性，素数筛可改变标记布局，文件计数可融合读取与归约。对应输入与结果相同，实际执行的指令和内存访问量可能不同。回显主要受进程启动影响。文件计数保留系统页缓存，不能推算冷盘吞吐量。

## 采样与 JSON

- 每个任务先给四条命令各做一次预构建和完整验收，成本记在 `preflight` 和 `explicit_preflight`，不计入中位数。默认在临时目录新建 Zig 全局与本地缓存。两路共用缓存，保留到所有任务完成。只有首次使用 Zig 编译时可能承担整套工具链准备成本，不能把每条预构建都视为冷缓存。外部设定 `ZIG_GLOBAL_CACHE_DIR` 时沿用该目录及原有内容。JSON 的 `protocol.zig_cache` 区分两种情况。
- 每轮构建都启动新进程并在新目录写入文件，计时到命令退出。正式数据反映驱动缓存已预热时的端到端构建，允许 Zig 复用缓存。输入生成、验收、额外去符号和摘要计算都在计时外。
- 运行最后一轮的原始产物，默认额外预热 1 轮，采样 11 轮。每次从启动进程到退出并收完输出，预热和采样都核对结果。数字任务每轮另测参数 `0`，文件计数另测空文件，单列为 `zero_ns`，不从主耗时扣除。各轮串行交错执行，按轮次循环左移顺序，用 `perf_counter_ns()` 计量墙钟时间，取中位数，不删除离群值。
- `workloads.<任务>.samples.<后端>` 下的 `builds`、`run_ns` 是原始样本，`median_build_ns`、`median_run_ns` 和 `median_raw_bytes` 是主要指标。显式 native 的原始构建见 `explicit_builds`。有节表时对副本执行 `strip --strip-all`，无节表时沿用原件，另报 `median_stripped_bytes`。每次构建都记录原件和去符号版本的 SHA-256。
- `machine`、`tools`、`runner_sha256`、`invocation` 和 `protocol` 记录机器、工具版本与摘要、脚本摘要、调用参数和命令模板。每项保留源文件摘要、输入、期望输出及错误契约。结束前复核工具、脚本、程序和输入摘要。不同机器或负载下的墙钟时间会有差异。
