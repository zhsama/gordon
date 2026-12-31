# 自动并行循环

在编译时传入 `--workers 4`，生成的程序可以让最多四个线程分担一次循环，包含调用者。省略此选项或指定 `--workers 1` 时按单线程生成。源文件里的 `for` 保持原来的顺序语义。

[音频限幅示例](../examples/proofs/parallel.gd)把超过峰值的样本截到边界，保留范围内的值，再从初值 17 开始累加。示例的结果为 701，断言通过后程序安静退出。

```sh
bin/gordan build examples/proofs/parallel.gd --workers 4 --stats -o build/limit
build/limit
bin/gordan run examples/proofs/parallel.gd --workers 1
```

`--stats` 在标准错误中输出 `parallel_loops` 和 `parallel_reductions`。本例在 Linux x86-64 上得到 `parallel_loops=2 parallel_reductions=1`，限幅和求和都生成了分段路径，其中求和需要合并各段结果。运行时可能因输入很短、范围需要逐项检查、系统资源不足或目标不支持线程而串行执行。大数组也可能受内存带宽限制，建议在目标机器上用同一批输入比较 1、2、4 个线程的实际用时。

## 怎样写可以分段的循环

```gordan
fn calibrate(samples: vecf, scale: f64, bias: f64) {
    for i in 0..len(samples) {
        samples[i] = samples[i] * scale + bias;
    }
}
```

这里的每一轮只读写自己的 `samples[i]`。编译器可以把区间切成不重叠的连续段，每个线程按从小到大的顺序处理一段。可以同时处理多个数组。即使两个参数指向同一数组，同一个下标的所有读写也保留在同一轮内，按源码顺序执行。结束时，调用线程会等所有段处理完毕再执行下一条语句。

也可以把各轮的计算结果合并到一个 `i64` 或 `u64` 变量，称为整数归约。

```gordan
fn sum_samples(samples: vec, seed: i64) -> i64 {
    var sum = seed;
    for i in 0..len(samples) {
        sum = sum + samples[i];
    }
    return sum;
}
```

这里各段的局部和从零开始。线程结束后合并各段之和，只加一次 `seed`。空区间返回原来的 `seed`。整数的普通加减和乘法按 64 位环绕，分段不改变结果。编译器也支持按位与、或、异或，以及带条件的更新。下面的写法会保留顺序执行。

- `sum = sum + samples[i]; samples[i] = sum;` 要写出每个前缀和，下一段依赖上一段的结果。
- `sum = samples[i] - sum;` 中累加值是减数。可以分段的是 `sum = sum - samples[i];`，每项贡献自己的相反数。
- 浮点加法重新分组可能改变舍入结果。`checked_add` 等检查运算也可能因计算顺序改变而在不同位置失败。

当前[独立性检查](../compiler/parallel.gd)采用保守规则。

- 外层是有上界的 `for i in lo..hi`，至少写一个数组或更新一个整数累加值。允许局部计算、分支和简单的嵌套范围循环。所有元素访问都要直接使用外层的 `i`。允许读取数组和字符串的长度。
- 循环体可以读取外层的局部值，修改本轮新建的局部变量。最多更新一个外层整数绑定，且只能在同一种归约的更新式中直接引用该绑定。加减可以混用。编译器至多捕获 32 个外层绑定，还会限制表达式和原生栈帧的大小。
- 读取上一轮的中间结果、使用全局变量、分配、I/O、调用用户函数或提前跳出都会阻止这次分段。可能失败的计算也会阻止分段，例如整数除以运行时给出的除数。编译器仍可应用其他[单线程优化](vectorization.md)。
- `ghost` 不变式可以描述整个数组。需要在循环头或回边实际执行的契约会保留逐步检查。

运行时先检查起点和每个捕获序列的长度。比如 `hi` 超过数组长度，但循环内部有条件保护，程序仍可能正确。此时按原顺序逐项执行，只有确实访问越界元素才会报错。空区间不读取任何元素。普通循环目前每个线程至少分配 16,384 轮，含内层循环时为 256 轮。阈值会随实现调优。

## 平台和资源

`build`、`run`、`test` 和 `bench` 接受 1 至 64 的十进制整数。`--workers` 与 `--scalar`、`--debug` 互斥。它用于程序构建，不用于库导出。无需安装单独的线程包。

| 生成方式 | 执行机制 |
| --- | --- |
| Linux 原生直出 | 通过 [clone](https://man7.org/linux/man-pages/man2/clone.2.html) 建立线程，使用 [futex](https://man7.org/linux/man-pages/man2/futex.2.html) 等待退出。普通单线程程序可省去这段调度代码。 |
| Windows 原生直出和可链接后端 | Windows 线程。 |
| macOS 原生直出，其他 POSIX 系统的 C、LLVM、汇编输出 | POSIX 线程。用 `gordan link` 重链接保留了首行标记的文本产物时，工具会带上所需的运行时和链接参数。 |
| WASI Preview 1 | 可以使用同一套构建选项，按单线程执行。 |

线程只在当前循环期间借用数据，辅助线程各预留 128 KiB 栈。创建部分线程后若资源不足，当前线程会处理尚未分配的整个后缀。已启动的线程完成后才会释放栈和返回。Gordan 程序无需管理线程对象，也没有因此引入垃圾回收器。

## 验证与重放

`-j` 限制同时工作的证明进程，`--workers` 限制生成程序的线程数。这两个参数可以独立设置。`verify` 使用 `--workers` 时必须同时指定 `-o`。

```sh
work=$(mktemp -d)
src=examples/proofs/parallel.gd
bin/gordan verify "$src" --total -j 2 --workers 4 --erase-contracts \
    --emit-smt "$work/proof" -o "$work/limit"
bin/gordan replay "$work/proof" --source "$src" --binary "$work/limit"
"$work/limit"
```

这份证明覆盖任意长度的样本向量和任意非负峰值，既检查输出范围，也检查每个值与输入的关系。`sum_samples` 的后置条件用 `fold_left` 定义顺序求和，覆盖任意 `i64` 初值和累加时的整数回绕。测试入口传入 131,077 个样本，足以触发四路分段，也覆盖不能整除的尾部。验证器证明类型化程序的顺序语义。编译器对迭代独立性的判断、机器码生成、线程启动和等待仍在信任范围内。`replay --source` 会使用记录中的线程数重建程序，核对产物摘要。详见[证明重放](replay.md)。
