# 从灰度转换看自动向量化

[grayscale.gd](../examples/proofs/grayscale.gd) 的输入是 `vec32`，一个像素占四个字节，按 `0xAARRGGBB` 排列。输出 `buf` 每个像素只占一个字节。函数把红、绿、蓝按 77、150、29 加权，加 128 后右移八位取整。三个权重之和为 256，输入全白时输出恰为 255。

```gordan
let color = pixels[i];
let red = (color >> 16) & 255;
let green = (color >> 8) & 255;
let blue = color & 255;
gray[i] = (red * 77 + green * 150 + blue * 29 + 128) >> 8;
```

## 运行与验证

在 Linux x86-64 仓库根目录运行。程序内置一组断言，通过时安静退出。`--stats` 的输出在标准错误中。

```sh
bin/gordan build examples/proofs/grayscale.gd --stats -o build/gray
build/gray
bin/gordan build examples/proofs/grayscale.gd --scalar --stats -o build/gray-scalar
build/gray-scalar
```

使用 Z3 还可检查任意等长输入下的数组访问、输出关系和终止性。选一个尚不存在的记录目录。

```sh
bin/gordan verify examples/proofs/grayscale.gd --total --erase-contracts \
  --emit-smt build/gray-proof -o build/gray-verified
bin/gordan replay build/gray-proof --source examples/proofs/grayscale.gd \
  --binary build/gray-verified
build/gray-verified
```

`ghost invariant` 说明已经写过的前缀满足公式。验证器把“有一个像素的结果不对”分成两种情况，检查它是否位于本次写入处。若是，代入新值检查舍入和字节截断。若否，用之前已经成立的不变量证明。可以只把函数体里的 `red * 77` 改成 `red * 76`，保留契约，再执行 `bin/gordan verify examples/proofs/grayscale.gd --function grayscale --total` 查看反例。

[证明](verification.md)针对程序的类型化表示。重放会核对源码和输出摘要。机器指令的正确性另外用[边界测试](../tests/test_lanes.py)和[不同 CPU 的差分测试](../tools/check_x86.py)检查。

## 读懂编译统计

简单的连续整数求和与字节计数单独计入 `vector_loops`。例如 [字节扫描](../bench/scan/main.gd)里的 `count_byte`，在 [ARM64](arm64.md)、Linux i686 和 Windows、macOS x86-64 直出目标上，每次比较 32 字节。`count_if(i in lo..hi, needle == data[i])`、`fold_left(i in lo..hi, x=seed, x+data[i])` 也能复用这些指令。前者要求单个字节相等或不等比较，后者要求整数加法。边界和初值各求值一次。未能证明整段在界内、比较值不在字节范围或长度不足一块时，按原顺序逐项执行。这个计数器也包含其他特定指令模式，不能与下列统计相加作为加速比。

[查找循环](../compiler/asm_search.gd)也会计入 `vector_loops`。ARM64 三个直出目标使用 [NEON](../compiler/neon_search.gd)，Linux i686 以及 Windows、macOS x86-64 使用 [SSE2](../compiler/sse_search.gd)。一次可比较 16 个字节、4 个 `vec32` 无符号值或 2 个 `vec` 有符号值。例如 `for i in 0..n { if a[i] < b[i] { return i; } }` 在首个可能命中的元素处恢复原循环。即使条件后半段会调用函数或修改数组，仍然按原顺序执行。若整段访问可能越界，编译器会保留逐项检查，允许程序在出错的下标之前返回。

Linux x86-64 和三种 ARM64 直出后端共用[循环分析](../compiler/lanes.gd)。`lane_loops` 统计通过该分析生成的整数或浮点向量循环数。`dword_loops` 和 `float_loops` 分别统计其中使用 32 位整数分量和双精度浮点分量的循环数。灰度程序默认前两项都是 1，第三项为 0。`--scalar` 或 Linux x86-64 的 `--sse2` 会令三项都变为 0。这些计数描述生成的代码，运行时还要检查 CPU、操作系统、区间和数组长度。

