# Gordon 移植差异与公平性披露（`bench/upstream/gordon/`）

本文档记录 `bench/upstream/gordon/` 中全部 22 个 Gordon 移植基准相对上游版本的算法对齐、编译器表示转换、标准库与应用移植区分，以及内存分配/运行时差异。所有 Gordon 可执行文件均由未修改的 `.gd` 源码按默认编译器选项构建（无 FFI、无 `unsafe`、无闭式捷径、无编译器特化补丁）。整体复现流程与其他语言的对称披露见 [docs/upstream-benchmarks.md](../../../docs/upstream-benchmarks.md)；许可原文见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。

## 1. Track 1：`threeway` 纯代码生成（`core/`）

五项主用例均从同一份 `.gd` 源码分别编译 `gordon-native`、`gordon-llvm` 与 `gordon-c`：

| 用例 | 算法对齐 | `gordon-native` 表示与代码生成 | `gordon-llvm` / `gordon-c`（`zig cc -O2 -static`） | 公平性披露 |
| --- | --- | --- | --- | --- |
| `collatz` | 与 Grace、Ichor、Blood、C 完全一致的标量 `1..=1,000,000`（`i64`）循环 | 纯标量循环（`series=0 vector_loops=0 flags=0 compact_vec=0`） | 完整标量 `1..=1,000,000` 循环（内联 `collatz_steps`） | 等价标量工作量；无代数或奇偶折叠捷径 |
| `vec_sum` | 相同算术（`(i*17+3)%997`，`len=1_000_000`，`passes=500`）；Gordon 使用定长零初始化 `vec(1_000_000)` 而非增长式 `Vec::push` | 执行**全部 500 轮**（读取 4 GB，**无外层循环提升**）；运行时 CPUID 派发 AVX2 `vpaddq`（SSE2 回退，`vector_loops=1 compact_vec=0`） | 执行**全部 500 轮**（读取 4 GB，无提升）；基线 128 位 SSE2 `paddq` | 真实 500 轮带宽负载（区别于 Grace/Ichor 默认折叠）；注意原生运行时 AVX2 与 LLVM/C 基线 SSE2 差异 |
| `sieve_50m` | 相同的 50,000,000 以内埃拉托斯特尼筛（`count ^ sum`） | 源码写 1 字节 `buf(50_000_000)`，默认原生启用 `flags=1 strided=1`：1 位压缩位图（~6.25 MB）+ 批处理跨步标记 + 按字扫描 | 完整 50 MB 1 字节缓冲 + 标准字节标记 + SSE2 扫描 | **`gordon-native` 存在显著工作集差异**：~6.25 MB 位图 vs `gordon-llvm`/`gordon-c` 与对照方的 50 MB 字节数组；仍执行完整 50M 筛 |
| `quicksort_2m` | **上游差异**：Grace、Blood、C 采用小分区优先递归 + `while lo < hi` 尾循环（$O(\log n)$ 栈）；Ichor 采用直接双递归。主版本匹配 3/4 共识，`core/controls/quicksort_2m_ichor_rec.gd` 复现 Ichor 双递归 | 默认原生对可证明 `[0, 2^31 - 1]` 写入启用 `compact_vec=1`：4 字节载荷步长（**~8 MB 触及工作集**）并保留运行时越界检查 | 完整 8 字节 `i64` 元素（16 MB 触及工作集） | **`gordon-native` 存在显著缓存占用差异**：4 字节步长（~8 MB）vs LLVM/C 与对照方的 8 字节 `i64`（16 MB） |
| `tail_lcg` | **上游差异**：Grace、Ichor、C 采用直接自尾递归；Blood 采用显式循环。主版本使用直接自尾递归，`core/controls/tail_lcg_iter.gd` 复现 Blood 循环 | 直接自尾递归降级为 $O(1)$ 栈回边跳转；逐次执行全部 **50,000,000** 步 LCG（已通过 256 KiB `RLIMIT_STACK` 验证） | 降级为 CFG 回边 / `goto`；LLVM/Clang `-O2` 展开 5× 并合并 5 步仿射递推，执行 **10,000,000** 次线性迭代（仍为 $O(N)$，非 $O(\log N)$） | 无需在 Gordon 源码改写为循环；三后端均为线性 $O(N)$（区别于 Grace/Ichor 默认 $O(\log N)$ 折叠） |

