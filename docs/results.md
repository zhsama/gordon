# Gordon 0.1 实测报告

以下全部 7 套基准均在 **Linux x86-64 本机**采集，不替代其他目标平台的真实硬件测试（跨目标真实执行与模拟边界见[平台表](targets.md)）。在六个端到端运行任务中，**2/6** 项同时比 Blood 和 Rattle 的发布配置快至少 10 倍（未达 10 倍门槛：命令行回显、整数依赖链、堆排序、文件计数）；独立统计的三组扩展运行任务为矩阵乘法 **2/3**（前两档存在溢出检查与指令集差异）、编辑距离 **0/3**、子串查找 **2/3**。编译耗时须按具体标志口径区分，不可笼统归为一般意义上的 release/dev 达标：旧重优化发布配置（Blood 强制 `--lto full`、Rattle `--whole-program`、Rust `-O3` 不开 LTO）下为 **9/9** 项达标；旧开发配置对照（Gordon 默认无 DWARF 构建对比对方开发构建，`--scalar` 仅作整组消融）下为 **8/8** 项（未测文件计数）。本次 7 套采样运行在 1/8 个逻辑 CPU 的亲和性限制下，可能约束多线程对照编译器的并行度（即使全核可用，也并非所有工具均使用满额线程）。去符号 ELF 体积相对普通 Rust 发布版为 **6/6** 项不超过 1/10（比值 95.23×–545.34×，最低为文件计数 95.23×）；五项固定任务中，相对 Rust `s`/`z` 较小者为 **5/5** 项（80.23×–456.83×），相对直接系统调用的 Rust `no_std` 为 **0/5** 项（1.61×–4.20×）。这些结果仅描述给定输入、工具版本、编译选项与机器，不能推出任意程序的加速比。

独立归档的同版本补充编译摘要（不与上文 7 套混算通过率）：全核可用（8/8 逻辑 CPU）纯 `new-output` 同参数旧口径轨：旧重优化 **3/3**、旧开发（Gordon 无 DWARF）**2/3**（未达标：10,000 函数）。单文件同构重复函数 `scale.py` 公平补充编译（与上文 7 套严格分轨、`new-output` 与 `overwrite` 互不混算）：常用默认发布（组 A，Blood 默认 `--release` 与 Rattle `-O3`，跨已收录 4 轨，Rust 另作参考）为 **12/12**，`--scalar` 整组消融 **12/12**；无用户 DWARF 开发档（组 B，对比 `blood-dev` 与 `rattle-dev`，Rust 另作参考）为 1 CPU 新建 **3/3**（`--scalar` 整组消融 2/3）、1 CPU 覆盖 **3/3**（`--scalar` 整组消融 2/3）、8 CPU 新建 **2/3**（未达标：10,000 函数；`--scalar` 整组消融 2/3）、8 CPU 覆盖 **2/3**（未达标：10,000 函数；`--scalar` 整组消融 2/3）；真实 DWARF 调试档（组 C，`gordon build -g`）因 Rattle 不支持 DWARF 无法计入双目标 10× 达标率，且 `gordon -g` 仅含 DWARF 4 行表与函数名，区别于 `blood --symbols` / `rust-debug` 的全量 DWARF。该对照仅测单文件同构函数，不含依赖解析与 `gordon build --locked` 等多文件工程的 CPython 冷启动成本，不可外推至实际多文件工程；`--scalar` 为关闭多项可选优化（含 `reroll` 等）的整组消融，不能将其全部耗时或体积变化归因于单项 `reroll`。

倍数为对照中位数除以 Gordon 中位数。大于 1 表示 Gordon 更快或文件更小。所有门槛都用未四舍五入的中位数判断。各程序逐项列出，未用平均值掩盖未达标的结果。

## 运行时间

完整进程墙钟时间，单位为毫秒。包括进程启动、输入输出和分配。回显主要反映启动开销。文件计数读取 16 MiB 非周期合成输入，保留系统页缓存。

| 任务 | `gordon` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 0.367 | 16.370 | 4.081 | 16.160 |
| 命令行回显 | 0.169 | 0.429 | 0.236 | 0.566 |
| 整数依赖链 | 47.707 | 59.987 | 53.191 | 60.309 |
| 素数筛 | 2.764 | 35.993 | 44.242 | 43.282 |
| 堆排序 | 25.366 | 49.675 | 49.182 | 49.898 |
| 文件计数 | 2.775 | 17.199 | 41.972 | 56.719 |

下表首列为 Gordon 的毫秒数，其余列为运行速度倍数。

| 任务 | `gordon` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 0.367 | 44.63× | 11.13× | 44.05× |
| 命令行回显 | 0.169 | 2.54× | 1.39× | 3.35× |
| 整数依赖链 | 47.707 | 1.26× | 1.11× | 1.26× |
| 素数筛 | 2.764 | 13.02× | 16.01× | 15.66× |
| 堆排序 | 25.366 | 1.96× | 1.94× | 1.97× |
| 文件计数 | 2.775 | 6.20× | 15.13× | 20.44× |

未达 10 倍门槛的 4 项为命令行回显、整数依赖链、堆排序、文件计数。周期扫描的 21 次运行样本分布于 0.191–0.645 毫秒（极值比 (max/min) 3.37×，参数 0 基准中位数 0.172 毫秒），相对 Rattle 为 11.13×，受亚毫秒调度波动与闭式周期优化共同影响（详见下文）。

## 从源码到可执行文件

