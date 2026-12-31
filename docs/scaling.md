# 编译速度随函数数量的变化

[规模基准](../bench/scale.py)用同一段整数计算生成不同大小的单文件程序，测量在全新空目录中从启动编译器到生成**全新可执行文件**的全量构建时间（非增量重建，非覆盖已有文件的热重建）。既有 `bench/results/scaling.json` 保留旧重优化发布（Blood `--lto full`、Rattle `--whole-program`、Rust `-O3` 无 LTO）与旧开发对照（Gordon 默认无 DWARF vs 对方开发构建）参数口径；切勿把这两组旧口径笼统概括为一般意义上的默认 release 或等价 dev 达标。对每个规模分别计算对照中位数除以 Gordon 中位数，缺少任何一项有效结果时，不能判定达标。

## 复现

按[对照环境](comparators.md)准备 Linux x86-64 工具链、预编译标准库和 Rattle 包装脚本，先构建仓库的 `bin/gordon` 与 `bin/gordonc`。需要 Python 3.11 以上版本、GNU `strip` 和 `readelf`，临时目录须允许执行文件。从仓库根目录运行。

```sh
# 仅测本仓库的 Gordon，忽略环境变量 GORDONC
python3 bench/scale.py --output /tmp/gordon-only.json

# 本机的独立工具链。传入可信目录会加载其中的 Blood 环境并使用 Rattle 包装脚本
export RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo

# 冒烟测试，含跨组调用。单轮结果仅用于校验流程
python3 bench/scale.py --comparators /tmp/gordan-comparators \
  --sizes 1 65 --builds 1 --output /tmp/gordon-scale-smoke.json

# 默认发布组为 gordon blood rattle rust，默认写入 build/scaling.json
python3 bench/scale.py --comparators /tmp/gordan-comparators

# 实测报告使用的完整配置
python3 bench/scale.py --comparators /tmp/gordan-comparators \
  --tools gordon gordon-scalar blood rattle rust blood-dev rattle-dev rust-debug \
  --builds 3 --output /tmp/gordon-scale.json

# 单独测开发配置
python3 bench/scale.py --comparators /tmp/gordan-comparators \
  --tools gordon blood-dev rattle-dev rust-debug --output /tmp/gordon-scale-dev.json
```

`--tools` 可指定[固定负载基准](benchmarks.md)中除 `rust-nostd` 外的任意配置。省略 `--tools` 时，传入 `--comparators` 会测试四个发布配置，否则只测 Gordon。默认 `--sizes 100 1000 10000 --builds 3`，可用空格分隔的正整数指定其他规模。不要混合不同配置的结果。

## 生成和校验

每个规模 N 生成 N 个不同的计算函数，另加分组函数和一个入口。入口读取命令行整数作为初始值。第 i 个计算函数接收上一步的输出，按下式更新，i 从 1 递增到 N。

```text
x = ((x ^ (x >> 11)) * 1103515245 + i) & 2147483647
```

所有语言都采用有符号 64 位整数，默认输入和规模下中间值均在范围内。Rattle 与 Rust 共用同一份源码。每组最多按顺序调用 64 个子函数，逐层分组直到只剩一个根节点。100、1,000、10,000 个计算函数分别需要 3、17、161 个分组函数。最大默认规模只有三层分组，避免构造深层嵌套表达式、递归链或含数万条语句的入口。每个计算函数从入口可达并执行一次，优化器仍可内联或合并代码。

Gordon 默认配置不含 DWARF 调试信息，且会[把连续的同构赋值恢复为循环](../compiler/reroll.gd)。生成的单参数函数恰好满足该转换，唯一的变化是常量 i 逐步加一。所有步骤仍按源顺序计算。类型检查涵盖全部函数，机器码只需保留仍然可达的函数和循环。`gordon-scalar` 仅作为禁用可选优化（含 `reroll`）的消融对照（仍无 DWARF），不是 dev 构建档，用于对照代码量与编译开销。实际项目若包含异构计算、多模块或需生成 DWARF（通过真实 `gordon build -g`），不能直接套用这里的体积或耗时比值。

每次构建并去符号后，以 `0`、`1`、`123456789`、`2147483647` 为输入，各启动一次程序。Python 参考实现用任意精度整数按序号循环，以整除 2048 和模 2³¹ 计算期望值，不读取生成代码或调用树。退出码必须为零，标准错误必须为空，标准输出必须逐字节等于十进制结果及一个 LF。

## 计时与失败处理

