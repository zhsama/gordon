# Gordan 0.1 实测报告

以下全部 7 套基准均在 **Linux x86-64 本机**采集，不替代其他目标平台的真实硬件测试（跨目标真实执行与模拟边界见[平台表](targets.md)）。在六个端到端运行任务中，**2/6** 项同时比 Blood 和 Rattle 的发布配置快至少 10 倍（未达 10 倍门槛：命令行回显、整数依赖链、堆排序、文件计数）；独立统计的三组扩展运行任务为矩阵乘法 **2/3**（前两档存在溢出检查与指令集差异）、编辑距离 **0/3**、子串查找 **1/3**。编译耗时须按具体标志口径区分，不可笼统归为一般意义上的 release/dev 达标：旧重优化发布配置（Blood 强制 `--lto full`、Rattle `--whole-program`、Rust `-O3` 不开 LTO）下为 **9/9** 项达标；旧开发配置对照（Gordan 默认无 DWARF 构建对比对方开发构建，`--scalar` 仅作整组消融）下为 **8/8** 项（未测文件计数）。本次 7 套采样运行在 1/8 个逻辑 CPU 的亲和性限制下，可能约束多线程对照编译器的并行度（即使全核可用，也并非所有工具均使用满额线程）。去符号 ELF 体积相对普通 Rust 发布版为 **6/6** 项不超过 1/10（比值 95.23×–545.31×，最低为文件计数 95.23×）；五项固定任务中，相对 Rust `s`/`z` 较小者为 **5/5** 项（80.23×–456.81×），相对直接系统调用的 Rust `no_std` 为 **0/5** 项（1.61×–4.20×）。这些结果仅描述给定输入、工具版本、编译选项与机器，不能推出任意程序的加速比。

独立归档的同版本补充编译摘要（不与上文 7 套混算通过率）：全核可用（8/8 逻辑 CPU）纯 `new-output` 同参数旧口径轨：旧重优化 **3/3**、旧开发（Gordan 无 DWARF）**2/3**（未达标：10,000 函数）。单文件同构重复函数 `scale.py` 公平补充编译（与上文 7 套严格分轨、`new-output` 与 `overwrite` 互不混算）：常用默认发布（组 A，Blood 默认 `--release` 与 Rattle `-O3`，跨已收录 4 轨，Rust 另作参考）为 **12/12**，`--scalar` 整组消融 **12/12**；无用户 DWARF 开发档（组 B，对比 `blood-dev` 与 `rattle-dev`，Rust 另作参考）为 1 CPU 新建 **3/3**（`--scalar` 整组消融 2/3）、1 CPU 覆盖 **3/3**（`--scalar` 整组消融 3/3）、8 CPU 新建 **2/3**（未达标：10,000 函数；`--scalar` 整组消融 2/3）、8 CPU 覆盖 **2/3**（未达标：10,000 函数；`--scalar` 整组消融 2/3）；真实 DWARF 调试档（组 C，`gordan build -g`）因 Rattle 不支持 DWARF 无法计入双目标 10× 达标率，且 `gordan -g` 仅含 DWARF 4 行表与函数名，区别于 `blood --symbols` / `rust-debug` 的全量 DWARF。该对照仅测单文件同构函数，不含依赖解析与 `gordan build --locked` 等多文件工程的 CPython 冷启动成本，不可外推至实际多文件工程；`--scalar` 为关闭多项可选优化（含 `reroll` 等）的整组消融，不能将其全部耗时或体积变化归因于单项 `reroll`。

倍数为对照中位数除以 Gordan 中位数。大于 1 表示 Gordan 更快或文件更小。所有门槛都用未四舍五入的中位数判断。各程序逐项列出，未用平均值掩盖未达标的结果。

## 运行时间

完整进程墙钟时间，单位为毫秒。包括进程启动、输入输出和分配。回显主要反映启动开销。文件计数读取 16 MiB 非周期合成输入，保留系统页缓存。

| 任务 | `gordan` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 0.397 | 16.468 | 4.113 | 16.305 |
| 命令行回显 | 0.166 | 0.419 | 0.231 | 0.570 |
| 整数依赖链 | 47.444 | 59.841 | 53.000 | 60.031 |
| 素数筛 | 2.830 | 35.779 | 44.328 | 44.089 |
| 堆排序 | 25.481 | 49.871 | 49.220 | 49.779 |
| 文件计数 | 3.210 | 17.896 | 42.689 | 57.473 |

下表首列为 Gordan 的毫秒数，其余列为运行速度倍数。

| 任务 | `gordan` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 0.397 | 41.52× | 10.37× | 41.11× |
| 命令行回显 | 0.166 | 2.52× | 1.39× | 3.42× |
| 整数依赖链 | 47.444 | 1.26× | 1.12× | 1.27× |
| 素数筛 | 2.830 | 12.64× | 15.66× | 15.58× |
| 堆排序 | 25.481 | 1.96× | 1.93× | 1.95× |
| 文件计数 | 3.210 | 5.58× | 13.30× | 17.91× |

未达 10 倍门槛的 4 项为命令行回显、整数依赖链、堆排序、文件计数。周期扫描的 21 次运行样本分布于 0.178–0.509 毫秒（极值比 (max/min) 2.87×，参数 0 基准中位数 0.170 毫秒），相对 Rattle 为 10.37×，受亚毫秒调度波动与闭式周期优化共同影响（详见下文）。

## 从源码到可执行文件