| 指令路径 | 一批 `i64` 或 `f64` 个数 | 可缩为 32 位时每批个数 |
| --- | ---: | ---: |
| [ARM64 NEON](arm64.md) | 2 | 4 |
| AVX2 | 4 | 8 |
| AVX-512F、BW、DQ | 8 | 16 |

在 Linux x86-64 上，`--avx2` 将可选指令限制在 AVX2 路径。短于一整批 512 位向量（32 位分量 16 项，64 位分量 8 项）、缺少相应指令或系统寄存器保存支持、无法确认整段都在界内时，执行原有标量循环。向量部分从实际起点开始，余下不足一批的元素逐项处理。其他架构、LLVM 和 C 后端有各自的代码生成策略。

## 哪些循环符合条件

[循环分析](../compiler/lanes.gd)识别半开区间 `for`、整数 `let`、同一下标的读写、无副作用的回绕整数运算、按位运算与常量移位。允许一个简单的加法累积。对同一对象的多个别名，后面的读取必须看到前面写入并截断的结果。因为只接受同一下标，两个不同迭代接触的元素互不重叠。像 `a[i] = a[i-1] + 1` 这样的依赖、未消除的循环检查和可能抛出错误的调用都会阻止这条优化。

[位宽分析](../compiler/lanes_width.gd)跟踪每项可能达到的无符号上界。加、减、乘、按位运算和左移都能只计算最终需要的低 32 位。右移前或送入累加器时，必须先证明高 32 位全为零。遇到可能为负的右移操作数，或访问八字节元素，保留 64 位计算。对 32 位数据求和时，先加宽再按 64 位回绕累加。

[寄存器分配](../compiler/lanes.gd)为跨迭代的广播常量、下标和累加器保留位置。普通表达式在最后一次读取后让出寄存器。所需寄存器数超过可用数量时放弃该路径。AVX2、AVX-512 和 NEON 分别可用 14、30、20 个向量值寄存器。

## 分块处理输入

下面的程序统计标准输入中的换行字节。输入只用于一个覆盖全部字节的计数表达式，因此 Linux x86-64 直出后端可以边读取边累计。`--stats` 中的 `streams=1` 表示这次读取采用了分块处理。

```gordan
fn main() {
    let data = read_stdin();
    println(count_if(i in 0..len(data), data[i] == '\n'));
}
```

也可以把计数换成 `fold_left(i in 0..len(data), total = 7, total + data[i])`。初值 7 只加一次，包括空输入。若要在读完后再次访问原数据，或使用 `len(data)` 作为累加器初值，编译器会保留完整输入。`--scalar` 可用于对照。有关同时统计字节、行和词的例子，见[文件计数](streams.md)。

## 浮点校正

[传感器示例](../examples/proofs/affine.gd)就地计算 `values[i] = scale * values[i] + bias`。编译器分别执行乘法和加法，保证每一步都按 `f64` 舍入。取负只翻转符号位，保留 NaN 载荷和正负零的区别。编译器在算术产生的 NaN 被存储或取负之前将其规范化。逐个相加的浮点总和保留标量顺序。

```sh
bin/gordan build --stats examples/proofs/affine.gd -o build/calibrate
bin/gordan build --target aarch64-linux --stats examples/proofs/affine.gd -o build/calibrate-arm
bin/gordan verify examples/proofs/affine.gd --total
```

在 Linux x86-64 上两次构建都显示 `float_loops=1`。示例使用 17 个元素，最后一个由标量路径处理。可参考[浮点差分测试](../tests/test_float.py)中的反例，两个数相乘后先舍入再减去 1 得到 0，融合乘加则会得到 −2⁻⁵⁴。

批量执行和标量尾部的设计可对照 [LLVM 19 的循环向量化说明](https://releases.llvm.org/19.1.0/docs/Vectorizers.html)。指令语义和 CPU 特性位见 [Intel 架构手册](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html)。
