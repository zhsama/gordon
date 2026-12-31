# 上游跨语言基准实测结果（Gordon vs Grace / Ichor / Blood / C）

本页汇总基于固定公开版本 `ab93eb575c17ef71e49ec61e574446e1b004803d` 的**两轮独立正式单核实测**（Run 1 与 Run 2，均通过 **167/167** 输出与哈希核验，不合并、不挑轮）。两份未经改动的脱敏原始样本归档于 [linux-x86_64-run1.json](../bench/upstream/results/linux-x86_64-run1.json) 与 [linux-x86_64-run2.json](../bench/upstream/results/linux-x86_64-run2.json)（内置自动标签与启发式名次仅为历史测量基线，未作修改），当前勘误版计时/复算工具位于 [bench/upstream/upstream_bench/](../bench/upstream/upstream_bench)；完整复现与公平性说明见 [上游基准复现指南](upstream-benchmarks.md) 与 [bench/upstream/README.md](../bench/upstream/README.md)。本页与 Gordon 既有 17 份实测的 [Gordon 0.1 实测报告](results.md) 严格分轨。

## 核心结论与阅读边界

- **绝不做跨套/跨轨总榜或跨轮总冠军**：Track 1（纯代码生成）、Track 2（标准库/应用移植）与 `blood-clbg` 互不合并跨套几何均值。严格可直接同口径比较的项仅有 **6 项主用例 + 1 项独立变体**：Track 2 的 `sort` 与 `mapint`、4 项严格 1:1 CLBG 内核（`nbody`、`spectral-norm`、`fannkuch-redux`、`mandelbrot`），以及单独列出的 `binary-trees-arena`（`binary-trees` **不属于** 4 项严格 CLBG）。
- **Track 2 严格可比 2 项**：在 200 万 `i64` `sort`（**四方主实现经源码/反汇编核实均执行 $O(N)$ 整数基数排序**）与 `mapint`（**四方均请求初始容量 `1,000,000`**）上，`gordon-native` 两轮均明显最慢（`sort` `88.89 / 87.85 ms`，慢于对照约 2.3×–3.7×；`mapint` `138.36 / 132.59 ms`，慢于对照约 2.3×–4.5×）。其中 `sort` 两轮原始样本均一致呈 `ichor < grace < blood < gordon-native`；而 `mapint` 中 Grace 与 Ichor 的**两轮中位数顺序发生翻转**（R1 Ichor `30.52 ms`、Grace `34.38 ms`；R2 Grace `38.91 ms`、Ichor `46.37 ms`），伴随高噪声与次缺页大幅变化。**不应将历史 JSON 中的 `uncertain` 标记或启发式 `=1` 带宽并列视作统计持平，亦不应在 Grace 与 Ichor 间宣称 `mapint` 或 Track 2 两题总榜/跨轮总冠军**。
- **4 项严格 CLBG 几何均值**：`gordon-native` 两轮分别为 **`1,458.31 / 1,459.13 ms`**，耗时约为 Blood（`364.42 / 364.26 ms`）的 **`4.00× / 4.01×`**、约 Clang 参考（`367.23 / 367.22 ms`）的 **`3.97×`**；`gordon-llvm`（`942 ms`）与 `gordon-c`（`894–895 ms`）约为 Blood 的 `2.45×–2.59×`。`clang:nofma` 仅覆盖 2 题（`nbody`、`spectral-norm`），不可与 4 项 CLBG 汇总比较。单列的 `binary-trees-arena` 上 `gordon-native` 为 `151.14 / 151.51 ms`（约 Blood 的 `1.57×–1.59×`、Clang 的 `2.23×–2.26×`）。
- **Track 1 存在显著改写与表示差异（0/5 统一排名）**：
  - `sieve_50m` 上 `gordon-native` 的 **`15.00 / 15.00 ms`**（单次进程峰值 RSS 中位数 `5.9 MiB`）源于将 50 MB 字节数组压缩为 1 位位图（`gordon-llvm`/`gordon-c` 用完整 50 MB 字节数组为 `231–236 ms`，与对照同量级），属于特定模式的表示优势，**不可泛化**。
  - `tail_lcg` 上 Grace 与 Ichor 默认折叠为 $O(\log N)$（~0.21 ms）；Ichor `v0.20.0` 加 `--no-alg-opt` 关闭折叠后为 `78.81 / 78.75 ms`，与 `gordon-native`（`78.94 / 78.65 ms`）**几乎一致**（相差 < 0.2%）。需注意早期 `ichor-v0.1.0-llvm:no_alg_opt`（`5.44 / 5.43 ms`）经 Clang `-O3` **合并 16 步迭代**，不可与 50M 逐步实现混为一谈；Blood（默认与 `overflow_wrap` 均约 `8.3–8.4 ms`）与 `gordon-llvm`/`gordon-c`（`~15.9 ms`）同样受益于循环合并。`vec_sum` 关闭折叠后完整 500 轮实现集中在 `137–151 ms`（Blood 默认检查 `195–196 ms`）。