单位为毫秒。官方 7 套及旧口径 8 CPU 轨均为纯 `new-output`：每轮在全新空目录从源码生成**全新输出文件**（不是增量重建，也不是覆盖已有输出文件的热重建），计时涵盖命令包装/启动器与链接，排除预安装标准库、Rattle 证明（`--unproved`）、下载、去符号和结果核对。当前 Linux x86-64 启动器按路径区分：常规构建支持先 `-o` 后接连续 `.gd` 文件直通 `gordonc`（与旧源文件前置可交错选项的直通路径并存），均免 Python 且不受 512 文件上限与暂存快照内存预算约束；至多 512 个连续 `.gd` 文件及编译器与全部源文件合并输入不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`（且空闲 FD 充足、匿名映射成功）仅适用于 `-g`、选定 `--target`、显式原生后端及 `--emit-*` 等暂存快照快路径（覆盖规范路径的 `new-output` 与单硬链接常规已有产物 `overwrite`）；项目构建（`gordon.toml`/`gordon build --locked`）及其他未覆盖情形（暂存快路径超 512 文件或合并输入超预算、低 FD、选项夹在源文件间、非规范/符号链接/多硬链接/特殊路径、外部后端及非 Linux x86-64 主机）仍回退 Python CLI。该单文件对照不含多文件工程的依赖解析与 `gordon build --locked` 的 CPython 工程冷启动成本，补充对照仍须将 `new-output` 与 `overwrite` 分轨记录，不得将单文件耗时或达标数外推到实际多文件工程或超预算大文件。

### 旧重优化发布配置对照（Blood full LTO / Rattle whole-program / Rust -O3 不开 LTO）

下表保留既有 7 套参数口径：`blood` 强制使用 `--release --opt 3 --lto full`（显著慢于 Blood 实际默认 `--release`），`rattle` 使用 `--unproved -O3 --whole-program --no-fallback`，`rust` 使用 `-C opt-level=3 -C strip=symbols`（不开 LTO）；`gordon` 为默认无 DWARF 构建，在单文件同构 `scale.py` 上触发 `reroll` 折叠。不可将本表直接视作各工具默认 release 标志的对比。

| 任务 | `gordon` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 0.811 | 3,570.877 | 355.507 | 106.393 |
| 命令行回显 | 0.625 | 3,347.788 | 306.760 | 72.863 |
| 整数依赖链 | 0.646 | 3,537.975 | 354.584 | 94.032 |
| 素数筛 | 0.751 | 3,501.144 | 376.362 | 98.037 |
| 堆排序 | 0.700 | 3,445.960 | 357.950 | 110.364 |
| 文件计数 | 0.791 | 3,698.050 | 419.247 | 88.851 |
| 100 个函数 | 0.810 | 3,572.238 | 354.025 | 128.858 |
| 1,000 个函数 | 2.072 | 4,437.366 | 383.700 | 463.434 |
| 10,000 个函数 | 14.525 | 17,884.640 | 765.246 | 9,050.629 |

下表首列为 Gordon 的毫秒数，其余列为上述旧重优化发布配置的编译速度倍数。

| 任务 | `gordon` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 0.811 | 4,402.90× | 438.34× | 131.18× |
| 命令行回显 | 0.625 | 5,352.96× | 490.50× | 116.51× |
| 整数依赖链 | 0.646 | 5,476.74× | 548.89× | 145.56× |
| 素数筛 | 0.751 | 4,662.30× | 501.18× | 130.55× |
| 堆排序 | 0.700 | 4,921.98× | 511.27× | 157.64× |
| 文件计数 | 0.791 | 4,672.49× | 529.72× | 112.26× |
| 100 个函数 | 0.810 | 4,410.25× | 437.08× | 159.09× |
| 1,000 个函数 | 2.072 | 2,141.68× | 185.19× | 223.68× |
| 10,000 个函数 | 14.525 | 1,231.27× | 52.68× | 623.09× |

### 旧开发配置对照（Gordon 默认无 DWARF 对比对方开发构建）

Gordon 无独立 dev 档；下表中 `gordon` 仍为默认构建（不含 DWARF 调试信息、含 `reroll`），对照方为 `blood-dev`（仅 `.symtab` 无用户 DWARF）、`rattle-dev`（仅 `.symtab` 无用户 DWARF）与 `rust-debug`（`-C opt-level=0 -C debuginfo=2` 全量 DWARF）。在本次采样亲和限制下，该非对等旧口径中同时快于 `blood-dev` 和 `rattle-dev` 至少 10 倍的有 **8/8** 项。未测文件计数的开发配置。全表均为毫秒。带调试信息的 `gordon build -g` 未计入旧 7 套，另见补充公平对照流程。

| 任务 | `gordon` | `blood-dev` | `rattle-dev` | `rust-debug` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 0.811 | 423.897 | 22.108 | 80.455 |
| 命令行回显 | 0.625 | 407.277 | 17.796 | 66.525 |
| 整数依赖链 | 0.646 | 407.308 | 20.015 | 74.340 |
| 素数筛 | 0.751 | 420.503 | 20.428 | 77.450 |
| 堆排序 | 0.700 | 409.496 | 21.137 | 78.867 |
| 100 个函数 | 0.810 | 448.277 | 22.250 | 90.763 |
| 1,000 个函数 | 2.072 | 805.232 | 47.528 | 239.713 |
| 10,000 个函数 | 14.525 | 4,143.002 | 179.293 | 1,861.995 |

注意：本次采样亲和性限定为 1/8 个逻辑 CPU（`[7]`），会约束多线程编译器（Blood、Rattle、Rust）的构建并行度，而 Gordon 编译器为单线程；上表结果（含 10,000 个函数相对 `rattle-dev` 的 12.34×）仅反映该亲和限制下的构建时间，不能直接等同于不限核环境下的编译速度比。`gordon-scalar` 仅作为关闭可选优化（含 `reroll`）的消融参照（同样无 DWARF），不是 dev 档，且属于整组消融，不能将与默认构建的全部耗时或体积变化归因于单项 `reroll`。在 10,000 个函数（单文件同构单参纯整数函数树）上，`gordon-scalar` 构建耗时 18.937 毫秒、产物 485,151 字节（默认构建启用 `reroll` 后为 13,539 字节，Rust 发布版为 580,768 字节，默认构建相对 Rust 体积比值 42.90×、`gordon-scalar` 整组消融相对 Rust 体积比值仅 1.20×、相对 `gordon-scalar` 对 `rattle-dev` 构建比值 9.47×）。

## 可执行文件体积

去符号后的 ELF 文件字节数。Gordon 直接生成没有节表的独立 ELF。共享库体积不计入文件大小；固定任务中，`gordon`、`rattle`、`rust-nostd` 无动态库依赖；`blood` 依赖 `libc.so.6`；`rust` 依赖 `libgcc_s.so.1`、`libc.so.6`、`ld-linux-x86-64.so.2`；`rust-s`、`rust-z` 依赖 `libgcc_s.so.1`、`libc.so.6`。

| 任务 | `gordon` | `blood` | `rattle` | `rust` |
| --- | ---: | ---: | ---: | ---: |
| 周期扫描 | 1,894 | 124,152 | 146,168 | 342,248 |
| 命令行回显 | 623 | 119,000 | 125,352 | 339,744 |
| 整数依赖链 | 1,279 | 124,968 | 142,072 | 341,392 |
| 素数筛 | 3,558 | 125,136 | 146,168 | 341,272 |
| 堆排序 | 1,763 | 124,024 | 150,264 | 342,200 |
| 文件计数 | 3,642 | 134,736 | 179,064 | 346,832 |

全部 6 项端到端任务中，常规动态链接 Rust 发布版相对 Gordon 为 **6/6** 项不超过 1/10（比值 95.23×–545.34×，最低项为文件计数 95.23×）。下表仅列出同时测了 `rust-s`、`rust-z` 与 `rust-nostd` 的 5 项固定任务（未测外部文件计数），因此下表常规 Rust 最低项显示为素数筛 95.92×，而计入上表全部 6 项时最低为文件计数 95.23×。五个固定任务中，Gordon 文件至多为 Rust 的 `s`、`z` 两种体积优化中较小者的十分之一的有 **5/5** 项（80.23×–456.83×）。与直接调用 Linux 接口、同样无动态库依赖的 Rust `no_std` 对照时，有 **0/5** 项达到同一目标（`rust-nostd` 去符号字节数为命令行回显 1,728、整数依赖链 5,368、周期扫描 5,464、素数筛 5,736、堆排序 5,992 字节，比值 1.61×–4.20×）。

| 任务 | `gordon` | `rust` | `rust-s` | `rust-z` | `rust-nostd` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 周期扫描 | 1,894 | 180.70× | 150.55× | 150.48× | 2.88× |
| 命令行回显 | 623 | 545.34× | 457.01× | 456.83× | 2.77× |
| 整数依赖链 | 1,279 | 266.92× | 223.17× | 223.09× | 4.20× |
| 素数筛 | 3,558 | 95.92× | 80.23× | 80.25× | 1.61× |
| 堆排序 | 1,763 | 194.10× | 162.45× | 162.57× | 3.40× |

## 优化的适用范围

下表是同一 Gordon 源码、同一编译器在不同优化设置下的运行毫秒数。`--scalar` 仅作整组消融开关（同时禁用多项可选转换），不代表开发构建档，差值也不能单独归因于 SIMD 或单项优化。

| 任务 | `gordon` | `gordon-scalar` |
| --- | ---: | ---: |
| 周期扫描 | 0.367 | 84.625 |
| 命令行回显 | 0.169 | 0.152 |
| 整数依赖链 | 47.707 | 52.989 |
| 素数筛 | 2.764 | 39.869 |
| 堆排序 | 25.366 | 34.360 |
| 文件计数 | 2.775 | 65.204 |

- [周期扫描](benchmarks.md)的字节来自已知仿射移位公式。默认编译器会合并 64 次只读查询为共享直方图；当周期内 256 个字节值均匀分布时（本输入长度 2,097,155、周期 32,768、余数 3 字节），编译器甚至不填充完整周期，仅按 16 字节对齐填充余数前缀，并用闭式公式写入 256 桶后再统计余数字节（仅非均匀周期才填充至多一个周期）。不能把逻辑扫描字节数除以耗时当作内存带宽。
- 素数筛的私有标记数组可按位存储，长距离置位操作能按缓存块合并执行。
- 堆排序中，默认编译器在证明全部写入值可放入无符号 32 位后启用紧凑向量存储（`compact_vec`，每元素 4 字节而非对照的 8 字节 `i64`）；整数依赖链会改写为掩码移位递推（`shifted_loops`），但每一步仍受数据依赖限制，堆排序还受数据相关分支与访存制约。
- [规模程序](scaling.md)由大量重复形状的单参数函数组成，默认构建能恢复循环（`reroll`）。实际项目的异构函数体、模块和调用关系会改变编译耗时与体积表现。

[文件计数](streams.md)使用与周期扫描不同的非周期外部输入。默认配置可流式分块处理并按 CPU 能力选择指令集。`--sse2` 和 `--avx2` 分别设置指令集上限，标量配置会保留整份文件。单位为毫秒。

| 任务 | `gordon` | `gordon-scalar` | `gordon-sse2` | `gordon-avx2` |
| --- | ---: | ---: | ---: | ---: |
| 文件计数 | 2.775 | 65.204 | 3.866 | 2.729 |

轮转顺序披露：`bench/streams/measure.py` 按固定 7 工具列表循环左移轮转，除排在当轮首位外，每个配置始终紧随同一前序工具运行；前序负载可能影响相邻读数（仅记录本次轮次拆分现象，不对底层成因作因果定论）。按本次 21 轮原始样本拆看：`gordon` 排在当轮首位（3/21 轮）中位数 2.066 ms，紧随 `rust`（18/21 轮）中位数 2.958 ms（全 21 轮中位数 2.775 ms）；`gordon-avx2` 排在当轮首位（3/21 轮）中位数 3.002 ms，紧随 `gordon-sse2`（18/21 轮）中位数 2.696 ms（全 21 轮中位数 2.729 ms）。全部 21 轮样本均原样保留、不剔除或重排轮次，本报告所有正式指标均以全部 21 轮中位数为准。

## 单线程矩阵乘法

采用 [rattle-bench 的公开规格](matmul.md)，矩阵边长 256。每项启动 3 个进程，每个进程预热至少一秒，测 7 次。下表为各进程中位数的中位数，单位为毫秒。仅计乘法内核，不计启动和生成输入。该组与上面的端到端运行分开统计。

| 任务 | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 按列点积 | 0.804 | 21.773 | 19.698 | 21.745 | 36.569 |
| 按行累加 | 0.156 | 15.277 | 22.905 | 14.683 | 20.122 |
| 分块优化 | 0.149 | 0.851 | 0.863 | 0.811 | 20.314 |

按同一档比较，**2/3** 项同时领先 Blood 和 Rattle 至少 10 倍。前两档存在显著的基线与指令集不对称：（1）Blood（`BLOOD_CPU=x86-64-v3`）、Rust（`-C target-cpu=x86-64-v3`）及三方 `optimized` 源码（`i32x8` / `micro_avx2`）均面向 256 位 AVX2 `i32`；Gordon 默认构建在支持的 CPU 上运行时派发 512 位指令，对 `naive` 调用行向量内核（AVX-512 `vpmulld`），对 `reordered` 与 `optimized` 调用批处理内核，并在运行时确认输入元素全部落入有符号 16 位范围（本规格为 0–999）后缩窄打包并启用 AVX-512 VNNI（`vpdpwssd`）或 AVX2 `vpmaddwd`；（2）前两档中 Blood、Rattle 使用默认带溢出检查的源码（未选用上游 `-wrapping` 变体），本次 Rust 构建显式启用了 `-C overflow-checks=yes`，而 Gordon 整数运算默认回绕，溢出检查会阻碍对照编译器的循环重排与自动向量化。在三方均关闭热循环溢出检查并采用显式 SIMD 的 `optimized` 档，比值为 `blood` 5.70×、`rattle` 5.79×、`rust` 5.44×（未达 10 倍门槛）。下表首列为 Gordon 毫秒数，其余列为速度倍数。

| 任务 | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 按列点积 | 0.804 | 27.08× | 24.50× | 27.05× | 45.48× |
| 按行累加 | 0.156 | 97.71× | 146.49× | 93.91× | 128.69× |
| 分块优化 | 0.149 | 5.70× | 5.79× | 5.44× | 136.18× |

## 单线程文本编辑距离

按[公开规格](edit-distance.md)生成 50 段四字符表文本，长度为 100 至 500。每轮计算所有两两组合，共涉及 101,465,075 个动态规划单元，距离总和为 234,871。每档启动 3 个进程，每个进程预热至少一秒后测 7 次。下表为各进程中位数的中位数，单位为毫秒。

| 任务 | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 完整表 | 207.275 | 325.099 | 330.284 | 304.939 | 267.866 |
| 滚动两行 | 126.474 | 163.273 | 292.811 | 126.844 | 179.441 |
| 位并行 | 4.194 | 4.142 | 4.638 | 4.061 | 5.919 |

按同一档比较，**0/3** 项同时领先 Blood 和 Rattle 至少 10 倍。其中 Gordon 慢于对照的档位：位并行（`blood` 0.99×、`rattle` 1.11×、`rust` 0.97×）。前两档使用相同递推，但 Gordon 表项为 32 位且算术回绕，三方对照为 64 位表项并检查溢出（Blood/Rattle 未用 `-wrapping` 变体，本次 Rust 显式启用 `-C overflow-checks=yes`）；另外在 `tworow` 档中 Blood 与 Rattle 每行逐元素复制数组，Gordon 与 Rust 交换行引用。Gordon 位并行档按上游 `SPEC.md` 采用 3 块（3×64 行）条带展开的 Myers/Hyyrö 实现，与 Blood、Rattle、Rust 上游单块循环源码不同，构建掩码也计入耗时。下表首列为 Gordon 毫秒数，其余列为速度倍数。

| 任务 | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 完整表 | 207.275 | 1.57× | 1.59× | 1.47× | 1.29× |
| 滚动两行 | 126.474 | 1.29× | 2.32× | 1.00× | 1.42× |
| 位并行 | 4.194 | 0.99× | 1.11× | 0.97× | 1.41× |

## 子串查找

对[同一批原始字节](find.md)查出全部匹配位置，包含重叠匹配。三种输入复用同一组可执行文件。Gordon 调用标准库 `str_find`（含自适应探针重选与失配前缀跳过，并可按 CPU 能力运行时派发至 AVX-512 宽向量筛选）；对照源码固定筛选首尾字节，且 Blood（`BLOOD_CPU=x86-64-v3`）与 Rust（`-C target-cpu=x86-64-v3`）目标指令集上限不同。单位为毫秒，包含启动、读取数据及查询、打印全部偏移量。该组与前六项端到端任务分开统计；单轮构建耗时与体积另记于原始 JSON。

| 任务 | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 编译器源码 | 2.356 | 27.585 | 29.979 | 27.369 | 37.843 |
| 二进制数据 | 1.285 | 9.758 | 12.349 | 9.710 | 22.386 |
| 重复前缀 | 0.318 | 4.386 | 3.232 | 4.422 | 0.914 |

三种输入中，**2/3** 种同时领先 Blood 和 Rattle 至少 10 倍。未达 10 倍门槛项：二进制数据。下表首列为 Gordon 毫秒数，其余列为速度倍数。

| 任务 | `gordon` | `blood` | `rattle` | `rust` | `gordon-scalar` |
| --- | ---: | ---: | ---: | ---: | ---: |
| 编译器源码 | 2.356 | 11.71× | 12.72× | 11.61× | 16.06× |
| 二进制数据 | 1.285 | 7.60× | 9.61× | 7.56× | 17.43× |
| 重复前缀 | 0.318 | 13.78× | 10.15× | 13.89× | 2.87× |

## 同一份 Gordon 源码的三种后端

在 Linux x86-64 上比较[原生直出、LLVM 和 C](backend-bench.md)。后两种通过 Zig 0.17.1 优化并静态链接 musl。为每种方式先预构建一次，再测 3 次，保留 Zig 缓存。上文跨语言编译速度与体积特征仅针对默认原生直出后端。下表为构建耗时中位数，单位为毫秒。原生列使用默认的单文件命令。

| 任务 | `native` | `llvm` | `c` |
| --- | ---: | ---: | ---: |
| 周期扫描 | 0.669 | 116.014 | 172.085 |
| 命令行回显 | 0.567 | 92.819 | 130.168 |
| 整数依赖链 | 0.611 | 105.306 | 151.265 |
| 素数筛 | 0.658 | 109.658 | 166.005 |
| 堆排序 | 0.706 | 114.982 | 165.940 |
| 文件计数 | 0.670 | 104.946 | 189.461 |

第一项任务的首次 LLVM 预构建用时 25.81 秒，包含首次准备目标库，未计入中位数。原始记录也包含显式选择原生后端的耗时，每轮确认两种原生命令的二进制相同。

运行每个后端的实际产物，每项预热一次，再测 11 次，取完整进程耗时的中位数，单位为毫秒。

| 任务 | `native` | `llvm` | `c` |
| --- | ---: | ---: | ---: |
| 周期扫描 | 0.253 | 56.624 | 56.685 |
| 命令行回显 | 0.144 | 0.227 | 0.228 |
| 整数依赖链 | 47.588 | 58.622 | 58.628 |
| 素数筛 | 2.627 | 40.575 | 40.556 |
| 堆排序 | 25.520 | 51.207 | 50.932 |
| 文件计数 | 1.953 | 25.841 | 25.662 |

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

以下补充数据均经严格同版本 `bin/gordon` / `bin/gordonc` 与对照工具链摘要校验，单列统计，**不替换官方单核 `scaling.json`，也不跨组混算同一通过率**；Blood 实际默认 `--release`（无 `--lto full`）与旧重优化组（`--lto full`）严格分轨，**`new-output`（全新规范路径新建输出）与 `overwrite`（覆盖已有输出文件）严格分轨，绝不混用**。另须区分采样进程亲和性（`affinity`）、容器可用 CPU 集（`cpuset`）与实际生效的 cgroup `cpu.max`/配额，且虚拟机/容器内允许调度的逻辑 CPU 不等于硬件独占物理核心，可用 CPU 核数亦不等于所有工具均启用满额线程（Blood 默认按物理/cgroup 内存约束并发，Gordon 编译器单线程）。

### 同机全核可用（8/8 逻辑 CPU）旧重优化 / 旧开发参数对照 · 纯 `new-output`

沿用原 `bench/scale.py` 参数（纯 `new-output`，全量新测、零复用，每规模 3 轮全新空目录新建输出，与 `overwrite` 独立分轨；进程亲和 `[0, 1, 2, 3, 4, 5, 6, 7]`、容器 `cpuset=0-7`、有效 `cpu.max` 配额 `unlimited (max)`、虚拟化 `KVM`；允许调度的逻辑 CPU 不等于硬件独占物理核心）。下表与官方单核 `scaling.json` 并列对照，严禁混算。

| 规模 | 工具 | 1 CPU (ms) | 全核 (ms) | 相对本组 `gordon` |
| --- | --- | ---: | ---: | ---: |
| 100 函数 | `gordon` | 0.810 | 0.839 | - |
| 100 函数 | `gordon-scalar` | 0.797 | 0.767 | 0.91× |
| 100 函数 | `blood` | 3,572.238 | 2,604.995 | 3,103.51× |
| 100 函数 | `rattle` | 354.025 | 140.558 | 167.46× |
| 100 函数 | `rust` | 128.858 | 129.164 | 153.88× |
| 100 函数 | `blood-dev` | 448.277 | 372.754 | 444.09× |
| 100 函数 | `rattle-dev` | 22.250 | 20.618 | 24.56× |
| 100 函数 | `rust-debug` | 90.763 | 87.365 | 104.08× |
| 1,000 函数 | `gordon` | 2.072 | 2.053 | - |
| 1,000 函数 | `gordon-scalar` | 2.480 | 2.528 | 1.23× |
| 1,000 函数 | `blood` | 4,437.366 | 3,127.697 | 1,523.56× |
| 1,000 函数 | `rattle` | 383.700 | 136.235 | 66.36× |
| 1,000 函数 | `rust` | 463.434 | 470.754 | 229.31× |
| 1,000 函数 | `blood-dev` | 805.232 | 505.970 | 246.47× |
| 1,000 函数 | `rattle-dev` | 47.528 | 26.350 | 12.84× |
| 1,000 函数 | `rust-debug` | 239.713 | 251.795 | 122.65× |
| 10,000 函数 | `gordon` | 14.525 | 19.239 | - |
| 10,000 函数 | `gordon-scalar` | 18.937 | 20.332 | 1.06× |
| 10,000 函数 | `blood` | 17,884.640 | 13,412.494 | 697.14× |
| 10,000 函数 | `rattle` | 765.246 | 300.792 | 15.63× |
| 10,000 函数 | `rust` | 9,050.629 | 9,158.151 | 476.01× |
| 10,000 函数 | `blood-dev` | 4,143.002 | 1,926.556 | 100.14× |
| 10,000 函数 | `rattle-dev` | 179.293 | 88.315 | 4.59× |
| 10,000 函数 | `rust-debug` | 1,861.995 | 1,873.834 | 97.40× |

- 本轨独立达标数（同时相对 Blood 与 Rattle ≥ 10×，Rust 仅作参考，不与单核 7 套混算）：旧重优化发布 **3/3**；旧开发对照（Gordon 无 DWARF）**2/3**（未达标：10,000 函数）。

### 公平补充比较：1 CPU 可用 · `new-output`（新建不存在的输出文件）

输出模式 `new-output`；进程亲和 `[7]` / 在线逻辑 CPU `8` / 容器 `cpuset=0-7` / 有效 `cpu.max` 配额 `unlimited (max)` / 虚拟化 `KVM`。全部 Gordon 配置均经真实 `bin/gordon build`（含真实 `bin/gordon build -g`）构建，剥离前用 `readelf --debug-dump=decodedline` 核验用户源码 DWARF；本轨为 `new-output` 独立轨道（与 `overwrite` 严格分轨）；按各样本行真实 `origin` 统计，共 6 项同参数配置（18/45 行，表中标有 `*(复用)*`）复用自 `scaling.json`，其余 9 项配置（27/45 行）为本轨新测（仅新测配置在本轨内按轮次交错）。复用旧计时与本轨新测配置分属不同计时窗口、未同轮交错，因此跨窗口比值为不同窗口中位数之比；各组不混算通过率。启动器路径边界同上：常规先 `-o` 后接连续 `.gd` 文件与旧源文件前置均直通 `gordonc`（不受 512 文件与快照预算约束）；至多 512 个连续 `.gd` 文件与编译器及全部源文件**合并输入**不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`仅适用于 `-g` 等暂存快照快路径，覆盖规范路径 `new-output` 与单硬链接常规文件 `overwrite`（本轨 100、1,000、10,000 函数最大项 `main.gd` = 1,140,826 B，与 `gordonc` 745,766 B 合计 1,886,592 B，即 1.80 MiB / 1.89 MB，均在 16 MiB 上限内）；项目与未覆盖情形回退 Python CLI。`new-output` 与 `overwrite` 须严格分轨记录；该单文件同构对照不含依赖解析与 `gordon build --locked` 的 CPython 工程冷启动成本，切勿将单文件发布或 `-g` 达标结果外推到实际多文件工程、跨平台或超预算大文件。

