# 字节串查找的端到端对照

[独立脚本](../bench/find/measure.py)比较四种语言在同一批文件中查找所有匹配位置的完整进程耗时。它不计入[六项主表](results.md)，也不代表通用字符串库或纯查找内核的性能。

## 复现

使用 Linux x86-64、Python 3.11 以上版本、GNU `strip` 和 `readelf`、允许执行程序的临时目录及已构建的 `bin/gordon`、`bin/gordonc`。在仓库根目录运行。

```sh
# 快速检查，直接使用原始的 compiler/search.gd
python3 bench/find/measure.py --file search.gd --bytes 65537 \
  --warmups 0 --runs 1 --output /tmp/find-smoke.json

# 四种语言，另含 Gordon 标量构建
RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo \
python3 bench/find/measure.py --comparators /tmp/gordan-comparators \
  --tools gordon gordon-scalar blood rattle rust \
  --warmups 1 --runs 11 --output /tmp/find.json

python3 -m unittest discover -s tests -p test_find_bench.py
```

见[对照工具链](comparators.md)的来源和安装说明。上面的 Rust 环境变量只适用于该本地安装。脚本会加载 `--comparators` 下的 `env.sh` 并运行 `build-rattle`，仅传入可信目录。省略 `--tools` 时，指定了对照目录就运行四种语言，否则只运行默认 Gordon。

## 输入与工作量

每种输入对应一个数据文件和一个后缀为 `.queries` 的查询文件。每条记录是一个无符号长度字节和相应数量的原始字节。编译器看不到运行时的文件内容。程序读入两份文件后，按顺序查找每条记录，命中后从该偏移量加一处继续，直至找完。所有偏移量从零开始，重叠也计入。每个命中单独输出一行十进制数，每条查询以一行 `-1` 结束。空针匹配从零到文件长度的所有位置。

- `compiler` 按文件名排序，将 [发布清单](../build.py)中的 `compiler/*.gd` 各取一次，原样相接，无分隔符，允许跨文件边界匹配。`--file search.gd` 等选项只取指定发布模块的原始字节。除下文的 17 个窗口外，还有 8 个固定查询，含函数名、重复空格前缀和缺失的字节序列。
- `binary` 用 ASCII 种子 `gordan-find-v1` 的 SHAKE256 输出生成默认 1 MiB 的数据，长度由 `--bytes` 指定，最小 256。从偏移量 `floor(N / 2)` 开始，用 16 对 `00 ff` 覆盖 32 字节。另有 4 个固定查询，覆盖相位不同的重叠命中及接近匹配的缺失项。
- `prefix` 固定为 32,767 对 `00 ff` 后接 `01 ff`。查询以 1、7、15、31 对 `00 ff` 开头，分别接 `01 ff` 和 `02 ff`。每个有效偶数起点都通过首尾筛选，完整比较要到倒数第二个字节才能排除近似匹配。其中四条仅在文件末尾匹配，四条缺失。

前两组都从长度为 N 的数据中截取 17 个 32 字节窗口，起点为 `floor(i × (N − 32) / 16)`，i 从 0 到 16，包含开头和结尾。窗口、附加查询和顺序在运行前确定。即使首个匹配在开头，也要继续查找剩余位置。报告的 `candidate_starts` 是各针合法起点数之和，即逐针累加 `max(0, N − 针长 + 1)`，实际执行的比较指令数取决于代码生成和内容。

## 实现和核验

[Gordon](../bench/find/main.gd) 直接调用标准库 [str_find](../std/src/strings.gd)。[Blood](../bench/find/main.blood) 和 [Rattle、Rust 共用的源码](../bench/find/main.rs) 使用相同的顺序查找，先比较首尾两个字节，都相同才从头逐字节比较整个查询串，遇到差异立即停止该次比较。均使用受检索引、64 位偏移量和单线程循环。三种对照在无符号计算前先排除长于数据的针，避免上界下溢。索引加减按 64 位回绕，在这些输入上不会溢出。Gordon 复制查询切片，另外三种实现借用切片。

Gordon 的标准库对长度 1、2 的查询串直接执行单字节或双字节扫描。长度不少于 3 时先核对起点 `start`，之后默认按首尾字节成对筛选。主循环中，如果核验到偏移 `mis >= 64` 才发现不同，后续候选会优先核对这个字节。较短的失配不会覆盖它。这样，即使周期文本中不同位置的探针命中次数相同，也能尽早排除需要重复核验长前缀的候选。

