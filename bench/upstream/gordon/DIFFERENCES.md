# Gordon 移植差异与公平性披露（`bench/upstream/gordon/`）

本文档记录 `bench/upstream/gordon/` 中全部 22 个 Gordon 移植基准相对上游版本的算法对齐、编译器表示转换、官方标准库与原生运行时加速边界，以及内存分配/运行时差异。所有 Gordon 可执行文件均由默认编译器选项构建（无 FFI、无 `unsafe`、无 `MADV_HUGEPAGE`）。整体复现流程与其他语言的对称披露见 [docs/upstream-benchmarks.md](../../../docs/upstream-benchmarks.md)；许可原文见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。

> **版本与历史档案说明**：仓库内已封存的历史基线结果 `bench/upstream/results/linux-x86_64-run{1,2}.json` 对应早期提交 `ab93eb57`（`gordon-v1-ab93eb57` 披露档案）。当前版本（`gordon-v2-current`）新增了正式标准库模块（`HashMap`、`IntHeap`、`crc32c`、`sha256`、`base64`、`json`）、原生后端专用标准库分派、浮点/循环/分区优化以及 16 MiB 有界 arena 块保留策略；评测框架按被测 Gordon 版本自动选择对应披露档案，历史档案复算保持零漂移。

## 1. Track 1：`threeway` 纯代码生成（`core/`）

五项主用例及两项诊断对照的 `.gd` 源码保持未修改，从同一份源码分别编译 `gordon-native`、`gordon-llvm` 与 `gordon-c`：

| 用例 | 算法对齐 | `gordon-native` 表示与代码生成 | `gordon-llvm` / `gordon-c`（`zig cc -O2 -static`） | 公平性披露 |
| --- | --- | --- | --- | --- |
| `collatz` | 与 Grace、Ichor、Blood、C 完全一致的 `1..=1,000,000`（`i64`）源码 | `tzcnt` + `shr`/`shrx` 折叠连续偶数步，并对小奇数尾部使用查表 | 完整标量 1 步/轮 `1..=1,000,000` 循环（内联 `collatz_steps`） | **`gordon-native` 为编译器改写路径**（与 Grace v0.5.2 / Ichor v0.20.0 对等折叠）；LLVM/C 仍为 1 步标量 |
| `vec_sum` | 相同算术（`(i*17+3)%997`，`len=1_000_000`，`passes=500`）；定长零初始化 `vec(1_000_000)` | 启用 `compact_vec=1`（4 字节步长 ~4 MB），并将纯不变外层归约提升为 `1×500`，配合 AVX-512 / AVX2 / SSE2 向量归约 | 执行**全部 500 轮**（读取 4 GB，无外层提升）；基线 128 位 SSE2 `paddq` | **`gordon-native` 折叠 500 轮为 `1×500`**（与 Grace / Ichor 默认一致）；LLVM/C 保持全 500 轮带宽负载 |
| `sieve_50m` | 相同的 50,000,000 以内埃拉托斯特尼筛（`count ^ sum`） | 源码写 1 字节 `buf(50_000_000)`，默认原生启用 `flags=1 strided=1`：1 位压缩位图（~6.25 MB）+ 32 KiB L1 分块延迟标记 + AVX2 按字扫描 | 完整 50 MB 1 字节缓冲 + 标准字节标记 + SSE2 扫描 | **`gordon-native` 存在显著工作集差异**：~6.25 MB 位图 vs `gordon-llvm`/`gordon-c` 与对照方的 50 MB 字节数组；仍执行完整 50M 筛 |
| `quicksort_2m` | **上游差异**：Grace、Blood、C 采用小分区优先递归 + `while lo < hi` 尾循环（$O(\log n)$ 栈）；Ichor 采用直接双递归。主版本匹配 3/4 共识，`core/controls/quicksort_2m_ichor_rec.gd` 复现 Ichor 双递归 | 组合 `compact_vec=1`（4 字节步长 ~8 MB）与运行时 AVX-512 分区 + 小分区插入排序派发（仅当递归排序完整匹配且分区顺序不可观察时触发；双递归对照同样可命中） | 完整 8 字节 `i64` 元素（16 MB 触及工作集），标量 Hoare 分区 | **`gordon-native` 兼具工作集压缩与 AVX-512 分区派发**（区别于标量 Hoare 与 Grace BlockQuicksort） |
| `tail_lcg` | **上游差异**：Grace、Ichor、C 采用直接自尾递归；Blood 采用显式循环。主版本使用直接自尾递归，`core/controls/tail_lcg_iter.gd` 复现 Blood 循环 | 对自尾递归与迭代对照均执行仿射递推快速幂，将 50,000,000 步折叠为 $O(\log N)$（~26 轮，进程启动主导 ~0.2 ms；已通过 256 KiB `RLIMIT_STACK` 验证） | 降级为 CFG 回边 / `goto`；LLVM/Clang `-O2` 合并 5 步仿射递推，执行 10,000,000 次线性迭代（$O(N)$） | **`gordon-native` 折叠为 $O(\log N)$**（与 Grace / Ichor 默认同档，启动时间主导，不参与倍率排名） |