**组 A：常用默认发布（Blood 实际默认 `--release` 无 `--lto full` / Rattle `-O3` 无 `--whole-program`）**

| 规模 | `gordon` (ms) | `gordon-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, 参考) | 相对 `gordon` | 相对 `gordon-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.810 *(复用)* | 0.797 *(复用)* | 751.856 | 360.907 | 128.858 *(复用)* | `gordon-scalar` 0.98× ｜ 双对照：`blood-release-default` 928.23×；`rattle-release-o3` 445.57× ｜ 参考：`rust` 159.09× | 双对照：`blood-release-default` 943.50×；`rattle-release-o3` 452.90× ｜ 参考：`rust` 161.70× |
| 1,000 函数 | 2.072 *(复用)* | 2.480 *(复用)* | 1,803.306 | 399.406 | 463.434 *(复用)* | `gordon-scalar` 1.20× ｜ 双对照：`blood-release-default` 870.36×；`rattle-release-o3` 192.77× ｜ 参考：`rust` 223.68× | 双对照：`blood-release-default` 727.28×；`rattle-release-o3` 161.08× ｜ 参考：`rust` 186.91× |
| 10,000 函数 | 14.525 *(复用)* | 18.937 *(复用)* | 12,450.095 | 929.820 | 9,050.629 *(复用)* | `gordon-scalar` 1.30× ｜ 双对照：`blood-release-default` 857.13×；`rattle-release-o3` 64.01× ｜ 参考：`rust` 623.09× | 双对照：`blood-release-default` 657.44×；`rattle-release-o3` 49.10× ｜ 参考：`rust` 477.93× |