复用 [run.py](../bench/run.py) 的工具配置、计时和 ELF 检查。每种规模按轮次轮转工具顺序，串行启动新进程，官方 7 套与旧口径 8 CPU 轨均为纯 `new-output`（每轮使用全新的空输出目录新建目标文件，非覆盖已有文件的热重建，并使用全新的 Blood 缓存）。保留系统页缓存。以 `perf_counter_ns()` 记录构建墙钟时间，包含命令包装/启动器和链接，排除生成源码、计算参考值、去符号和运行校验。每次编译和每次运行各限时 120 秒。须区分采样进程亲和性（`affinity`，`nproc` 仅反映此项）、容器可用 CPU 集（`cpuset`）与实际生效的 cgroup `cpu.max`/配额；虚拟机/容器内允许调度的 8 个逻辑 CPU 不等于硬件 8 个独占物理核心，且可用 CPU 数不代表所有工具均使用满额线程（例如 Blood 默认受物理/cgroup 内存约束并发，Gordon 编译器为单线程）。

若需同时评估不限核（如 8 逻辑 CPU 可用）、Blood 实际默认 `--release`（无 `--lto full`，与旧 full LTO 严格分轨）、Rattle 标准 `-O3`（无 `--whole-program`）以及真实 `gordon build -g` 对照可比 DWARF 调试档，应将同版本补充 JSON（`scaling-8cpu.json`、`fair-scaling-1cpu.json`、`fair-scaling-8cpu.json` 与独立的 `fair-scaling-{1cpu,8cpu}-overwrite.json`）独立归档并与 `tools/bench_report.py --check --require-local` 一起复核，严禁与单核 7 套混算通过率、严禁混用 `new-output` 与 `overwrite`、严禁跨编译器版本套用。按当前集成的 Linux x86-64 启动器，仅 `-g`/选定目标/后端/导出等需要内存暂存快照的快路径受至多 512 个 `.gd` 文件与 `min(宿主总内存 / 16, RLIMIT_AS / 4, 16 MiB)` 合并输入上限约束（普通 `-o` 前置直通已实测 600 文件，源文件在前时的交错参数亦保留原直通语义，均不受此快照上限限制）。规范路径的单文件与连续多文件（≤ 512 文件）在 `new-output` 与 `overwrite` 下只要**编译器与全部源文件的合并输入**不超过上述动态上限（且可用 FD 充足、匿名映射成功）即可走原生 `-g` 路径（本套件 100、1,000 及 10,000 函数 `main.gd` = 1,140,826 B 加上 `gordonc` 共约 1.80 MiB / 1.89 MB，远低于 16 MiB 上限）；但项目构建（`gordon build --locked`）、暂存路径超过 512 个文件、合并输入超预算、非规范/符号链接/硬链接/特殊路径及非 Linux x86-64 平台仍回退 Python CLI。新建输出与覆盖已有产物仍须分轨记录，切勿将单文件 `-g` 耗时外推到项目构建、跨平台或超大文件。

JSON 记录机器、工具版本、命令、脚本摘要和轮次。`workloads` 以 N 的十进制字符串为键，包含分组函数的数量、各文件字节数与 SHA-256、各输入的期望输出。`samples` 下按工具保存原始构建样本、中位数和 `build_ratio_to_gordon`。终端显示的比值经过四舍五入，判断 10 倍门槛时用原始中位数。

编译、ELF 检查或输出校验失败时，脚本记录 `failed_round` 和 `error`，保留此前通过的样本，跳过该工具在本规模的剩余轮次，不为它计算中位数和倍数。其他工具和后续规模继续执行，写出报告后脚本以非零状态退出。若某规模的 Gordon 失败，该规模所有比值均留空。启动时缺少工具或运行期间 `gordonc` 发生变化会直接终止，不写本次报告。

这里的程序主要考察单文件同构小函数与顺序调用（不含多文件依赖解析、`gordon build --locked` 工程冷启动或异构代码分布）。公平补充轨中的常用默认发布合成编译（12/12）与开发对照均仅适用于该单文件合成范围，不能据此推断多模块项目、增量构建或程序运行速度。另须注意：`fair-scaling-1cpu` / `fair-scaling-8cpu`（`new-output`）对同参数基础配置复用了前序窗口的中位数（报告标为 `*(复用)*`），与本轨新测未同轮交错，窗口间常规波动可能导致表观跨窗口差异（例如 8 CPU `new-output` 10,000 函数中复用的无 `-g` `gordon` 中位 `19.097 ms` 略高于本轨新测 `gordon-debug` 的 `18.048 ms`，未改变达标判定）；直接比较无 `-g` 与 `-g` 耗时时请优先对照同窗口零复用的 `overwrite` 轨或独立同轮重测。文件体积仅作辅助记录，运行时间和体积目标请结合[固定负载基准](benchmarks.md)单独评估。