## 2. Track 2：`threeway` 官方标准库与运行时（`std/`）

Gordon `std` 现已正式收录 `HashMap`、`IntHeap`、`crc32c`、`sha256`、`base64`、`json` 等模块。所有 Gordon 标准库源码均通过 `bin/gordon verify std --locked --total` 的 Z3 全量总正确性与终止性证明；**范围说明**：Z3 证明覆盖 Gordon 源码的契约、内存边界、状态不变式与终止性，原生后端（`gordon-native`）在严格验证真实标准库文件身份、完整签名、跨文件依赖与容器封装后分派的 x86-64 汇编内核则通过差分与边界测试验证等价性。所有模块均不使用 `MADV_HUGEPAGE`。

| 用例 | 归类 | 使用的 Gordon `std` / 内建能力 | 语义、实现与公平性披露 |
| --- | --- | --- | --- |
| `sort` | **直接调用 Gordon `std`** | `vec_radix_sort`（`std/src/radix.gd`） | Z3 验证的原地 MSD 基数排序（插入/堆排序回退）。`gordon-native` 派发汇编分块 MSD 基数排序 + AVX2 窄键打包（固定 264 KiB $O(1)$ 临时映射）；`gordon-llvm`/`gordon-c` 运行可移植 Gordon 实现 |
| `mapint` | **直接调用 Gordon `std`** | `HashMap`（`std/src/hashmap.gd`：`hash_map`、`hash_map_put`、`hash_map_get_or`、`hash_map_remove`、`hash_map_size`、`hash_map_grow`） | Z3 验证的 16 路对齐分组 SwissTable（乘法散列、7 位标签、墓碑删除、原位重哈希、显式 `hash_map_grow`），预分配容量 1,000,000（旧 `IntMap` 保留在 `std/src/collections.gd` 不变）。当 `HashMap` 静态封装成立时，`gordon-native` 派发基线 SSE2 16 路探测；非封装场景自动回退纯 Gordon 实现 |
| `heap` | **直接调用 Gordon `std`** | `IntHeap`（`std/src/heap.gd`：`int_heap`、`int_heap_push`、`int_heap_pop`） | Z3 验证的定容最大优先队列：初始批次在首次弹出时排序形成有序后缀，后续交错操作合并降序段与二叉最大堆。**公平性披露**：基准为先全推 100 万后全弹 100 万，主要执行初始批量排序（与 Grace v0.5.2 基数归并 + 败者树类似，区别于 Blood/Ichor 4 叉堆，因而在评测框架中标为 `algo_discrepancy` 且不统一排名） |
| `churn` | **Gordon 内建（`vec` + `arena`）** | `vec(1_000_000)`、`arena { ... }` | `arena` 运行时保留不超过 16 MiB 的根块与有界空闲块缓存（三后端均复用了 8 MB 分配，500 轮约 2,040 次次缺页而非早期约 977,000 次，逻辑周转与写入量仍为完整 4.0 GB，峰值 RSS ~8–11 MiB）。`gordon-native` 进一步启用死零初始化消除与 64 字节对齐 AVX-512/AVX2/SSE2 填充+求和融合（`rt_mod_fill`，逐元素真实写入全部 4.0 GB） |
| `crc32c` | **直接调用 Gordon `std`** | `crc32c_buf`（`std/src/crc32c.gd`） | 100 MB Castagnoli CRC-32C。`gordon-native` 按 CPUID+XGETBV 运行时分派 AVX-512 VPCLMULQDQ / PCLMULQDQ / SSE4.2 `crc32`（归入 HW 组）；`gordon-llvm`/`gordon-c` 运行单表逐字节纯软件回退（归入 SW 组） |
| `sha256` | **直接调用 Gordon `std`** | `sha256_buf_hex`（`std/src/sha256.gd`） | 64 MiB FIPS 180-4 SHA-256。`gordon-native` 按 CPUID 运行时分派 SHA-NI 块压缩（填充与摘要序列化保持 Gordon 实现，归入 HW 组）；`gordon-llvm`/`gordon-c` 运行纯软件标量实现（归入 SW 组） |
| `base64` | **直接调用 Gordon `std`** | `base64_encode_buf`、`base64_decode_into`（`std/src/base64.gd`） | 32 MiB 规范填充 RFC 4648 Base64 编码 + 严格解码。`gordon-native` 按 CPUID+XGETBV 分派 AVX-512 VBMI / AVX2 SIMD（归入 HW 组）；`gordon-llvm`/`gordon-c` 运行纯软件实现（归入 SW 组）。**分配披露**：基准解码阶段复用原输入 `buf` 作为 `base64_decode_into` 输出目标缓冲，避免二次 32 MiB 分配 |
| `json` | **直接调用 Gordon `std`** | `json_parse`、`json_is_valid`、`json_len`（`std/src/json.gd`） | 完整 RFC 8259 校验（含 UTF-8、代理对与 512 层嵌套限制）并构建根数组元素 32 位偏移索引（不物化完整 DOM 磁带）；`gordon-native` 在支持 AVX2 + BMI1 的主机上使用 SIMD 扫描（其余主机回退标量）。读取共享 7,827,791 B `payload.json` 并输出 `100000` |
| `json_strict` | **独立变体（`variant_id="strict"`），直接调用 Gordon `std`** | `json_parse`、`json_at_get_i64`（`std/src/json.gd`） | 与未修改 `json` 严格隔离，仅报绝对耗时：调用同一 `json_parse` 完整校验并索引，再由 `json_at_get_i64` 按需读取全部 100,000 条记录的 `"score"` 求和（`499950000`；`gordon-native` 启用封装守卫的 AVX2 + BMI1 查找，`gordon-llvm`/`gordon-c` 走可移植标量路径） |