## 2. Track 2：`threeway` 标准库与应用移植（`std/`）

Gordon `std` 刻意不包含 CRC-32C、SHA-256、Base64 与 JSON 解析器，因此 Track 2 必须严格区分直接调用标准库与纯 Gordon 应用移植：

| 用例 | 归类 | 使用的 Gordon `std` / 内建能力 | 语义与算法披露 |
| --- | --- | --- | --- |
| `sort` | **直接调用 Gordon `std`** | `vec_radix_sort`（`std/src/radix.gd`） | 直接调用经过验证的原地 MSD 基数排序（带插入/堆排序回退）排序 2,000,000 个 `i64`；各对照语言 `std.sort` 算法族不同 |
| `mapint` | **直接调用 Gordon `std`** | `IntMap`（`int_map`、`int_map_put`、`int_map_get_or`、`int_map_remove`、`int_map_size`） | 定容开放寻址哈希表（`2*n + 1` 槽、SplitMix64、线性探测、后移删除）对比对照方的动态扩容表；全部 `n = 1,000,000` 键预分配且互异，无扩容 |
| `heap` | **应用包装 + Gordon `std`** | `vec_sift_down`（`std/src/vec.gd`）、`I64_MAX`（`std/src/lib.gd`） | Gordon `std` 提供 `vec_sift_down`（二叉大根堆）而无独立堆容器或上滤辅助；本地 `IntHeap` + `heap_push`/`heap_pop` 委托 `std::vec_sift_down`。对照使用不同堆族（Blood 0.0.26 / Grace 0.2.17 / Ichor 0.20.0 为四叉堆，Ichor 0.1.0 为八叉堆，Grace 0.5.2 为基数排序 + 败者树） |
| `churn` | **Gordon 内建（`vec` + `arena`）** | `vec(n)`、`arena { ... }` | 定长零初始化 `vec(1_000_000)` 置于每轮显式 `arena` 块内，每轮向内核 `munmap` 8 MB 并在下轮按需缺页分配新零页（总周转 4.0 GB、三后端峰值 RSS ~8 MiB、约 977k 次次缺页；带用户态分配器的对照通常跨轮复用常驻页） |
| `crc32c` | **应用移植（非标准库）** | 内建 `buf`、`vec32` | 100 MB 上的可移植标量 slicing-by-8 Castagnoli CRC-32C（`0x82F63B78`，无 SSE4.2/ARMv8 硬件 CRC 指令）。不可报告为内置标准库性能 |
| `sha256` | **应用移植 + `std` 辅助（非标准库）** | `binary::write_u64_be`、`binary::write_u32_be`、`bytes_hex` | 64 MiB 上的可移植标量 FIPS 180-4 SHA-256（无 SHA-NI / Crypto 硬件指令）。不可报告为内置标准库性能 |
| `base64` | **应用移植（非标准库）** | 内建 `buf`、`vec` | 32 MiB 上的可移植标量 RFC 4648 标准 Base64 编码 + 严格解码（无 AVX2/NEON SIMD）。不可报告为内置标准库性能 |
| `json` | **应用移植 + `std` 辅助（非标准库）** | 本地 `json_lib` + `std`（`utf8`、`strings`、`bytes`） | 完整急切 RFC 8259 扁平磁带 DOM 解析器，执行严格 Unicode 标量校验（拒绝孤立 UTF-16 代理项，保留合法代理对与转义），读取共享 7,827,791 B `payload.json` 并输出根长度 `100000`。可移植标量实现（无 SIMD），区别于部分对照的延迟或仅结构扫描路径。不可报告为内置标准库 JSON |
| `json_strict` | **独立变体（`variant_id="strict"`），应用移植** | 同 `json_lib` + `std` | 与未修改 `json` 严格隔离：按相同严格 RFC 8259 DOM 解析并对全部 100,000 个元素累加整数字段 `"score"`（`499950000`）。不混入 Track 2 未修改几何均值 |