单位为毫秒。官方 7 套及旧口径 8 CPU 轨均为纯 `new-output`：每轮在全新空目录从源码生成**全新输出文件**（不是增量重建，也不是覆盖已有输出文件的热重建），计时涵盖命令包装/启动器与链接，排除预安装标准库、Rattle 证明（`--unproved`）、下载、去符号和结果核对。当前 Linux x86-64 启动器按路径区分：常规构建支持先 `-o` 后接连续 `.gd` 文件直通 `gordanc`（与旧源文件前置可交错选项的直通路径并存），均免 Python 且不受 512 文件上限与暂存快照内存预算约束；至多 512 个连续 `.gd` 文件及编译器与全部源文件合并输入不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`（且空闲 FD 充足、匿名映射成功）仅适用于 `-g`、选定 `--target`、显式原生后端及 `--emit-*` 等暂存快照快路径（覆盖规范路径的 `new-output` 与单硬链接常规已有产物 `overwrite`）；项目构建（`gordan.toml`/`gordan build --locked`）及其他未覆盖情形（暂存快路径超 512 文件或合并输入超预算、低 FD、选项夹在源文件间、非规范/符号链接/多硬链接/特殊路径、外部后端及非 Linux x86-64 主机）仍回退 Python CLI。该单文件对照不含多文件工程的依赖解析与 `gordan build --locked` 的 CPython 工程冷启动成本，补充对照仍须将 `new-output` 与 `overwrite` 分轨记录，不得将单文件耗时或达标数外推到实际多文件工程或超预算大文件。

### 旧重优化发布配置对照（Blood full LTO / Rattle whole-program / Rust -O3 不开 LTO）

下表保留既有 7 套参数口径：`blood` 强制使用 `--release --opt 3 --lto full`（显著慢于 Blood 实际默认 `--release`），`rattle` 使用 `--unproved -O3 --whole-program --no-fallback`，`rust` 使用 `-C opt-level=3 -C strip=symbols`（不开 LTO）；`gordan` 为默认无 DWARF 构建，在单文件同构 `scale.py` 上触发 `reroll` 折叠。不可将本表直接视作各工具默认 release 标志的对比。

| 任务 | `gordan` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 0.775 | 3,698.477 | 374.785 | 103.768 |
| 命令行回显 | 0.618 | 3,457.224 | 282.917 | 73.602 |
| 整数依赖链 | 0.658 | 3,594.576 | 333.676 | 94.636 |
| 素数筛 | 0.762 | 3,612.522 | 360.967 | 96.472 |
| 堆排序 | 0.737 | 3,569.397 | 361.507 | 110.459 |
| 文件计数 | 0.812 | 3,839.450 | 384.618 | 87.494 |
| 100 个函数 | 0.853 | 3,744.188 | 340.678 | 127.258 |
| 1,000 个函数 | 2.108 | 4,559.042 | 380.878 | 469.520 |
| 10,000 个函数 | 15.025 | 18,327.138 | 738.274 | 9,290.546 |

下表首列为 Gordan 的毫秒数，其余列为上述旧重优化发布配置的编译速度倍数。

| 任务 | `gordan` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 0.775 | 4,771.88× | 483.56× | 133.88× |
| 命令行回显 | 0.618 | 5,596.56× | 457.99× | 119.15× |
| 整数依赖链 | 0.658 | 5,460.37× | 506.87× | 143.76× |
| 素数筛 | 0.762 | 4,740.89× | 473.71× | 126.60× |
| 堆排序 | 0.737 | 4,845.88× | 490.79× | 149.96× |
| 文件计数 | 0.812 | 4,726.52× | 473.48× | 107.71× |
| 100 个函数 | 0.853 | 4,388.47× | 399.30× | 149.16× |
| 1,000 个函数 | 2.108 | 2,162.97× | 180.70× | 222.76× |
| 10,000 个函数 | 15.025 | 1,219.80× | 49.14× | 618.35× |

### 旧开发配置对照（Gordan 默认无 DWARF 对比对方开发构建）

Gordan 无独立 dev 档；下表中 `gordan` 仍为默认构建（不含 DWARF 调试信息、含 `reroll`），对照方为 `blood-dev`（仅 `.symtab` 无用户 DWARF）、`rattle-dev`（仅 `.symtab` 无用户 DWARF）与 `rust-debug`（`-C opt-level=0 -C debuginfo=2` 全量 DWARF）。在本次采样亲和限制下，该非对等旧口径中同时快于 `blood-dev` 和 `rattle-dev` 至少 10 倍的有 **8/8** 项。未测文件计数的开发配置。全表均为毫秒。带调试信息的 `gordan build -g` 未计入旧 7 套，另见补充公平对照流程。

| 任务 | `gordan` | `blood-dev` | `rattle-dev` | `rust-debug` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 0.775 | 430.040 | 19.821 | 79.848 |
| 命令行回显 | 0.618 | 408.658 | 14.167 | 67.483 |
| 整数依赖链 | 0.658 | 420.655 | 17.504 | 73.895 |
| 素数筛 | 0.762 | 440.430 | 18.070 | 77.613 |
| 堆排序 | 0.737 | 417.736 | 19.156 | 83.074 |
| 100 个函数 | 0.853 | 449.764 | 19.967 | 89.658 |
| 1,000 个函数 | 2.108 | 806.327 | 35.391 | 241.360 |
| 10,000 个函数 | 15.025 | 4,423.115 | 181.741 | 1,900.796 |

注意：本次采样亲和性限定为 1/8 个逻辑 CPU（`[7]`），会约束多线程编译器（Blood、Rattle、Rust）的构建并行度，而 Gordan 编译器为单线程；上表结果（含 10,000 个函数相对 `rattle-dev` 的 12.10×）仅反映该亲和限制下的构建时间，不能直接等同于不限核环境下的编译速度比。`gordan-scalar` 仅作为关闭可选优化（含 `reroll`）的消融参照（同样无 DWARF），不是 dev 档，且属于整组消融，不能将与默认构建的全部耗时或体积变化归因于单项 `reroll`。在 10,000 个函数（单文件同构单参纯整数函数树）上，`gordan-scalar` 构建耗时 19.886 毫秒、产物 485,151 字节（默认构建启用 `reroll` 后为 13,539 字节，Rust 发布版为 580,768 字节，默认构建相对 Rust 体积比值 42.90×、`gordan-scalar` 整组消融相对 Rust 体积比值仅 1.20×、相对 `gordan-scalar` 对 `rattle-dev` 构建比值 9.14×）。

## 可执行文件体积

去符号后的 ELF 文件字节数。Gordan 直接生成没有节表的独立 ELF。共享库体积不计入文件大小；固定任务中，`gordan`、`rattle`、`rust-nostd` 无动态库依赖；`blood` 依赖 `libc.so.6`；`rust` 依赖 `libgcc_s.so.1`、`libc.so.6`、`ld-linux-x86-64.so.2`；`rust-s`、`rust-z` 依赖 `libgcc_s.so.1`、`libc.so.6`。

| 任务 | `gordan` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 1,894 | 124,152 | 146,168 | 342,232 |
| 命令行回显 | 623 | 119,000 | 125,352 | 339,728 |
| 整数依赖链 | 1,279 | 124,968 | 142,072 | 341,392 |
| 素数筛 | 3,558 | 125,136 | 146,168 | 341,256 |
| 堆排序 | 1,763 | 124,024 | 150,264 | 342,184 |
| 文件计数 | 3,642 | 134,736 | 179,064 | 346,832 |

全部 6 项端到端任务中，常规动态链接 Rust 发布版相对 Gordan 为 **6/6** 项不超过 1/10（比值 95.23×–545.31×，最低项为文件计数 95.23×）。下表仅列出同时测了 `rust-s`、`rust-z` 与 `rust-nostd` 的 5 项固定任务（未测外部文件计数），因此下表常规 Rust 最低项显示为素数筛 95.91×，而计入上表全部 6 项时最低为文件计数 95.23×。五个固定任务中，Gordan 文件至多为 Rust 的 `s`、`z` 两种体积优化中较小者的十分之一的有 **5/5** 项（80.23×–456.81×）。与直接调用 Linux 接口、同样无动态库依赖的 Rust `no_std` 对照时，有 **0/5** 项达到同一目标（`rust-nostd` 去符号字节数为命令行回显 1,728、整数依赖链 5,368、周期扫描 5,464、素数筛 5,736、堆排序 5,992 字节，比值 1.61×–4.20×）。

| 任务 | `gordan` | `rust` | `rust-s` | `rust-z` | `rust-nostd` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 周期扫描 | 1,894 | 180.69× | 150.55× | 150.48× | 2.88× |
| 命令行回显 | 623 | 545.31× | 456.99× | 456.81× | 2.77× |
| 整数依赖链 | 1,279 | 266.92× | 223.17× | 223.09× | 4.20× |
| 素数筛 | 3,558 | 95.91× | 80.23× | 80.25× | 1.61× |
| 堆排序 | 1,763 | 194.09× | 162.44× | 162.56× | 3.40× |

## 优化的适用范围

下表是同一 Gordan 源码、同一编译器在不同优化设置下的运行毫秒数。`--scalar` 仅作整组消融开关（同时禁用多项可选转换），不代表开发构建档，差值也不能单独归因于 SIMD 或单项优化。

| 任务 | `gordan` | `gordan-scalar` |
| --- | ---: | ---: |
| 周期扫描 | 0.397 | 84.379 |
| 命令行回显 | 0.166 | 0.153 |
| 整数依赖链 | 47.444 | 52.859 |
| 素数筛 | 2.830 | 39.843 |
| 堆排序 | 25.481 | 34.793 |
| 文件计数 | 3.210 | 66.264 |

- [周期扫描](benchmarks.md)的字节来自已知仿射移位公式。默认编译器会合并 64 次只读查询为共享直方图；当周期内 256 个字节值均匀分布时（本输入长度 2,097,155、周期 32,768、余数 3 字节），编译器甚至不填充完整周期，仅按 16 字节对齐填充余数前缀，并用闭式公式写入 256 桶后再统计余数字节（仅非均匀周期才填充至多一个周期）。不能把逻辑扫描字节数除以耗时当作内存带宽。
- 素数筛的私有标记数组可按位存储，长距离置位操作能按缓存块合并执行。
- 堆排序中，默认编译器在证明全部写入值可放入无符号 32 位后启用紧凑向量存储（`compact_vec`，每元素 4 字节而非对照的 8 字节 `i64`）；整数依赖链会改写为掩码移位递推（`shifted_loops`），但每一步仍受数据依赖限制，堆排序还受数据相关分支与访存制约。
- [规模程序](scaling.md)由大量重复形状的单参数函数组成，默认构建能恢复循环（`reroll`）。实际项目的异构函数体、模块和调用关系会改变编译耗时与体积表现。

[文件计数](streams.md)使用与周期扫描不同的非周期外部输入。默认配置可流式分块处理并按 CPU 能力选择指令集。`--sse2` 和 `--avx2` 分别设置指令集上限，标量配置会保留整份文件。单位为毫秒。

| 任务 | `gordan` | `gordan-scalar` | `gordan-sse2` | `gordan-avx2` |
| --- | ---: | ---: | ---: | ---: |
| 文件计数 | 3.210 | 66.264 | 4.549 | 3.413 |

轮转顺序披露：`bench/streams/measure.py` 按固定 7 工具列表循环左移轮转，除排在当轮首位外，每个配置始终紧随同一前序工具运行；前序负载可能影响相邻读数（仅记录本次轮次拆分现象，不对底层成因作因果定论）。按本次 21 轮原始样本拆看：`gordan` 排在当轮首位（3/21 轮）中位数 2.304 ms，紧随 `rust`（18/21 轮）中位数 3.276 ms（全 21 轮中位数 3.210 ms）；`gordan-avx2` 排在当轮首位（3/21 轮）中位数 3.609 ms，紧随 `gordan-sse2`（18/21 轮）中位数 3.309 ms（全 21 轮中位数 3.413 ms）。全部 21 轮样本均原样保留、不剔除或重排轮次，本报告所有正式指标均以全部 21 轮中位数为准。

## 单线程矩阵乘法

采用 [rattle-bench 的公开规格](matmul.md)，矩阵边长 256。每项启动 3 个进程，每个进程预热至少一秒，测 7 次。下表为各进程中位数的中位数，单位为毫秒。仅计乘法内核，不计启动和生成输入。该组与上面的端到端运行分开统计。

| 任务 | `gordan` | `blood` | `rattle` | `rust` | `gordan-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 按列点积 | 0.807 | 21.821 | 19.720 | 21.948 | 37.384 |
| 按行累加 | 0.154 | 15.158 | 23.060 | 13.942 | 20.141 |
| 分块优化 | 0.151 | 1.042 | 0.861 | 0.808 | 20.195 |

按同一档比较，**2/3** 项同时领先 Blood 和 Rattle 至少 10 倍。前两档存在显著的基线与指令集不对称：（1）Blood（`BLOOD_CPU=x86-64-v3`）、Rust（`-C target-cpu=x86-64-v3`）及三方 `optimized` 源码（`i32x8` / `micro_avx2`）均面向 256 位 AVX2 `i32`；Gordan 默认构建在支持的 CPU 上运行时派发 512 位指令，对 `naive` 调用行向量内核（AVX-512 `vpmulld`），对 `reordered` 与 `optimized` 调用批处理内核，并在运行时确认输入元素全部落入有符号 16 位范围（本规格为 0–999）后缩窄打包并启用 AVX-512 VNNI（`vpdpwssd`）或 AVX2 `vpmaddwd`；（2）前两档中 Blood、Rattle 使用默认带溢出检查的源码（未选用上游 `-wrapping` 变体），本次 Rust 构建显式启用了 `-C overflow-checks=yes`，而 Gordan 整数运算默认回绕，溢出检查会阻碍对照编译器的循环重排与自动向量化。在三方均关闭热循环溢出检查并采用显式 SIMD 的 `optimized` 档，比值为 `blood` 6.89×、`rattle` 5.69×、`rust` 5.34×（未达 10 倍门槛）。下表首列为 Gordan 毫秒数，其余列为速度倍数。