- 本轨组 A 双目标达标数（同时相对 `blood-release-default` 与 `rattle-release-o3` ≥ 10×）：**3/3**（`--scalar` 整组消融：**3/3**；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust` 仅作参考，不计入双目标达标率。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`gordon`、`gordon-scalar`、`rust`）复用自 `scaling.json`，本轨新测为 `blood-release-default`、`rattle-release-o3`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

**组 B：无用户 DWARF 开发配置（Non-DWARF Dev）**

| 规模 | `gordon` (ms) | `gordon-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, 参考) | 相对 `gordon` | 相对 `gordon-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.810 *(复用)* | 0.797 *(复用)* | 448.277 *(复用)* | 22.250 *(复用)* | 83.130 | `gordon-scalar` 0.98× ｜ 双对照：`blood-dev` 553.44×；`rattle-dev` 27.47× ｜ 参考：`rust-dev-nodebug` 102.63× | 双对照：`blood-dev` 562.54×；`rattle-dev` 27.92× ｜ 参考：`rust-dev-nodebug` 104.32× |
| 1,000 函数 | 2.072 *(复用)* | 2.480 *(复用)* | 805.232 *(复用)* | 47.528 *(复用)* | 209.297 | `gordon-scalar` 1.20× ｜ 双对照：`blood-dev` 388.64×；`rattle-dev` 22.94× ｜ 参考：`rust-dev-nodebug` 101.02× | 双对照：`blood-dev` 324.75×；`rattle-dev` 19.17× ｜ 参考：`rust-dev-nodebug` 84.41× |
| 10,000 函数 | 14.525 *(复用)* | 18.937 *(复用)* | 4,143.002 *(复用)* | 179.293 *(复用)* | 1,459.481 | `gordon-scalar` 1.30× ｜ 双对照：`blood-dev` 285.23×；`rattle-dev` 12.34× ｜ 参考：`rust-dev-nodebug` 100.48× | 双对照：`blood-dev` 218.77×；`rattle-dev` 9.47× ｜ 参考：`rust-dev-nodebug` 77.07× |

- 本轨组 B 双目标达标数（同时相对 `blood-dev` 与 `rattle-dev` ≥ 10×）：**3/3**（`--scalar` 整组消融：**2/3**，未达标：10,000 函数；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust-dev-nodebug` 仅作参考，不计入双目标达标率（`rust-dev-nodebug` 含预编译标准库调试节，无用户 `main.rs` DWARF）。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`gordon`、`gordon-scalar`、`blood-dev`、`rattle-dev`）复用自 `scaling.json`，本轨新测为 `rust-dev-nodebug`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

**组 C：真实用户源码 DWARF 调试（真实 `gordon build -g`）**

调试级别口径差异：`gordon -g` 仅输出 DWARF 4 行表 + CU/函数名 + `.symtab`（不含局部变量类型、位置或 `.debug_loc`）；`blood-dev-symbols`、`blood-release-symbols` 与 `rust-debug`（`-C debuginfo=2`）输出全量 DWARF（含 `.debug_loc` 等）；`rust-dev-lines` / `rust-release-lines`（`-C debuginfo=line-tables-only`）在调试信息粒度上最接近 `gordon -g`。各配置实测 ELF 调试节见文末配置表。

