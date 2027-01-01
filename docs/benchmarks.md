# 端到端基准

[运行脚本](../bench/run.py)分别测量从源码到可执行文件的全量构建耗时、完整进程耗时和去符号后的 ELF 字节数。五项任务逐项报告，覆盖命令行回显、整数依赖链、素数筛、原地堆排序和重复字节扫描。结果只适用于所测输入、工具版本和机器。

## 复现

在 Linux x86-64 上使用 Python 3.11 以上版本及 GNU `strip`、`readelf`，临时目录须允许执行程序。只需准备选中的工具。Gordon 使用本仓库的 `bin/gordon` 和 `bin/gordonc`。其他工具的版本、CPU 要求、预编译标准库和 Rattle 包装脚本见[对照环境](comparators.md)。在仓库根目录运行下列命令。

```sh
# 只测 Gordon，默认写入 build/benchmarks.json
python3 bench/run.py

# 发布配置和五项任务的 Rust 体积对照
python3 bench/run.py --tools gordon blood rattle rust rust-s rust-z rust-nostd \
  --builds 3 --warmups 1 --runs 11 --output build/release.json

# 开发构建分别比较
python3 bench/run.py --tools gordon blood-dev rattle-dev rust-debug \
  --output build/dev.json

# 对比直接系统调用与标准库版本的输出，单个样本不用于性能结论
python3 bench/run.py --tools rust-nostd rust \
  --builds 1 --runs 1 --warmups 0 --output build/smoke.json
```