| 任务 | `gordan` | `blood` | `rattle` | `rust` | `gordan-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 按列点积 | 0.807 | 27.02× | 24.42× | 27.18× | 46.30× |
| 按行累加 | 0.154 | 98.32× | 149.58× | 90.44× | 130.65× |
| 分块优化 | 0.151 | 6.89× | 5.69× | 5.34× | 133.46× |

## 单线程文本编辑距离

按[公开规格](edit-distance.md)生成 50 段四字符表文本，长度为 100 至 500。每轮计算所有两两组合，共涉及 101,465,075 个动态规划单元，距离总和为 234,871。每档启动 3 个进程，每个进程预热至少一秒后测 7 次。下表为各进程中位数的中位数，单位为毫秒。

| 任务 | `gordan` | `blood` | `rattle` | `rust` | `gordan-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 完整表 | 208.511 | 323.393 | 330.889 | 304.327 | 266.039 |
| 滚动两行 | 126.415 | 162.023 | 292.469 | 126.903 | 179.260 |
| 位并行 | 4.218 | 4.160 | 4.629 | 4.063 | 5.950 |

按同一档比较，**0/3** 项同时领先 Blood 和 Rattle 至少 10 倍。其中 Gordan 慢于对照的档位：位并行（`blood` 0.99×、`rattle` 1.10×、`rust` 0.96×）。前两档使用相同递推，但 Gordan 表项为 32 位且算术回绕，三方对照为 64 位表项并检查溢出（Blood/Rattle 未用 `-wrapping` 变体，本次 Rust 显式启用 `-C overflow-checks=yes`）；另外在 `tworow` 档中 Blood 与 Rattle 每行逐元素复制数组，Gordan 与 Rust 交换行引用。Gordan 位并行档按上游 `SPEC.md` 采用 3 块（3×64 行）条带展开的 Myers/Hyyrö 实现，与 Blood、Rattle、Rust 上游单块循环源码不同，构建掩码也计入耗时。下表首列为 Gordan 毫秒数，其余列为速度倍数。

| 任务 | `gordan` | `blood` | `rattle` | `rust` | `gordan-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 完整表 | 208.511 | 1.55× | 1.59× | 1.46× | 1.28× |
| 滚动两行 | 126.415 | 1.28× | 2.31× | 1.00× | 1.42× |
| 位并行 | 4.218 | 0.99× | 1.10× | 0.96× | 1.41× |

## 子串查找

对[同一批原始字节](find.md)查出全部匹配位置，包含重叠匹配。三种输入复用同一组可执行文件。Gordan 调用标准库 `str_find`（含自适应探针重选与失配前缀跳过，并可按 CPU 能力运行时派发至 AVX-512 宽向量筛选）；对照源码固定筛选首尾字节，且 Blood（`BLOOD_CPU=x86-64-v3`）与 Rust（`-C target-cpu=x86-64-v3`）目标指令集上限不同。单位为毫秒，包含启动、读取数据及查询、打印全部偏移量。该组与前六项端到端任务分开统计；单轮构建耗时与体积另记于原始 JSON。

| 任务 | `gordan` | `blood` | `rattle` | `rust` | `gordan-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 编译器源码 | 2.537 | 27.968 | 30.604 | 27.770 | 38.270 |
| 二进制数据 | 1.389 | 10.055 | 12.648 | 9.991 | 22.719 |
| 重复前缀 | 0.332 | 4.449 | 3.260 | 4.499 | 0.895 |

三种输入中，**1/3** 种同时领先 Blood 和 Rattle 至少 10 倍。未达 10 倍门槛项：二进制数据、重复前缀。下表首列为 Gordan 毫秒数，其余列为速度倍数。

| 任务 | `gordan` | `blood` | `rattle` | `rust` | `gordan-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 编译器源码 | 2.537 | 11.02× | 12.06× | 10.94× | 15.08× |
| 二进制数据 | 1.389 | 7.24× | 9.11× | 7.19× | 16.36× |
| 重复前缀 | 0.332 | 13.42× | 9.83× | 13.57× | 2.70× |

## 同一份 Gordan 源码的三种后端

在 Linux x86-64 上比较[原生直出、LLVM 和 C](backend-bench.md)。后两种通过 Zig 0.17.1 优化并静态链接 musl。为每种方式先预构建一次，再测 3 次，保留 Zig 缓存。上文跨语言编译速度与体积特征仅针对默认原生直出后端。下表为构建耗时中位数，单位为毫秒。原生列使用默认的单文件命令。

| 任务 | `native` | `llvm` | `c` |
| --- | ---: | ---: | ---: |
| 周期扫描 | 0.733 | 125.392 | 181.103 |
| 命令行回显 | 0.660 | 103.017 | 143.057 |
| 整数依赖链 | 0.699 | 111.408 | 163.138 |
| 素数筛 | 0.730 | 114.837 | 173.992 |
| 堆排序 | 0.748 | 121.579 | 170.059 |
| 文件计数 | 0.725 | 112.547 | 199.951 |

第一项任务的首次 LLVM 预构建用时 28.24 秒，包含首次准备目标库，未计入中位数。原始记录也包含显式选择原生后端的耗时，每轮确认两种原生命令的二进制相同。

运行每个后端的实际产物，每项预热一次，再测 11 次，取完整进程耗时的中位数，单位为毫秒。

| 任务 | `native` | `llvm` | `c` |
| --- | ---: | ---: | ---: |
| 周期扫描 | 0.340 | 56.725 | 56.892 |
| 命令行回显 | 0.137 | 0.225 | 0.225 |
| 整数依赖链 | 47.635 | 59.039 | 58.995 |
| 素数筛 | 2.674 | 40.286 | 40.339 |
| 堆排序 | 25.584 | 52.189 | 51.494 |
| 文件计数 | 2.872 | 26.585 | 26.556 |

直接构建得到的可执行文件大小，单位为字节，不再额外去符号。

| 任务 | `native` | `llvm` | `c` |
| --- | ---: | ---: | ---: |
| 周期扫描 | 1,894 | 26,152 | 25,704 |
| 命令行回显 | 623 | 24,376 | 23,864 |
| 整数依赖链 | 1,279 | 24,760 | 24,296 |
| 素数筛 | 3,558 | 25,848 | 25,112 |
| 堆排序 | 1,763 | 25,784 | 24,776 |
| 文件计数 | 3,642 | 29,864 | 29,496 |

## 补充编译对照（不限核与公平分组，`new-output` 与 `overwrite` 分轨，不与上文 7 套混算）

以下补充数据均经严格同版本 `bin/gordan` / `bin/gordanc` 与对照工具链摘要校验，单列统计，**不替换官方单核 `scaling.json`，也不跨组混算同一通过率**；Blood 实际默认 `--release`（无 `--lto full`）与旧重优化组（`--lto full`）严格分轨，**`new-output`（全新规范路径新建输出）与 `overwrite`（覆盖已有输出文件）严格分轨，绝不混用**。另须区分采样进程亲和性（`affinity`）、容器可用 CPU 集（`cpuset`）与实际生效的 cgroup `cpu.max`/配额，且虚拟机/容器内允许调度的逻辑 CPU 不等于硬件独占物理核心，可用 CPU 核数亦不等于所有工具均启用满额线程（Blood 默认按物理/cgroup 内存约束并发，Gordan 编译器单线程）。

### 同机全核可用（8/8 逻辑 CPU）旧重优化 / 旧开发参数对照 · 纯 `new-output`

沿用原 `bench/scale.py` 参数（纯 `new-output`，全量新测、零复用，每规模 3 轮全新空目录新建输出，与 `overwrite` 独立分轨；进程亲和 `[0, 1, 2, 3, 4, 5, 6, 7]`、容器 `cpuset=0-7`、有效 `cpu.max` 配额 `unlimited (max)`、虚拟化 `KVM`；允许调度的逻辑 CPU 不等于硬件独占物理核心）。下表与官方单核 `scaling.json` 并列对照，严禁混算。

| 规模 | 工具 | 1 CPU (ms) | 全核 (ms) | 相对本组 `gordan` |
| --- | --- | ---: | ---: | ---: |
| 100 函数 | `gordan` | 0.853 | 0.817 | - |
| 100 函数 | `gordan-scalar` | 0.809 | 0.802 | 0.98× |
| 100 函数 | `blood` | 3,744.188 | 2,348.514 | 2,874.58× |
| 100 函数 | `rattle` | 340.678 | 149.601 | 183.11× |
| 100 函数 | `rust` | 127.258 | 131.198 | 160.59× |
| 100 函数 | `blood-dev` | 449.764 | 398.103 | 487.28× |
| 100 函数 | `rattle-dev` | 19.967 | 21.832 | 26.72× |
| 100 函数 | `rust-debug` | 89.658 | 87.717 | 107.37× |
| 1,000 函数 | `gordan` | 2.108 | 2.170 | - |
| 1,000 函数 | `gordan-scalar` | 2.576 | 2.595 | 1.20× |
| 1,000 函数 | `blood` | 4,559.042 | 2,899.371 | 1,335.89× |
| 1,000 函数 | `rattle` | 380.878 | 156.505 | 72.11× |
| 1,000 函数 | `rust` | 469.520 | 479.117 | 220.75× |
| 1,000 函数 | `blood-dev` | 806.327 | 574.942 | 264.91× |
| 1,000 函数 | `rattle-dev` | 35.391 | 32.286 | 14.88× |
| 1,000 函数 | `rust-debug` | 241.360 | 254.250 | 117.15× |
| 10,000 函数 | `gordan` | 15.025 | 19.097 | - |
| 10,000 函数 | `gordan-scalar` | 19.886 | 21.506 | 1.13× |
| 10,000 函数 | `blood` | 18,327.138 | 13,578.563 | 711.05× |
| 10,000 函数 | `rattle` | 738.274 | 293.695 | 15.38× |
| 10,000 函数 | `rust` | 9,290.546 | 9,194.871 | 481.49× |
| 10,000 函数 | `blood-dev` | 4,423.115 | 2,191.911 | 114.78× |
| 10,000 函数 | `rattle-dev` | 181.741 | 88.628 | 4.64× |
| 10,000 函数 | `rust-debug` | 1,900.796 | 2,030.261 | 106.32× |

- 本轨独立达标数（同时相对 Blood 与 Rattle ≥ 10×，Rust 仅作参考，不与单核 7 套混算）：旧重优化发布 **3/3**；旧开发对照（Gordan 无 DWARF）**2/3**（未达标：10,000 函数）。

### 公平补充比较：1 CPU 可用 · `new-output`（新建不存在的输出文件）

输出模式 `new-output`；进程亲和 `[7]` / 在线逻辑 CPU `8` / 容器 `cpuset=0-7` / 有效 `cpu.max` 配额 `unlimited (max)` / 虚拟化 `KVM`。全部 Gordan 配置均经真实 `bin/gordan build`（含真实 `bin/gordan build -g`）构建，剥离前用 `readelf --debug-dump=decodedline` 核验用户源码 DWARF；本轨为 `new-output` 独立轨道（与 `overwrite` 严格分轨）；按各样本行真实 `origin` 统计，共 6 项同参数配置（18/45 行，表中标有 `*(复用)*`）复用自 `scaling.json`，其余 9 项配置（27/45 行）为本轨新测（仅新测配置在本轨内按轮次交错）。复用旧计时与本轨新测配置分属不同计时窗口、未同轮交错，因此跨窗口比值为不同窗口中位数之比；各组不混算通过率。启动器路径边界同上：常规先 `-o` 后接连续 `.gd` 文件与旧源文件前置均直通 `gordanc`（不受 512 文件与快照预算约束）；至多 512 个连续 `.gd` 文件与编译器及全部源文件**合并输入**不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`仅适用于 `-g` 等暂存快照快路径，覆盖规范路径 `new-output` 与单硬链接常规文件 `overwrite`（本轨 100、1,000、10,000 函数最大项 `main.gd` = 1,140,826 B，与 `gordanc` 745,770 B 合计 1,886,596 B，即 1.80 MiB / 1.89 MB，均在 16 MiB 上限内）；项目与未覆盖情形回退 Python CLI。`new-output` 与 `overwrite` 须严格分轨记录；该单文件同构对照不含依赖解析与 `gordan build --locked` 的 CPython 工程冷启动成本，切勿将单文件发布或 `-g` 达标结果外推到实际多文件工程、跨平台或超预算大文件。