| 规模 | `gordon-debug` (ms) | `gordon-debug-scalar` (ms) | `blood-dev-symbols` (ms, 全量 DWARF) | `blood-release-symbols` (ms, 全量 DWARF) | `rust-dev-lines` (ms, 行表参考) | `rust-release-lines` (ms, 行表参考) | `rust-debug` (ms, 全量参考) | 相对 `gordon-debug` | 相对 `gordon-debug-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 1.543 | 1.455 | 949.800 | 3,672.658 | 81.170 | 138.884 | 90.763 *(复用)* | `gordon-debug-scalar` 0.94× ｜ 单方 Blood（全量）：`blood-dev-symbols` 615.49×；`blood-release-symbols` 2,379.97× ｜ 参考 Rust：`rust-dev-lines` 52.60×；`rust-release-lines` 90.00×；`rust-debug` 58.82× | 单方 Blood（全量）：`blood-dev-symbols` 652.85×；`blood-release-symbols` 2,524.43× ｜ 参考 Rust：`rust-dev-lines` 55.79×；`rust-release-lines` 95.46×；`rust-debug` 62.39× |
| 1,000 函数 | 2.844 | 3.618 | 1,388.639 | 4,958.552 | 221.285 | 497.996 | 239.713 *(复用)* | `gordon-debug-scalar` 1.27× ｜ 单方 Blood（全量）：`blood-dev-symbols` 488.33×；`blood-release-symbols` 1,743.74× ｜ 参考 Rust：`rust-dev-lines` 77.82×；`rust-release-lines` 175.13×；`rust-debug` 84.30× | 单方 Blood（全量）：`blood-dev-symbols` 383.83×；`blood-release-symbols` 1,370.57× ｜ 参考 Rust：`rust-dev-lines` 61.16×；`rust-release-lines` 137.65×；`rust-debug` 66.26× |
| 10,000 函数 | 16.055 | 25.622 | 5,520.849 | 17,676.156 | 1,656.012 | 9,495.393 | 1,861.995 *(复用)* | `gordon-debug-scalar` 1.60× ｜ 单方 Blood（全量）：`blood-dev-symbols` 343.87×；`blood-release-symbols` 1,100.98× ｜ 参考 Rust：`rust-dev-lines` 103.15×；`rust-release-lines` 591.43×；`rust-debug` 115.98× | 单方 Blood（全量）：`blood-dev-symbols` 215.47×；`blood-release-symbols` 689.89× ｜ 参考 Rust：`rust-dev-lines` 64.63×；`rust-release-lines` 370.60×；`rust-debug` 72.67× |

- 不支持项保留：`rattle-debug` = `unsupported`（rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).）——因此本组无法计算同时领先 Blood 与 Rattle 的 10× 达标率，亦不得将不支持项计作达标。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`rust-debug`）复用自 `scaling.json`，本轨新测为 `gordon-debug`、`gordon-debug-scalar`、`blood-dev-symbols`、`blood-release-symbols`、`rust-dev-lines`、`rust-release-lines`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

### 公平补充比较：8 CPU 可用 · `new-output`（新建不存在的输出文件）

输出模式 `new-output`；进程亲和 `[0, 1, 2, 3, 4, 5, 6, 7]` / 在线逻辑 CPU `8` / 容器 `cpuset=0-7` / 有效 `cpu.max` 配额 `unlimited (max)` / 虚拟化 `KVM`。全部 Gordon 配置均经真实 `bin/gordon build`（含真实 `bin/gordon build -g`）构建，剥离前用 `readelf --debug-dump=decodedline` 核验用户源码 DWARF；本轨为 `new-output` 独立轨道（与 `overwrite` 严格分轨）；按各样本行真实 `origin` 统计，共 6 项同参数配置（18/45 行，表中标有 `*(复用)*`）复用自 `scaling-8cpu.json`，其余 9 项配置（27/45 行）为本轨新测（仅新测配置在本轨内按轮次交错）。复用旧计时与本轨新测配置分属不同计时窗口、未同轮交错，因此跨窗口比值为不同窗口中位数之比；各组不混算通过率。启动器路径边界同上：常规先 `-o` 后接连续 `.gd` 文件与旧源文件前置均直通 `gordonc`（不受 512 文件与快照预算约束）；至多 512 个连续 `.gd` 文件与编译器及全部源文件**合并输入**不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`仅适用于 `-g` 等暂存快照快路径，覆盖规范路径 `new-output` 与单硬链接常规文件 `overwrite`（本轨 100、1,000、10,000 函数最大项 `main.gd` = 1,140,826 B，与 `gordonc` 745,766 B 合计 1,886,592 B，即 1.80 MiB / 1.89 MB，均在 16 MiB 上限内）；项目与未覆盖情形回退 Python CLI。`new-output` 与 `overwrite` 须严格分轨记录；该单文件同构对照不含依赖解析与 `gordon build --locked` 的 CPython 工程冷启动成本，切勿将单文件发布或 `-g` 达标结果外推到实际多文件工程、跨平台或超预算大文件。

**组 A：常用默认发布（Blood 实际默认 `--release` 无 `--lto full` / Rattle `-O3` 无 `--whole-program`）**

| 规模 | `gordon` (ms) | `gordon-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, 参考) | 相对 `gordon` | 相对 `gordon-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.839 *(复用)* | 0.767 *(复用)* | 591.988 | 144.724 | 129.164 *(复用)* | `gordon-scalar` 0.91× ｜ 双对照：`blood-release-default` 705.28×；`rattle-release-o3` 172.42× ｜ 参考：`rust` 153.88× | 双对照：`blood-release-default` 771.52×；`rattle-release-o3` 188.62× ｜ 参考：`rust` 168.34× |
| 1,000 函数 | 2.053 *(复用)* | 2.528 *(复用)* | 762.426 | 142.025 | 470.754 *(复用)* | `gordon-scalar` 1.23× ｜ 双对照：`blood-release-default` 371.39×；`rattle-release-o3` 69.18× ｜ 参考：`rust` 229.31× | 双对照：`blood-release-default` 301.57×；`rattle-release-o3` 56.18× ｜ 参考：`rust` 186.20× |
| 10,000 函数 | 19.239 *(复用)* | 20.332 *(复用)* | 2,937.522 | 256.545 | 9,158.151 *(复用)* | `gordon-scalar` 1.06× ｜ 双对照：`blood-release-default` 152.68×；`rattle-release-o3` 13.33× ｜ 参考：`rust` 476.01× | 双对照：`blood-release-default` 144.48×；`rattle-release-o3` 12.62× ｜ 参考：`rust` 450.43× |

- 本轨组 A 双目标达标数（同时相对 `blood-release-default` 与 `rattle-release-o3` ≥ 10×）：**3/3**（`--scalar` 整组消融：**3/3**；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust` 仅作参考，不计入双目标达标率。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`gordon`、`gordon-scalar`、`rust`）复用自 `scaling-8cpu.json`，本轨新测为 `blood-release-default`、`rattle-release-o3`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

**组 B：无用户 DWARF 开发配置（Non-DWARF Dev）**

| 规模 | `gordon` (ms) | `gordon-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, 参考) | 相对 `gordon` | 相对 `gordon-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.839 *(复用)* | 0.767 *(复用)* | 372.754 *(复用)* | 20.618 *(复用)* | 78.678 | `gordon-scalar` 0.91× ｜ 双对照：`blood-dev` 444.09×；`rattle-dev` 24.56× ｜ 参考：`rust-dev-nodebug` 93.73× | 双对照：`blood-dev` 485.80×；`rattle-dev` 26.87× ｜ 参考：`rust-dev-nodebug` 102.54× |
| 1,000 函数 | 2.053 *(复用)* | 2.528 *(复用)* | 505.970 *(复用)* | 26.350 *(复用)* | 198.408 | `gordon-scalar` 1.23× ｜ 双对照：`blood-dev` 246.47×；`rattle-dev` 12.84× ｜ 参考：`rust-dev-nodebug` 96.65× | 双对照：`blood-dev` 200.13×；`rattle-dev` 10.42× ｜ 参考：`rust-dev-nodebug` 78.48× |
| 10,000 函数 | 19.239 *(复用)* | 20.332 *(复用)* | 1,926.556 *(复用)* | 88.315 *(复用)* | 1,472.095 | `gordon-scalar` 1.06× ｜ 双对照：`blood-dev` 100.14×；`rattle-dev` 4.59× ｜ 参考：`rust-dev-nodebug` 76.51× | 双对照：`blood-dev` 94.75×；`rattle-dev` 4.34× ｜ 参考：`rust-dev-nodebug` 72.40× |

- 本轨组 B 双目标达标数（同时相对 `blood-dev` 与 `rattle-dev` ≥ 10×）：**2/3**；未达标：10,000 函数（`--scalar` 整组消融：**2/3**，未达标：10,000 函数；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust-dev-nodebug` 仅作参考，不计入双目标达标率（`rust-dev-nodebug` 含预编译标准库调试节，无用户 `main.rs` DWARF）。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`gordon`、`gordon-scalar`、`blood-dev`、`rattle-dev`）复用自 `scaling-8cpu.json`，本轨新测为 `rust-dev-nodebug`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

**组 C：真实用户源码 DWARF 调试（真实 `gordon build -g`）**

调试级别口径差异：`gordon -g` 仅输出 DWARF 4 行表 + CU/函数名 + `.symtab`（不含局部变量类型、位置或 `.debug_loc`）；`blood-dev-symbols`、`blood-release-symbols` 与 `rust-debug`（`-C debuginfo=2`）输出全量 DWARF（含 `.debug_loc` 等）；`rust-dev-lines` / `rust-release-lines`（`-C debuginfo=line-tables-only`）在调试信息粒度上最接近 `gordon -g`。各配置实测 ELF 调试节见文末配置表。

