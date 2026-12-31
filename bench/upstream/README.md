# 上游跨语言基准对照（`bench/upstream/`）

本目录用于同机复现 [Grace](https://github.com/egoist/grace)、[Ichor](https://github.com/yetone/ichor)、[Blood](https://github.com/anomalyco/blood)（含 [blood-benchmarks](https://github.com/anomalyco/blood-benchmarks)）与 Clang C 的上游公开基准，并将 Gordon 移植版本与便携单核计时/复算工具纳入同一契约。目录与仓库既有 `bench/*.py`、`bench/results/*.json` 及 `build.py` 发布清单严格隔离，不改动现有 17 份跑分记录与 SDK 归档。

- 两轮独立正式实测汇总与勘误口径：[docs/upstream-results.md](../../docs/upstream-results.md)
- 完整复现指南、共享夹具策略与公平性披露：[docs/upstream-benchmarks.md](../../docs/upstream-benchmarks.md)

## 目录结构

| 路径 | 用途 |
| --- | --- |
| [gordon.py](gordon.py) · [gordon_oracles.py](gordon_oracles.py) · [gordon_verify.py](gordon_verify.py) · [gordon/](gordon) | Gordon 22 目标便携构建入口（默认 `native`，可选 `--all-backends`）、纯 Python 独立预言机、源码/扰动核验模块及 23 个 `.gd` 源码、10 组 `std/` 锁定包、[DIFFERENCES.md](gordon/DIFFERENCES.md)、[THIRD-PARTY-NOTICES.md](gordon/THIRD-PARTY-NOTICES.md) 与 [SHA256SUMS.txt](gordon/SHA256SUMS.txt) |
| [prepare.py](prepare.py) · [common.py](common.py) · [pins.json](pins.json) · [PROVENANCE.md](PROVENANCE.md) | 第三方上游对照准备入口（6 目标、101 条）与固定提交/发行包 SHA-256/许可归属，不随仓分发第三方源码或二进制 |
| [upstream_bench/](upstream_bench) | 便携单核计时、校验与报告包（14 文件，含 `exec_probe.c`，仅依赖 Python 3 标准库 + C 编译器，无 `git` 运行时依赖）；当前树为测量基线之上的独立勘误版 |
| [results/](results) | 两轮独立正式单核脱敏原始样本：[linux-x86_64-run1.json](results/linux-x86_64-run1.json)、[linux-x86_64-run2.json](results/linux-x86_64-run2.json)（不可变历史基线，未经事后修改） |
| [test_gordon.py](test_gordon.py) · [test_prepare.py](test_prepare.py) · [test_upstream_bench.py](test_upstream_bench.py) | 离线行为与契约单测（不进入仓库 `tests/` 发现范围） |

## 历史测量提交与勘误提交边界

- **冻结测量提交（5 个基线提交）**：完整保留首次提交 `results/linux-x86_64-run{1,2}.json` 时的 14 个 `upstream_bench/` 冻结文件，与两份 JSON 内置 `runner_sha256` 逐字节一致（14/14）；两份原始 JSON 的采样、自动标签、启发式名次及脱敏相对占位符（`<repo>/build/...` 与历史参考 SHA，均不含私密信息）作为历史基线原样保留、不改写也不添加校验绕过。
- **独立勘误提交（本树）**：在冻结基线之上更新 `prepare.py`、`upstream_bench/` 勘误代码、单测与文档——修复重复 `--cases` 参数（`action="extend"`）与 `schema.py` 披露 `work_class` 优先级，同步历史 `ichor-v0.1.0-llvm:no_alg_opt` 的 16 步合并披露并更新描述性标签与 `actively ranked` / `unranked/solo-primary` 展示，明确 `Med Peak RSS (MiB)`（11 轮单次峰值中位数），在存在底层高噪声不确定项时取消几何均值总榜冠军名次并拆分 `Case #1 (Sole/Tied)` 与 `Uncertain Cases`，将 `clang:nofma` 等部分子集诊断项与全分母汇总表分离，并为 `verify-results` 与 `report` 明确区分历史核验与勘误展示。**不改变任何原始计时样本、RSS/缺页统计或原存排名计算**；两份历史 JSON 中自动生成的旧标签与启发式名次仅属历史基线，阅读正式口径请以 [docs/upstream-results.md](../../docs/upstream-results.md) 与 [docs/upstream-benchmarks.md](../../docs/upstream-benchmarks.md) 为准。

## 命令行用法（在仓库根目录执行）

`validate` 与 `run` 同时支持单次 `--cases A B` 与重复 `--cases A --cases B`。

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
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli validate \
  --require-oracle \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json

taskset -c 2 env PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli run \
  --mode formal --cpu 2 --warmups 2 --runs 11 \
  --gordon-sdk . --gordon-source-rev ab93eb575c17ef71e49ec61e574446e1b004803d \
  --cases build/upstream-gordon/cases.json build/upstream-work/cases.json \
  --output-dir build/upstream-formal
```

### 3. 严格复算、勘误渲染与历史测量提交追溯

- **`verify-results`（当前更正版 CLI 严格原始复算，不改写输入文件）**：由原始 `runs[]`/`raw_wall_ns`/`raw_maxrss_kib`/`raw_minflt` 重算全部统计与名次（0 diff）、执行泄露扫描（0 leaks），并核对当前树的 `runner_sha256`——对本树新产出的结果报告 `MATCH (14/14)`，对历史 `run1`/`run2` 报告 `HISTORICAL (N/14 differ: ...)`。更正版新增的 `--require-runner-match` 用于强制要求 14/14 与当前磁盘一致（在更正版自身新跑结果上通过，在更正树上对历史 JSON 按预期返回非零）。
- **`report` 与 `--md`/`--html` 往返校验契约（仅适用于更正版 CLI；冻结版 `v0.2.0` 尚无 `--refresh-disclosures` 与 `--require-runner-match`）**：
  - 默认 `report --input <原始.json> --md ... --html ...`（先零偏差复算，再按当前注册表刷新历史过期披露并标注 **Errata Display Note**，原 JSON 不变）→ 用 `verify-results --input <原始.json> --refresh-disclosures --md ... --html ...` 验算；
  - `report --input <原始.json> --preserve-stored-labels --md ... --html ...`（保留历史原存标签）→ 用 `verify-results --input <原始.json> --md ... --html ...` 验算（不加 `--refresh-disclosures`）；
  - `report --input <原始.json> --json-out <更正.json> --md ... --html ...`（导出更正视图 JSON）→ 可直接 `verify-results --input <更正.json> --md ... --html ...` 验算。

```sh
# 1) 在当前勘误树上严格复算两份历史 JSON（预期 0 diffs、0 leaks、runner 状态 HISTORICAL）
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run2.json

# 2) 默认勘误渲染并往返验算（不修改入库 JSON；若传 --preserve-stored-labels 则校验时去掉 --refresh-disclosures；
#    若传 --json-out build/run1-errata.json 则可直接 verify-results --input build/run1-errata.json --md ... --html ...）
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli report \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --md build/upstream-run1.md --html build/upstream-run1.html
PYTHONPATH=bench/upstream python3 -B -m upstream_bench.cli verify-results \
  --input bench/upstream/results/linux-x86_64-run1.json \
  --refresh-disclosures \
  --md build/upstream-run1.md --html build/upstream-run1.html

# 3) 严格追溯冻结测量提交（首次引入两份原始 JSON 的提交 882b079255aae34ce808f79d8be5326fa48fb817，
#    也可用 git log --diff-filter=A --format=%H -n 1 -- bench/upstream/results/linux-x86_64-run1.json 解析；
#    勿用 HEAD~1，且冻结版 CLI v0.2.0 尚无 --require-runner-match / --refresh-disclosures，切勿传入）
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

# 4) 离线行为与契约自检 + 源码校验和
PYTHONPATH=bench/upstream python3 -B -m unittest discover -s bench/upstream -p 'test_*.py' -v
(cd bench/upstream/gordon && sha256sum -c SHA256SUMS.txt)
```