**组 A：常用默认发布（Blood 实际默认 `--release` 无 `--lto full` / Rattle `-O3` 无 `--whole-program`）**

| 规模 | `gordan` (ms) | `gordan-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, 参考) | 相对 `gordan` | 相对 `gordan-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.853 *(复用)* | 0.809 *(复用)* | 814.194 | 389.360 | 127.258 *(复用)* | `gordan-scalar` 0.95× ｜ 双对照：`blood-release-default` 954.30×；`rattle-release-o3` 456.36× ｜ 参考：`rust` 149.16× | 双对照：`blood-release-default` 1,005.97×；`rattle-release-o3` 481.07× ｜ 参考：`rust` 157.23× |
| 1,000 函数 | 2.108 *(复用)* | 2.576 *(复用)* | 1,890.598 | 414.931 | 469.520 *(复用)* | `gordan-scalar` 1.22× ｜ 双对照：`blood-release-default` 896.96×；`rattle-release-o3` 196.86× ｜ 参考：`rust` 222.76× | 双对照：`blood-release-default` 733.86×；`rattle-release-o3` 161.06× ｜ 参考：`rust` 182.25× |
| 10,000 函数 | 15.025 *(复用)* | 19.886 *(复用)* | 12,883.428 | 820.520 | 9,290.546 *(复用)* | `gordan-scalar` 1.32× ｜ 双对照：`blood-release-default` 857.48×；`rattle-release-o3` 54.61× ｜ 参考：`rust` 618.35× | 双对照：`blood-release-default` 647.87×；`rattle-release-o3` 41.26× ｜ 参考：`rust` 467.20× |

- 本轨组 A 双目标达标数（同时相对 `blood-release-default` 与 `rattle-release-o3` ≥ 10×）：**3/3**（`--scalar` 整组消融：**3/3**；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust` 仅作参考，不计入双目标达标率。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`gordan`、`gordan-scalar`、`rust`）复用自 `scaling.json`，本轨新测为 `blood-release-default`、`rattle-release-o3`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

**组 B：无用户 DWARF 开发配置（Non-DWARF Dev）**

| 规模 | `gordan` (ms) | `gordan-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, 参考) | 相对 `gordan` | 相对 `gordan-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.853 *(复用)* | 0.809 *(复用)* | 449.764 *(复用)* | 19.967 *(复用)* | 87.496 | `gordan-scalar` 0.95× ｜ 双对照：`blood-dev` 527.16×；`rattle-dev` 23.40× ｜ 参考：`rust-dev-nodebug` 102.55× | 双对照：`blood-dev` 555.70×；`rattle-dev` 24.67× ｜ 参考：`rust-dev-nodebug` 108.10× |
| 1,000 函数 | 2.108 *(复用)* | 2.576 *(复用)* | 806.327 *(复用)* | 35.391 *(复用)* | 214.688 | `gordan-scalar` 1.22× ｜ 双对照：`blood-dev` 382.55×；`rattle-dev` 16.79× ｜ 参考：`rust-dev-nodebug` 101.86× | 双对照：`blood-dev` 312.98×；`rattle-dev` 13.74× ｜ 参考：`rust-dev-nodebug` 83.33× |
| 10,000 函数 | 15.025 *(复用)* | 19.886 *(复用)* | 4,423.115 *(复用)* | 181.741 *(复用)* | 1,586.927 | `gordan-scalar` 1.32× ｜ 双对照：`blood-dev` 294.39×；`rattle-dev` 12.10× ｜ 参考：`rust-dev-nodebug` 105.62× | 双对照：`blood-dev` 222.43×；`rattle-dev` 9.14× ｜ 参考：`rust-dev-nodebug` 79.80× |

- 本轨组 B 双目标达标数（同时相对 `blood-dev` 与 `rattle-dev` ≥ 10×）：**3/3**（`--scalar` 整组消融：**2/3**，未达标：10,000 函数；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust-dev-nodebug` 仅作参考，不计入双目标达标率（`rust-dev-nodebug` 含预编译标准库调试节，无用户 `main.rs` DWARF）。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`gordan`、`gordan-scalar`、`blood-dev`、`rattle-dev`）复用自 `scaling.json`，本轨新测为 `rust-dev-nodebug`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

**组 C：真实用户源码 DWARF 调试（真实 `gordan build -g`）**

调试级别口径差异：`gordan -g` 仅输出 DWARF 4 行表 + CU/函数名 + `.symtab`（不含局部变量类型、位置或 `.debug_loc`）；`blood-dev-symbols`、`blood-release-symbols` 与 `rust-debug`（`-C debuginfo=2`）输出全量 DWARF（含 `.debug_loc` 等）；`rust-dev-lines` / `rust-release-lines`（`-C debuginfo=line-tables-only`）在调试信息粒度上最接近 `gordan -g`。各配置实测 ELF 调试节见文末配置表。