- **噪声、RSS 口径与历史基线边界**：Run 1 有 **33/167** 项、Run 2 有 **29/167** 项触发高噪声（`IQR% > 5%` 或 `MAD% > 3%`），两轮 `host_telemetry` 均观测到其他核心背景负载（Run 1 最高 38.5%、Run 2 最高 27.5%）与少量虚拟化 steal（最多 1–3 ticks，cgroup 限流为 0）。本文及工具输出的 RSS（`peak_rss_kib` / `peak_rss_mib`）均为 **11 轮各次进程峰值 RSS（`ru_maxrss`）的中位数**，而非 11 轮最大值。两份原始 JSON 保持原字节未修改，其内置自动标签与启发式名次仅为历史测量基线，第四节逐项列明勘误与展示边界。

---

## 测量口径与原样证据

- **主机与协议**：Linux `x86_64`（`Linux-6.12.115+-x86_64-with-glibc2.41`，Intel Xeon 虚拟机 8 逻辑 CPU），单核绑定 `CPU 2`，保留默认 OS ASLR（`va_space=2`）与权限；每组 **2 轮预热 + 11 轮左轮转交错实测**（`CLOCK_MONOTONIC_RAW` + C `exec_probe` `wait4` 采样子进程 `ru_maxrss`/`ru_minflt`，表中 RSS 均为 11 轮单次峰值中位数）；`/bin/true` 启动参考为 `0.416 ms`（R1）/ `0.410 ms`（R2），**绝不扣减**。
- **固定身份**：Gordon `ab93eb575c17ef71e49ec61e574446e1b004803d`（`bin/gordon` `dca71775ab3e...`、`bin/gordonc` `1b8dea4ea67c...`）；Grace `v0.5.2`（历史 `v0.2.17`）、Ichor `v0.20.0`（CLI 自报 `0.13.0`，历史 `v0.1.0`）、Blood `0.0.26`（`BLOOD_CPU=x86-64-v3`）、Clang `19.1.7`（`-O3 -march=x86-64-v3`）；两轮 167 份二进制与输出 SHA-256 及冻结 `runner_sha256`（14/14）完全一致。
- **原始证据（下表均为由 `raw_wall_ns` 独立重算的 `Run 1 / Run 2` 中位毫秒；标 `*` 表示该轮高噪声）**：
  - Run 1（`2026-12-31T20:33:39Z`）：[linux-x86_64-run1.json](../bench/upstream/results/linux-x86_64-run1.json)（`2,600,056 B`，`d494e8bc80724b26dd95379c6295726cdeeb2ee6aaf1148532477eb530973096`）
  - Run 2（`2026-12-31T20:49:23Z`）：[linux-x86_64-run2.json](../bench/upstream/results/linux-x86_64-run2.json)（`2,600,901 B`，`a85e7434e434b4a21c502d08a6dce1202002956ae302fa3153655f5fd147d722`）

---

## 一、严格可直接对比项

### 1.1 `threeway` Track 2 可比标准库项（`sort`、`mapint`，单位：ms，`R1 / R2`）

