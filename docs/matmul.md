# 单线程矩阵乘法

[测量脚本](../bench/matmul/measure.py)按社区项目 rattle-bench 的[公开规格](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/matmul/SPEC.md)比较 [Gordon](../bench/matmul/main.gd)、Blood、Rattle 和 Rust 的乘法内核。默认测 `reordered 256 7`，四种语言用相同的循环次序、矩阵和线程数。计时不含进程启动，与[端到端报告](results.md)分开。

本机三个档位的耗时和速度倍数见[实测报告](results.md#单线程矩阵乘法)。[原始结果](../bench/results/matmul.json)记录每个进程的输出。运行 `python3 tools/bench_report.py --check --require-local` 可复核各进程声明的参数和结果、重算中位数与总和，并重新编译两个 Gordon 配置核对可执行文件摘要。

## 复现

在 Linux x86-64 上准备 Python 3.11 以上版本、GNU `strip` 和 `readelf`、允许执行文件的临时目录，以及仓库的 `bin/gordon` 和 `bin/gordonc`。从仓库根目录运行。

```sh
# 仅用 Gordon 校验，预期 checksum=518001526000
python3 bench/matmul/measure.py --n 128 --reps 2 --procs 1 --output build/matmul-smoke.json

# 本机已准备好对照工具和公开源码。默认写入 build/matmul.json
export RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo
python3 bench/matmul/measure.py --comparators /tmp/gordan-comparators

# 分档比较，并加入同一份 Gordon 源码的标量构建
python3 bench/matmul/measure.py --comparators /tmp/gordan-comparators \
  --tools gordon gordon-scalar blood rattle rust --variants naive reordered optimized \
  --n 256 --reps 7 --procs 3 --output build/matmul-all.json
```

在其他机器上按[对照环境](comparators.md)准备工具和预编译标准库。将 `blood`、`rattle`、`rustc` 放在 `PATH` 中，设置 `RATTLE_LIB` 指向包含 `core/core.rti` 等文件的目录。公开源码保留在仓库外。

```sh
git clone https://github.com/CS21B043/rattle-bench.git /tmp/rattle-bench
git -C /tmp/rattle-bench checkout --detach a90532a1db1208db5f20adeeca50513e45b43c82
python3 bench/matmul/measure.py --suite /tmp/rattle-bench
```

`--comparators DIR` 适用于本机的独立工具目录。Blood 会加载可信的 `DIR/env.sh`，Rattle 使用 `DIR/rattle/rattle` 和 `DIR/rattle-std/*.rti`，Rust 沿用调用者的环境。公开源码默认取自 `DIR/rattle-bench-src`，可用 `--suite` 指定其他位置。传入任一目录时默认测四种语言，否则只测 Gordon。可用 `--tools` 选子集。

脚本将所选[公开源码](https://github.com/CS21B043/rattle-bench/tree/a90532a1db1208db5f20adeeca50513e45b43c82/matmul)、Blood 包描述和规格复制到临时目录，逐一核对固定提交的 SHA-256。每种配置串行构建一次。所有进程设置 `THREADS=1`、`BLOOD_THREADS=1` 和 `BLOOD_JOBS=1`，清除外部 `GORDONC`、`LANG_LABEL`。

| 配置 | 构建 |
| --- | --- |
| `gordon` / `gordon-scalar` | `bin/gordon build main.gd -o OUT`，标量配置另加 `--scalar` |
| `blood` | 在 `blood/` 用 `blood build --release --opt 3 --lto full --offline -o OUT`。固定本地工具链、`BLOOD_CPU=x86-64-v3` 和全新缓存 |
| `rattle` | 直接用 `rattle build --unproved -O3 --whole-program --no-fallback --threads 1` 编译 `rattle/rust-dialect/src/main.rt`。链接预编译标准库，跳过证明，没有证明保证 |
| `rust` | `rustc -O -C target-cpu=x86-64-v3 -C overflow-checks=yes -C codegen-units=1 rust/matmul.rs -o OUT` |

## 输入与校验

矩阵按行存储，边长 N 为 1 到 2048。状态从 42 开始，先填完 A 再连续填 B，每个元素先更新 `s = (1103515245 × s + 12345) mod 2³¹`，再取 `(s >> 16) mod 1000`。Gordon 使用 4 字节的 [`vec32`](language.md) 单元，读取为非负 `i64`。其他三份源码使用 `i32`。全部元素非负，点积至多为 2048 × 999² = 2,043,906,048，能用有符号 32 位整数精确表示。普通循环（`naive`、`reordered`）中 Blood、Rattle 使用默认带溢出检查的变体（未测上游同源码的 `-wrapping` 变体），本次 Rust 构建显式启用 `-C overflow-checks=yes`，而 Gordon 整数运算回绕。溢出检查会阻碍循环重排与自动向量化，且 Blood、Rust 及三方 `optimized` 代码均面向 `x86-64-v3`（AVX2），指令集与检查开销差异会显著影响前两档与分块档的比值。

每个程序计算最后一轮 C 的所有元素之和。Python 在计时外独立生成输入，保留 A 的各列和，逐行读取 B，再累加对应乘积。

```text
sum(C) = Σ_k (Σ_i A[i,k]) × (Σ_j B[k,j])
```

这样校验只需要 O(N²) 时间和 O(N) 额外空间。N 为 256 时应得到 `4150875336870`。总和相同不能保证每个元素都正确。程序必须正常退出、标准错误为空，并且只打印一行以 LF 结束的 `RESULT`。脚本核对语言标签、档位、N、重复次数、线程数、最短时间、中位数和校验值。Rattle 的标签为 `rattle-rust-dialect`，两种 Gordon 构建都输出 `gordon`。时间须为有限正数，最短时间不能超过中位数。单次采样时两者须相等。小矩阵用时若被舍入成零，应增大 N 再测。

## 档位与计时

| 档位 | 单线程内核 |
| --- | --- |
| `naive` | 按 i、j、k 计算 A 的一行与 B 的一列的点积 |
| `reordered` | 清零 C，按 i、k、j 遍历，内层连续读 B 并更新 C |
| `optimized` | 允许各自优化。Gordon 按 k 每 32 行分块复用 B，三份对照源码打包 B，使用 4 × 16 的 SIMD 内核并处理边缘 |

档位描述的是源程序。Gordon 默认编译器在保证读写相互独立且下标全部有效时，会对 `naive` 派发行向量内核（`rt_rows32`，在支持的 CPU 上使用 AVX-512 `vpmulld`），并对 `reordered` 与 `optimized` 派发批处理内核（`rt_batch32`，在 [runtime/rows.s](../runtime/rows.s) 中运行时检测输入元素可无损装入有符号 16 位整数后缩窄打包，并优先使用 AVX-512 VNNI `vpdpwssd` 或 AVX2 `vpmaddwd`）。`reordered` 与 `optimized` 因此在运行时走同一快速路径。`gordon-scalar` 关闭这一转换，便于分辨源码遍历顺序与编译器/运行时优化的影响。

解读档位倍数时需同时区分三层边界：(1) **指令集上限**：默认 Gordon 可在支持的 CPU 上派发 AVX-512 / AVX-512 VNNI，而对照方限定于 `x86-64-v3`（AVX2），可在同一 ISA 上限下用 `--avx2` 单独对照；(2) **溢出检查语义**：普通档中对照方保留溢出检查，Gordon 整数回绕，溢出检查会阻碍循环重排与向量化；(3) **循环改写与运行时缩窄**：即便对齐 AVX2 与回绕语义，`naive` 中 Gordon 仍将列访存点积改写为按行向量化内核并提升边界检查，`reordered`/`optimized` 则在运行时核验输入落入 16 位有符号范围后缩窄打包并执行 16 位乘加，与三方 32 位循环结构不同。因此结果体现默认语言语义、循环改写与运行时缩窄的综合效果，而非纯指令编码差异。

每个档位默认跑 3 轮独立进程，轮间将工具顺序循环左移一位。每个进程先反复执行同一内核预热至少 1 秒，再用单调时钟测 7 次乘法。需要的清零、打包均计入内核，输入生成、结果校验和输出在计时区间外。`--procs` 控制进程轮数，`--reps` 控制每个进程的计时次数。单条命令限时 120 秒。脚本用进程总耗时排除不足 1 秒的运行，倍数只使用内核数据。

JSON 的 `invocation` 保留启动目录和命令，`machine`、`tools`、`runner_sha256` 和 `protocol` 记录机器、版本、命令模板、环境、脚本摘要和顺序。`upstream`、`sha256`、`input` 和 `binaries` 记录公开提交、源文件摘要、输入规则、期望总和及实测可执行文件的大小和 SHA-256。任何构建、校验或工具链复查失败都不会写入本次报告。

`workloads.<档位>.samples.<工具>.processes` 保存每个进程的完整标准输出和解析出的毫秒值。公开程序只输出最短时间和中位数，无法从中还原各次乘法耗时。`median_min_ms` 是各进程最短时间的中位数，对应[上游统计](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/common/summarize.py)。本报告的 `median_ms` 取各进程中位数的中位数，`ratio_to_gordon` 用该值除以同档 Gordon 的 `median_ms`。大于 1 表示 Gordon 在这一档更快。未选 `gordon` 时省略倍数，不能跨档比较或外推到多线程。