`--tools` 和 `--workloads` 分别接受空格分隔的任意子集，省略时只测 Gordon 的五项任务。所有配置都支持这五项任务。脚本不会下载依赖或跳过缺失工具，临时目录默认使用系统 `/tmp`（须位于仓库检出树外，见[对照环境](comparators.md#临时目录缓存与发布锁)）。若使用本次测试的独立工具目录，可在命令前设置 Rust 环境（正式采集直接调用工具链 `bin/rustc` 以排除 `rustup` 代理开销），并传入可信目录。脚本只为 Blood 在子 shell 加载其中的 `env.sh`，Rattle 使用其中的 `rattle/rattle` 和 `build-rattle[-dev]`。

```sh
RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo \
python3 bench/run.py --comparators /tmp/gordan-comparators \
  --tools gordon gordon-scalar blood rattle rust rust-s rust-z rust-nostd rust-debug blood-dev rattle-dev \
  --builds 5 --warmups 2 --runs 21 --output build/all.json
```

## 编译器回归检查

在 Linux x86-64 上，从源码仓库根目录运行 `python3 -B build.py`，再用 `python3 -B bench/compiler/check_performance.py` 复现 CI 检查。

前六组检查类型推断，每组都用同一个 `gordonc --check` 处理两份等长源码。前五组都声明含 1 个和 4,096 个类型参数的泛型实例，分别比较重复 4,096 次结构体构造、枚举构造、模式匹配、实参推断或字段访问的开销。第六组声明 32,000 个结构体和 32,000 个纯函数，比较函数返回同一类型与各自返回不同类型的开销。

第七组用 `gordonc --check` 检查嵌套字段访问。两份源码都沿着 704 层结构体取值 64 次。对照组从一个已知类型的参数取值，另一组从 `match` 的结果取值，用于检测是否在每一层重复扫描剩余的字段。

最后一组只编译一次，分别用 16 字节和 32 KiB 的字符串运行同一个程序。每次运行比较同一字符串的两个引用 32,768 次，验证所有比较均相等。两边指向同一个不可变字符串时，比较成本应与字符串长度无关。

脚本固定一个 CPU，每组预热一对，再交替顺序测量五对进程的用户态和内核态 CPU 总时间。每对用压力样例耗时除以对照耗时，五个比值的中位数超过 4 倍时 CI 失败。此阈值用于识别重复遍历类型表、完整类型实参列表或字符串内容带来的开销。伦敦路线的结果和性能另按 Dijkstra 基准检查。

## 输入与验收

各语言从命令行读取同一个参数。Rust 标准库版本和 Rattle 共用每个目录下的 `main.rs`。所有计算均为单线程，使用 64 位整数和受检索引。数组下标在 Gordon 为有符号数，在 Blood 和 Rust 源码中为无符号数，测试范围内均非负且可表示。Gordon 的加减乘回绕，Blood 使用 `@overflow(wrap)`，共享源码的热循环显式使用 `wrapping_*`。所有测试值的中间运算都在对应类型范围内。

`rust-nostd` 从各目录的 `nostd.rs` 构建。四个计算任务用 `include!` 编译同一份 `main.rs`，保留 `i64`、`usize`、`u8`、整数解析和数组边界检查。[共享代码](../bench/nostd)从 Linux 进程初始栈读取参数，用 `core` 格式化数字，直接调用 `write` 和 `exit`。三个数组任务使用 `alloc::vec!`，通过 `mmap` 获取匿名零页，释放时调用 `munmap`。[回显](../bench/echo/nostd.rs)直接写出参数字节和换行。各版本对无效参数的错误处理不在比较范围内。

| 程序 | 计时参数 | 工作量与标准输出，每行以 LF 结尾 |
| --- | ---: | --- |
| [echo](../bench/echo) | `hello world` | 原样回显单个参数及换行，观察小程序体积和启动开销 |
| [mix](../bench/mix) | 24000000 | 初值为参数，从 0 起逐轮异或右移 11 位的自身，再乘 1103515245、加轮号并保留低 31 位，最终输出 `641509779` |
| [sieve](../bench/sieve) | 10000000 | 分配 n+1 字节的零数组，从每个素数的平方起标记合数，扫描到含 n，依次输出素数个数 `664579` 和总和 `3203324994356` |
| [heapsort](../bench/heapsort) | 400000 | 由 n 播种，按 `(1664525 × state + 1013904223) mod 2³¹` 生成状态，右移 12 位后存入 64 位数组。原地大根堆升序排序，再从 0 起依次乘 65599、加元素并保留低 31 位，输出 `1842099052` |
| [scan](../bench/scan) | 2097155 | 从下标 0 起，按 `(37 × i + (i >> 7) + n) mod 256` 填充 n 字节。对 q 从 0 到 63，统计 `(n + 37 × q) mod 256` 在整个数组中的出现次数。从 0 起逐次乘 31、加次数并保留低 31 位，输出 `380565439` |

所有版本的 `scan` 源码都写了 64 次完整扫描。Gordon 默认构建会将只读查询[合并为一次直方图统计](../compiler/histogram.gd)。此外，初值公式在下标增加 32,768 后低八位不变，且完整周期内 256 个字节值均匀出现。若能排除别名和后续读取，[周期分析](../compiler/periods.gd)与[填充优化](../compiler/fills.gd)会保留原长度的分配：对均匀周期甚至不填充完整周期，仅按 16 字节对齐填充余数前缀，并用闭式公式写入 256 桶后再统计余数字节（非均匀周期才填充至多一个周期）。用 `bin/gordon build bench/scan/main.gd --stats -o build/scan` 可核对 `histograms=1 periodic=1`。在 `scan` 的均匀 32,768 字节周期输入上，该折叠把 2 MiB 填充与 64 轮完整扫描化简为常数级闭式计数加余数字节，因此端到端耗时主要反映进程启动而非扫描 134 MB，对照方则执行完整填充与扫描；通用非周期字节扫描吞吐必须以[外部文件计数](streams.md)（`wc`）为准，不能由 `scan` 推算。在 Linux x86-64 的 21 轮循环轮转实测中，`scan`（`gordon`）排在轮次首位时为 `0.191–0.196 ms`，紧随较重前序负载时为 `0.325–0.645 ms`（总中位 `0.367 ms`，极值比 `3.37×`，相对 Rattle `11.13×` 属窄幅结果）；此处仅记录已观测到的前序差异，不对底层微架构原因作因果外推。

`heapsort` 在默认构建下，编译器若证明全部写入 `vec` 的值均可放入无符号 32 位整数，会启用紧凑 4 字节存储（`compact_vec=1`），而对照使用 8 字节 `i64`。`mix` 会改写为掩码移位递推（`shifted_loops=1`）。`sieve` 的逻辑数组用字节表示每个标记。Gordon 默认构建证明数组未逃逸、只有跨步置 1 和查询时，会[按位存储](../compiler/flags.gd)，对短步长批量标记，并按字查找匹配的下标。用 `bin/gordon build bench/sieve/main.gd --stats -o build/sieve` 可核对 `flags=1`。用 `--scalar` 可比较关闭这些转换的程序。

[Python 参考实现](../bench/oracle.py)在计时外计算结果，使用任意精度整数、切片标记、内建排序和 `bytes.count`。每次构建后校验计时输入和附加输入，五项共 25 组，涵盖空字符串、中文、零长度、极小数组、素数、素数平方及 15、16、17 字节的扫描边界。每次预热和正式运行也必须退出码为零、标准错误为空且标准输出逐字节匹配。失败即停止，不写入本次结果。排序和扫描的校验值仍存在碰撞可能。输出校验无法替代算法审查。

## 采样方法

- **编译**默认每项 3 轮。每轮每个工具启动新进程，在全新空目录从源码生成**全新输出文件**（不是增量重建，也不是覆盖已有输出文件的热重建）。Blood 每次指定全新的绝对路径 `BLOOD_CACHE_DIR`。从启动命令到编译器退出计时，含命令包装/启动器和链接，排除下载、自举、预装标准库、Rattle 证明（`--unproved`）、外部去符号与输出校验。保留操作系统页缓存。没有测增量构建、无改动重建、覆盖已有文件重建或冷启动系统。
- **运行**取最后一次构建并去符号的程序，额外预热 1 轮，再采样 11 轮。每次均从 Python 启动新进程到收完输出并退出，包含调度、参数解析、内存分配和 I/O。四个计算任务每轮另测同一二进制的参数 `0`，估计极少计算时的进程开销，单独记录，不从总耗时相减。脚本没有测进程内部的纯计算时间。
- **次序**按工作负载分组。构建和运行各自从命令行指定的工具顺序开始，每轮将首项移到末尾。各工具串行交错执行，使用 `perf_counter_ns()` 记录墙钟耗时，取中位数，不删除离群值。报告仅按固定阈值（构建 `n>3` ≥ 5×、`n≤3` ≥ 2.5×，运行 ≥ 10×）标注显著单轮尖峰；未触线不代表零波动，首轮冷缓存构建与亚毫秒运行仍存在常规离散。单个命令限时 120 秒。建议在空闲机器上复测并检查原始样本的离散程度，尤其留意亚毫秒结果。脚本本身不锁频、不调整亲和性；若调用方通过 `taskset` 等方式限制进程亲和性，子进程会继承该限制，JSON 的 `machine.logical_cpus` 与 `machine.affinity` 会分别记录系统在线逻辑 CPU 总数和当前采样进程亲和集（注意 `nproc` 仅反映进程亲和集，容器可用 CPU 集与实际生效的 cgroup `cpu.max`/配额须另行核对，且虚拟机/容器内允许调度的逻辑 CPU 不等于硬件独占物理核心）。即使全核可用，也并非所有工具均使用满额线程（例如 Blood 默认按内存/cgroup 上限限制并发且 `--lto full` 链接期单线程，Gordon 编译器为单线程）。
- **体积**记录每次构建的原始文件长度。有节表的 ELF 用 `strip --strip-all` 处理，无节表的 ELF 保留原文件，记录 `sectionless`。比较文件字节数的中位数，另列 `readelf -Wd` 的直接动态依赖。共享库占用、安装体积、常驻内存与文件大小是不同指标。

## 配置和结果解读

| 配置 | 编译口径 |
| --- | --- |
| `gordon` | `bin/gordon build FILE.gd -o OUT`，默认无 DWARF 调试信息；无独立 dev 档，旧 7 套中作各组参照 |
| `gordon-scalar` / `gordon-sse2` / `gordon-avx2` | 分别加 `--scalar`、`--sse2` 或 `--avx2`；`--scalar` 仅作关闭可选优化（含 `reroll`/SIMD）的消融对照（仍无 DWARF），**不是**开发构建档 |
| `blood` / `blood-dev` | `blood build --offline`，旧重优化发布组强制加 `--release --opt 3 --lto full`（显著慢于 Blood 实际默认 `--release`）；`blood-dev` 用 `--dev`（仅 `.symtab`，无用户 DWARF）。固定本地工具链和 `BLOOD_CPU=x86-64-v3` |
| `rattle` / `rattle-dev` | 标准库预编译，均为 `--unproved`，不计证明且没有证明保证。旧重优化发布组加 `-O3 --whole-program --no-fallback`；`rattle-dev` 为默认开发构建（均仅 `.symtab`，Rattle 无 DWARF 选项） |
| `rust` / `rust-debug` | Rust 2024，目标 CPU 为 `x86-64-v3`。普通发布用 `-C opt-level=3 -C strip=symbols`（不开 LTO），调试用 `-C opt-level=0 -C debuginfo=2`（全量 DWARF） |
| `rust-s` / `rust-z` | 分别用 `opt-level=s`、`z`，均加 `codegen-units=1`、`lto=fat`、`panic=abort`、`strip=symbols` |
| `rust-nostd` | 五项均沿用 `rust-z` 的 Rust 2024、`x86-64-v3` 目标及优化设置，另加 `-C link-arg=-nostartfiles -C relocation-model=static -C link-arg=-static`，不链接 `std` 和 C 启动文件 |

JSON 中 `machine`、`tools`、`protocol` 记录平台、时间、版本、命令模板、文件摘要和轮次。选择 `rust-nostd` 时，`workloads.<任务>.sha256` 还包含共享目录 `../nostd/` 的源文件摘要。Rattle 的包装脚本记录摘要和预期标志，复核时应确认脚本内容。`workloads.<任务>.samples.<配置>` 中的 `builds` 保存每轮 `build_ns`、`raw_bytes`、`stripped_bytes`、`stripped_sha256` 和 `needed`，`run_ns` 与 `zero_ns` 保存运行样本，`median_*` 为中位数。

### 复核历史样本

`bench/results/` 中的发布样本与提交 `ab93eb575c17ef71e49ec61e574446e1b004803d` 的源码匹配。子串查找基准使用编译器源码生成输入，修改编译器后直接核对旧样本会报告 `find sources or scripts changed`。在有完整 Git 历史的仓库中，可导出当时的源码并独立核对，当前工作区保持不变。

```sh
snapshot=$(mktemp -d)
git archive ab93eb575c17ef71e49ec61e574446e1b004803d | tar -x -C "$snapshot"
(cd "$snapshot" && python3 -B tools/bench_report.py --check)
```

从根目录运行 `python3 tools/bench_report.py --check` 可重算七组发布样本（以及 `bench/results/` 中已收录的补充编译对照）的中位数，涵盖固定任务、[编译规模](scaling.md)、[外部文件计数](streams.md)、[单线程矩阵乘法](matmul.md)、[文本编辑距离](edit-distance.md)、[子串查找](find.md)和[后端对照](backend-bench.md)。命令会重新生成输入和参考答案，检查源文件及脚本清单是否完整，并核对 `docs/results.md` 以及 HTML 模板渲染；若本地已存在派生文件 `build/benchmarks.html`（或显式传入 `--html-out` / `--require-html`），也会同步校验 HTML 与当前渲染完全一致（SDK 发行包默认不含本地派生的 `build/benchmarks.html`，全新解包或只读 SDK 中缺省时不会因该派生文件不存在而失败）。加上 `--require-local` 会对照本地的启动器、编译器和 Zig 摘要，重新从源码编译各配置的 Gordon 程序（含补充轨中的真实 `gordon build -g` DWARF 核验），再核对每次记录的 ELF 大小和摘要。该命令仅运行本地工具链，不执行报告内的命令或程序。不同的 C 编译器版本可能生成不同的启动器。摘要用于发现不一致，无法证明测量来源或重现当时的机器负载。

同一工作负载、同一指标用对照中位数除以 Gordon 中位数。运行时间分别与 Blood 和 Rattle 发布配置比较；编译时间须明确区分旧重优化发布（Blood `--lto full` / Rattle `--whole-program` / Rust `-O3` 无 LTO）、旧开发对照（Gordon 默认无 DWARF vs 对方开发构建），以及单独归档的常用默认发布与真实 `gordon build -g`（含 DWARF 核验）公平补充比较，不可笼统合并为同一“dev/release 达标率”。五项固定任务的体积都要分别报告 Rust 普通发布、`rust-s` 和 `rust-z` 中较小者、以及直接系统调用的 `rust-nostd`；非周期外部[文件计数](streams.md)（`wc`）未纳入 `*-dev` 开发构建（故旧开发分母为 8/8 而非 9/9）及 `rust-s`/`rust-z`/`rust-nostd` 体积项（故分母为 5/5 与 0/5 而非 6/6）。只有相应比值达到 10，才能说该任务的 Gordon 文件至多为该配置的十分之一。不能将标准库版本的倍数套用到 `no_std`，不能跨编译器版本套用补充样本，也不能将单项结果外推为语言整体的优势。