## 3. `blood-clbg`：CLBG 核心内核（`clbg/`）

六项内核 `.gd` 源码均保持未修改，保留上游 `bench.toml` 默认 `N`、`argv[1]` 缩放、非法参数 `exit 2` 契约、严格 IEEE-754 binary64（禁用 FMA 收缩）及三后端逐字节一致标准输出：

1. **`binary-trees`（`strict-1to1-per-node-alloc`）——关键分配器披露（严格逐节点释放排名中标记 `UNRANKED`）**：
   - 使用递归 `enum Tree { Leaf, Node(Tree, Tree) }` 对每棵树执行全部 $2^{d+1}-1$ 次独立堆单元分配（不省略叶节点；16 B `Leaf` + 32 B `Node`，均摊 24 B/节点）及递归 `item_check`。
   - **运行时与代码生成披露**：`gordon-native` 启用尾递归模加（TRMA）、内联 arena 指针递增分配与 16 MiB 有界块保留；跨多块重置时释放超额块，但本质仍为区域批量回收而非 C/Blood 的 $O(\text{nodes})$ 逐节点 `free`/GC。因此 [gordon.py](../gordon.py) 继续将其标记为 `work_class="allocator_model_mismatch"` 与 `exclude_from_ranking=true`，排除出严格逐节点释放排名。
2. **`binary-trees-arena`（`idiomatic-safe`，`variant_id="arena"`）**：
   - 与 `binary-trees` 严格隔离。使用单个连续 `vec32(2 * count)` 交错存放 `(left, right)` `u32` 索引（8 B/节点、每树 1 次分配、`MAX_N = 30`）。三后端均受惠于 16 MiB 有界 arena 块保留（消除 256 KiB–16 MiB 区间反复 `mmap`/`munmap`），`gordon-native` 还启用扁平树递归快速路径。
3. **`nbody`（`strict-1to1-soa`）与 `spectral-norm`（`strict-1to1`）**：
   - 严格 1:1 IEEE-754 binary64（三后端均禁用 FMA 收缩，输出逐字节一致）。`gordon-native` 对 `nbody` 的 5 体 10 对内层交互启用无 FMA 的 AVX-512/AVX2 配对 SLP 向量化（SSE2 标量回退），对 `spectral-norm` 启用严格保序的 AVX-512/AVX2 浮点归约与 XMM 树求值。
4. **`fannkuch-redux`（`strict-1to1`）**：
   - 严格 1:1 索引翻转排列循环（64 位 `vec(n)`）；`gordon-native` 对前缀翻转/平移循环、叶函数内联与已证明边界检查进行加速。
5. **`mandelbrot`（`strict-1to1-ieee754`）**：
   - 严格 1:1 IEEE-754 binary64 PBM P4 生成器（`ITER = 50`、`LIMIT_SQ = 4.0`、零 FMA），在 `N = 4000` 按 SHA-256（`d7c903ec...`）与字节长度（`2,000,013` B）核验。`gordon-native` 启用 AVX-512/AVX2 活跃通道递推，同时仍保留输出前 `text(out, total_bytes)` 的一次 2 MB 像素缓冲拷贝。
6. **后端优化标志**：
   - `gordon-native` 直接生成零 libc 静态 x86-64 ELF64（支持处启用运行时 CPUID/XGETBV ISA 派发）。
   - `gordon-llvm` 与 `gordon-c` 沿用 Gordon 未修改驱动标志（`zig cc -target x86_64-linux-musl -std=c11 -O2 -ffp-contract=off -fno-fast-math -fno-strict-aliasing -s -static`），未开启 `-O3` 或 `-march=x86-64-v3`。
