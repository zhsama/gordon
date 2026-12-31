# 单线程文本编辑距离

[测量脚本](../bench/levenshtein/measure.py)按 rattle-bench 的[公开规格](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/levenshtein/SPEC.md)比较 [Gordan](../bench/levenshtein/main.gd)、Blood、Rattle 和 Rust。输入是由四种符号生成的文本。插入、删除和替换一个符号的代价都是 1。每轮计算所有文本对的精确 Levenshtein 距离。

默认选择上游[常规规模](https://github.com/CS21B043/rattle-bench/blob/a90532a1db1208db5f20adeeca50513e45b43c82/levenshtein/run.sh)中的 50 条文本。每轮共 1,225 对，`work=101465075`，`checksum=234871`。这一规模下完整表可以日常运行，位并行版本的单轮耗时也足以用毫秒表示。各档位耗时和速度倍数见[实测报告](results.md#单线程文本编辑距离)，每个进程的完整输出见[原始结果](../bench/results/edit-distance.json)。

## 复现

在 Linux x86-64 上准备 Python 3.11 或更新版本、GNU `strip` 和 `readelf`、可执行程序的临时目录，以及本仓库的 `bin/gordan` 和 `bin/gordanc`。从仓库根目录运行。

```sh
# 仅运行 Gordan，预期 work=15607101 checksum=35361
python3 bench/levenshtein/measure.py --n 20 --reps 2 --procs 1 --output build/edit-distance/smoke.json

# 本机已有固定版本的对照工具和公开源码
export RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo
python3 bench/levenshtein/measure.py --comparators /tmp/gordan-comparators \
  --tools gordan gordan-scalar blood rattle rust --variants naive tworow optimized \
  --n 50 --reps 7 --procs 3 --output build/edit-distance.json

# 无需外部编译器即可测试算法、计时与解析，并复核已收录的结果
python3 -m unittest discover -s tests -p 'test_edit_distance.py' -v
python3 tools/bench_report.py --check --require-local
```

不指定参数时只测 Gordan 的 `tworow 50 7`，运行 3 个进程，写入 `build/edit-distance.json`。传入 `--comparators DIR` 或 `--suite ROOT` 时默认比较四种语言。可用 `--tools` 指定子集，`gordan-scalar` 在同一份源码上启用 `--scalar`。

对照环境沿用[矩阵基准](matmul.md#复现)的构建参数。使用 `--comparators DIR` 时，Blood 加载可信的 `DIR/env.sh`，Rattle 使用 `DIR/rattle/rattle` 和 `DIR/rattle-std/*.rti`，Rust 沿用调用者环境。公开项目根目录默认为 `DIR/rattle-bench-src`。也可以按[对照工具链文档](comparators.md)配置 `PATH` 和 `RATTLE_LIB`，单独传入 `--suite ROOT`，其中 `ROOT/levenshtein` 应为[固定提交](https://github.com/CS21B043/rattle-bench/tree/a90532a1db1208db5f20adeeca50513e45b43c82/levenshtein)下的目录。

脚本复制所选公开源码、包描述和规格到临时目录，逐一核对 SHA-256。Blood 用全新缓存离线构建，Rattle 以 `--unproved` 编译 Rust 方言，跳过证明，Rust 以 `-O -C target-cpu=x86-64-v3 -C overflow-checks=yes -C codegen-units=1` 构建 `rust/lev.rs`。各配置串行构建一次。程序的运行环境固定为 `THREADS=1`、`BLOOD_THREADS=1`、`BLOOD_JOBS=1`、`LC_ALL=C`，清除 `GORDANC` 和 `LANG_LABEL`。本报告仅包含单线程档位。

## 输入与算法

生成器从 `s = 42` 开始。每次 `draw(k)` 先更新 `s = (1103515245 × s + 12345) mod 2³¹`，再返回 `(s >> 16) mod k`。每段文本先抽取长度 `100 + draw(401)`，再连续抽取相应数量的 `"ACGT"[draw(4)]`。所有文本共用一个连续的状态序列。Gordan 和三个对照程序都用 0 到 3 表示这四个符号。

对每个 `i < j`，第 i 段作为第一参数，长度 m，第 j 段作为第二参数，长度 n。工作量 `work` 累加 m × n，不计边界行和边界列。校验值 `checksum` 累加每一对的距离。N 至少为 2。Gordan 和脚本将 N 限制在 8,589,935 以内，保证即使每段长 500，总工作量也能用有符号 64 位整数表示。运行时间会随文本对数增长，实际可用规模受内存和命令时限约束。

| 档位 | Gordan 每轮计入的工作 |
| --- | --- |
| `naive` | 每对新分配一张 (m + 1) × (n + 1) 的表，初始化边界，逐行填写，取右下角的值后释放 |
| `tworow` | 每对新分配两行，每行 n + 1 项。使用同一递推，逐行交换当前行和上一行的位置，处理完该对后释放 |
| `optimized` | 每轮为全部文本构建符号掩码（每段长度不超过 `BLOCKS * 64` 字节），以 Myers 位并行算法的 Hyyrö 分块形式计算距离。每个机器字处理至多 64 行，按至多 3 块（192 行）为一条带推进列循环，两个复用缓冲区在条带间传递水平距离差，末列用 `count_ones` 汇总垂直差分得到精确距离 |

前两档对空前缀的距离取另一前缀的长度，每个内部单元取上方加 1、左方加 1、左上方加替换代价三者的最小值。符号相同时替换代价为 0。任一前缀对的距离至多为两者中较长的长度，因此 Gordan 用 `vec32` 存储表项足够。三个对照程序在 x86-64 上用 64 位表项；且在 `tworow` 档中，Blood 与 Rattle 上游源码每行逐元素将当前行复制到上一行，Gordan 与 Rust 交换行引用。Gordan 的整数运算回绕，三种对照构建在普通递推中检查溢出（Blood 与 Rattle 未选用 `-wrapping` 变体，Rust 启用 `-C overflow-checks=yes`）。存储宽度、行复制、内存分配和检查成本都会影响结果。

## 计时与校验

每个进程先生成文本并统计 `work`。接着重复执行所选档位的全部文本对，直至单调时钟累计至少 1 秒。之后逐轮计时 `--reps` 次。分配和回收临时空间、初始化、构建掩码、计算距离及累加校验值都在计时区间内。进程启动、输入生成、统计工作量、预热、样本排序和输出均在计时区间外。

脚本在计时外用 Python 独立生成文本、统计工作量并计算距离和。Python 使用任意精度整数一次处理完整的一列，最后按位计数求出距离。[测试](../tests/test_edit_distance.py)再用逐格动态规划复核，覆盖空串、块与条带边界、512 字节上限及 513 字节超界拒绝、首尾长度、重复符号和全对逐对结果（含 `--avx2`、`--sse2` 与 `--scalar` 模式），并用可控时钟检查预热与每轮分配。总和相等本身不能保证每一对都正确。

程序须成功退出、标准错误为空，且只输出一行以 LF 结束的 `RESULT`。脚本核对语言标签、档位、N、重复次数、线程数、工作量、校验值和两项耗时。时间必须是有限正数，最短时间不能超过中位数，单次采样时两者须相等。对照程序按毫秒保留三位小数，若时间舍入成零，需增大 N。每条命令限时 120 秒，总耗时不足一秒的进程会被拒绝。脚本在写入前复查工具链及实测二进制文件摘要。

每个档位运行 `--procs` 轮独立进程，每轮将工具顺序循环左移一位。`workloads.<档位>.samples.<工具>.processes` 保留逐进程标准输出、最短时间和中位数。公开协议只输出这两项时间统计量，无法还原单次计时样本。

- `median_min_ms` 取各进程最短时间的中位数，`median_ms` 取各进程中位数的中位数。
- 控制台的 `Gcells/s` 为 `work / median_ms / 1,000,000`，表示每秒处理的十亿个逻辑单元数。
- `ratio_to_gordan` 为该工具的 `median_ms` 除以同档 Gordan 的 `median_ms`，大于 1 表示 Gordan 更快。未选 `gordan` 时省略该值。

JSON 还保留命令、机器信息、构建参数、程序和脚本摘要、公开版本、输入规则及采样顺序。`input.expected_work` 和 `input.expected_checksum` 分别是 Python 算出的工作量与距离和。