| 规模 | `gordan-debug` (ms) | `gordan-debug-scalar` (ms) | `blood-dev-symbols` (ms, 全量 DWARF) | `blood-release-symbols` (ms, 全量 DWARF) | `rust-dev-lines` (ms, 行表参考) | `rust-release-lines` (ms, 行表参考) | `rust-debug` (ms, 全量参考) | 相对 `gordan-debug` | 相对 `gordan-debug-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 1.673 | 1.500 | 1,011.399 | 3,793.327 | 89.744 | 149.124 | 89.658 *(复用)* | `gordan-debug-scalar` 0.90× ｜ 单方 Blood（全量）：`blood-dev-symbols` 604.69×；`blood-release-symbols` 2,267.92× ｜ 参考 Rust：`rust-dev-lines` 53.66×；`rust-release-lines` 89.16×；`rust-debug` 53.60× | 单方 Blood（全量）：`blood-dev-symbols` 674.29×；`blood-release-symbols` 2,528.97× ｜ 参考 Rust：`rust-dev-lines` 59.83×；`rust-release-lines` 99.42×；`rust-debug` 59.77× |
| 1,000 函数 | 3.200 | 4.177 | 1,428.202 | 5,163.216 | 225.579 | 507.497 | 241.360 *(复用)* | `gordan-debug-scalar` 1.31× ｜ 单方 Blood（全量）：`blood-dev-symbols` 446.26×；`blood-release-symbols` 1,613.33× ｜ 参考 Rust：`rust-dev-lines` 70.49×；`rust-release-lines` 158.58×；`rust-debug` 75.42× | 单方 Blood（全量）：`blood-dev-symbols` 341.93×；`blood-release-symbols` 1,236.14× ｜ 参考 Rust：`rust-dev-lines` 54.01×；`rust-release-lines` 121.50×；`rust-debug` 57.78× |
| 10,000 函数 | 17.664 | 26.378 | 5,722.006 | 18,263.003 | 1,771.363 | 9,558.277 | 1,900.796 *(复用)* | `gordan-debug-scalar` 1.49× ｜ 单方 Blood（全量）：`blood-dev-symbols` 323.93×；`blood-release-symbols` 1,033.88× ｜ 参考 Rust：`rust-dev-lines` 100.28×；`rust-release-lines` 541.10×；`rust-debug` 107.61× | 单方 Blood（全量）：`blood-dev-symbols` 216.93×；`blood-release-symbols` 692.37× ｜ 参考 Rust：`rust-dev-lines` 67.15×；`rust-release-lines` 362.36×；`rust-debug` 72.06× |

- 不支持项保留：`rattle-debug` = `unsupported`（rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).）——因此本组无法计算同时领先 Blood 与 Rattle 的 10× 达标率，亦不得将不支持项计作达标。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`rust-debug`）复用自 `scaling.json`，本轨新测为 `gordan-debug`、`gordan-debug-scalar`、`blood-dev-symbols`、`blood-release-symbols`、`rust-dev-lines`、`rust-release-lines`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

### 公平补充比较：8 CPU 可用 · `new-output`（新建不存在的输出文件）

输出模式 `new-output`；进程亲和 `[0, 1, 2, 3, 4, 5, 6, 7]` / 在线逻辑 CPU `8` / 容器 `cpuset=0-7` / 有效 `cpu.max` 配额 `unlimited (max)` / 虚拟化 `KVM`。全部 Gordan 配置均经真实 `bin/gordan build`（含真实 `bin/gordan build -g`）构建，剥离前用 `readelf --debug-dump=decodedline` 核验用户源码 DWARF；本轨为 `new-output` 独立轨道（与 `overwrite` 严格分轨）；按各样本行真实 `origin` 统计，共 6 项同参数配置（18/45 行，表中标有 `*(复用)*`）复用自 `scaling-8cpu.json`，其余 9 项配置（27/45 行）为本轨新测（仅新测配置在本轨内按轮次交错）。复用旧计时与本轨新测配置分属不同计时窗口、未同轮交错，因此跨窗口比值为不同窗口中位数之比；各组不混算通过率。启动器路径边界同上：常规先 `-o` 后接连续 `.gd` 文件与旧源文件前置均直通 `gordanc`（不受 512 文件与快照预算约束）；至多 512 个连续 `.gd` 文件与编译器及全部源文件**合并输入**不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`仅适用于 `-g` 等暂存快照快路径，覆盖规范路径 `new-output` 与单硬链接常规文件 `overwrite`（本轨 100、1,000、10,000 函数最大项 `main.gd` = 1,140,826 B，与 `gordanc` 745,770 B 合计 1,886,596 B，即 1.80 MiB / 1.89 MB，均在 16 MiB 上限内）；项目与未覆盖情形回退 Python CLI。`new-output` 与 `overwrite` 须严格分轨记录；该单文件同构对照不含依赖解析与 `gordan build --locked` 的 CPython 工程冷启动成本，切勿将单文件发布或 `-g` 达标结果外推到实际多文件工程、跨平台或超预算大文件。

**组 A：常用默认发布（Blood 实际默认 `--release` 无 `--lto full` / Rattle `-O3` 无 `--whole-program`）**

| 规模 | `gordan` (ms) | `gordan-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, 参考) | 相对 `gordan` | 相对 `gordan-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.817 *(复用)* | 0.802 *(复用)* | 641.684 | 159.383 | 131.198 *(复用)* | `gordan-scalar` 0.98× ｜ 双对照：`blood-release-default` 785.42×；`rattle-release-o3` 195.08× ｜ 参考：`rust` 160.59× | 双对照：`blood-release-default` 799.76×；`rattle-release-o3` 198.65× ｜ 参考：`rust` 163.52× |
| 1,000 函数 | 2.170 *(复用)* | 2.595 *(复用)* | 911.424 | 177.284 | 479.117 *(复用)* | `gordan-scalar` 1.20× ｜ 双对照：`blood-release-default` 419.94×；`rattle-release-o3` 81.68× ｜ 参考：`rust` 220.75× | 双对照：`blood-release-default` 351.23×；`rattle-release-o3` 68.32× ｜ 参考：`rust` 184.64× |
| 10,000 函数 | 19.097 *(复用)* | 21.506 *(复用)* | 3,320.126 | 296.405 | 9,194.871 *(复用)* | `gordan-scalar` 1.13× ｜ 双对照：`blood-release-default` 173.86×；`rattle-release-o3` 15.52× ｜ 参考：`rust` 481.49× | 双对照：`blood-release-default` 154.38×；`rattle-release-o3` 13.78× ｜ 参考：`rust` 427.55× |

- 本轨组 A 双目标达标数（同时相对 `blood-release-default` 与 `rattle-release-o3` ≥ 10×）：**3/3**（`--scalar` 整组消融：**3/3**；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust` 仅作参考，不计入双目标达标率。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`gordan`、`gordan-scalar`、`rust`）复用自 `scaling-8cpu.json`，本轨新测为 `blood-release-default`、`rattle-release-o3`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

**组 B：无用户 DWARF 开发配置（Non-DWARF Dev）**

| 规模 | `gordan` (ms) | `gordan-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, 参考) | 相对 `gordan` | 相对 `gordan-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.817 *(复用)* | 0.802 *(复用)* | 398.103 *(复用)* | 21.832 *(复用)* | 84.253 | `gordan-scalar` 0.98× ｜ 双对照：`blood-dev` 487.28×；`rattle-dev` 26.72× ｜ 参考：`rust-dev-nodebug` 103.13× | 双对照：`blood-dev` 496.17×；`rattle-dev` 27.21× ｜ 参考：`rust-dev-nodebug` 105.01× |
| 1,000 函数 | 2.170 *(复用)* | 2.595 *(复用)* | 574.942 *(复用)* | 32.286 *(复用)* | 210.262 | `gordan-scalar` 1.20× ｜ 双对照：`blood-dev` 264.91×；`rattle-dev` 14.88× ｜ 参考：`rust-dev-nodebug` 96.88× | 双对照：`blood-dev` 221.56×；`rattle-dev` 12.44× ｜ 参考：`rust-dev-nodebug` 81.03× |
| 10,000 函数 | 19.097 *(复用)* | 21.506 *(复用)* | 2,191.911 *(复用)* | 88.628 *(复用)* | 1,547.673 | `gordan-scalar` 1.13× ｜ 双对照：`blood-dev` 114.78×；`rattle-dev` 4.64× ｜ 参考：`rust-dev-nodebug` 81.04× | 双对照：`blood-dev` 101.92×；`rattle-dev` 4.12× ｜ 参考：`rust-dev-nodebug` 71.96× |

- 本轨组 B 双目标达标数（同时相对 `blood-dev` 与 `rattle-dev` ≥ 10×）：**2/3**；未达标：10,000 函数（`--scalar` 整组消融：**2/3**，未达标：10,000 函数；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust-dev-nodebug` 仅作参考，不计入双目标达标率（`rust-dev-nodebug` 含预编译标准库调试节，无用户 `main.rs` DWARF）。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`gordan`、`gordan-scalar`、`blood-dev`、`rattle-dev`）复用自 `scaling-8cpu.json`，本轨新测为 `rust-dev-nodebug`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

**组 C：真实用户源码 DWARF 调试（真实 `gordan build -g`）**

调试级别口径差异：`gordan -g` 仅输出 DWARF 4 行表 + CU/函数名 + `.symtab`（不含局部变量类型、位置或 `.debug_loc`）；`blood-dev-symbols`、`blood-release-symbols` 与 `rust-debug`（`-C debuginfo=2`）输出全量 DWARF（含 `.debug_loc` 等）；`rust-dev-lines` / `rust-release-lines`（`-C debuginfo=line-tables-only`）在调试信息粒度上最接近 `gordan -g`。各配置实测 ELF 调试节见文末配置表。

