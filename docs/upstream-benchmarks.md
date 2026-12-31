# 上游跨语言基准复现指南（Gordon vs Grace / Ichor / Blood / C）

本指南说明如何在 Linux x86-64 同机准备并核验三方公开上游基准及其 Gordon 移植版本。全部脚本与源码位于 [bench/upstream/](../bench/upstream/README.md)，两轮独立正式实测结果见 [上游基准实测结果](upstream-results.md)，与既有 [端到端基准](benchmarks.md)、[原生性能对照](comparators.md)、[实测报告](results.md) 以及 `bench/*.py`、`bench/results/*.json`、`build.py` 发布清单完全隔离。两套准备脚本**均不做正式计时**，也不随仓库重新分发第三方源码、工具链二进制或本机私有日志。

详细上游提交、发行包/种子 SHA-256 与构建标志见 [PROVENANCE.md](../bench/upstream/PROVENANCE.md)；Gordon 逐用例算法与后端披露见 [DIFFERENCES.md](../bench/upstream/gordon/DIFFERENCES.md)；上游 MIT 与修订版三条款 BSD 许可原文见 [THIRD-PARTY-NOTICES.md](../bench/upstream/gordon/THIRD-PARTY-NOTICES.md)。

## 覆盖范围（合计 167 条全后端 / 123 条原生）

### 1. Gordon 移植（[gordon.py](../bench/upstream/gordon.py)，22 个可执行目标）

所有 22 个目标（23 个 `.gd` 源码，含共享 `std/json_lib`）均由**同一份未修改 `.gd` 源码**编译，默认生成 `gordon-native`（22 条），传入 `--all-backends` 时另生成 `gordon-llvm` 与 `gordon-c` 辅助后端（共 66 条）：

| `--suites` | 目录 | 目标数 | 套件与角色 |
| --- | --- | ---: | --- |
| `core` | `gordon/core/` | 5 + 2 | `threeway` Track 1 主用例：`collatz`、`vec_sum`、`sieve_50m`、`quicksort_2m`、`tail_lcg`（`unmodified`）+ 2 项算法诊断对照 `core/controls/{quicksort_2m_ichor_rec,tail_lcg_iter}.gd`（`threeway-control`，`variant_id="control"`，`role="diagnostic"`） |
| `std` | `gordon/std/` | 8 + 1 | `threeway` Track 2 主用例：`crc32c`、`sha256`、`base64`、`churn`、`mapint`、`heap`、`sort`、`json`（`unmodified`）+ 独立变体 `json_strict`（`variant_id="strict"`）；各包通过相对路径 `../../../../../std` 锁定引用仓库内置标准库 |
| `clbg` | `gordon/clbg/` | 5 + 1 | `blood-clbg` 严格 1:1 内核：`nbody`、`spectral-norm`、`fannkuch-redux`、`mandelbrot`、`binary-trees`（Gordon `binary-trees` 标记 `exclude_from_ranking`）+ 独立变体 `binary-trees-arena`（`variant_id="arena"`） |

### 2. 第三方上游对照（[prepare.py](../bench/upstream/prepare.py) + [pins.json](../bench/upstream/pins.json)，6 目标共 101 条）

| `--targets` | 套件 | 条目数 | 口径与角色 |
| --- | --- | ---: | --- |
| `grace` | `threeway` | 13 | Grace `v0.5.2`（零 LLVM 原生静态 ELF），`role="primary"`（5 纯代码生成 + 8 标准库） |
| `grace-0.2.17` | `threeway` | 13 | Grace `v0.2.17`（历史三方基线，LLVM + Clang），`role="historical"` |
| `ichor` | `threeway` | 17 | Ichor `v0.20.0`（零 LLVM 原生，自报 `0.13.0`）：13 `primary` + 3 同用例诊断（`vec_sum`/`tail_lcg` `--no-alg-opt`、`sha256` `ICHOR_NO_HW_SHA2=1`）+ 独立变体 `json_strict`（`variant_id="strict"`） |
| `ichor-0.1.0` | `threeway` | 19 | Ichor `v0.1.0`（历史 LLVM 基线）：13 `historical` + 5 同用例诊断（`--no-alg-opt`、`--arch portable`）+ 独立变体 `json_strict` |
| `blood-clbg` | `blood-clbg` | 20 | Blood `0.0.26` + Clang C（`clbg-kernels`）：5 项严格 1:1（含 `blood` `primary`、`blood:thin_lto` `diagnostic`、`clang` `reference`，`nbody`/`spectral-norm` 另含仅 2 题的 `clang:nofma`；`mandelbrot` 为 2,000,013 B 二进制 PBM P4，`expected_stdout: null`，按 `expected_stdout_sha256` + 字节数核验）+ 独立变体 `binary-trees-arena`（`variant_id="arena"`，3 条） |
| `blood-threeway` | `threeway` | 19 | Blood `0.0.26`（`egoist/grace/bench/blood`）：13 默认溢出检查 `primary` + 6 `@overflow(wrap)` 诊断变体 |