## 3. `blood-clbg`：CLBG 核心内核（`clbg/`）

六项内核均保留上游 `bench.toml` 默认 `N`、`argv[1]` 缩放、非法参数 `exit 2` 契约、严格 IEEE-754 binary64（禁用 FMA 收缩）及三后端逐字节一致标准输出：

1. **`binary-trees`（`strict-1to1-per-node-alloc`）——关键分配器披露（严格逐节点释放排名中标记 `UNRANKED`）**：
   - 使用递归 `enum Tree { Leaf, Node(Tree, Tree) }` 对每棵树执行全部 $2^{d+1}-1$ 次独立堆单元分配（不省略叶节点；16 B `Leaf` + 32 B `Node`，均摊 24 B/节点）及递归指针追踪 `item_check`。
   - **不可避免的运行时差异**：Gordon 无逐节点 `free()`、析构函数或 GC，其运行时通过 `arena` 区域重置（`rt_mark`/`rt_reset`）以 $O(1)$ 批量回收临时树，而非像 C（`malloc`/`free`）或 Blood 那样执行 $O(\text{nodes})$ 逐节点释放遍历。因此 [gordon.py](../gordon.py) 将 Gordon `binary-trees` 标记为 `work_class="allocator_model_mismatch"` 与 `exclude_from_ranking=true`，保留完整实测与校验记录但排除出严格逐节点释放排名。
2. **`binary-trees-arena`（`idiomatic-safe`，`variant_id="arena"`）**：
   - 与 `binary-trees` 严格隔离。使用单个连续 `vec32(2 * count)` 交错存放 `(left, right)` `u32` 子节点索引（8 B/节点、4 字节对齐、`NONE = 0xFFFF_FFFF`、每树 1 次分配、$2^{d+1}-1$ 节点、`MAX_N = 30`），与 Blood `Vec<Node>` 及 C `c_arena.c` 对等比较。
3. **`nbody`（`strict-1to1-soa`）与 `spectral-norm`（`strict-1to1`）**：
   - 严格 1:1 IEEE-754 binary64（无 FMA 收缩）。`nbody` 在 `advance_steps` 内提升 7 个局部 `vecf(5)` 数组，与 Blood/C SoA 提升一致。两项均内置精确 IEEE-754 `format_f64_fixed9` 格式化器，从原始 `f64_bits` 实现与 `printf("%.9f")` 一致的银行家舍入。
4. **`fannkuch-redux`（`strict-1to1`）**：
   - 严格 1:1 索引翻转排列循环，使用 64 位 `vec(n)`（`i64`），对应 C `uint64_t` / Blood `u64`。
5. **`mandelbrot`（`strict-1to1-ieee754`）**：
   - 严格 1:1 IEEE-754 binary64 PBM P4 生成器（`ITER = 50`、`LIMIT_SQ = 4.0`、无 FMA），在 `N = 4000` 按 SHA-256 与字节长度（`2,000,013` 字节）核验。因 `print` 接受不可变 `str` 而非可变 `buf`，`text(out, total_bytes)` 在输出前会额外执行一次 2 MB 像素缓冲 `memcpy`。
6. **后端优化标志**：
   - `gordon-native` 直接生成零 libc 静态 x86-64 ELF64（支持处启用运行时 ISA 派发）。
   - `gordon-llvm` 与 `gordon-c` 沿用 Gordon 未修改驱动标志（`zig cc -target x86_64-linux-musl -std=c11 -O2 -ffp-contract=off -fno-fast-math -fno-strict-aliasing -s -static`），未开启 `-O3` 或 `-march=x86-64-v3`。