| 规模 | `gordan-debug` (ms) | `gordan-debug-scalar` (ms) | `blood-dev-symbols` (ms, 全量 DWARF) | `blood-release-symbols` (ms, 全量 DWARF) | `rust-dev-lines` (ms, 行表参考) | `rust-release-lines` (ms, 行表参考) | `rust-debug` (ms, 全量参考) | 相对 `gordan-debug` | 相对 `gordan-debug-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 1.868 | 1.964 | 465.116 | 1,314.993 | 93.065 | 152.480 | 87.717 *(复用)* | `gordan-debug-scalar` 1.05× ｜ 单方 Blood（全量）：`blood-dev-symbols` 249.05×；`blood-release-symbols` 704.13× ｜ 参考 Rust：`rust-dev-lines` 49.83×；`rust-release-lines` 81.65×；`rust-debug` 46.97× | 单方 Blood（全量）：`blood-dev-symbols` 236.84×；`blood-release-symbols` 669.61× ｜ 参考 Rust：`rust-dev-lines` 47.39×；`rust-release-lines` 77.64×；`rust-debug` 44.67× |
| 1,000 函数 | 3.417 | 4.422 | 630.509 | 1,529.525 | 244.754 | 514.139 | 254.250 *(复用)* | `gordan-debug-scalar` 1.29× ｜ 单方 Blood（全量）：`blood-dev-symbols` 184.51×；`blood-release-symbols` 447.59× ｜ 参考 Rust：`rust-dev-lines` 71.62×；`rust-release-lines` 150.46×；`rust-debug` 74.40× | 单方 Blood（全量）：`blood-dev-symbols` 142.58×；`blood-release-symbols` 345.87× ｜ 参考 Rust：`rust-dev-lines` 55.35×；`rust-release-lines` 116.26×；`rust-debug` 57.49× |
| 10,000 函数 | 18.048 | 27.565 | 2,259.114 | 4,155.934 | 1,793.161 | 9,551.704 | 2,030.261 *(复用)* | `gordan-debug-scalar` 1.53× ｜ 单方 Blood（全量）：`blood-dev-symbols` 125.17×；`blood-release-symbols` 230.27× ｜ 参考 Rust：`rust-dev-lines` 99.36×；`rust-release-lines` 529.24×；`rust-debug` 112.49× | 单方 Blood（全量）：`blood-dev-symbols` 81.96×；`blood-release-symbols` 150.77× ｜ 参考 Rust：`rust-dev-lines` 65.05×；`rust-release-lines` 346.51×；`rust-debug` 73.65× |

- 不支持项保留：`rattle-debug` = `unsupported`（rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).）——因此本组无法计算同时领先 Blood 与 Rattle 的 10× 达标率，亦不得将不支持项计作达标。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`rust-debug`）复用自 `scaling-8cpu.json`，本轨新测为 `gordan-debug`、`gordan-debug-scalar`、`blood-dev-symbols`、`blood-release-symbols`、`rust-dev-lines`、`rust-release-lines`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

### 公平补充比较：1 CPU 可用 · `overwrite`（覆盖已有输出文件）

输出模式 `overwrite`；进程亲和 `[7]` / 在线逻辑 CPU `8` / 容器 `cpuset=0-7` / 有效 `cpu.max` 配额 `unlimited (max)` / 虚拟化 `KVM`。全部 Gordan 配置均经真实 `bin/gordan build`（含真实 `bin/gordan build -g`）构建，剥离前用 `readelf --debug-dump=decodedline` 核验用户源码 DWARF；本轨为 `overwrite` 独立轨道（与 `new-output` 严格分轨），全部 15 项配置（45/45 行）均为本轨全量新测、零复用，各配置在本轨内按轮次交错计时，不沿用 `new-output` 轨旧计时；各组不混算通过率。启动器路径边界同上：常规先 `-o` 后接连续 `.gd` 文件与旧源文件前置均直通 `gordanc`（不受 512 文件与快照预算约束）；至多 512 个连续 `.gd` 文件与编译器及全部源文件**合并输入**不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`仅适用于 `-g` 等暂存快照快路径，覆盖规范路径 `new-output` 与单硬链接常规文件 `overwrite`（本轨 100、1,000、10,000 函数最大项 `main.gd` = 1,140,826 B，与 `gordanc` 745,770 B 合计 1,886,596 B，即 1.80 MiB / 1.89 MB，均在 16 MiB 上限内）；项目与未覆盖情形回退 Python CLI。`new-output` 与 `overwrite` 须严格分轨记录；该单文件同构对照不含依赖解析与 `gordan build --locked` 的 CPython 工程冷启动成本，切勿将单文件发布或 `-g` 达标结果外推到实际多文件工程、跨平台或超预算大文件。

**组 A：常用默认发布（Blood 实际默认 `--release` 无 `--lto full` / Rattle `-O3` 无 `--whole-program`）**

| 规模 | `gordan` (ms) | `gordan-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, 参考) | 相对 `gordan` | 相对 `gordan-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.945 | 0.859 | 779.289 | 381.345 | 132.038 | `gordan-scalar` 0.91× ｜ 双对照：`blood-release-default` 824.30×；`rattle-release-o3` 403.37× ｜ 参考：`rust` 139.66× | 双对照：`blood-release-default` 907.53×；`rattle-release-o3` 444.10× ｜ 参考：`rust` 153.77× |
| 1,000 函数 | 2.228 | 2.690 | 1,911.065 | 397.824 | 488.173 | `gordan-scalar` 1.21× ｜ 双对照：`blood-release-default` 857.56×；`rattle-release-o3` 178.52× ｜ 参考：`rust` 219.06× | 双对照：`blood-release-default` 710.42×；`rattle-release-o3` 147.89× ｜ 参考：`rust` 181.47× |
| 10,000 函数 | 15.117 | 19.989 | 13,479.581 | 812.757 | 9,361.129 | `gordan-scalar` 1.32× ｜ 双对照：`blood-release-default` 891.70×；`rattle-release-o3` 53.77× ｜ 参考：`rust` 619.26× | 双对照：`blood-release-default` 674.33×；`rattle-release-o3` 40.66× ｜ 参考：`rust` 468.30× |

- 本轨组 A 双目标达标数（同时相对 `blood-release-default` 与 `rattle-release-o3` ≥ 10×）：**3/3**（`--scalar` 整组消融：**3/3**；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust` 仅作参考，不计入双目标达标率。

**组 B：无用户 DWARF 开发配置（Non-DWARF Dev）**

| 规模 | `gordan` (ms) | `gordan-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, 参考) | 相对 `gordan` | 相对 `gordan-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.945 | 0.859 | 494.632 | 19.606 | 82.328 | `gordan-scalar` 0.91× ｜ 双对照：`blood-dev` 523.20×；`rattle-dev` 20.74× ｜ 参考：`rust-dev-nodebug` 87.08× | 双对照：`blood-dev` 576.03×；`rattle-dev` 22.83× ｜ 参考：`rust-dev-nodebug` 95.88× |
| 1,000 函数 | 2.228 | 2.690 | 853.351 | 34.638 | 211.417 | `gordan-scalar` 1.21× ｜ 双对照：`blood-dev` 382.93×；`rattle-dev` 15.54× ｜ 参考：`rust-dev-nodebug` 94.87× | 双对照：`blood-dev` 317.22×；`rattle-dev` 12.88× ｜ 参考：`rust-dev-nodebug` 78.59× |
| 10,000 函数 | 15.117 | 19.989 | 4,620.850 | 220.164 | 1,579.662 | `gordan-scalar` 1.32× ｜ 双对照：`blood-dev` 305.68×；`rattle-dev` 14.56× ｜ 参考：`rust-dev-nodebug` 104.50× | 双对照：`blood-dev` 231.16×；`rattle-dev` 11.01× ｜ 参考：`rust-dev-nodebug` 79.02× |

- 本轨组 B 双目标达标数（同时相对 `blood-dev` 与 `rattle-dev` ≥ 10×）：**3/3**（`--scalar` 整组消融：**3/3**；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust-dev-nodebug` 仅作参考，不计入双目标达标率（`rust-dev-nodebug` 含预编译标准库调试节，无用户 `main.rs` DWARF）。

**组 C：真实用户源码 DWARF 调试（真实 `gordan build -g`）**

调试级别口径差异：`gordan -g` 仅输出 DWARF 4 行表 + CU/函数名 + `.symtab`（不含局部变量类型、位置或 `.debug_loc`）；`blood-dev-symbols`、`blood-release-symbols` 与 `rust-debug`（`-C debuginfo=2`）输出全量 DWARF（含 `.debug_loc` 等）；`rust-dev-lines` / `rust-release-lines`（`-C debuginfo=line-tables-only`）在调试信息粒度上最接近 `gordan -g`。各配置实测 ELF 调试节见文末配置表。