## 环境要求、缓存隔离与共享 JSON 夹具

- **主机与依赖**：Linux `x86-64-v3`、Python 3.11+、`git`。
  - `gordon.py` 默认 `native` 仅需仓库内已通过 `./build.py` 构建的 `bin/gordon` 与 `bin/gordonc`（零 Zig 依赖）；附加 `llvm`/`c` 后端需 Zig `0.17.1`（通过 `gordon toolchain path zig`、`GORDON_ZIG` 或 `--zig` 提供）。
  - `prepare.py` 中 `grace` 与 `ichor` 零 LLVM，不依赖 `clang`；其余 4 目标需 `clang`（Blood 还需同目录 `ld.lld`/`lld`），无系统 `clang` 时通过 `--clang` 与可选 `--clang-libdir` 显式传入（支持 `clang-19` 等带版本号文件名）。
- **缓存隔离**：Blood `0.0.26` 拒绝 `BLOOD_CACHE_DIR` 位于 Git 工作树内；两套脚本默认在系统 `TMPDIR` 创建隔离缓存目录，且仅向 `--work-dir` 写出二进制、`cases.json`、`SHA256SUMS.txt`（及 Gordon 的 `verification.json`），不污染源码树或用户主目录。
- **共享 JSON 夹具（只读复用、冲突拒覆盖）**：上游未修改的 `json` / `json_strict` 源码均硬编码读取 `/tmp/grace_std_bench/payload.json`（Gordon 移植版默认同路径，亦支持命令行首参或 `--json-fixture` 指定测试路径）。全语言统一使用 **Grace 零填充格式**（100,000 条记录、`user_000000`、`7,827,791` B，SHA-256 `3e902759134b5aea659e3c8204569a7fd767aaf81e6aa6afe8815b2c10f4c156`），不可混用 Ichor `run_3way_bench.ichor` 生成的无零填充版本。文件缺失时通过临时文件 + `os.link` 原子发布；哈希匹配时只读复用；**遇到内容冲突、非普通文件或符号链接时一律拒绝覆盖并报错退出**。

## 复现命令

### 1. 构建并核验 Gordon 移植

```sh
# 默认 native 后端（22 项，含源码 fmt/check/lint、独立预言机与全量参数扰动验证）
python3 bench/upstream/gordon.py --work-dir build/upstream-gordon

# 附加 llvm 与 c 辅助后端（共 66 条，需 Zig 0.17.1）；可加 --check-repro 核验双次构建逐字节一致
python3 bench/upstream/gordon.py --all-backends --check-repro --work-dir build/upstream-gordon

# 仅构建单个套件或跳过全量扰动（如仅做规范输出核验）
python3 bench/upstream/gordon.py --suites clbg --backends native --verify default --work-dir build/upstream-gordon-clbg
```

`--verify full`（默认）不依赖硬编码答案信任：对 `core/` 执行纯 Python 数学预言机、`tail_lcg` 256 KiB `RLIMIT_STACK` 常量栈检查及 19 组 `.gd` 常量替换重编译；对 `std/` 执行 RFC 3720 / FIPS 180-4 / RFC 4648 / UTF-8 代理对与错误输入 `exit 2` 校验及 `churn` 峰值 RSS 回收检查；对 `clbg/` 执行多规模 IEEE-754 / PBM P4 / 树深预言机、省略参数默认一致、`binary-trees-arena` `N=18` 校验及非法参数 `exit 2` 检查。

### 2. 准备第三方上游对照（默认不联网，需显式 `--fetch`）

```sh
# 一键在线拉取并准备全部 101 条（无系统 clang 时附加 --clang /path/to/clang --clang-libdir /path/to/lib）
python3 bench/upstream/prepare.py --fetch --work-dir build/upstream-work

# 仅准备零 LLVM 原生子集（无需 clang 或 Blood）
python3 bench/upstream/prepare.py --fetch --targets grace ichor --work-dir build/upstream-zero-llvm
```