| 规模 | `gordon-debug` (ms) | `gordon-debug-scalar` (ms) | `blood-dev-symbols` (ms, 全量 DWARF) | `blood-release-symbols` (ms, 全量 DWARF) | `rust-dev-lines` (ms, 行表参考) | `rust-release-lines` (ms, 行表参考) | `rust-debug` (ms, 全量参考) | 相对 `gordon-debug` | 相对 `gordon-debug-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 1.644 | 1.555 | 400.639 | 1,281.708 | 78.719 | 135.341 | 87.365 *(复用)* | `gordon-debug-scalar` 0.95× ｜ 单方 Blood（全量）：`blood-dev-symbols` 243.66×；`blood-release-symbols` 779.52× ｜ 参考 Rust：`rust-dev-lines` 47.88×；`rust-release-lines` 82.31×；`rust-debug` 53.13× | 单方 Blood（全量）：`blood-dev-symbols` 257.67×；`blood-release-symbols` 824.32× ｜ 参考 Rust：`rust-dev-lines` 50.63×；`rust-release-lines` 87.04×；`rust-debug` 56.19× |
| 1,000 函数 | 3.152 | 3.792 | 551.877 | 1,369.175 | 212.039 | 509.706 | 251.795 *(复用)* | `gordon-debug-scalar` 1.20× ｜ 单方 Blood（全量）：`blood-dev-symbols` 175.10×；`blood-release-symbols` 434.41× ｜ 参考 Rust：`rust-dev-lines` 67.28×；`rust-release-lines` 161.72×；`rust-debug` 79.89× | 单方 Blood（全量）：`blood-dev-symbols` 145.53×；`blood-release-symbols` 361.06× ｜ 参考 Rust：`rust-dev-lines` 55.92×；`rust-release-lines` 134.41×；`rust-debug` 66.40× |
| 10,000 函数 | 16.904 | 27.460 | 2,013.043 | 3,824.463 | 1,658.100 | 9,245.204 | 1,873.834 *(复用)* | `gordon-debug-scalar` 1.62× ｜ 单方 Blood（全量）：`blood-dev-symbols` 119.08×；`blood-release-symbols` 226.24× ｜ 参考 Rust：`rust-dev-lines` 98.09×；`rust-release-lines` 546.91×；`rust-debug` 110.85× | 单方 Blood（全量）：`blood-dev-symbols` 73.31×；`blood-release-symbols` 139.27× ｜ 参考 Rust：`rust-dev-lines` 60.38×；`rust-release-lines` 336.68×；`rust-debug` 68.24× |

- 不支持项保留：`rattle-debug` = `unsupported`（rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).）——因此本组无法计算同时领先 Blood 与 Rattle 的 10× 达标率，亦不得将不支持项计作达标。

- 本组复用与窗口说明：标有 `*(复用)*` 的项（`rust-debug`）复用自 `scaling-8cpu.json`，本轨新测为 `gordon-debug`、`gordon-debug-scalar`、`blood-dev-symbols`、`blood-release-symbols`、`rust-dev-lines`、`rust-release-lines`；复用旧计时与本轨新测分属不同计时窗口、未同轮交错，跨窗口比值为不同窗口中位数之比。

### 公平补充比较：1 CPU 可用 · `overwrite`（覆盖已有输出文件）

输出模式 `overwrite`；进程亲和 `[7]` / 在线逻辑 CPU `8` / 容器 `cpuset=0-7` / 有效 `cpu.max` 配额 `unlimited (max)` / 虚拟化 `KVM`。全部 Gordon 配置均经真实 `bin/gordon build`（含真实 `bin/gordon build -g`）构建，剥离前用 `readelf --debug-dump=decodedline` 核验用户源码 DWARF；本轨为 `overwrite` 独立轨道（与 `new-output` 严格分轨），全部 15 项配置（45/45 行）均为本轨全量新测、零复用，各配置在本轨内按轮次交错计时，不沿用 `new-output` 轨旧计时；各组不混算通过率。启动器路径边界同上：常规先 `-o` 后接连续 `.gd` 文件与旧源文件前置均直通 `gordonc`（不受 512 文件与快照预算约束）；至多 512 个连续 `.gd` 文件与编译器及全部源文件**合并输入**不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`仅适用于 `-g` 等暂存快照快路径，覆盖规范路径 `new-output` 与单硬链接常规文件 `overwrite`（本轨 100、1,000、10,000 函数最大项 `main.gd` = 1,140,826 B，与 `gordonc` 745,766 B 合计 1,886,592 B，即 1.80 MiB / 1.89 MB，均在 16 MiB 上限内）；项目与未覆盖情形回退 Python CLI。`new-output` 与 `overwrite` 须严格分轨记录；该单文件同构对照不含依赖解析与 `gordon build --locked` 的 CPython 工程冷启动成本，切勿将单文件发布或 `-g` 达标结果外推到实际多文件工程、跨平台或超预算大文件。

**组 A：常用默认发布（Blood 实际默认 `--release` 无 `--lto full` / Rattle `-O3` 无 `--whole-program`）**

| 规模 | `gordon` (ms) | `gordon-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, 参考) | 相对 `gordon` | 相对 `gordon-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.825 | 0.799 | 732.000 | 357.696 | 127.875 | `gordon-scalar` 0.97× ｜ 双对照：`blood-release-default` 887.14×；`rattle-release-o3` 433.51× ｜ 参考：`rust` 154.98× | 双对照：`blood-release-default` 915.88×；`rattle-release-o3` 447.55× ｜ 参考：`rust` 160.00× |
| 1,000 函数 | 2.055 | 2.502 | 1,787.423 | 441.387 | 460.702 | `gordon-scalar` 1.22× ｜ 双对照：`blood-release-default` 869.66×；`rattle-release-o3` 214.75× ｜ 参考：`rust` 224.15× | 双对照：`blood-release-default` 714.32×；`rattle-release-o3` 176.40× ｜ 参考：`rust` 184.11× |
| 10,000 函数 | 15.831 | 19.911 | 12,369.288 | 797.503 | 8,966.420 | `gordon-scalar` 1.26× ｜ 双对照：`blood-release-default` 781.35×；`rattle-release-o3` 50.38× ｜ 参考：`rust` 566.40× | 双对照：`blood-release-default` 621.23×；`rattle-release-o3` 40.05× ｜ 参考：`rust` 450.32× |

- 本轨组 A 双目标达标数（同时相对 `blood-release-default` 与 `rattle-release-o3` ≥ 10×）：**3/3**（`--scalar` 整组消融：**3/3**；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust` 仅作参考，不计入双目标达标率。

**组 B：无用户 DWARF 开发配置（Non-DWARF Dev）**

| 规模 | `gordon` (ms) | `gordon-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, 参考) | 相对 `gordon` | 相对 `gordon-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.825 | 0.799 | 436.382 | 20.419 | 73.210 | `gordon-scalar` 0.97× ｜ 双对照：`blood-dev` 528.87×；`rattle-dev` 24.75× ｜ 参考：`rust-dev-nodebug` 88.73× | 双对照：`blood-dev` 546.00×；`rattle-dev` 25.55× ｜ 参考：`rust-dev-nodebug` 91.60× |
| 1,000 函数 | 2.055 | 2.502 | 809.046 | 34.220 | 198.504 | `gordon-scalar` 1.22× ｜ 双对照：`blood-dev` 393.64×；`rattle-dev` 16.65× ｜ 参考：`rust-dev-nodebug` 96.58× | 双对照：`blood-dev` 323.33×；`rattle-dev` 13.68× ｜ 参考：`rust-dev-nodebug` 79.33× |
| 10,000 函数 | 15.831 | 19.911 | 4,243.674 | 181.433 | 1,449.774 | `gordon-scalar` 1.26× ｜ 双对照：`blood-dev` 268.07×；`rattle-dev` 11.46× ｜ 参考：`rust-dev-nodebug` 91.58× | 双对照：`blood-dev` 213.13×；`rattle-dev` 9.11× ｜ 参考：`rust-dev-nodebug` 72.81× |

- 本轨组 B 双目标达标数（同时相对 `blood-dev` 与 `rattle-dev` ≥ 10×）：**3/3**（`--scalar` 整组消融：**2/3**，未达标：10,000 函数；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust-dev-nodebug` 仅作参考，不计入双目标达标率（`rust-dev-nodebug` 含预编译标准库调试节，无用户 `main.rs` DWARF）。

**组 C：真实用户源码 DWARF 调试（真实 `gordon build -g`）**

调试级别口径差异：`gordon -g` 仅输出 DWARF 4 行表 + CU/函数名 + `.symtab`（不含局部变量类型、位置或 `.debug_loc`）；`blood-dev-symbols`、`blood-release-symbols` 与 `rust-debug`（`-C debuginfo=2`）输出全量 DWARF（含 `.debug_loc` 等）；`rust-dev-lines` / `rust-release-lines`（`-C debuginfo=line-tables-only`）在调试信息粒度上最接近 `gordon -g`。各配置实测 ELF 调试节见文末配置表。

