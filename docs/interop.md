# 在现有工程里调用 Gordan 函数

`gordan export` 默认把选定函数导出为 C 接口。需要浏览器、Worker 或 Node.js 调用时，可导出[不依赖 WASI 的 WebAssembly 库](wasm.md#导出纯计算库)。调用方可以是 C、C++、Rust 或任何能使用 C ABI 的语言。下面让三个程序共用一个库，给五个整数排序，再查找第一个 `5`。

如果程序入口在 Gordan 一侧，想复用现成的 C 库，请看[从 Gordan 调用 C](extern.md)。导入时直接借用数组，导出时按下面的接口复制和写回。

## 先用一个函数试试

从仓库根目录运行，先把已构建工具链的 `bin/` 加入 `PATH`。每次用一个新目录接收文件。默认只生成独立的 C11 实现和头文件，生成时无须安装 C 编译器。

```sh
export PATH="$PWD/bin:$PATH"
gordan export examples/proofs/updates.gd --function swap -o build/swap
cat build/swap/gordan.h
```

[源函数](../examples/proofs/updates.gd)要求两个下标都在范围内。生成的头文件声明以下接口。

```c
const char *gordan_swap(int64_t *x_values, size_t n_values, int64_t x_i, int64_t x_j);
```

传入数组首地址、元素个数和两个下标。**返回空指针表示成功**，此时调用方的数组已经更新。下标越界时返回错误字符串，原数组保持不变。字符串归库所有，不得释放。调用方可以记录错误并继续使用这个库。

## 让 C、Rust 和 Python 共用一份经源级验证的实现

下面的命令适用于 Linux x86-64，需要本机 `cc` 和 [Z3](toolchain.md)。只有运行相应示例时才需要 Rust 或 Python。证明排序所需的时间比普通导出更长。只试接口时可以去掉 `--verify --timeout-ms 30000`。

```sh
gordan export std --locked --function vec_sort --function vec_binary_search \
    --kind shared --verify --timeout-ms 30000 -o build/sorted
lib="$PWD/build/sorted"
export LD_LIBRARY_PATH="$lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
cc -std=c11 -I "$lib" examples/interop/sort.c "$lib/gordan.so" -o build/c-demo
rustc --edition=2024 examples/interop/sort.rs -C link-arg="$lib/gordan.so" -o build/rust-demo
build/c-demo
build/rust-demo
python3 examples/interop/sort.py "$lib/gordan.so"
```

[C](../examples/interop/sort.c)、[Rust](../examples/interop/sort.rs) 和 [Python](../examples/interop/sort.py) 各打印两行。下标从 0 开始，重复出现的 `5` 第一次出现在下标 2。

```text
-8 1 5 5 12
2
```

`vec_sort` 的后置条件保证有序且每个值的出现次数保持不变。二分查找有一条 `ghost requires`，要求输入已经有序。示例先排序再查找，调用方需要保证其间没有改动数据。头文件会在有这类要求的函数前标注提醒。具体约束见[标准库源码](../std/src/vec.gd)。

## 选取接口

- 输入可以是一个项目目录或一组 `.gd` 文件，默认读取当前项目。项目可使用 `--locked`。导出库不需要 `main`。包含 `main` 时也只生成所选函数和实际依赖的实现。
- 每个 `--function` 指定一个普通函数。导出符号以 `gordan_` 开头，名字中的 `::` 变成 `_`。例如 `math::scale` 变为 `gordan_math_scale`。若两个名字映射到同一个符号会报错。导出泛型时请先写一个带具体类型的包装函数。
- 库的输入文件不能声明可变全局量。可从接口调用的代码不能读写文件、标准流、进程参数、系统时钟或执行 `exit`。库不调用宿主回调。每次调用有独立的分配区域和快照，函数返回或报告错误时回收。不同线程可以同时调用。不能从信号处理函数重入。
- C 参数按声明顺序展开。返回 `void` 的函数只有输入参数，其他函数最后带一个非空的结果指针。成功时才写入结果。布尔输入以非零表示真，输出为 0 或 1。

| Gordan | C 输入参数 | C 结果槽 |
| --- | --- | --- |
| `i64` | `int64_t` | `int64_t *` |
| `u64` | `uint64_t` | `uint64_t *` |
| `f64` | `double` | `double *` |
| `bool` | `uint8_t` | `uint8_t *` |
| `str` | `const char *, size_t`，长度按字节计算，允许内嵌零 | 不支持 |
| `buf`、`vec32`、`vec`、`vecf` | 元素指针和 `size_t` 元素个数，元素类型分别为 `uint8_t`、`uint32_t`、`int64_t`、`double` | 用 `modifies` 指定原地更新的数组 |

库为每个字符串和数组参数分别创建副本，即使传入的缓冲区相同或部分重叠。只有 `modifies` 列出的数组使用可写指针，其余输入指针均为 `const`。调用成功后，库按函数参数的声明顺序写回每个可写数组的全部内容。若 `a` 在 `b` 之前声明，即使写成 `modifies b, a`，重叠部分也以 `b` 的副本为准。调用失败时，所有缓冲区和结果槽保持不变。

长度为零时允许传入空指针。调用方须保证缓冲区有效、长度正确，且结果槽不与任何可写缓冲区重叠。跨接口复制的时间和额外空间随输入长度增长，大量数据宜一次批量处理。

运行时检查失败会返回非空的错误指针。字面量 `panic` 可返回原消息，动态消息返回 `panic`。错误消息按 C 字符串读取，遇到内嵌零会截断。库不能从无效的宿主指针、栈耗尽或系统强制终止中恢复。

## 编译和分发

每次导出 C 接口都包含 `gordan.h` 和 `gordan.c`。用 `--kind object` 额外得到可链接的 `gordan.o`，链接时按需要加 `-lm`。用 `--kind shared` 额外得到 Linux 的 `gordan.so`、macOS 的 `gordan.dylib`，或 Windows 的 `gordan.dll` 和导入库 `gordan.lib`。Linux 和 macOS 调用方要配置好库的加载路径。

```sh
gordan export std --function int_midpoint --kind object --target aarch64-linux -o build/arm-math
gordan export std --function int_midpoint --kind shared --target x86_64-windows -o build/win-math
```

目标文件和共享库使用[目标平台的 C 工具链](targets.md#选择外部工具)。本机默认使用系统 C 编译器。[Android](android.md#调用-c-接口) 使用 NDK Clang，其他交叉编译使用已安装的 Zig。Zig 静态 musl 配置提供目标文件，跨平台生成 Linux 共享库请选择对应的 `-linux-gnu` 目标。WASI Preview 1 不提供这里恢复失败调用所需的 `setjmp` 与 `longjmp`。WASI 命令程序见[WebAssembly 说明](wasm.md)。

自行编译 `gordan.c` 时使用 C11、`-ffp-contract=off -fno-fast-math -fno-strict-aliasing` 和默认的浮点舍入环境。32 位 x86 还需 SSE2 浮点计算。Windows 构建 DLL 时定义 `GORDAN_SHARED`。头文件可在 C++ 中包含，实现文件按 C 编译。

## 证明范围与复查

`--verify` 在同一次前端处理里验证所选入口及其依赖，要求证明终止性。加 `-j 4` 可[并行验证](verification.md#并行验证)独立调用组。任一入口失败、求解超时或输入在构建期间改变时不会发布整个目录。外部调用总是保留普通契约检查。静态证明只覆盖满足前置条件的 Gordan 程序，不覆盖宿主代码、调用方提供的地址、C 编译器或生成的机器码。

在已构建的 Linux x86-64 源码目录运行 `python3 tools/check_exports.py --verify --require-run` 可用 C 程序实测本机接口。加 `--all` 选择全部支持的目标，未配置 NDK 时会跳过 Android。运行器参数与[平台检查](targets.md#如何复查)相同。该脚本先证明一份源码，再核对各目标实际导出的头文件和 C 实现与这份源码生成的结果逐字节一致。缺少运行器时只检查链接和文件格式，指定 `--require-run` 时会报告失败。