网络受限时，可只读传入与 `pins.json` 同提交的本地检出目录及预下载归档/二进制，不加 `--fetch` 即纯离线运行（**校验差异**：通过 `--fetch` 或 `--blood-tar` 使用官方固定包时会同时校验 `tar_sha256` 与解压后的 `bin_sha256`；显式传入 `--blood-bin` 自定义路径时为兼容本地自建二进制会跳过 `pins.json` 的 `bin_sha256` 校验，仅检查可执行权限及 `blood --version` 包含 `0.0.26`，而 `--grace-bin`/`--grace-0217-bin` 始终校验 `bin_sha256`。严格复现官方发行包建议优先使用 `--fetch` 或 `--blood-tar`，或预先对照 `pins.json` 核对自定义 `blood` 的 SHA-256）：

```sh
python3 bench/upstream/prepare.py \
  --work-dir build/upstream-repro \
  --grace-src /path/to/grace-src \
  --ichor-src /path/to/ichor-src \
  --blood-benchmarks-src /path/to/blood-benchmarks-src \
  --grace-bin /path/to/grace-v0.5.2/grace \
  --grace-0217-bin /path/to/grace-v0.2.17/grace \
  --blood-tar /path/to/blood-0.0.26-linux-x86_64.tar.gz \
  --clang /path/to/clang \
  --clang-libdir /path/to/llvm-libdir
```

### 3. 离线自检与校验和核对

```sh
PYTHONPATH=bench/upstream python3 -B -m unittest discover -s bench/upstream -p 'test_*.py' -v
(cd bench/upstream/gordon && sha256sum -c SHA256SUMS.txt)
(cd build/upstream-gordon && sha256sum -c SHA256SUMS.txt)
(cd build/upstream-work && sha256sum -c SHA256SUMS.txt)
```

### 4. 单核计时框架、勘误渲染与严格历史核验（`upstream_bench`）

`gordon.py` 与 `prepare.py` 均输出符合 `upstream-bench-v2` 契约的顶层 JSON 数组 `cases.json`。当前 [bench/upstream/upstream_bench/](../bench/upstream/upstream_bench) 为冻结测量基线之上的独立勘误版，`validate` / `run` 同时支持单次 `--cases A B` 与重复 `--cases A --cases B`：

```sh
# 校验清单
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli validate \
  --require-oracle \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json

# 空闲单核正式采样（2 预热 + 11 交错轮次，产出至 build/）
taskset -c 2 env PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli run \
  --mode formal --cpu 2 --warmups 2 --runs 11 \
  --gordon-sdk . --gordon-source-rev ab93eb575c17ef71e49ec61e574446e1b004803d \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json \
  --output-dir build/upstream-formal

# 严格复算历史入库 JSON（不修改标签与输入文件；对历史 JSON 报告 runner 状态 HISTORICAL）
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run2.json

# 默认勘误渲染并往返验算（刷新历史过期披露并标注 Errata Display Note，原 JSON 不变）：
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli report \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --md build/upstream-run1.md --html build/upstream-run1.html
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --refresh-disclosures \
  --md build/upstream-run1.md --html build/upstream-run1.html
```

- **更正版 CLI 报告验算与 `runner_sha256` 开关（均仅适用于更正版，勿用于冻结提交）**：
  - 默认 `report` 产出的 `--md`/`--html` 使用 `verify-results --input <原始.json> --refresh-disclosures --md ... --html ...` 验算；若渲染时传入 `--preserve-stored-labels`，校验时不加 `--refresh-disclosures`；若同时通过 `--json-out <更正.json>` 导出更正 JSON，可直接对该导出文件运行 `verify-results --input <更正.json> --md ... --html ...`。
  - `verify-results --require-runner-match` 强制要求磁盘 14 个 runner 文件与 JSON 内置 `runner_sha256` 逐字节一致——适用于校验**本更正版自身新跑出的结果**；在勘误树上对历史 `run1`/`run2` 传入该开关会如实报告 `HISTORICAL` 并返回非零退出码。
- **冻结测量提交原样复验**：首次引入两份原始 JSON 的冻结提交为 `882b079255aae34ce808f79d8be5326fa48fb817`（亦可由 `git log --diff-filter=A --format=%H -n 1 -- bench/upstream/results/linux-x86_64-run1.json` 定位，**切勿使用 `HEAD~1`**）。该提交中的冻结版 CLI `v0.2.0` **尚无 `--require-runner-match` 与 `--refresh-disclosures` 开关**，请通过 `git archive` 导出到临时目录，直接执行冻结版 `verify-results` 并独立核对全部 14 项 `runner_sha256`：