| 规模 | `gordon-debug` (ms) | `gordon-debug-scalar` (ms) | `blood-dev-symbols` (ms, 全量 DWARF) | `blood-release-symbols` (ms, 全量 DWARF) | `rust-dev-lines` (ms, 行表参考) | `rust-release-lines` (ms, 行表参考) | `rust-debug` (ms, 全量参考) | 相对 `gordon-debug` | 相对 `gordon-debug-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 1.400 | 1.437 | 944.558 | 3,604.803 | 77.216 | 132.574 | 80.900 | `gordon-debug-scalar` 1.03× ｜ 单方 Blood（全量）：`blood-dev-symbols` 674.89×；`blood-release-symbols` 2,575.62× ｜ 参考 Rust：`rust-dev-lines` 55.17×；`rust-release-lines` 94.72×；`rust-debug` 57.80× | 单方 Blood（全量）：`blood-dev-symbols` 657.25×；`blood-release-symbols` 2,508.31× ｜ 参考 Rust：`rust-dev-lines` 53.73×；`rust-release-lines` 92.25×；`rust-debug` 56.29× |
| 1,000 函数 | 2.773 | 3.998 | 1,427.591 | 4,831.414 | 212.543 | 526.043 | 238.671 | `gordon-debug-scalar` 1.44× ｜ 单方 Blood（全量）：`blood-dev-symbols` 514.73×；`blood-release-symbols` 1,742.01× ｜ 参考 Rust：`rust-dev-lines` 76.63×；`rust-release-lines` 189.67×；`rust-debug` 86.06× | 单方 Blood（全量）：`blood-dev-symbols` 357.08×；`blood-release-symbols` 1,208.46× ｜ 参考 Rust：`rust-dev-lines` 53.16×；`rust-release-lines` 131.58×；`rust-debug` 59.70× |
| 10,000 函数 | 15.458 | 26.175 | 5,663.099 | 17,653.451 | 1,702.295 | 9,297.763 | 1,879.834 | `gordon-debug-scalar` 1.69× ｜ 单方 Blood（全量）：`blood-dev-symbols` 366.35×；`blood-release-symbols` 1,142.01× ｜ 参考 Rust：`rust-dev-lines` 110.12×；`rust-release-lines` 601.48×；`rust-debug` 121.61× | 单方 Blood（全量）：`blood-dev-symbols` 216.35×；`blood-release-symbols` 674.43× ｜ 参考 Rust：`rust-dev-lines` 65.03×；`rust-release-lines` 355.21×；`rust-debug` 71.82× |

- 不支持项保留：`rattle-debug` = `unsupported`（rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).）——因此本组无法计算同时领先 Blood 与 Rattle 的 10× 达标率，亦不得将不支持项计作达标。

### 公平补充比较：8 CPU 可用 · `overwrite`（覆盖已有输出文件）

输出模式 `overwrite`；进程亲和 `[0, 1, 2, 3, 4, 5, 6, 7]` / 在线逻辑 CPU `8` / 容器 `cpuset=0-7` / 有效 `cpu.max` 配额 `unlimited (max)` / 虚拟化 `KVM`。全部 Gordon 配置均经真实 `bin/gordon build`（含真实 `bin/gordon build -g`）构建，剥离前用 `readelf --debug-dump=decodedline` 核验用户源码 DWARF；本轨为 `overwrite` 独立轨道（与 `new-output` 严格分轨），全部 15 项配置（45/45 行）均为本轨全量新测、零复用，各配置在本轨内按轮次交错计时，不沿用 `new-output` 轨旧计时；各组不混算通过率。启动器路径边界同上：常规先 `-o` 后接连续 `.gd` 文件与旧源文件前置均直通 `gordonc`（不受 512 文件与快照预算约束）；至多 512 个连续 `.gd` 文件与编译器及全部源文件**合并输入**不超过 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)`仅适用于 `-g` 等暂存快照快路径，覆盖规范路径 `new-output` 与单硬链接常规文件 `overwrite`（本轨 100、1,000、10,000 函数最大项 `main.gd` = 1,140,826 B，与 `gordonc` 745,766 B 合计 1,886,592 B，即 1.80 MiB / 1.89 MB，均在 16 MiB 上限内）；项目与未覆盖情形回退 Python CLI。`new-output` 与 `overwrite` 须严格分轨记录；该单文件同构对照不含依赖解析与 `gordon build --locked` 的 CPython 工程冷启动成本，切勿将单文件发布或 `-g` 达标结果外推到实际多文件工程、跨平台或超预算大文件。

**组 A：常用默认发布（Blood 实际默认 `--release` 无 `--lto full` / Rattle `-O3` 无 `--whole-program`）**

| 规模 | `gordon` (ms) | `gordon-scalar` (ms) | `blood-release-default` (ms) | `rattle-release-o3` (ms) | `rust` (ms, 参考) | 相对 `gordon` | 相对 `gordon-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.806 | 0.844 | 598.714 | 151.547 | 128.028 | `gordon-scalar` 1.05× ｜ 双对照：`blood-release-default` 743.07×；`rattle-release-o3` 188.09× ｜ 参考：`rust` 158.90× | 双对照：`blood-release-default` 708.96×；`rattle-release-o3` 179.45× ｜ 参考：`rust` 151.60× |
| 1,000 函数 | 2.182 | 2.570 | 790.706 | 158.922 | 479.900 | `gordon-scalar` 1.18× ｜ 双对照：`blood-release-default` 362.40×；`rattle-release-o3` 72.84× ｜ 参考：`rust` 219.95× | 双对照：`blood-release-default` 307.66×；`rattle-release-o3` 61.83× ｜ 参考：`rust` 186.72× |
| 10,000 函数 | 15.879 | 20.710 | 3,195.569 | 271.782 | 8,971.944 | `gordon-scalar` 1.30× ｜ 双对照：`blood-release-default` 201.25×；`rattle-release-o3` 17.12× ｜ 参考：`rust` 565.03× | 双对照：`blood-release-default` 154.30×；`rattle-release-o3` 13.12× ｜ 参考：`rust` 433.22× |

- 本轨组 A 双目标达标数（同时相对 `blood-release-default` 与 `rattle-release-o3` ≥ 10×）：**3/3**（`--scalar` 整组消融：**3/3**；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust` 仅作参考，不计入双目标达标率。

**组 B：无用户 DWARF 开发配置（Non-DWARF Dev）**