| 用例 | `gordon-native` | `gordon-llvm` | `gordon-c` | `grace` (v0.5.2) | `ichor` (v0.20.0) | `blood` (0.0.26) | 历史参照 (`grace-0.2.17` / `ichor-0.1.0`) | 两轮观察与核实说明 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `sort` | 88.89 / 87.85 | 79.46 / 79.80 | 87.50 / 87.15 | 27.26 / 25.71 | 23.72 / 23.58 | 38.36 / 38.72 | 25.50 / 25.30 · 27.25 / 26.45 | 两轮中位顺序一致为 `ichor < grace < blood < gordon-native`（Ichor 两轮均快于 Grace 约 9%–15%；历史 JSON 在 R2 标 `=1` 仅为 2×IQR 启发式带宽，非统计持平）。**四方（及两历史版）在 2M `i64` 上经源码/反汇编核实均执行基数排序**：Grace [`std/sort.grace#L1465-L1470`](https://github.com/egoist/grace/blob/abfe919327c6edf4a094bba423ef0173ed3c487c/std/sort.grace#L1465-L1470)、Blood [`std/slice.blood#L1104-L1108`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/slice.blood#L1104-L1108)、Ichor 与 Gordon `std::vec_radix_sort` |
| `mapint` | 138.36* / 132.59 | 99.47 / 97.54 | 99.42 / 97.24 | 34.38 / 38.91 | 30.52* / 46.37* | 58.58 / 56.64* | 31.93* / 38.07* · 37.82 / 34.01 | **Grace 与 Ichor 两轮中位数顺序翻转**（R1 Ichor `30.52` vs Grace `34.38`；R2 Grace `38.91` vs Ichor `46.37`，IQR 达 24.8%，同时伴随 Grace/Ichor 次缺页由 ~174–178 升至 ~3,240–3,244），二者间不判胜负亦不颁 Track 2 总冠军。**四方均请求初始容量 `1,000,000`**（差异仅在于 Gordon `IntMap` 为定容、三方为可扩展类型，绝不将差距归因于动态扩容）；`gordon-native` 两轮均明显慢于三方 |

### 1.2 `blood-clbg` 4 项严格 1:1 内核、几何均值与 `binary-trees` 分列（单位：ms，`R1 / R2`）

4 项严格 1:1 内核（不含 `binary-trees`）两轮复现偏差均 < 1%、全部低噪声（IQR ≤ 1.9%）。Blood 与 Clang 使用 `-O3 -march=x86-64-v3`（Clang 在 `nbody`/`spectral-norm` 默认允许浮点收缩，另附仅 2 题的 `-ffp-contract=off` `clang:nofma` 对照）；`gordon-llvm`/`gordon-c` 使用未改驱动默认的 `zig cc -O2 -ffp-contract=off`。

| 用例（默认 `N`） | 口径归属 | `gordon-native` | `gordon-llvm` | `gordon-c` | `blood` (`--release`) | `blood` (`thin_lto`) | `clang` (参考) | `clang:nofma`（仅 2 题） |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `nbody` (`5,000,000`) | 严格 1:1 | 1,340.65 / 1,344.13 | 1,244.21 / 1,247.80 | 919.87 / 923.17 | 237.65 / 238.28 | 237.66 / 237.87 | 230.48 / 230.76 | 354.79 / 358.30 |
| `spectral-norm` (`2,500`) | 严格 1:1 | 3,016.19 / 3,017.90 | 614.14 / 613.03 | 574.34 / 574.31 | 315.66 / 314.53 | 316.05 / 314.90 | 316.07 / 315.72 | 316.63 / 316.86 |
| `fannkuch-redux` (`10`) | 严格 1:1 | 290.06 / 290.36 | 219.44 / 220.07 | 230.53 / 230.90 | 228.46 / 229.16 | 261.81 / 262.97 | 242.56 / 244.27 | — |
| `mandelbrot` (`4,000`) | 严格 1:1（0-FMA） | 3,855.92 / 3,848.53 | 4,699.78 / 4,683.48 | 5,250.21 / 5,242.84 | 1,029.08 / 1,025.06 | 1,030.33 / 1,027.06 | 1,029.25 / 1,021.88 | —（主项即 0-FMA） |
| **4 项严格 CLBG 几何均值** | **独立分轮几何均值** | **1,458.31 / 1,459.13** | **942.19 / 942.29** | **894.23 / 895.07** | **364.42 / 364.26** | **377.29 / 377.14** | **367.23 / 367.22** | —（仅 2 题，不参与 4 项汇总） |
| 相对 Blood 倍数（越低越快） | 4 项几何均值比 | **4.00× / 4.01×** | 2.59× / 2.59× | 2.45× / 2.46× | 1.00× / 1.00× | 1.04× / 1.04× | 1.01× / 1.01× | — |
| `binary-trees-arena` (`16`) | **独立对等变体**（8 B/节点） | 151.14 / 151.51 | 491.84 / 488.11 | 498.64 / 486.92 | 96.40 / 95.30 | 95.30 / 94.70 | 67.82 / 67.08 | — |
| `binary-trees` (`16`) | **不计排名**（非 4 项之一） | 105.07 / 105.10（`UNRANKED`） | 127.61 / 127.74 | 116.49 / 116.60 | 247.16 / 248.13（唯一主项，不授 `#1`） | 236.91 / 235.99 | 238.24 / 235.58 | — |

- **`clang:nofma` 与 `binary-trees` 边界**：`clang:nofma` 仅含 `nbody` 与 `spectral-norm` 两题（同 2 题几何均值 `335.17 / 336.94 ms`，对比同 2 题 `clang` `269.90 / 269.92 ms`、`blood` `273.89 / 273.76 ms`），**切勿将 2 题子集比值与 4 题 CLBG 几何均值并列比较**。`binary-trees` 上 Gordon 执行逐节点分配但经 $O(1)$ 区域重置批量回收，不同于逐节点释放，因此标记 `UNRANKED` 且不计入 4 项严格 CLBG；在内存模型对等的 `binary-trees-arena` 中，`gordon-native` 约为 Blood 的 `1.57×–1.59×`（伴随 ~26.7k 次缺页），`gordon-llvm`/`gordon-c` 为 `487–499 ms`（同时伴随约 `358.7k` 次缺页）。

---

## 二、存在工作量、表示优化或硬件加速差异的项（不做统一排名）

### 2.1 `threeway` Track 1 纯代码生成 5 项（含 `--no-alg-opt`、`overflow_wrap` 与历史对照，单位：ms，`R1 / R2`）

| 用例 | `gordon-native` | `gordon-llvm` / `gordon-c` | `grace` (v0.5.2) | `ichor` (v0.20.0) | `ichor:no_alg_opt` | `blood` (默认 / `wrap`) | 历史参照 (`grace-0.2.17` / `ichor-0.1.0`) | 关键工作量与表示差异 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `collatz` | 396.99 / 397.94 | 164.54 / 164.85 · 166.54 / 166.57 | 83.40 / 83.38 | 84.53 / 84.65 | — | 259.94 / 260.36 · 160.71 / 161.82 | 158.85 / 158.81 · 162.92 / 162.86 | Grace `v0.5.2` 与 Ichor `v0.20.0` 默认合并连续偶步；其余标量实现（`gordon-llvm`/`c`、Blood `wrap`、历史版）集中在 159–167 ms，Blood 默认检查约 260 ms，`gordon-native` 约 397 ms |
| `vec_sum` | 143.27* / 143.04 | 149.67* / 138.95* · 142.92* / 137.33* | 11.55* / 5.27* | 8.04* / 3.93* | 150.51* / 146.68 | 195.13* / 196.02 · 142.83* / 145.69 | 4.44* / 4.16* · 4.55* / 3.56（`0.1.0:no_alg_opt` 138.56* / 145.12） | Grace 与 Ichor 默认将 500 轮折叠为 1×500（且高波动 IQR 51%–145%）；**关闭折叠后**，完整 500 轮实现（Gordon 三后端、Ichor `no_alg_opt`、Blood `wrap`）集中在 **137–151 ms** |
| `sieve_50m` | **15.00 / 15.00** | 231.39 / 235.67 · 233.77 / 236.16 | 137.51* / 127.50* | 239.56* / 223.39* | — | 252.11 / 255.30 · 208.06 / 209.50 | 248.18* / 235.91* · 212.81 / 219.35 | **`gordon-native` 15 ms 为 50 MB→~6.25 MB 位图表示优化（单次峰值 RSS 中位数 5.9 MiB），不可泛化**；Grace `v0.5.2` 做分块筛；完整 50 MB 字节数组实现（含 `gordon-llvm`/`c`）均在 208–255 ms |
| `quicksort_2m` | 205.03 / 203.77 | 199.28 / 196.82 · 196.29 / 194.21 | 145.04* / 139.92* | 204.87 / 198.31* | — | 214.59 / 212.30 · 208.94 / 205.16 | 207.80 / 202.21* · 192.14 / 191.82 | Grace `v0.5.2` 改写为分块无分支分区；`gordon-native` 启用 4 字节紧凑存储（单次峰值 RSS 中位数 7.6 MiB vs 15–17 MiB）；Ichor 源码双递归，其余标量 Hoare 集中在 192–215 ms |
| `tail_lcg` | 78.94 / 78.65 | 15.93 / 15.91 · 15.96 / 15.92 | 0.21 / 0.20 | 0.21 / 0.21 | **78.81 / 78.75** | 8.37 / 8.31 · 8.39 / 8.35 | 0.52 / 0.51 · 0.56* / 0.52（`0.1.0:no_alg_opt` 5.44 / 5.43） | Grace/Ichor 默认折叠为 $O(\log N)$；**关闭折叠后 `gordon-native` 与 `ichor:no_alg_opt`（v0.20.0）几乎一致（~78.8 ms）**；**早期 `ichor-v0.1.0-llvm:no_alg_opt` 经 LLVM 合并 16 步（`5.44/5.43 ms`），不可视作 50M 逐步**；Blood 默认与 `overflow_wrap`（~8.3–8.4 ms）及 `gordon-llvm`/`c`（~15.9 ms）亦经多步循环合并 |

- **Track 1 算法控制变体（`threeway-control`）**：`quicksort_2m_ichor_rec` 为 Gordon 原生 `201.33 / 200.73`、LLVM `197.56 / 194.31`、C `193.90 / 192.05 ms`；`tail_lcg_iter` 为原生 `78.62 / 78.69`、LLVM `15.90 / 15.94`、C `15.91 / 15.94 ms`。

### 2.2 `threeway` Track 2 其余 6 项及独立变体 `json_strict`（单位：ms，`R1 / R2`）

Gordon 在 `crc32c`、`sha256`、`base64`、`json`、`json_strict` 中均为**纯 Gordon 应用移植（非内置标准库）**，`heap` 为本地包装层委托 `std::vec_sift_down`。`crc32c`/`sha256`/`base64` 的硬件加速组因内核态耗时与主机系统状态耦合波动，**不做硬件组内胜负排名**。

| 用例 | 分组与差异重点 | `gordon-native` | `gordon-llvm` / `gordon-c` | `grace` (v0.5.2) | `ichor` (v0.20.0) | `blood` (0.0.26) | 软件/历史补充对照（`R1 / R2`） |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `crc32c` | 硬件加速 vs 软件查表 | 109.81 / 106.83 (软件) | 107.54 / 103.52 · 104.70 / 101.94 (软件) | 82.67* / 110.81* (硬件分派) | 80.51* / 94.93* (硬件分派) | 70.44 / 68.13 (软件查表) | Grace `v0.5.2` 与 Ichor `v0.20.0` 采用运行时硬件 CRC 分派（含多级硬件加速与回退）；Blood [`std/hash.blood#L2514-L2537`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/hash.blood#L2514-L2537) 为纯软件并行 slicing-by-8/16 查表，快于单路软件 Gordon 与 `ichor-0.1.0:portable`（287.26 / 285.62）；`grace-0.2.17` 89.46* / 101.51*、`ichor-0.1.0` 58.07 / 55.01* |
| `sha256` | 硬件加速 vs 标量软件 | 556.32 / 551.70 (软件) | 379.59 / 375.79 · 387.31 / 383.66 (软件) | 83.84* / 99.59* (硬件加速) | 52.63* / 92.72* (硬件加速) | 72.04 / 71.12 (硬件加速) | `ichor:no_hw_sha2` 711.79* / 733.70 (软件)；`ichor-0.1.0` 282.65 / 280.42 (软件)；`grace-0.2.17` 56.32* / 94.40* (硬件加速) |
| `base64` | 向量加速 vs 标量软件 | 106.25 / 107.27 (软件) | 98.06 / 102.90* · 99.78 / 103.28* (软件) | 32.76* / 82.64* (向量加速) | 11.58* / 49.12* (向量加速) | 34.38* / 33.36* (向量加速) | Grace `v0.5.2` 与 Ichor `v0.20.0` 含运行时向量分派（AVX-512 VBMI / AVX2），Blood [`std/enc/base64.blood#L58-L306`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/enc/base64.blood#L58-L306) 为向量实现；`ichor-0.1.0`（123.26 / 117.19*）与 `:portable`（117.87 / 118.05）源码走标量循环；`grace-0.2.17` 22.16* / 75.90* |
| `churn` | 区域归还 OS vs 分配器复用 | 1,715.85 / 1,729.00 | 1,745.25 / 1,756.30 · 1,739.19 / 1,747.20 | 307.81 / 307.25 | 304.61 / 305.50 | 542.68 / 543.38 (`wrap` 484.89 / 484.06) | 实测次缺页：Gordon ~977k 次 vs Grace/Ichor 448–518 次、Blood ~2,041 次、Ichor `v0.1.0` ~4,002 次；`grace-0.2.17` 602.01 / 599.86；`ichor-0.1.0` 475.99 / 475.10 |
| `heap` | 堆结构/包装不同 | 157.15 / 151.72 | 161.36 / 159.57 · 160.65 / 159.16 | 29.51 / 33.47* | 70.14 / 69.81 | 121.38 / 119.19 | Grace 采用不同优先队列结构；`grace-0.2.17` 62.33 / 60.86；`ichor-0.1.0` 59.21 / 57.95 |
| `json` | 完整结构 vs 轻量/按需解析 | 39.18 / 37.91 (32.5 MiB) | 32.19 / 30.07 · 30.88 / 30.31 (40.4 MiB) | 8.39* / 7.55 (7.4 MiB) | 9.88 / 9.58 (8.2 MiB) | 12.49 / 11.92 (21.6 MiB) | 括号内为 11 轮单次进程峰值 RSS 的中位数：Grace `v0.5.2` 与 Ichor 不构建完整 DOM；Blood 与 Gordon 应用移植构建完整结构；`grace-0.2.17` 10.92* / 10.15；`ichor-0.1.0` 12.02 / 11.78 |
| `json_strict` | **独立变体**（绝对耗时） | 45.07 / 43.79 | 32.21 / 31.36 · 30.32* / 30.06 | — | 18.25 / 17.59 | — | `ichor-0.1.0` 14.82 / 14.55（均提取并累加 10 万条 `score=499950000`） |

---

## 三、Gordon 三后端代表性差距（`gordon-native` vs `gordon-llvm` / `gordon-c`）

| 方向 | 代表用例 | `gordon-native` (R1 / R2) | `gordon-llvm` (R1 / R2) | `gordon-c` (R1 / R2) | 实测观察 |
| --- | --- | ---: | ---: | ---: | --- |
| 原生明显领先 | `sieve_50m` | 15.00 / 15.00 | 231.39 / 235.67 | 233.77 / 236.16 | 原生触发 1 位位图压缩（约快 15×） |
| 原生明显领先 | `binary-trees-arena` | 151.14 / 151.51 | 491.84 / 488.11 | 498.64 / 486.92 | 原生快约 3.2×（原生伴随 ~26.7k 次缺页，LLVM/C 伴随 ~358.7k 次缺页） |
| 原生明显领先 | `mandelbrot` | 3,855.92 / 3,848.53 | 4,699.78 / 4,683.48 | 5,250.21 / 5,242.84 | 原生快于 LLVM 约 1.22×、快于 C 约 1.36× |
| 三后端接近 | `vec_sum` / `quicksort_2m` / `crc32c` / `churn` / `heap` | 143 / 204 / 108 / 1,722 / 154 | 144 / 198 / 106 / 1,751 / 160 | 140 / 195 / 103 / 1,743 / 160 | 三后端差异在 ~1%–6% 内 |
| LLVM/C 明显领先 | `spectral-norm` | 3,016.19 / 3,017.90 | 614.14 / 613.03 | 574.34 / 574.31 | 双精度标量嵌套循环差距最大（LLVM/C 快约 4.9×–5.3×） |
| LLVM/C 明显领先 | `tail_lcg` | 78.94 / 78.65 | 15.93 / 15.91 | 15.96 / 15.92 | LLVM/C `-O2` 合并多步仿射递推（快约 5.0×） |
| LLVM/C 明显领先 | `collatz` | 396.99 / 397.94 | 164.54 / 164.85 | 166.54 / 166.57 | 标量分支/除法循环差距（LLVM/C 快约 2.4×） |
| LLVM/C 明显领先 | `sha256` / `nbody` / `mapint` / `fannkuch-redux` | 554 / 1,342 / 135 / 290 | 378 / 1,246 / 99 / 220 | 385 / 922 / 98 / 231 | LLVM/C 快约 1.25×–1.47×（`fannkuch-redux` 上 `gordon-llvm` 略快于 Blood） |

---

## 四、波动边界、历史基线自动标签与勘误展示范围

1. **波动与多因素耦合边界（不推断单一因果）**：两轮分别有 33/167 与 29/167 项高噪声，`host_telemetry` 在部分分组观测到同机其他核心活动（R1 最高 38.5%、R2 最高 27.5%）及少量虚拟化 steal（1–3 ticks，cgroup 限流为 0）。在 Grace 与 Ichor 的 `base64`、`sha256`、`crc32c` 与 `mapint` 上，两轮耗时漂移同时伴随内核态耗时（`stime`）与次缺页数（`ru_minflt`）的显著变化（如 `sha256` 中 Grace 由 89 变至 16,440，`mapint` 中 Grace/Ichor 由 ~174–178 变至 ~3,240–3,244；而 `crc32c` 在 `minflt` 未变时 `stime` 仍出现明显漂移），属系统态、内存子系统与主机并发负载耦合所致，不做单一归因。4 项严格 CLBG、Gordon 多数大耗时用例及 `collatz`/`tail_lcg` 两轮偏差均在 ±1% 内。
2. **两份历史 JSON 的原样基线定位与已知自动标签/名次边界**：两份入库 JSON 保持原字节未修改（其中 `<repo>/build/...` 脱敏相对占位符与历史参考 SHA 均不含私密信息，无需重写），内置自动标签、启发式名次与旧版自动渲染报告仅为历史测量基线，存在以下已核实偏差（**默认 `upstream_bench.cli report` 在不修改 JSON 的前提下按当前注册表刷新历史过期描述字段并标注 Errata Display Note，同时在展示层取消含高噪声底层相对项的几何均值总榜名次并将 2 题子集 `clang:nofma` 单列，本页已按核验结论统一披露**）：
   - **`threeway/sort`**：历史 JSON 误标 Grace/Blood 为比较排序，源码与反汇编核实四方（及两历史版）在 2M `i64` 上均执行 $O(N)$ 基数排序；且历史 JSON 中 R2 的 `=1` 仅为 2×IQR 启发式带宽，非统计持平（原始两轮均稳定为 `ichor < grace < blood < gordon-native`）。
   - **`threeway/mapint` 与 Track 2 自动排名**：历史 JSON 称三方为“dynamic growth”，实际四方均请求初始容量 `1,000,000`（差异仅为定容与可扩展类型）；历史 JSON 在两轮间输出翻转的 Track 2 两题几何均值 `#1/#2` 与非对称 `~2`/`~3 (uncertain)` 标记，不能据此认定 Grace/Ichor 胜负、统计持平或跨轮总冠军。
   - **`threeway/tail_lcg`**：历史 JSON 将 `ichor-v0.1.0-llvm:no_alg_opt` 误标为 `TAILREC_50M_STEPS` / `same_actual_work`，反汇编核实其经 Clang `-O3` 合并了 16 步迭代（`5.44/5.43 ms`）；`blood:overflow_wrap` 与 `blood` 执行相同的 10 步循环合并（~8.3–8.4 ms），历史 JSON 中 `work_class` 亦未统一。
   - **`threeway/crc32c` 与 `threeway/base64`**：历史 JSON 对新 Grace/Ichor 硬件路径描述偏窄（`crc32c` 含运行时多级硬件分派与回退、`base64` 含运行时向量分派）；硬件组内受内核态噪声主导，不作组内排名。
   - **`threeway/churn`、`threeway/json`、`blood-clbg` 与 RSS 字段语义**：历史 JSON 中 `churn`/`json`/`binary-trees-arena` 静态注释含过期探针数值；`blood-clbg` 原始元数据曾将 `binary-trees` 列入 `rankable_unmodified_cases`（勘误展示已区分为 `actively ranked: 4` 与 `unranked/solo-primary: 1`），且自动两两汇总表中 `clang:nofma` 仅为 2/4 子集、不可与 4/4 CLBG 几何均值并列比较；`peak_rss_kib`/`peak_rss_mib` 语义为 11 轮各次进程峰值 RSS 的中位数。

---

## 五、完整复现与独立复算命令

### 1. 构建清单与正式单核复现

`validate` 与 `run` 同时支持单次 `--cases A B` 与重复 `--cases A --cases B`：

```sh
# 1. 构建 Gordon 22 目标 × 3 后端（66 条）
python3 bench/upstream/gordon.py --all-backends \
  --revision ab93eb575c17ef71e49ec61e574446e1b004803d \
  --work-dir build/upstream-gordon

# 2. 准备第三方上游对照（101 条；无系统 clang 时加 --clang / --clang-libdir）
python3 bench/upstream/prepare.py --fetch --work-dir build/upstream-work

# 3. 预检清单并在空闲单核运行正式测量（2 预热 + 11 交错轮次）
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli validate \
  --require-oracle \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json

taskset -c 2 env PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli run \
  --mode formal --cpu 2 --warmups 2 --runs 11 \
  --gordon-sdk . --gordon-source-rev ab93eb575c17ef71e49ec61e574446e1b004803d \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json \
  --output-dir build/upstream-formal
```

### 2. 复核、勘误渲染与历史测量提交追溯（无需重测）

```sh
# 1) 当前勘误树严格复算原始样本（0 diffs、0 leaks；runner 状态如实报告 HISTORICAL）
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run2.json

# 2) 默认勘误渲染并往返验算（不改原 JSON；--preserve-stored-labels 校验不加 --refresh-disclosures；
#    --json-out 导出的更正 JSON 可直接 verify-results --input <更正.json> --md ... --html ...）
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli report \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --md build/upstream-run1.md --html build/upstream-run1.html
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --refresh-disclosures \
  --md build/upstream-run1.md --html build/upstream-run1.html

# 3) 追溯首次引入两份原始 JSON 的冻结提交 882b079255aae34ce808f79d8be5326fa48fb817
#    （也可用 git log --diff-filter=A --format=%H -n 1 -- bench/upstream/results/linux-x86_64-run1.json 解析；
#     勿用 HEAD~1；冻结版 CLI v0.2.0 尚无 --require-runner-match 与 --refresh-disclosures，仅属更正版 CLI）
MEAS_COMMIT=882b079255aae34ce808f79d8be5326fa48fb817
git diff --exit-code "$MEAS_COMMIT" HEAD -- \
  bench/upstream/results/linux-x86_64-run1.json bench/upstream/results/linux-x86_64-run2.json
TMP_VERIFY=$(mktemp -d)
git archive "$MEAS_COMMIT" bench/upstream | tar -x -C "$TMP_VERIFY"
for f in linux-x86_64-run1.json linux-x86_64-run2.json; do
  PYTHONPATH="$TMP_VERIFY/bench/upstream" python3 -B -m upstream_bench.cli verify-results \
    --input "$TMP_VERIFY/bench/upstream/results/$f"
done
python3 -B - "$TMP_VERIFY/bench/upstream" <<'PY'
import hashlib, json, pathlib, sys
root = pathlib.Path(sys.argv[1])
for name in ("linux-x86_64-run1.json", "linux-x86_64-run2.json"):
    stored = json.loads((root / "results" / name).read_text(encoding="utf-8"))["runner_sha256"]
    for rel, exp in sorted(stored.items()):
        got = hashlib.sha256((root / "upstream_bench" / rel).read_bytes()).hexdigest()
        assert got == exp, f"{name}: {rel} mismatch"
    print(f"{name}: runner_sha256 MATCH ({len(stored)}/{len(stored)})")
PY
rm -rf "$TMP_VERIFY"
```

零外部依赖的纯标准库 Python 独立复算（核对 167 项中位数、高噪声计数、4 项严格 CLBG 几何均值、`clang:nofma` 同 2 题对照与 `mapint`）：

```sh
python3 -B - <<'PY'
import json, math, pathlib, statistics

for name in ("linux-x86_64-run1.json", "linux-x86_64-run2.json"):
    d = json.loads((pathlib.Path("bench/upstream/results") / name).read_text(encoding="utf-8"))
    entries = [e for g in d["groups"] for e in g["entries"]]
    ok = sum(1 for e in entries if e["measured_valid"] and e["self_check_ok"])
    hn = sum(1 for e in entries if e["stats"]["iqr_pct"] > 5.0 or e["stats"]["mad_pct"] > 3.0)
    err = max(abs(statistics.median(e["raw_wall_ns"]) / 1e6 - e["median_ms"]) for e in entries)
    m = {
        (g["suite"], g["case"], e["participant"]["participant_id"]): statistics.median(e["raw_wall_ns"]) / 1e6
        for g in d["groups"] for e in g["entries"]
    }
    clbg = ("nbody", "spectral-norm", "fannkuch-redux", "mandelbrot")
    gm = {p: math.exp(sum(math.log(m[("blood-clbg", c, p)]) for c in clbg) / 4) for p in ("gordon-native", "blood", "clang")}
    g2_cl = math.sqrt(m[("blood-clbg", "nbody", "clang")] * m[("blood-clbg", "spectral-norm", "clang")])
    g2_nf = math.sqrt(m[("blood-clbg", "nbody", "clang:nofma")] * m[("blood-clbg", "spectral-norm", "clang:nofma")])
    gn, bl = gm["gordon-native"], gm["blood"]
    mg, mi = m[("threeway", "mapint", "grace")], m[("threeway", "mapint", "ichor")]
    print(f"{name}: valid={ok}/{len(entries)} high_noise={hn} max_med_err={err:.1e} "
          f"CLBG4_gm(gordon={gn:.2f}, blood={bl:.2f}, ratio={gn/bl:.2f}x) "
          f"CLBG2(clang={g2_cl:.2f}, nofma={g2_nf:.2f}) "
          f"mapint(grace={mg:.2f}, ichor={mi:.2f})")
PY
```