```sh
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

基于固定发布版本 `ab93eb575c17ef71e49ec61e574446e1b004803d` 的两轮独立正式实测原始样本归档于 [linux-x86_64-run1.json](../bench/upstream/results/linux-x86_64-run1.json) 与 [linux-x86_64-run2.json](../bench/upstream/results/linux-x86_64-run2.json)（原始自动标签、启发式名次及脱敏相对占位符 `<repo>/build/...` 与历史参考 SHA 均作为未修改历史基线保留，不含任何私密信息），完整解读见 [docs/upstream-results.md](upstream-results.md)。

## 公平性披露与不可直接复现边界

阅读或汇总由计时工具生成的报告时，须严格分轨（Track 1、Track 2 与 CLBG 互不合并跨轨几何均值；`< 10 ms` 折叠用例不作吞吐倍数；变体 `json_strict` / `binary-trees-arena` / `threeway-control` 独立呈现；报告中的 RSS 指标 `peak_rss_kib`/`peak_rss_mib` 为 **11 轮单次进程峰值 RSS（`ru_maxrss`）的中位数**，而非 11 轮最大值），并留意以下核实差异（若与两份历史 JSON 的自动标签、启发式并列/不确定标记或早期自动渲染报告不一致，以本节及 [docs/upstream-results.md](upstream-results.md) 第四节为准）：

1. **Track 1 编译器改写与工作量差异**：
   - **Grace `v0.5.2`** 在默认 `--release` 下对全部 5 项均做改写且无 `--no-alg-opt` 开关：`collatz`（合并连续偶步）、`vec_sum`（500 轮折叠为 1×500 + 8 MB 预分配）、`sieve_50m`（256 KiB L2 分块筛）、`quicksort_2m`（分块无分支分区）、`tail_lcg`（50M 步折叠为 $O(\log N)$ 矩阵快速幂）。`grace-0.2.17` 亦折叠 `vec_sum` 与 `tail_lcg`，其余 3 项为标量/未分块。
   - **Ichor `v0.20.0`** 默认折叠 `vec_sum` 与 `tail_lcg`（可用 `--no-alg-opt` 关闭）、对 `collatz` 做连续偶步合并（无关闭开关）、`sieve_50m` 下沉跨步填充/扫描、`quicksort_2m` 为双递归源码（右分支尾调用优化）。**老版 Ichor `v0.1.0`** 的 `collatz` 未折叠（纯标量），`vec_sum`/`tail_lcg` 默认折叠，但反汇编核实其 `tail_lcg` 加 `--no-alg-opt` 后仍经 Clang `-O3` **合并 16 步迭代**，不可与 `v0.20.0` / `gordon-native` 的 50M 逐步等同。
   - **Blood `0.0.26`** 的 `tail_lcg` 为迭代循环（非自尾递归），默认溢出检查与 `@overflow(wrap)` 均经 LLVM `-O3` 做多步循环合并；`vec_sum` 与 `sieve_50m` 的默认溢出检查会阻断 LLVM 向量化（`@overflow(wrap)` 可解除）。
   - **Gordon**：`gordon-native` 对 `sieve_50m`（~6.25 MB 位图表示，对照 50 MB 字节数组）和 `quicksort_2m`（4 字节紧凑存储 ~8 MB，对照 16 MB）做表示优化；`gordon-llvm`/`gordon-c` 对 `tail_lcg` 经 `-O2` 合并多步线性递推（仍为 $O(N)$），其余详情见 [DIFFERENCES.md](../bench/upstream/gordon/DIFFERENCES.md)。
2. **Track 2 标准库、应用移植与运行时差异**：
   - **`sort`（四方均为基数排序）**：在 200 万 `i64` 输入上，源码与反汇编核实四方主实现（及两历史版）均执行 $O(N)$ 整数基数排序——Grace `v0.5.2`（[`std/sort.grace#L1465-L1470`](https://github.com/egoist/grace/blob/abfe919327c6edf4a094bba423ef0173ed3c487c/std/sort.grace#L1465-L1470)）、Grace `v0.2.17`、Blood `0.0.26`（[`std/slice.blood#L1104-L1108`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/slice.blood#L1104-L1108)）、Ichor 与 Gordon（`std::vec_radix_sort`）。
   - **`mapint`（四方均请求初始容量 `1,000,000`）**：源码核实四方基准全部预申请 100 万容量（Gordon `int_map(n)`、Grace/Ichor `HashMap.with_capacity(n)`、Blood `std.Map.with_capacity(1_000_000)`），差异仅在于 Gordon `IntMap` 为定容不可扩容实现而三方为可扩展哈希表类型，**绝不可将耗时差距归因于运行时动态扩容**。
   - **Gordon 标准库与应用移植区分**：Gordon `sort` 与 `mapint` 直接调用标准库，`heap` 为本地包装层委托 `std::vec_sift_down`，`churn` 使用内建 `vec` + `arena`（每轮归还 OS，实测伴随约 977k 次次缺页，对照实测约 448–4,002 次）；而 `crc32c`、`sha256`、`base64`、`json`、`json_strict` 均为**纯 Gordon 应用移植（非内置标准库）**，不可表述为内置标准库性能。
   - **`heap`**：Grace `v0.5.2` 大堆为基数归并 + 败者树结构；Ichor `v0.1.0` 为八叉堆；Ichor `v0.20.0` 与 Blood `0.0.26` 为四叉堆；Gordon 为二叉堆包装。
   - **`json` / `json_strict`**：Grace `v0.5.2` 与 Ichor 在 7.8 MB 文件上不构建完整 DOM（实测各轮进程峰值 RSS 中位数约 `7.4 MiB` 与 `8.2 MiB`，`v0.1.0` 约 `10.1 MiB`）；Blood（约 `21.6 MiB`）与 Gordon 应用移植（约 `32.5–40.4 MiB`，执行严格 Unicode 标量校验，接受合法 UTF-16 代理对并拒绝孤立/反转代理项）均构建完整结构。
   - **`crc32c` / `sha256` / `base64`**：按硬件/向量加速与软件查表/标量区分，且硬件组内因内核态耗时与主机系统状态耦合波动，不做组内胜负排名。`crc32c` 中 Grace `v0.5.2` 与 Ichor `v0.20.0` 采用运行时硬件 CRC 分派（含多级硬件加速及回退路径），历史版 `grace-0.2.17` / `ichor-v0.1.0` 为 SSE4.2 硬件 CRC，Blood（[`std/hash.blood#L2514-L2537`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/hash.blood#L2514-L2537)）为纯软件并行 slicing-by-8/16 查表，Gordon 为单路 slicing-by-8 软件应用移植；`base64` 中 Grace `v0.5.2`、Ichor `v0.20.0`（含运行时 AVX-512 VBMI / AVX2 分派）、`grace-0.2.17` 与 Blood（[`std/enc/base64.blood#L58-L306`](https://github.com/anomalyco/blood/blob/5e39bf1df33b6f948a10ad29dc8060682bf0233d/std/enc/base64.blood#L58-L306)）采用向量加速路径，Ichor `v0.1.0` 在 x86-64 源码走标量循环（其 `--arch portable` 未移除 Clang `-march=native`），Gordon 为标量软件移植；`sha256` 中 Ichor `v0.20.0` 支持 `ICHOR_NO_HW_SHA2=1`（`--arch portable` 为空操作），Ichor `v0.1.0` 与 Gordon 为标量软件实现。
3. **CLBG 内存模型、子集分母与优化标志差异**：
   - **`binary-trees`**：Gordon 执行全部 $2^{d+1}-1$ 次逐节点 `enum` 分配，但通过 $O(1)$ 区域重置而非逐节点 `free`/析构回收，因此标记为 `allocator_model_mismatch` / `exclude_from_ranking`（保留实测与核验结果，不参与严格逐节点释放排名；对等比较看独立变体 `binary-trees-arena`）。
   - **标志与子集分母差异**：`gordon-llvm`/`gordon-c` 使用未修改驱动默认标志 `zig cc -O2 -ffp-contract=off`（基线 SSE2），而 Blood 与 Clang C 对照使用 `-O3 -march=x86-64-v3`（Clang `nbody`/`spectral-norm` 默认允许 FMA，另附 `-ffp-contract=off` `clang:nofma` 对照）。**`clang:nofma` 仅覆盖 2 题（`nbody`、`spectral-norm`），绝不可与 4 题 CLBG 几何均值直接对比**。
4. **工具链与排除范围**：`blood-clbg` 上游历史收据基于 `clang-23` + `blood 0.0.12`（EPYC 9554P），本机复现使用本地 `--clang`（如 Debian Clang 19.1.7）与 Blood `0.0.26`；Ichor `v0.1.0` 无官方 Linux x86-64 预编译包，必须经 `--clang` 从 `ichor_stage0.ll.gz` 自举（`stage1.ll == stage2.ll` 确定性一致，最终 ELF 随本机 Clang 与 `-march=native` 变化，Grace `v0.2.17` 亦依赖本机 Clang/glibc）；固定压缩包仅面向 Linux `x86-64-v3`；非 CLI / VM / 多线程 / 依赖外部 C 库的上游扩展套件（`blood_bench.sim`、`mt_mandelbrot`、`det_race_1000`、`bench_ai`、`gzip`/`toml`、`bvr41`、`benches/json`、`bsqlite`、`brotli`、`zstd`）不纳入。
