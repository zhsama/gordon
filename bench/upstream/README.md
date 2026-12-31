# 上游跨语言基准对照（`bench/upstream/`）

本目录用于同机复现 [Grace](https://github.com/egoist/grace)、[Ichor](https://github.com/yetone/ichor)、[Blood](https://github.com/anomalyco/blood)（含 [blood-benchmarks](https://github.com/anomalyco/blood-benchmarks)）与 Clang C 的上游公开基准，并将 Gordon 移植版本与便携单核计时/复算工具纳入同一契约。目录与仓库既有 `bench/*.py`、`bench/results/*.json` 及 `build.py` 发布清单严格隔离，不改动现有 17 份跑分记录与 SDK 归档。

- 两轮独立正式实测汇总与勘误口径：[docs/upstream-results.md](../../docs/upstream-results.md)
- 完整复现指南、共享夹具策略与公平性披露：[docs/upstream-benchmarks.md](../../docs/upstream-benchmarks.md)

## 目录结构

| 路径 | 用途 |
| --- | --- |
| [gordon.py](gordon.py) · [gordon_oracles.py](gordon_oracles.py) · [gordon_verify.py](gordon_verify.py) · [gordon/](gordon) | Gordon 22 目标便携构建入口（默认 `native`，可选 `--all-backends`）、纯 Python 独立预言机、源码/扰动核验模块及 23 个 `.gd` 源码、10 组 `std/` 锁定包、[DIFFERENCES.md](gordon/DIFFERENCES.md)、[THIRD-PARTY-NOTICES.md](gordon/THIRD-PARTY-NOTICES.md) 与 [SHA256SUMS.txt](gordon/SHA256SUMS.txt) |
| [prepare.py](prepare.py) · [common.py](common.py) · [pins.json](pins.json) · [PROVENANCE.md](PROVENANCE.md) | 第三方上游对照准备入口（6 目标、101 条）与固定提交/发行包 SHA-256/许可归属，不随仓分发第三方源码或二进制 |
| [upstream_bench/](upstream_bench) | 冻结测量版 `v0.2.0`（`upstream-bench-v2`）便携单核计时、校验与报告包（14 文件，含 `exec_probe.c`，仅依赖 Python 3 标准库 + C 编译器，无 `git` 运行时依赖）；**逐字节保持与两份正式 JSON 的 `runner_sha256` 一致** |
| [results/](results) | 两轮独立正式单核脱敏原始样本：[linux-x86_64-run1.json](results/linux-x86_64-run1.json)、[linux-x86_64-run2.json](results/linux-x86_64-run2.json)（未经事后修改，供 `verify-results` 原样复算） |
| [test_gordon.py](test_gordon.py) · [test_prepare.py](test_prepare.py) · [test_upstream_bench.py](test_upstream_bench.py) | 离线行为与契约单测（不进入仓库 `tests/` 发现范围） |

## 原样复现与勘误口径区分

- **原样复现入口（冻结哈希）**：`upstream_bench/` 全部 14 个文件与 `results/linux-x86_64-run{1,2}.json` 均保持正式测量时的原始字节，确保 `verify-results` 复核 0 diff 且 `runner_sha256` 14/14 严格匹配。
- **勘误口径（报告与文档）**：两份原始 JSON 中由冻结版 `disclosures.py` 自动写入的部分静态标签存在已核实偏差（如 `sort` 误标对比排序、`ichor-v0.1.0-llvm:no_alg_opt` 误标 50M 逐步、`churn`/`json` 沿用旧探针数值及节列表将 `binary-trees` 列入可排项）。[docs/upstream-results.md](../../docs/upstream-results.md) 与 [docs/upstream-benchmarks.md](../../docs/upstream-benchmarks.md) 已采用源码与反汇编核验后的口径并逐项披露；后续独立更正提交将在此冻结基线之上更新 `upstream_bench`。

## 命令行用法（在仓库根目录执行）

> **注意（冻结版 `--cases` 约束）**：请将全部清单路径写在**同一个 `--cases` 之后**（例如 `--cases build/upstream-gordon/cases.json build/upstream-work/cases.json`）。**切勿**重复写成 `--cases A --cases B`，因为冻结版 `cli.py` 使用 `nargs="+"` 与 `action="store"`，第二次 `--cases` 会覆盖第一次。

### 1. 构建两份交接清单（仅编译与正确性核验）

```sh
# Gordon 22 目标 × 3 后端（仅 native 可省略 --all-backends，无需 Zig）
python3 bench/upstream/gordon.py --all-backends \
  --revision ab93eb575c17ef71e49ec61e574446e1b004803d \
  --work-dir build/upstream-gordon

# 第三方上游对照（101 条；仅零 LLVM 子集可加 --targets grace ichor）
python3 bench/upstream/prepare.py --fetch --work-dir build/upstream-work
```

### 2. 校验清单与运行正式单核实测（`upstream_bench`）

正式测量需 C 编译器（编译 `exec_probe.c`）与单核亲和绑定（`taskset -c <N>` + `--cpu <N>`），保留默认 OS ASLR 与权限，每组执行 2 轮预热 + 11 轮确定性左轮转交错实测：

```sh
# 正式预检（单次 --cases 后列两份路径）
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli validate \
  --require-oracle \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json

# 空闲单核正式采集（产出 results.json / report.md / report.html 至被忽略的 build/）
taskset -c 2 env PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli run \
  --mode formal --cpu 2 --warmups 2 --runs 11 \
  --gordon-sdk . --gordon-source-rev ab93eb575c17ef71e49ec61e574446e1b004803d \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json \
  --output-dir build/upstream-formal
```

### 3. 确定性复算、重渲染与离线测试

```sh
# 对两份入库原始 JSON 执行零改动复算校验与泄露扫描（可附加 --md / --html 校验渲染一致性）
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run2.json

# 按原始样本重新渲染单轮 Markdown / 交互 HTML 至 build/（不修改入库文件）
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli report \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --md build/upstream-run1.md --html build/upstream-run1.html

# 离线行为与契约自检 + 源码校验和
PYTHONPATH=bench/upstream python3 -B -m unittest discover -s bench/upstream -p 'test_*.py' -v
(cd bench/upstream/gordon && sha256sum -c SHA256SUMS.txt)
```