| 规模 | `gordan-debug` (ms) | `gordan-debug-scalar` (ms) | `blood-dev-symbols` (ms, 全量 DWARF) | `blood-release-symbols` (ms, 全量 DWARF) | `rust-dev-lines` (ms, 行表参考) | `rust-release-lines` (ms, 行表参考) | `rust-debug` (ms, 全量参考) | 相对 `gordan-debug` | 相对 `gordan-debug-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 1.658 | 1.586 | 1,005.100 | 3,743.601 | 90.210 | 148.664 | 96.692 | `gordan-debug-scalar` 0.96× ｜ 单方 Blood（全量）：`blood-dev-symbols` 606.08×；`blood-release-symbols` 2,257.40× ｜ 参考 Rust：`rust-dev-lines` 54.40×；`rust-release-lines` 89.64×；`rust-debug` 58.31× | 单方 Blood（全量）：`blood-dev-symbols` 633.93×；`blood-release-symbols` 2,361.15× ｜ 参考 Rust：`rust-dev-lines` 56.90×；`rust-release-lines` 93.76×；`rust-debug` 60.99× |
| 1,000 函数 | 2.981 | 4.125 | 1,459.033 | 5,104.959 | 226.318 | 504.807 | 246.737 | `gordan-debug-scalar` 1.38× ｜ 单方 Blood（全量）：`blood-dev-symbols` 489.46×；`blood-release-symbols` 1,712.55× ｜ 参考 Rust：`rust-dev-lines` 75.92×；`rust-release-lines` 169.35×；`rust-debug` 82.77× | 单方 Blood（全量）：`blood-dev-symbols` 353.69×；`blood-release-symbols` 1,237.52× ｜ 参考 Rust：`rust-dev-lines` 54.86×；`rust-release-lines` 122.37×；`rust-debug` 59.81× |
| 10,000 函数 | 16.150 | 29.662 | 5,961.513 | 17,914.370 | 1,761.821 | 9,549.006 | 2,008.219 | `gordan-debug-scalar` 1.84× ｜ 单方 Blood（全量）：`blood-dev-symbols` 369.14×；`blood-release-symbols` 1,109.26× ｜ 参考 Rust：`rust-dev-lines` 109.09×；`rust-release-lines` 591.28×；`rust-debug` 124.35× | 单方 Blood（全量）：`blood-dev-symbols` 200.98×；`blood-release-symbols` 603.95× ｜ 参考 Rust：`rust-dev-lines` 59.40×；`rust-release-lines` 321.93×；`rust-debug` 67.70× |

- 不支持项保留：`rattle-debug` = `unsupported`（rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).）——因此本组无法计算同时领先 Blood 与 Rattle 的 10× 达标率，亦不得将不支持项计作达标。

### 公平补充比较：8 CPU 可用 · `overwrite`（覆盖已有输出文件）

输出模式 `overwrite`；进程亲和 `[0, 1, 2, 3, 4, 5, 6, 7]` / 在线逻辑 CPU `8` / 容器 `cpuset=0-7` / 有效 `cpu.max` 配额 `unlimited (max)` / 虚拟化 `KVM`。全部 Gordan 配置均经真实 `bin/gordan build`（含真实 `bin/gordan build -g`）构建，剥离前用 `readelf --debug-dump=decodedline` 核验用户源码 DWARF；本轨为 `overwrite` 独立轨道（与 `new-output` 严格分轨），全部 15 项配置（45/45 行）均为本轨全量新测、零复用，各配置在本轨内按轮次交错计时，不沿用 `new-output` 轨旧计时；各组不混算通过率。启动器路径边界同上：常规先 `-o` 后接连续 `.gd` 文件与旧源文件前置均直通 `gordanc`（不受 512 文件与快照预算约束）；至多 512 个连续 `.gd` 文件与编译器及全部源文件**合并输入**不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`仅适用于 `-g` 等暂存快照快路径，覆盖规范路径 `new-output` 与单硬链接常规文件 `overwrite`（本轨 100、1,000、10,000 函数最大项 `main.gd` = 1,140,826 B，与 `gordanc` 745,770 B 合计 1,886,596 B，即 1.80 MiB / 1.89 MB，均在 16 MiB 上限内）；项目与未覆盖情形回退 Python CLI。`new-output` 与 `overwrite` 须严格分轨记录；该单文件同构对照不含依赖解析与 `gordan build --locked` 的 CPython 工程冷启动成本，切勿将单文件发布或 `-g` 达标结果外推到实际多文件工程、跨平台或超预算大文件。

**组 A：常用默认发布（Blood 实际默认 `--release` 无 `--lto full` / Rattle `-O3` 无 `--whole-program`）**

| 规模 | `gordan` (ms) | `gordan-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, 参考) | 相对 `gordan` | 相对 `gordan-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.873 | 0.871 | 630.427 | 186.151 | 131.654 | `gordan-scalar` 1.00× ｜ 双对照：`blood-release-default` 722.14×；`rattle-release-o3` 213.23× ｜ 参考：`rust` 150.81× | 双对照：`blood-release-default` 724.06×；`rattle-release-o3` 213.80× ｜ 参考：`rust` 151.21× |
| 1,000 函数 | 2.248 | 2.647 | 815.995 | 161.280 | 504.238 | `gordan-scalar` 1.18× ｜ 双对照：`blood-release-default` 363.00×；`rattle-release-o3` 71.75× ｜ 参考：`rust` 224.31× | 双对照：`blood-release-default` 308.29×；`rattle-release-o3` 60.93× ｜ 参考：`rust` 190.50× |
| 10,000 函数 | 15.547 | 24.294 | 3,119.554 | 283.149 | 9,143.942 | `gordan-scalar` 1.56× ｜ 双对照：`blood-release-default` 200.65×；`rattle-release-o3` 18.21× ｜ 参考：`rust` 588.15× | 双对照：`blood-release-default` 128.41×；`rattle-release-o3` 11.65× ｜ 参考：`rust` 376.38× |

- 本轨组 A 双目标达标数（同时相对 `blood-release-default` 与 `rattle-release-o3` ≥ 10×）：**3/3**（`--scalar` 整组消融：**3/3**；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust` 仅作参考，不计入双目标达标率。

**组 B：无用户 DWARF 开发配置（Non-DWARF Dev）**

| 规模 | `gordan` (ms) | `gordan-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, 参考) | 相对 `gordan` | 相对 `gordan-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.873 | 0.871 | 400.905 | 19.253 | 81.182 | `gordan-scalar` 1.00× ｜ 双对照：`blood-dev` 459.23×；`rattle-dev` 22.05× ｜ 参考：`rust-dev-nodebug` 92.99× | 双对照：`blood-dev` 460.45×；`rattle-dev` 22.11× ｜ 参考：`rust-dev-nodebug` 93.24× |
| 1,000 函数 | 2.248 | 2.647 | 521.953 | 28.814 | 204.951 | `gordan-scalar` 1.18× ｜ 双对照：`blood-dev` 232.19×；`rattle-dev` 12.82× ｜ 参考：`rust-dev-nodebug` 91.17× | 双对照：`blood-dev` 197.20×；`rattle-dev` 10.89× ｜ 参考：`rust-dev-nodebug` 77.43× |
| 10,000 函数 | 15.547 | 24.294 | 1,993.780 | 83.216 | 1,511.654 | `gordan-scalar` 1.56× ｜ 双对照：`blood-dev` 128.24×；`rattle-dev` 5.35× ｜ 参考：`rust-dev-nodebug` 97.23× | 双对照：`blood-dev` 82.07×；`rattle-dev` 3.43× ｜ 参考：`rust-dev-nodebug` 62.22× |

- 本轨组 B 双目标达标数（同时相对 `blood-dev` 与 `rattle-dev` ≥ 10×）：**2/3**；未达标：10,000 函数（`--scalar` 整组消融：**2/3**，未达标：10,000 函数；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust-dev-nodebug` 仅作参考，不计入双目标达标率（`rust-dev-nodebug` 含预编译标准库调试节，无用户 `main.rs` DWARF）。

**组 C：真实用户源码 DWARF 调试（真实 `gordan build -g`）**

调试级别口径差异：`gordan -g` 仅输出 DWARF 4 行表 + CU/函数名 + `.symtab`（不含局部变量类型、位置或 `.debug_loc`）；`blood-dev-symbols`、`blood-release-symbols` 与 `rust-debug`（`-C debuginfo=2`）输出全量 DWARF（含 `.debug_loc` 等）；`rust-dev-lines` / `rust-release-lines`（`-C debuginfo=line-tables-only`）在调试信息粒度上最接近 `gordan -g`。各配置实测 ELF 调试节见文末配置表。