调用入口不预先采样，只有在实际出现连续密集误报（距上次误报不足 32 字节或不超过 `2 × mis` 字节且累计两次）或单次较长前缀误报（`mis >= 64`）并越过指数退避窗口后，才在剩余文本至少还有 65 个起点时触发探针重选。

重选探针时，`str_find` 在当前位置之后紧邻的 64 字节和剩余文本中段的 64 字节两处采样，以当前探针的命中数为上界，优先评估刚失配的位置 `mis`，再在退避预算范围内最多试探 4 个在当前窗口失配的内部偏移（前 64 字节内跳过与首字节相同的字节），遇到零命中立即返回，否则改用样本命中更少的位置。优先核对的字节直接失配时，无需重扫前缀。其他情况下，若本次未触发探针重选、仍处于连续密集误报且失配前缀不少于 3 字节（且 `needle[0]` 与 `needle[mis - 1]` 均不等于失配处文本字节），则通过单字节扫描检查该失配字节是否未在 `needle[0..mis]` 中出现；若未出现，一次跳过至 `min(hit + mis + 1, limit)`，否则仅前进一步。

样本可能误导选择，失配字节恰落在较长前缀深处时也会带来一次额外的前缀扫描开销。每个通过筛选的候选仍要核对完整查询串。三份对照固定筛选首尾字节且使用标量循环，因此 `find`（包括达到 10× 的 `compiler` 项）反映的是 Gordon 自适应 SIMD 标准库 `str_find` 与对照方最小标量循环的整体差异，而非相同算法或 `memchr` 下的纯代码生成加速比；即便改写为与对照逐行等价的源码算法，若编译器同时对候选筛选与逐字节核验循环做了自动向量化，整进程耗时仍混合了向量化代码生成与标准库 I/O 开销，二者应分别解读。最坏情况下，比较次数仍与两串长度的乘积成正比。

[编译器](../compiler/search.gd)在 Linux x86-64 上可以同时筛选 16 个起点，再从首个候选位置继续原循环。[宽向量路径](../compiler/search_avx.gd)在支持的 CPU 上还可以一次处理 32 或 64 个起点。ARM64 的三种直出格式、Linux i686 和 Windows、macOS x86-64 也能一次筛选 [16 个起点](vectorization.md#读懂编译统计)。下文的计时只覆盖 Linux x86-64。用以下命令查看统计，`vector_loops` 包括算法内部的采样与前缀跳过扫描。`--scalar` 还会关闭其他可选优化，两种构建的差值不能全部归因于某一条指令。

```sh
bin/gordon build std/src/*.gd bench/find/main.gd --stats -o /tmp/gordon-find
```

Python 独立调用 `bytes.find` 计算每个位置和结束标记。每个产物先核对全部正式输入，并检查空输入、空针、超长针、单字节、NUL、非 UTF-8 字节、重叠和向量边界附近的匹配。预热和正式采样也逐次检查退出码、空标准错误和逐字节相等的标准输出。输入、查询、可执行文件或工具链的复核失败时不写本次报告。

## 计时范围

复用 [bench/run.py](../bench/run.py) 的配置、构建、去符号、计时和校验。各工具只构建一次。Gordon 使用常规构建，保留运行时契约检查。Blood 用全新缓存离线执行 `--release --opt 3 --lto full`，设 `BLOOD_CPU=x86-64-v3`。Rattle 的包装脚本使用 `--unproved -O3 --whole-program --no-fallback`，跳过证明。Rust 用 `-C opt-level=3 -C target-cpu=x86-64-v3 -C strip=symbols`。各工具实际使用的指令集可能不同。

按 `compiler`、`binary`、`prefix` 顺序在每组内交错执行工具，工具顺序按轮号循环左移，预热从负轮号开始，正式采样从零开始。

`perf_counter_ns` 从启动新进程前计到收完输出并退出，含启动、文件读取、内存分配、查询解析、查找和输出。保留系统页缓存，不扣除启动或 I/O。生成输入、编译、参考计算和比对都在计时外。小文件结果尤其容易受启动成本影响。

JSON 记录复现命令、机器、工具版本、路径、构建参数及 SHA-256，另有驱动脚本、源码、产物、逐模块输入和查询文件的摘要。`workloads` 各组保存 `needles_hex`、`expected_stdout`、`candidate_starts` 和各工具的全部 `run_ns`、最小值、中位数与最大值。保留所有样本，单次构建数据仅用于追溯。

见[实测报告](results.md#子串查找)和[全部样本](../bench/results/find.json)。编译器源码或标准库变化后，请先核对相应的输入和工具摘要。