| 规模 | `gordon` (ms) | `gordon-scalar` (ms) | `blood-dev` (ms) | `rattle-dev` (ms) | `rust-dev-nodebug` (ms, 参考) | 相对 `gordon` | 相对 `gordon-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 0.806 | 0.844 | 372.881 | 18.759 | 73.599 | `gordon-scalar` 1.05× ｜ 双对照：`blood-dev` 462.79×；`rattle-dev` 23.28× ｜ 参考：`rust-dev-nodebug` 91.34× | 双对照：`blood-dev` 441.54×；`rattle-dev` 22.21× ｜ 参考：`rust-dev-nodebug` 87.15× |
| 1,000 函数 | 2.182 | 2.570 | 518.089 | 28.887 | 201.226 | `gordon-scalar` 1.18× ｜ 双对照：`blood-dev` 237.45×；`rattle-dev` 13.24× ｜ 参考：`rust-dev-nodebug` 92.23× | 双对照：`blood-dev` 201.58×；`rattle-dev` 11.24× ｜ 参考：`rust-dev-nodebug` 78.29× |
| 10,000 函数 | 15.879 | 20.710 | 1,991.948 | 127.846 | 1,477.533 | `gordon-scalar` 1.30× ｜ 双对照：`blood-dev` 125.45×；`rattle-dev` 8.05× ｜ 参考：`rust-dev-nodebug` 93.05× | 双对照：`blood-dev` 96.18×；`rattle-dev` 6.17× ｜ 参考：`rust-dev-nodebug` 71.34× |

- 本轨组 B 双目标达标数（同时相对 `blood-dev` 与 `rattle-dev` ≥ 10×）：**2/3**；未达标：10,000 函数（`--scalar` 整组消融：**2/3**，未达标：10,000 函数；关闭多项可选优化，不能将全部变化归因于单项 `reroll`）；`rust-dev-nodebug` 仅作参考，不计入双目标达标率（`rust-dev-nodebug` 含预编译标准库调试节，无用户 `main.rs` DWARF）。

**组 C：真实用户源码 DWARF 调试（真实 `gordon build -g`）**

调试级别口径差异：`gordon -g` 仅输出 DWARF 4 行表 + CU/函数名 + `.symtab`（不含局部变量类型、位置或 `.debug_loc`）；`blood-dev-symbols`、`blood-release-symbols` 与 `rust-debug`（`-C debuginfo=2`）输出全量 DWARF（含 `.debug_loc` 等）；`rust-dev-lines` / `rust-release-lines`（`-C debuginfo=line-tables-only`）在调试信息粒度上最接近 `gordon -g`。各配置实测 ELF 调试节见文末配置表。

| 规模 | `gordon-debug` (ms) | `gordon-debug-scalar` (ms) | `blood-dev-symbols` (ms, 全量 DWARF) | `blood-release-symbols` (ms, 全量 DWARF) | `rust-dev-lines` (ms, 行表参考) | `rust-release-lines` (ms, 行表参考) | `rust-debug` (ms, 全量参考) | 相对 `gordon-debug` | 相对 `gordon-debug-scalar` (整组消融) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 函数 | 1.617 | 1.628 | 409.312 | 1,247.835 | 79.411 | 135.558 | 81.387 | `gordon-debug-scalar` 1.01× ｜ 单方 Blood（全量）：`blood-dev-symbols` 253.14×；`blood-release-symbols` 771.73× ｜ 参考 Rust：`rust-dev-lines` 49.11×；`rust-release-lines` 83.84×；`rust-debug` 50.33× | 单方 Blood（全量）：`blood-dev-symbols` 251.49×；`blood-release-symbols` 766.70× ｜ 参考 Rust：`rust-dev-lines` 48.79×；`rust-release-lines` 83.29×；`rust-debug` 50.01× |
| 1,000 函数 | 3.087 | 3.995 | 562.033 | 1,404.353 | 223.061 | 514.841 | 242.044 | `gordon-debug-scalar` 1.29× ｜ 单方 Blood（全量）：`blood-dev-symbols` 182.04×；`blood-release-symbols` 454.87× ｜ 参考 Rust：`rust-dev-lines` 72.25×；`rust-release-lines` 166.76×；`rust-debug` 78.40× | 单方 Blood（全量）：`blood-dev-symbols` 140.69×；`blood-release-symbols` 351.53× ｜ 参考 Rust：`rust-dev-lines` 55.84×；`rust-release-lines` 128.87×；`rust-debug` 60.59× |
| 10,000 函数 | 17.754 | 28.638 | 2,075.278 | 3,882.644 | 1,633.870 | 9,549.346 | 1,892.705 | `gordon-debug-scalar` 1.61× ｜ 单方 Blood（全量）：`blood-dev-symbols` 116.89×；`blood-release-symbols` 218.69× ｜ 参考 Rust：`rust-dev-lines` 92.03×；`rust-release-lines` 537.87×；`rust-debug` 106.61× | 单方 Blood（全量）：`blood-dev-symbols` 72.47×；`blood-release-symbols` 135.58× ｜ 参考 Rust：`rust-dev-lines` 57.05×；`rust-release-lines` 333.45×；`rust-debug` 66.09× |

- 不支持项保留：`rattle-debug` = `unsupported`（rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).）——因此本组无法计算同时领先 Blood 与 Rattle 的 10× 达标率，亦不得将不支持项计作达标。

## 复核数据

本机为 Intel(R) Xeon(R) Processor，系统为 `Linux-6.12.115+-x86_64-with-glibc2.41`。系统可见 8 个在线逻辑 CPU，本次七组采样进程亲和性限定在 1 个逻辑 CPU 上执行（亲和集合 `[7]`），这会限制多线程编译器与工具的并行度；进程亲和集、容器 `cpuset` 与实际生效的 cgroup `cpu.max` 配额须分别核对，且虚拟机/容器内允许调度的逻辑 CPU 不等于硬件独占物理核心。七组采集开始时间分别为 2026-12-31T18:47:44, 2026-12-31T18:53:07, 2026-12-31T18:53:36, 2026-12-31T18:55:52, 2026-12-31T18:56:55, 2026-12-31T18:58:46, 2026-12-31T18:58:53 UTC。工具按轮次交错运行，保留全部计时，不减去空进程耗时。共享环境的调度噪声对亚毫秒样本尤其明显。全部基准仅覆盖 Linux x86-64 本机直出与执行；跨目标验证分别处于本机、模拟器/兼容层（QEMU、Wine、FreeBSD QEMU TCG、Node WASI）与仅格式/链接检查（macOS Mach-O），详见[平台与测试范围](targets.md)。本报告另附同版本校验通过的 5 套补充编译对照数据及 5 份元文件（连同 7 套主数据共 17 份记录，见文末独立章节，不与 7 套混算）。原始记录中观测到以下单轮显著尖峰（具体成因未做内核或宿主机追踪定因，不作未证明归因；所有中位数均保留全部原始样本、不剔除离群值）：`fair-scaling-8cpu-overwrite/100/rattle-dev` 构建峰值 44.6 ms（3 轮中位数 18.8 ms，极值比 (max/min) 2.6×）；`fair-scaling-8cpu-overwrite/10000/rattle-dev` 构建峰值 209.4 ms（3 轮中位数 127.8 ms，极值比 (max/min) 2.6×）。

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

编译器 `bin/gordonc` 的 SHA-256 为 `1b8dea4ea67c34939a87d0bd549e81da3c3d7a297f14f2f79cad6af0e9b7e945`，启动器 `bin/gordon` 的 SHA-256 为 `dca71775ab3e0d16b265106b7c7029bf2f00848b8d77ceafec4a35beb7c68b22`。Rattle 使用与上游对应提交匹配的非官方预编译包，并以 `--unproved` 构建（跳过证明）。矩阵与编辑距离套件运行及构建均固定 `THREADS=1`、`BLOOD_THREADS=1`、`BLOOD_JOBS=1`。下表从原始 JSON 汇总各配置实际使用的版本与构建参数（含已收录补充轨的实测 ELF 调试节证据），来源和复现步骤见[对照环境](comparators.md)。

| 配置 | 版本 | 实际构建标志与关键环境 |
| --- | --- | --- |
| `gordon` | `gordon 0.1.0` | `build`；实测节: 无（sectionless，无用户 DWARF） |
| `gordon-scalar` | `gordon 0.1.0` | `build --scalar`；实测节: 无（sectionless，无用户 DWARF） |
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
| `gordon-debug` *(补充)* | `gordon 0.1.0` | `build -g`；含用户源码 DWARF，实测节: .debug_line, .debug_abbrev, .debug_info, .symtab, .strtab |
| `gordon-debug-scalar` *(补充)* | `gordon 0.1.0` | `build -g --scalar`；含用户源码 DWARF，实测节: .debug_line, .debug_abbrev, .debug_info, .symtab, .strtab |
| `blood-release-default` *(补充)* | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --release --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local`；无用户源码 DWARF，实测节: .eh_frame |
| `blood-dev-symbols` *(补充)* | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --dev --symbols --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local`；含用户源码 DWARF，实测节: .eh_frame, .debug_abbrev, .debug_info, .debug_str, .debug_line, .debug_ranges, .debug_loc, .symtab, .strtab |
| `blood-release-symbols` *(补充)* | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` | `build --release --symbols --offline BLOOD_CPU=x86-64-v3 BLOOD_TOOLCHAIN=local`；含用户源码 DWARF，实测节: .eh_frame, .debug_loc, .debug_abbrev, .debug_info, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rattle-release-o3` *(补充)* | `rattle 3237c1496` | `--unproved -O3`；无用户源码 DWARF，实测节: .symtab, .strtab |
| `rust-dev-nodebug` *(补充)* | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=0 -C debuginfo=0`；无用户源码 DWARF（仅预编译标准库调试节），实测节: .eh_frame, .debug_abbrev, .debug_info, .debug_aranges, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rust-dev-lines` *(补充)* | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=0 -C debuginfo=line-tables-only`；含用户源码 DWARF，实测节: .debug_gdb_scripts, .eh_frame, .debug_abbrev, .debug_info, .debug_aranges, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rust-release-lines` *(补充)* | `rustc 1.101.0 (4fe83d837 2026-12-22)` | `--edition 2024 -C target-cpu=x86-64-v3 -C opt-level=3 -C debuginfo=line-tables-only`；含用户源码 DWARF，实测节: .debug_gdb_scripts, .eh_frame, .debug_abbrev, .debug_info, .debug_aranges, .debug_ranges, .debug_str, .debug_line, .symtab, .strtab |
| `rattle-debug` *(补充)* | `rattle 3237c1496` | `unsupported`（rattle 3237c1496 provides no -g / DWARF debuginfo emission option; all build modes emit .symtab/.strtab only (no .debug_* sections).） |

从仓库根目录运行 `python3 tools/bench_report.py --check` 可重建输入及参考输出，并核对七组（以及同目录中已收录的任何补充编译对照 JSON）的样本、中位数、脚本、源码清单、本报告及 HTML 模板渲染；当默认 `build/benchmarks.html` 存在于本地（或显式传入 `--html-out` / `--require-html`）时，也会同步校验 HTML 与当前渲染输出完全一致（SDK 发行包默认不含本地派生的 `build/benchmarks.html`，全新解包或只读 SDK 中缺省时不会因缺失该本地派生文件而报错；若改写了 `--markdown-out` 而未指定 `--html-out`/`--require-html`，则仅校验指定的 Markdown 与模板可渲染性）。加 `--require-local` 还会核对本地编译器与启动器，并重新编译各档 Gordon 程序（含 `gordon build -g` 时的真实 DWARF 核验），核对每轮记录的 ELF 大小与 SHA-256。运行 `python3 tools/bench_report.py` 可从原始 JSON 重新生成本报告及 `build/benchmarks.html`。这些检查只能发现不一致，不能替代在目标机器上复测。