| 规模 | `gordan-debug` (ms) | `gordan-debug-scalar` (ms) | `blood-dev-symbols` (ms, 全量 DWARF) | `blood-release-symbols` (ms, 全量 DWARF) | `rust-dev-lines` (ms, 行表参考) | `rust-release-lines` (ms, 行表参考) | `rust-debug` (ms, 全量参考) | 相对 `gordan-debug` | 相对 `gordan-debug-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 1.859 | 1.799 | 422.135 | 1,318.135 | 87.345 | 144.593 | 95.221 | `gordan-debug-scalar` 0.97× ｜ 单方 Blood（全量）：`blood-dev-symbols` 227.07×；`blood-release-symbols` 709.05× ｜ 参考 Rust：`rust-dev-lines` 46.98×；`rust-release-lines` 77.78×；`rust-debug` 51.22× | 单方 Blood（全量）：`blood-dev-symbols` 234.65×；`blood-release-symbols` 732.71× ｜ 参考 Rust：`rust-dev-lines` 48.55×；`rust-release-lines` 80.37×；`rust-debug` 52.93× |
| 1,000 函数 | 3.605 | 4.651 | 585.440 | 1,550.731 | 222.470 | 543.904 | 253.927 | `gordan-debug-scalar` 1.29× ｜ 单方 Blood（全量）：`blood-dev-symbols` 162.41×；`blood-release-symbols` 430.21× ｜ 参考 Rust：`rust-dev-lines` 61.72×；`rust-release-lines` 150.89×；`rust-debug` 70.44× | 单方 Blood（全量）：`blood-dev-symbols` 125.88×；`blood-release-symbols` 333.43× ｜ 参考 Rust：`rust-dev-lines` 47.84×；`rust-release-lines` 116.95×；`rust-debug` 54.60× |
| 10,000 函数 | 17.664 | 29.442 | 2,125.519 | 3,973.747 | 1,732.969 | 9,452.635 | 1,966.298 | `gordan-debug-scalar` 1.67× ｜ 单方 Blood（全量）：`blood-dev-symbols` 120.33×；`blood-release-symbols` 224.96× ｜ 参考 Rust：`rust-dev-lines` 98.10×；`rust-release-lines` 535.12×；`rust-debug` 111.31× | 单方 Blood（全量）：`blood-dev-symbols` 72.19×；`blood-release-symbols` 134.97× ｜ 参考 Rust：`rust-dev-lines` 58.86×；`rust-release-lines` 321.06×；`rust-debug` 66.78× |

- 不支持项保留：`rattle-debug` = `unsupported`（rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).）——因此本组无法计算同时领先 Blood 与 Rattle 的 10× 达标率，亦不得将不支持项计作达标。

## 复核数据

本机为 Intel(R) Xeon(R) Processor，系统为 `Linux-6.12.115+-x86_64-with-glibc2.41`。系统可见 8 个在线逻辑 CPU，本次七组采样进程亲和性限定在 1 个逻辑 CPU 上执行（亲和集合 `[7]`），这会限制多线程编译器与工具的并行度；进程亲和集、容器 `cpuset` 与实际生效的 cgroup `cpu.max` 配额须分别核对，且虚拟机/容器内允许调度的逻辑 CPU 不等于硬件独占物理核心。七组采集开始时间分别为 2026-12-31T13:39:18, 2026-12-31T13:44:44, 2026-12-31T13:45:12, 2026-12-31T13:47:32, 2026-12-31T13:48:35, 2026-12-31T13:50:27, 2026-12-31T13:50:34 UTC。工具按轮次交错运行，保留全部计时，不减去空进程耗时。共享环境的调度噪声对亚毫秒样本尤其明显。全部基准仅覆盖 Linux x86-64 本机直出与执行；跨目标验证分别处于本机、模拟器/兼容层（QEMU、Wine、FreeBSD QEMU TCG、Node WASI）与仅格式/链接检查（macOS Mach-O），详见[平台与测试范围](targets.md)。本报告另附同版本校验通过的 5 套补充编译对照数据及 5 份元文件（连同 7 套主数据共 17 份记录，见文末独立章节，不与 7 套混算）。

- [固定任务原始数据](../bench/results/linux-x86_64.json)每个配置构建 5 次，预热 2 次，运行 21 次。
- [文件计数原始数据](../bench/results/streams.json)每个配置构建 5 次，预热 2 次，运行 21 次。
- [规模原始数据](../bench/results/scaling.json)每个配置构建 3 次，每次运行 4 组输入核对输出，不记录该组运行耗时。
- [矩阵原始数据](../bench/results/matmul.json)含每次进程输出、输入校验值与上游源码摘要。
- [编辑距离原始数据](../bench/results/edit-distance.json)另含每次核对的工作量与距离总和。
- [子串查找原始数据](../bench/results/find.json)包含每条查询及预期偏移，每项预热一次、运行 11 次。
- [三个后端原始数据](../bench/results/backends.json)包含首次构建、热缓存构建、运行和体积数据。
- [8 CPU 旧重优化/旧开发独立轨（`scaling-8cpu.json`）](../bench/results/scaling-8cpu.json)与[元文件](../bench/results/scaling-8cpu-meta.json)：`new-output`，每规模构建 3 次，亲和 `[0, 1, 2, 3, 4, 5, 6, 7]`。
- [1 CPU 公平补充对照（`fair-scaling-1cpu.json`）](../bench/results/fair-scaling-1cpu.json)与[元文件](../bench/results/fair-scaling-1cpu-meta.json)：`new-output`，每规模构建 3 次，亲和 `[7]`。
- [8 CPU 公平补充对照（`fair-scaling-8cpu.json`）](../bench/results/fair-scaling-8cpu.json)与[元文件](../bench/results/fair-scaling-8cpu-meta.json)：`new-output`，每规模构建 3 次，亲和 `[0, 1, 2, 3, 4, 5, 6, 7]`。
- [1 CPU 公平补充对照（overwrite 原地覆盖）（`fair-scaling-1cpu-overwrite.json`）](../bench/results/fair-scaling-1cpu-overwrite.json)与[元文件](../bench/results/fair-scaling-1cpu-overwrite-meta.json)：`overwrite`，每规模构建 3 次，亲和 `[7]`。
- [8 CPU 公平补充对照（overwrite 原地覆盖）（`fair-scaling-8cpu-overwrite.json`）](../bench/results/fair-scaling-8cpu-overwrite.json)与[元文件](../bench/results/fair-scaling-8cpu-overwrite-meta.json)：`overwrite`，每规模构建 3 次，亲和 `[0, 1, 2, 3, 4, 5, 6, 7]`。

编译器 `bin/gordanc` 的 SHA-256 为 `6dcf362463424531e8a717458510898ab7f505cb01df4d1f33d653429e7da300`，启动器 `bin/gordan` 的 SHA-256 为 `9c75118874f70ba3525f5fd131349caccfe011a8f78dcbeed69a7675eac05ff3`。Rattle 使用与上游对应提交匹配的非官方预编译包，并以 `--unproved` 构建（跳过证明）。矩阵与编辑距离套件运行及构建均固定 `THREADS=1`、`BLOOD_THREADS=1`、`BLOOD_JOBS=1`。下表从原始 JSON 汇总各配置实际使用的版本与构建参数（含已收录补充轨的实测 ELF 调试节证据），来源和复现步骤见[对照环境](comparators.md)。

| 配置 | 版本 | 实际构建标志与关键环境 |
| --- | --- | --- |
| `gordan` | `gordan 0.1.0` | `build`；实测节: 无（sectionless，无用户 DWARF） |
| `gordan-scalar` | `gordan 0.1.0` | `build --scalar`；实测节: 无（sectionless，无用户 DWARF） |
| `blood` | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --release --opt 3 --lto full --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local` |
| `blood-dev` | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --dev --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local`；无用户源码 DWARF，实测节: .eh_frame, .symtab, .strtab |
| `rattle` | `rattle 3237c1496` | `--unproved -O3 --whole-program --no-fallback` |
| `rattle-dev` | `rattle 3237c1496` | `--unproved`；无用户源码 DWARF，实测节: .symtab, .strtab |
| `rust` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=3 -C strip=symbols`；无用户源码 DWARF，实测节: .eh_frame |
| `rust-debug` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=0 -C debuginfo=2`；含用户源码 DWARF，实测节: .debug_gdb_scripts, .eh_frame, .debug_loc, .debug_abbrev, .debug_info, .debug_aranges, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rust-s` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=s -C codegen-units=1 -C lto=fat -C panic=abort -C strip=symbols` |
| `rust-z` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=z -C codegen-units=1 -C lto=fat -C panic=abort -C strip=symbols` |
| `rust-nostd` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=z -C link-arg=-nostartfiles -C relocation-model=static -C link-arg=-static -C codegen-units=1 -C lto=fat -C panic=abort -C strip=symbols` |
| `rust（矩阵/编辑距离）` | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `-O -C target-cpu=x86-64-v3 -C overflow-checks=yes -C codegen-units=1` |
| `rattle（矩阵/编辑距离）` | `rattle 3237c1496` | `build --unproved -O3 --whole-program --no-fallback --threads 1` |
| `gordan-debug` *(补充)* | `gordan 0.1.0` | `build -g`；含用户源码 DWARF，实测节: .debug_line, .debug_abbrev, .debug_info, .symtab, .strtab |
| `gordan-debug-scalar` *(补充)* | `gordan 0.1.0` | `build -g --scalar`；含用户源码 DWARF，实测节: .debug_line, .debug_abbrev, .debug_info, .symtab, .strtab |
| `blood-release-default` *(补充)* | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --release --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local`；无用户源码 DWARF，实测节: .eh_frame |
| `blood-dev-symbols` *(补充)* | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --dev --symbols --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local`；含用户源码 DWARF，实测节: .eh_frame, .debug_abbrev, .debug_info, .debug_str, .debug_line, .debug_ranges, .debug_loc, .symtab, .strtab |
| `blood-release-symbols` *(补充)* | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --release --symbols --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local`；含用户源码 DWARF，实测节: .eh_frame, .debug_loc, .debug_abbrev, .debug_info, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rattle-release-o3` *(补充)* | `rattle 3237c1496` | `--unproved -O3`；无用户源码 DWARF，实测节: .symtab, .strtab |
| `rust-dev-nodebug` *(补充)* | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=0 -C debuginfo=0`；无用户源码 DWARF（仅预编译标准库调试节），实测节: .eh_frame, .debug_abbrev, .debug_info, .debug_aranges, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rust-dev-lines` *(补充)* | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=0 -C debuginfo=line-tables-only`；含用户源码 DWARF，实测节: .debug_gdb_scripts, .eh_frame, .debug_abbrev, .debug_info, .debug_aranges, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rust-release-lines` *(补充)* | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=3 -C debuginfo=line-tables-only`；含用户源码 DWARF，实测节: .debug_gdb_scripts, .eh_frame, .debug_abbrev, .debug_info, .debug_aranges, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rattle-debug` *(补充)* | `rattle 3237c1496` | `unsupported`（rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).） |

从仓库根目录运行 `python3 tools/bench_report.py --check` 可重建输入及参考输出，并核对七组（以及同目录中已收录的任何补充编译对照 JSON）的样本、中位数、脚本、源码清单、本报告及 HTML 模板渲染；当默认 `build/benchmarks.html` 存在于本地（或显式传入 `--html-out` / `--require-html`）时，也会同步校验 HTML 与当前渲染输出完全一致（SDK 发行包默认不含本地派生的 `build/benchmarks.html`，全新解包或只读 SDK 中缺省时不会因缺失该本地派生文件而报错；若改写了 `--markdown-out` 而未指定 `--html-out`/`--require-html`，则仅校验指定的 Markdown 与模板可渲染性）。加 `--require-local` 还会核对本地编译器与启动器，并重新编译各档 Gordan 程序（含 `gordan build -g` 时的真实 DWARF 核验），核对每轮记录的 ELF 大小与 SHA-256。运行 `python3 tools/bench_report.py` 可从原始 JSON 重新生成本报告及 `build/benchmarks.html`。这些检查只能发现不一致，不能替代在目标机器上复测。
