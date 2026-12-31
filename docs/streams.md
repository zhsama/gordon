# 外部文件计数基准

[独立脚本](../bench/streams/measure.py)比较 Gordon、Blood、Rattle 和 Rust 读取同一个文件并统计行、词、字节的完整进程耗时。它与[五项固定负载](benchmarks.md)分开报告。`scan` 的字节来自程序内的周期公式，可以利用周期和直方图。这里程序只拿到文件路径，词数还取决于字节顺序。例如 `x x\n` 和 `xx \n` 的字节频次相同，词数分别为 2 和 1。

[词数统计示例](../examples/wordcount/src/main.gd)展示了如何在项目中使用同一优化。它把输入交给独立函数，用标准库 `ascii_space` 判定空白。所有调用都直接传入 `read_file` 或 `read_stdin` 的结果，所以普通文件和标准输入都可以边读边统计。基准的输入、源码和计时仍使用下面的独立脚本。

## 复现

在 Linux x86-64 上准备 Python 3.11 以上版本、GNU `strip` 和 `readelf`、允许执行文件的临时目录，以及[对照工具链](comparators.md)。在仓库根目录运行以下命令。

```sh
# 仅用本地 Gordon 快速校验
python3 bench/streams/measure.py --bytes 262147 --builds 1 --warmups 0 --runs 1 \
  --output /tmp/gordon-wc-smoke.json

# 四方发布构建，使用本机独立安装的工具
RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo \
python3 bench/streams/measure.py --comparators /tmp/gordan-comparators \
  --tools gordon gordon-scalar gordon-sse2 gordon-avx2 blood rattle rust \
  --builds 5 --warmups 2 --runs 21 \
  --output /tmp/gordon-wc.json
```

`--output` 必填。省略 `--tools` 时，有 `--comparators` 就测四种工具，否则只测 Gordon。也可使用 `PATH` 中的对照工具并显式指定 `--tools`。只向 `--comparators` 传入可信目录，脚本会加载其中的 `env.sh` 并运行 `build-rattle`。

默认文件为 16 MiB。Python 在计时外以 `gordan-streams-v1` 的 UTF-8 字节为种子，用 SHAKE256 生成指定长度的字节串。将值 128–154 映射为空格，155–158 映射为 LF，159 映射为水平制表符，其余字节不变。这样能产生长度不一的词和行，同时保留 NUL 和无效 UTF-8。默认文件 SHA-256 为 `e71c2df38baeeeb32ac5a65dbbbbabf985c44f6fce44a572af69cd9c90aaffe9`，预期输出为 `328243 2122291 16777216\n`。

用 `--bytes` 和 `--seed` 改变文件长度和随机样本。也可改用 `--input 文件路径`，脚本将普通文件复制到同一临时目录供所有程序读取，不能同时指定生成参数。自备文件需自行保留，复测时核对摘要。合成数据只代表这种字节分布，建议另用实际语料复核。

## 计算与校验

[Gordon](../bench/streams/main.gd) 用 `read_file`，[Blood](../bench/streams/main.blood) 用 `std.sys.Fs.read`，[Rattle 和 Rust 共用的源码](../bench/streams/main.rs)用 `std::fs::read`。各语言源码均读取整个文件，单线程顺序扫描一次，使用受检索引和 64 位计数器。Gordon 使用有符号整数，其余使用无符号整数，测试范围内均可表示。

Gordon 编译器能证明此处只使用每个字节一次，归约结束后只查询长度。因此默认构建会将读取和统计[合并为分块循环](../compiler/streams.gd)，每次至多读取 64 KiB，跨块保留前一个字节的空白状态，按 CPU 能力选择 SSE2、AVX2 或 AVX-512。可用 `bin/gordon build bench/streams/main.gd --stats -o build/wc` 核对 `streams=1`。用 `--sse2`、`--avx2` 限制指令集，或用 `--scalar` 禁止分块与向量化。标量构建和其余语言的程序需容纳整个文件，Python 参考计算还要容纳分词结果。

- 行数只计 LF。CRLF 计一行，末尾没换行不补算。
- 空白限定为字节 9–13 和 32。每段连续非空白字节算一个词，无需解码。字节数取读取结果的长度。
- 标准输出为三个十进制数，依次是行、词、字节，以单个空格分隔，以 LF 结束。

Python 通过 `data.count(b"\n")`、`len(data.split())` 和 `len(data)` 独立计算期望值。每次构建后检查计时输入和七个附加文件，覆盖空文件、纯空白、全部字节值、二进制与末尾无换行、同频次不同顺序、跨 4 KiB 边界的 CRLF 和长词。预热和正式运行也逐次检查退出码为零、标准错误为空、标准输出逐字节相同。结束前复查输入和工具信息，失败时不发布本次报告。

## 计时与结果

复用 [bench/run.py](../bench/run.py) 的工具配置、构建、去符号、计时和轮换顺序。Gordon 使用默认构建，Blood 使用全量 LTO 和每轮独立的缓存，Rattle 使用 `-O3 --whole-program --no-fallback --unproved`，未做证明，Rust 使用普通发布配置。构建计时包含编译和链接，排除去符号和校验。默认构建 3 轮，使用最后一轮的产物额外预热 1 轮、采样 11 轮。各轮工具顺序循环左移，先全部运行计时文件，再全部运行空文件。

运行时间从启动新进程到收完输出并退出，包含打开文件、读取、分配、扫描和输出。保留系统页缓存，没有测冷盘速度或进程内纯计算时间。空文件同样要打开并读取，结果单列，不从总耗时扣除。

由于每轮按固定的 `--tools` 列表循环左移一位，除排在当轮首位（紧接上轮空文件阶段或首轮起始）外，每个配置都始终紧随同一前序工具运行（例如七工具顺序 `gordon gordon-scalar gordon-sse2 gordon-avx2 blood rattle rust` 中，`gordon` 在非首位轮次总是紧随整文件读入的 `rust`，`gordon-avx2` 总是紧随分块流式读取的 `gordon-sse2`）。不同前序工具的负载模式可能影响相邻读数，但单凭交错总耗时不对具体底层成因作因果定论。为保持口径一致与可复核，本脚本保留全部轮次原始样本，不剔除离群值、不按位置筛选，也不改动固定轮转顺序；正式报告统一以全轮原始中位数为准，位置拆分可按 `protocol.tool_order` 与轮次索引从 `samples.<工具>.run_ns` 复算（具体数值由[实测报告](results.md)按原始 JSON 动态生成）。

JSON 中 `machine`、`tools`、`runner_sha256` 和 `protocol` 记录机器、编译器和包装脚本摘要、命令、测量脚本摘要及轮次。`workloads.wc` 下的 `sha256` 和 `inputs` 可复核源码、输入和期望输出。`samples.<工具>` 保存逐次构建信息、`run_ns`、`zero_ns` 和中位数，不剔除离群值。比较运行时间时，用各对照的 `median_run_ns` 除以 Gordon 同项中位数，仅在输入和配置一致时解读。
