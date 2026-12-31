# 用 `gordan verify` 验证契约和访问边界

给定满足 `requires` 的任意输入，验证器检查断言、调用前置条件、除数非零、索引和分配大小，并证明每次正常返回都满足 `ensures`。输出中的 `termination proved` 表示还证明了终止性。显示 `partial correctness only` 时，程序可能一直执行。

## 运行

需要 Python 3.11 以上版本、已构建的 `gordanc` 和 Z3 共享库。可运行 [`gordan toolchain install z3`](toolchain.md) 安装固定版本。验证器通过 `ctypes` 依次查找 `GORDAN_Z3` 指定的库、已安装的托管库或系统库。它使用 [Z3 4.13.3 的 C 接口](https://github.com/Z3Prover/z3/blob/z3-4.13.3/src/api/z3_api.h) 执行 SMT-LIB，不需要 Python 的 z3 包或独立的 z3 命令。

```sh
bin/gordan verify examples/proofs/verified.gd
bin/gordan verify examples/proofs/verified.gd --function transfer
bin/gordan verify --timeout-ms 10000 --function next_byte examples/proofs/verified.gd
bin/gordan verify examples/proofs/sequences.gd
bin/gordan verify examples/proofs/quantified.gd --total
bin/gordan verify examples/proofs/range_guard.gd --total
bin/gordan verify examples/proofs/series.gd --total
bin/gordan verify examples/proofs/polynomial.gd --total
bin/gordan verify examples/proofs/updates.gd --total
bin/gordan verify examples/proofs/recursion.gd --total
bin/gordan verify examples/proofs/choices.gd -o build/checked
build/checked
bin/gordan verify std --function int_parse --locked --total
bin/gordan verify std --function str_count_byte
bin/gordan verify std --function vec_binary_search
bin/gordan verify std --locked --total -j 4 --timeout-ms 30000
```

也可传入多个 `.gd` 文件或一个项目目录。省略路径时选择当前项目。项目使用包管理器解析到的源码及本地依赖。验证器调用 `gordanc --dump-ir --lib` 读取版本 1 的类型化 IR，不执行目标程序。

显式文件默认检查全部函数。项目默认检查根包中每个函数以及它们传递调用的依赖函数，`--all` 还检查其余依赖定义。遇到首个失败时停止。`--function NAME` 选择一个入口和它直接或间接调用的函数。其他定义仍需通过编译器的类型检查，但不会为它们给出证明。没有匹配的函数、输入完全没有函数、求解器缺失、返回 `unknown`、超时或遇到不支持的操作都会以非零状态退出。每个求解查询默认限时 5000 毫秒，`--timeout-ms` 可调整此值。

### 验证项目测试

`gordan verify --tests` 用 [`gordan test --list`](packages.md#测试和基准) 的规则从本包的 `src/` 和 `tests/` 选择入口，证明这些函数及其直接或间接调用的函数。依赖包只提供 `src/` 源码。加 `--function` 时要写出一个测试的完整名称，包括可能的 `::` 前缀。即使只选一个入口，其他测试源码也要通过类型检查。

```sh
bin/gordan verify std --tests --function test_result_optional_value --total --locked -j 2 \
  --emit-smt build/option-proof
bin/gordan replay build/option-proof --source std --locked
```

验证和重放都不会运行测试。除了断言、契约和安全检查，验证器还会证明每个选中的 `i64` 测试入口在所有正常返回路径上都返回零。这里检查完整的整数值，不截断为操作系统退出码。若还要求终止性，请加 `--total`。无测试、入口签名无效或指定的函数不属于本包测试时命令失败。`--tests` 不能与独立源码文件、`--all` 或 `-o` 一起使用。

测试证明使用版本 4 的 `report.json`。`roots` 列出选中的入口，`test_function` 记录指定的完整名称，验证全部测试时为 `null`。`replay --source` 需要项目目录，会重新发现入口并比较完整的类型化 IR。改动未选中的测试也可能导致比对失败。普通项目验证和旧记录的重放仍只读取项目及依赖的 `src/`。

### 并行验证

`verify -j 2 --workers 4 -o app` 可以让两个进程分担证明工作，并让生成的 `app` 用最多四个线程执行[相互独立的循环](parallel.md)。只做证明时使用 `-j` 即可。

`-j N` 或 `--jobs N` 允许至多 N 组互相独立的函数同时验证，默认 1，上限为系统报告的逻辑 CPU 数，Windows 最多 61 个工作进程。调用方要等被调用方证明完成。互相递归的函数组成一组，只有全组验证成功后，其他函数才能使用其中的契约。单条依赖链按顺序验证。

独立任务通过[进程池](https://docs.python.org/3.13/library/concurrent.futures.html#processpoolexecutor)并行，每个函数使用独立的 [Z3 上下文](https://github.com/Z3Prover/z3/blob/z3-4.13.3/src/api/z3_api.h#L1490-L1495)。这样做可以隔离[根据进程内存占用选择的求解策略](https://github.com/Z3Prover/z3/blob/z3-4.13.3/src/tactic/smtlogics/qfbv_tactic.cpp#L90-L106)。进程启动和复制类型化 IR 需要时间，增加进程数也会提高峰值内存。验证短程序时建议保留默认的单进程设置。

`-j` 不改变证明范围、每次求解的超时设置、报告顺序或脚本编号。`gordan replay` 和 `gordan export --verify` 也支持这个参数。任意组失败都不会生成成功报告或发布新程序。已经开始的验证可能继续运行到本次调用结束。

标准库的测试可以整批证明、用另一种并行度从源码复核。较复杂的哈希表删除和滑动窗口不变式需要较长时间。以下命令为每次查询留出 30 秒。

```sh
work=$(mktemp -d)
bin/gordan verify std --tests --total --locked -j 4 --timeout-ms 30000 --emit-smt "$work/stdlib"
bin/gordan replay "$work/stdlib" -j 3 --source std --locked
```

## 将证明和产物绑定

`--total` 要求每个选定函数都证明终止，任何部分正确性报告都会使命令失败。`--locked` 要求使用具有最新锁文件的项目目录，不会自动更新锁文件。

`gordan verify 文件或项目 -o 路径` 以 `main` 为唯一入口，验证它和可达的调用，隐含 `--total`，不能和 `--function` 并用。此模式拒绝项目及依赖中的 `[native]` C 源码和可变全局变量，避免把程序启动时的额外初始化排除在检查之外。独立的未调用函数仍需通过类型检查。

编译器用一次 `--emit-ir --await-proof` 调用输出验证 IR，在内存中保留已检查的语法树。证明通过后才从该树生成目标代码，完成所需的汇编和链接，最后在目标目录原子替换输出。目标与输入源码、项目清单、锁文件或它们的别名冲突时会被拒绝。编译错误、无法证明、求解超时或不支持的操作都不会替换原有产物。

可以加 `--backend` 和 `--target` 选择[目标平台](targets.md)，两个选项都要求 `-o`。下面的例子使用 LLVM 为 ARM64 Linux 生成程序，并在构建机上复核。只需目标工具链，不会运行 ARM 程序。

```sh
gordan verify examples/proofs/checked_math.gd --backend llvm --target aarch64-linux \
  -o build/amount-arm --emit-smt build/amount-proof
gordan replay build/amount-proof --source examples/proofs/checked_math.gd --binary build/amount-arm
```

默认保留普通编译时的运行时检查。可显式加 `--erase-contracts`，只允许与 `-o` 一起使用。验证器仍检查所有契约。通过后，编译器省去前后置条件、循环不变式、递减度量、可写参数的别名检查和入口快照。`assert` 及其参数的求值仍会执行，除零和下标等语言安全检查仍按普通构建的规则处理。此流程避免了在验证与生成之间重新读取源码，不能证明后端翻译本身正确。

## 任意输入与求解记录

默认不允许外部输入输出。若要验证命令行程序，`--allow-io` 明确假设标准输入输出会成功完成，允许 `print`、`println`、`eprint`、`eprintln`、`read_stdin`、`argc` 和 `arg`。验证器仍检查实参求值，每次读取 `arg(i)` 都要证明 `0 <= i && i < argc()`。输入和命令行参数按任意字节串建模。不同读取可以得到不同内容，这种保守模型可能无法证明多次读取相等的性质。证明不保证外部设备可用、不会阻塞或实际输出了预期文本。

```sh
bin/gordan verify examples/proofs/checked_input.gd --allow-io -o build/first-byte
printf 'hello' | build/first-byte
bin/gordan verify examples/proofs/choices.gd -o build/choices --emit-smt build/choices-trace
bin/gordan replay build/choices-trace --source examples/proofs/choices.gd --binary build/choices
```

`--emit-smt` 创建一个新目录，不覆盖已有目录。其中 `program.json` 是本次验证的类型化树，按函数分开的 `.smt2` 是本次向 Z3 提交的查询。每个查询有注释标出用途与预期答案。证明义务查询寻找反例，`unsat` 表示没有反例。可行性查询检查是否有可达状态，所以 `sat` 也会正常出现。可用同版本的 Z3 命令行重放单个文件，例如 `z3 build/choices-trace/0001-main.smt2`。

成功证明后生成 `report.json`，记录入口、终止性要求、契约消除选项、外部假设、查询时限、输入摘要和证明统计。与 `-o` 一起使用时还记录产物的 SHA-256。`report.sha256` 用来发现单独改动的报告。[重放命令](replay.md)从 IR 重做证明并对照记录。`--source` 重新编译指定源码，核对类型化 IR，若有产物还会重建并核对产物摘要。`--binary` 单独检查现有文件的摘要。摘要不能证明来源。失败时可以检查保留下来的部分查询。这些文件用于复现和审阅，仍需信任求解器与语义编码。它们可能包含绝对路径和字面量，请在分享前检查。

## 阅读证明结果

- `verified` 列出已证明的义务及数量。一个后置条件在不同返回点会产生多个义务。`assumed N requires` 表示当前函数入口假定了 N 个前置条件，调用处会逐条证明它们。
- `checked ... no proof obligations` 表示没有可达的证明义务。例如单独的 `return x + 1;` 没有声明结果必须大于输入。验证器不会替作者补上此性质。
- `unreachable obligations` 单独计数路径条件不可满足的义务。若前置条件相互矛盾，或符号执行中不存在任何可行的正常返回路径，验证失败并报告 `vacuous`。循环和调用使用近似模型，模型中的可行路径仍可能无法由真实执行到达。
- `cannot prove` 给出文件、行和从 1 起算的 UTF-8 字节列。`counterexample` 后标有 `solver model` 的值是求解器找到的一组能让当前检查失败的值。验证器没有运行程序，真实执行未必能到达这个状态。若反例违反程序中实际成立的关系，可以加强循环不变式或被调用函数的后置条件。
- `unsupported` 表示超出可处理的程序范围。`inconclusive` 表示求解器未能作出判定。这两种情况均不能据此断言程序有错。

### 读懂一次越界反例

```gd
fn main() {
    let a = vec32(2);
    a[1 + 1] = 13;
}
```

对这段代码运行 `gordan verify`，会看到 `vec32 write at index=2, length=2`。先看 `length`，数组只有两个位置，编号从 0 开始，所以只能写 `a[0]` 或 `a[1]`。再看 `index`，表达式 `1 + 1` 算出了 2，超出了范围。若想写最后一个元素，这里应写 `a[1] = 13;`。长度为 0 时没有合法下标。

`read` 表示读，`write` 表示写。`str` 和 `buf` 的长度和下标按字节计，`vec32`、`vec` 和 `vecf` 按元素计。若先把 `-1` 写入上例的 `a[0]`，再用 `a[0]` 作下标，报告会显示 `index=4294967295`，因为 `vec32` 只保留低 32 位，读出时按无符号数解释。越界位置没有可报告的元素值。

`slice` 会列出起点、终点和原长度，`text` 会列出要取的字节数和缓冲区长度。检查命令行参数 `arg(i)` 时，可以对照下标和参数个数 `argc()`。分配大小检查失败时会列出请求长度和允许的范围。

同一模型中，`i@loop:17` 代表循环头的值，`f@8:12` 代表调用的返回值，`s@9:14[0]=255` 表示第 9 行第 14 列处对 `s[0]` 的读取值为 255。读取记录只显示模型确认所在分支成立的最近 8 项，`earlier reads omitted` 给出省略的项数。`symbolic values omitted` 表示有些值无法具体化。省略只影响显示，所有边界检查仍然保留。若含有累积前缀的完整查询超时，验证器还可以在较短的输入上寻找满足所有约束的反例。搜索范围内无解仍然算作未决，不能据此证明断言。

## 算术、分支与调用

[`extern "C" fn`](extern.md) 只有签名。它的返回值、对数组的写入和终止性都没有 Gordan 实现可供检查。验证器拒绝将它作为根或已选根的依赖，`--allow-io` 不会放宽此限制。程序里有外部调用时仍可用 `--function` 单独证明独立的计算函数。

`i64` 和 `u64` 都用 64 位位向量建模。加减乘和取负按模 2⁶⁴ 回绕，移位量只取低 6 位。`i64` 的比较、除余和右移采用有符号语义，除法向零截断，最小整数除以 −1 得到原值，余数为 0。`u64` 使用无符号比较、除余和逻辑右移，反例按非负十进制显示。`i64(x)` 与 `u64(x)` 都保留全部位。`/` 与 `%` 都必须证明除数非零，契约中的运算也遵循此规则。检查多个 `requires` 时，只有前面的条件可以保护后面的计算。

[位计数与重排](language.md#位计数与重排)采用[逐位定义](../tools/gordan/verify/bitops.py)。例如 `count_ones` 将 64 个单独的位逐层扩宽后相加。验证器可以用这个定义检查不同平台的代码都应满足的性质。在仓库根目录运行 `gordan verify examples/proofs/bitops.gd --total`，可证明所有 64 位输入的置位数都不超过其有效位宽，按字节翻转位序两次会恢复原输入，左右旋转同一距离也可还原输入。证明覆盖源程序语义，机器指令另做差分测试。

[包头示例](../examples/proofs/packet.gd)的 `unpack` 对任意 64 位输入证明三个字段不越界，并能重组为原值。`roundtrip` 证明另一个方向，任意符合位宽约束的字段打包再解包都能还原。删掉 `sequence` 上的掩码会破坏第一个结论。

使用 `checked_add`、`checked_sub` 和 `checked_mul` 时，验证器还要证明数学结果能用两个参数的共同类型表示。`i64` 的范围是 −2⁶³ 至 2⁶³ − 1，`u64` 的范围是 0 至 2⁶⁴ − 1。可以先用 `add_fits`、`sub_fits` 和 `mul_fits` 处理范围外的情形。见[带溢出检查的算术](checked-math.md)。

变量取余仍按 `bvsrem` 精确计算。为减少大位宽除法的求解成本，验证器还显式写入截断取余的范围关系。若 `x >= 0 && d > 0`，则 `0 <= x % d && x % d < d`。负被除数不能使用这个非负下界。涉及量词时，验证器可先把余数视为未知整数，只保留范围及相同操作数产生相同余数的必要条件。只有这组较弱约束无解时才能由此得出证明。构造反例或验证路径可达时恢复所有取余等式。

验证器为 `if` 的两个分支分别建立路径条件，用条件表达式合并仍会继续执行的变量值。值表达式 `if d != 0 { x / d } else { 0 }` 只在非零分支需要证明除法安全。作为值选中的数组可以直接读取，若选择结果会让可写数组带着别名跨过后续修改，验证器会拒绝该用法。可以把写操作移到各自的分支中，明确更新哪个数组。`&&` 和 `||` 只在右侧会执行的路径上检查右侧表达式。例如 [正例](../examples/proofs/verified.gd) 中的 `d == 0 || result == x / d` 对零除数安全。

每次证明目标 P 时，求解器检查“当前路径条件且 P 不成立”是否可满足。只有不可满足才算证明。调用普通函数时，先验证被调用函数的实现，再在调用点证明前置条件。正常返回时只用已证明的后置条件约束一个新的返回值。缺少后置条件时，调用者不能推断该返回值的具体性质。只要有一个被调用函数未证明终止，调用者也仅报告部分正确性。

### 纯函数

`pure fn` 可以给反复使用的表达式命名。例如下面的 `first` 依靠 `sorted(xs)` 证明第一个元素不大于第二个元素。

```gd
pure fn sorted(xs: vec) -> bool {
    return forall(i in 1..len(xs), xs[i-1] <= xs[i]);
}

fn first(xs: vec) -> i64
    requires len(xs) >= 2;
    ghost requires sorted(xs);
    ensures result <= xs[1];
{
    return xs[0];
}
```

验证器先对任意合法输入单独验证每个可达纯函数的安全性和终止性。即使所有调用者都传入非空向量，直接返回 `xs[0]` 的纯函数也会因空向量越界而失败。纯函数不能声明自己的前置条件，可以在表达式内用 `len(xs) > 0 && xs[0] > 0` 保护读取。

在普通代码、契约、`ghost` 条件和量词中，验证器都用纯函数的返回表达式计算调用结果。实参从左到右各求值一次。先读出的标量保留原值，先传入的数组引用能看到后续实参的写入。形参和量词下标只在各自的作用域内绑定。展开后仍遵循原有的短路、浮点和量词规则，计数和累积的嵌套深度也按展开后的表达式计算。

纯函数可以返回由字段或参数选出的不可变结构体和枚举，例如[标准库的 `std::value_or`](stdlib.md#可选值和错误处理)。验证器保留返回值的变体标签、载荷和字段，调用者可以在契约中继续解包。可变数组不能通过返回值带出。递归类型和超出[验证范围](#结构体枚举与区域)的类型会被拒绝。

`--function first` 的报告也会列出 `sorted`。`--emit-smt` 为它单独记录证明，并在调用者的查询中保留展开后的表达式。`replay` 从记录的类型化 IR 重新验证两者。

### 浮点数和转换

`f64` 以原始 64 位存储，运算与比较使用 Z3 的浮点理论。每次算术运算和开平方分别按最近偶数舍入，结果是 NaN 时使用约定的位模式。`f64_bits`、`f64_from_bits` 和一元负号直接处理位模式。反例会给出 `f64_from_bits(0x…)`，可以原样放进程序重现，包括负零和带特殊载荷的 NaN。

比较结果时要明确你想验证的性质。`a == b` 认为正负零相等，遇到 NaN 总返回假。要证明复制保留了 NaN 的全部位，可写 `f64_bits(a) == f64_bits(b)`。`to_i64(x)` 在运行前需要证明 −2⁶³ ≤ x < 2⁶³。这一要求同时排除了 NaN 和无穷大。

[颜色通道示例](../examples/proofs/color.gd)把任意读数限制到 0 到 1，再映射到一个字节。验证覆盖任意浮点输入，包括缺失读数 NaN。执行结果为三行 `0`、`128` 和 `255`。

```sh
bin/gordan verify examples/proofs/color.gd --total --allow-io --erase-contracts -o build/color
build/color
```

[传感器校正](../examples/proofs/affine.gd)把数组中的每个读数乘以比例，再加上偏置。两个循环不变式分别描述已校正的前缀和仍与入口时相同的后缀。契约比较每个结果的原始位，适用于任意长度和所有浮点位模式。可以用 `bin/gordan verify examples/proofs/affine.gd --total` 复现。只把函数体中的 `+ bias` 改成 `- bias`，验证器会报告无法保持前缀不变式。

对带量词的目标，验证器可以先把每种浮点算术视为输入位到输出位的任意函数，只使用相同输入产生相同输出这一条性质。若放宽后的条件仍无反例，结论对具体的 IEEE 运算也成立。反例必须经精确的浮点语义确认。仅在证明区间被有限展开完全覆盖后，才可用该展开证明目标。参见[浮点编码](../tools/gordan/verify/floats.py)和[求解过程](../tools/gordan/verify/solver.py)。

静态验证尚不建模 `parse_float` 和 `str_float` 的十进制转换。启用 `--allow-io` 可输出浮点数，证明不保证写出的文本格式。

## 只用于证明的契约

`ghost` 标明条件只参与静态验证。比如[标准库二分查找](../std/src/vec.gd)需要一个已排序的向量，但在每次查询前检查所有元素会使查询变慢。它用以下前置条件描述输入。

```gordan
ghost requires forall(i in 0..len(values), forall(j in i..len(values), values[i] <= values[j]));
```

单独验证这个函数时，验证器假设输入满足上述关系，并检查前置条件能够成立。验证调用者时，每个调用点都要证明传入的向量满足它。未验证的代码调用这个函数时，编译器不会插入排序检查。此时调用者仍需保证顺序，传入乱序数据可能得到错误的查找结果。

`ghost ensures` 在正常返回处证明，`ghost invariant` 在第一次进入及每条回边上证明。函数体内还可以用 `ghost let` 记住某一时刻的值，用 `ghost assert` 证明中间结论。下面摘自[库存调拨](../examples/proofs/transfer.gd)。函数在两个不同货位间移动库存，最后检查总量保持不变。

```gordan
ghost let total = checked_add(stock[source], stock[target]);
stock[source] = checked_sub(stock[source], units);
ghost assert(stock[target] == old(stock)[target]);
stock[target] = checked_add(stock[target], units);
ghost assert(checked_add(stock[source], stock[target]) == total);
```

`total` 记录执行到声明时的和。`old(stock)` 始终指函数入口处的内容。两者在循环里也有这个区别。验证器要证明每次下标访问合法、显式检查的算术没有溢出、断言在所有到达该行的路径上成立。证明成功后，后文可以使用这个结论。可用 `gordan verify examples/proofs/transfer.gd --total` 检查完整例子。

`ghost let` 使用普通 `let` 的作用域和命名规则。绑定可以保存标量、字符串和不含可变数组的结构体或枚举。可以读取数组元素，不能把数组引用本身存入绑定。绑定只在后续可见的 `ghost` 表达式中使用，不能影响普通条件、断言、返回值或其他运行时行为。`ghost` 表达式和普通契约有相同的纯度、类型和访问安全要求，不能用 `ghost` 修饰 `modifies`、`decreases` 或可变声明。

`--dump-ir` 在证明专用的契约表达式或语句节点上标记 `"ghost":true`。普通构建也会检查类型，生成代码前会移除这些节点，所以未经验证的程序不会在错误的 `ghost assert` 处停下。需要运行时检查时请使用 `assert`。`verify --erase-contracts -o PATH` 在验证成功后还能省去普通契约检查，保留普通 `assert`。

两个相邻的 `forall` 可以合成对下标对的全称量化，两个相邻的 `exists` 也可以同样合并。第二个下标的范围仍可以依赖第一个下标。证明不成立时的两个下标无需相同。验证器可以先从反例候选和数组读取中挑选若干下标对，尝试用必要条件排除反例。标准库据此从一次相邻元素扫描推出任意两个下标之间的有序关系。

对嵌套量词，验证器还可以把相同形式的内层判断替换成一个未解释函数，其参数包含它引用的所有外部值。参数完全相同的判断具有相同真值。原公式的每个模型都可以把这个函数解释为真实的判断，因此弱化后的反例查询不可满足足以证明性质。有候选模型或求解未决时仍需继续查证，只有精确公式的模型可以作为反例。

## 泛型函数

验证以[具体实例](language.md#泛型)为单位。`gordan verify examples/generics --total --allow-io` 的报告会分别列出 `demo::value_or[str]` 和 `demo::value_or[demo::Pair[str,i64]]`。用 `--function demo::value_or` 会检查本次编译生成的这两个实例及其调用的函数。若指定的模板没有实例，此命令会报错。未实例化的模板不会产生证明。要检查一个特定组合，可用 `--function 'demo::flip[str,i64]'`。`--emit-smt` 记录具体的参数和返回类型，`replay` 不需要重新实例化源码。

## 结构体、枚举与区域

验证器把不可变结构体表示为字段集合，把枚举表示为受变体范围约束的标签及对应载荷。遇到 `match` 时按标签检查分支，再根据路径合并结果。末尾的 `else` 用一个条件表示所有未列出的标签，只需验证一次。后置条件可以约束 `result.value` 等字段，见[读数归一化示例](../examples/proofs/choices.gd)。反例中的 `.tag` 是从 0 开始的声明顺序，只有选中分支的载荷会显示。

`==` 和 `!=` 可以直接比较同类型的不可变结构体或枚举。编译器在类型检查时把比较展开为纯函数，因此在报告中可以看到形如 `$eq:Point` 的辅助函数名。证明按字段和当前变体的载荷进行。若要让调用者推导函数返回值等于实参，可写 `ensures result == input;`。值中可能含 NaN 时这个条件未必成立，检查浮点数的原始位可用 `f64_bits`。

[区间长度](../examples/proofs/interval.gd)演示了如何用 `match` 表达式约束枚举返回值。`ensures match result { Empty => { start == end }, Width(n) => { n > 0 && n == end - start } };` 要求空区间的端点相等，还要求非空区间携带正确的正长度。验证器在每个标签的路径条件下证明对应分支，调用者也能据此证明两个端点相等时 `width(measure(start, end)) == 0`。模式绑定在分支外不可见，后置条件里的模式不能绑定名为 `result` 的变量。

支持由整数、浮点数、布尔值、字符串和其他有限结构体或枚举组成的类型。结构体还可以直接拥有数组字段，此时其余字段只能是数组、整数、浮点数、布尔值或字符串。这样的结构体不能再装进其他结构体或枚举。验证器拒绝递归类型、枚举携带可变数组以及展开超过 4096 个节点的类型。`arena` 按局部作用域处理，引用不会逃逸依赖编译器的区域检查。验证器不建模内存回收操作本身。

## 字节和数组

`str`、`buf`、`vec32`、`vec` 和 `vecf` 各由一个非负长度和一个 SMT 数组表示。`len` 对前两者返回字节数，对向量返回元素数。`str` 和 `buf` 的读取结果介于 0 和 255 之间。`vec32` 的元素使用 32 位位向量，读取时零扩展到 64 位。`vec` 保留完整的有符号 64 位值。`vecf` 以 64 位位向量存储每个浮点数，初始元素为正零。字符串比较长度和所有有效字节，包括零字节。例如 `len("中\0") == 4`。

可变数组的符号长度还受运行时分配上限约束。给长度字、16 字节对齐、块头和页取整留出空间后，`buf` 最多为 2⁶³−4136 字节，`vec32` 的元素上限为该值除以 4 后向下取整，`vec` 和 `vecf` 则除以 8 后向下取整。每次读写都要证明 `0 <= i && i < len(data)`。这也适用于前置条件、后置条件、不变式和递减度量中的读取。下面的后置条件只在索引合法时读取向量。

```gd
fn lookup_or(values: vec, i: i64, fallback: i64) -> i64
    ensures i < 0 || i >= len(values) || result == values[i];
    ensures (i >= 0 && i < len(values)) || result == fallback;
{
    if i >= 0 && i < len(values) {
        return values[i];
    }
    return fallback;
}
```

数组参数默认只读，可以传给同样经过验证的只读函数。当前函数直接用 `buf(n)`、`vec32(n)`、`vec(n)` 或 `vecf(n)` 新建的局部数组可以写入，初始元素全为零，写入 `buf` 和 `vec32` 分别只保留低 8 位和低 32 位。验证器检查长度非负，并为运行时的长度字段、对齐、块头和页取整保守预留空间。符号长度缺少上界时可能无法证明分配大小。即使证明通过，实际运行仍可能耗尽内存。

函数可返回新建的数组或拥有新建数组的结构体。返回从参数借来的数组或含此类数组的结构体会被拒绝。构造结构体时，数组字段须直接传入新的分配表达式或返回新数组的调用，避免让旧名字继续持有同一存储。可以用 `let` 给已有数组、直接持有数组的结构体或它的数组字段另取名字。例如，`let a = queue.values;` 之后对 `a[0]` 的写入也会改变 `queue.values[0]`。验证器在分析循环写集合和调用参数之前解析这些别名。别名不增加写权限，也不能用来规避同一调用中的独占要求。条件选择产生的可写别名、使用 `var` 为可写数组取别名以及重新绑定序列或含数组的结构体仍会被拒绝。循环体可能写入数组时，归纳步骤保留长度并重新引入任意内容。要在循环结束后使用元素的值，应像 [fill_last](../examples/proofs/sequences.gd) 一样显式声明相应的不变式。

`slice` 和 `text` 分别要求半开区间或前缀在输入范围内，`concat` 检查总长度。三者都检查新分配大小。验证器为新字符串建立独立、零填充的字节快照，后续修改原缓冲区不会改变该值。与已知短串比较时按字节检查。某些含符号切片的数组相等问题可能得到 `inconclusive`。

标准库的 [`int_parse`](stdlib.md#十进制整数) 证明了成功标记与十进制语法及范围条件 `int::fits(s)` 等价，包括任意数量的前导零和正负极值。每个非零数字都给后续前缀的绝对值设定下界，最终不可能有 20 位有效数字。对于至多 19 位的输入，先证明末位之前的前缀可表示，再检查末位。成功时还证明了数值符合逐位乘十加数字并应用符号的 64 位递推，失败时值为 0。

`str_count_byte` 证明了读取安全、计数范围、精确出现次数和终止性。`vec_binary_search` 在向量有序的前置条件下，证明了有匹配时返回第一个匹配的位置，无匹配时返回 −1。

## 原地更新与入口值

[交换元素](../examples/proofs/updates.gd)用 `modifies values;` 声明可写参数。在 `ensures` 或 `invariant` 中，`values[k]` 是当前值，`old(values)[k]` 是本次函数入口对应位置的值。递归的每一层都独立保存入口值，循环中也始终以函数入口为准。只有普通运行时契约用到 `old` 时，普通构建才会复制数组。

无论有无返回值，每个函数可在同一条 `modifies` 中列出一个或多个可写参数。每个参数的类型为 `vec`、`vec32`、`vecf`、`buf` 或直接拥有数组的结构体。调用时可以传入具名的新建数组或结构体、自己的可写参数，或其中的数组字段。普通构建会在入口检查所有可写数组是否互不重合，并检查它们是否与其他参数或其直接字段共用存储。只读实参之间可以共享。对写权限、受限聚合类型和局部别名的完整检查由 `verify` 完成。未申请验证的普通代码仍有语言常规的引用语义。

[交换两列的前缀](../examples/proofs/swap_prefix.gd)声明 `modifies x, y;`。调用时传入同一个结构体的两个独立数组字段。每轮循环先证明已处理位置的值分别来自 `old(y)` 和 `old(x)`，再证明其余位置各自保持原值。两个数组的长度可以不同。把第二个实参改为与第一个相同的字段时，`verify` 会拒绝这个调用。示例中的 `old` 只出现在 `ghost` 条款里，普通构建无需复制这两列。

[栈示例](../examples/proofs/stack.gd)把元素数组和栈大小放在同一个 `Stack` 里。`modifies s;` 允许更新其中的数组，`old(s).size[0]` 读取入栈前的大小。`round_trip` 对任意有空间的栈证明压入再弹出的值正确，大小恢复，原有有效元素保持不变。未使用的尾部不受约束。

参数从左到右求值。先传入的数组引用会看到后续实参对内容的更改，已经读取的标量和复制出的字符串保留原值。例如 `text(a, fill(a))` 会先调用 `fill`，再用其返回值作为长度复制更新后的内容。`&&` 和 `||` 右侧的写入仅在该侧实际求值时发生。若 `while` 的条件会修改数组，验证器还会比较相邻两次进入循环体时的度量，防止条件把已减小的值重新增大。

调用后验证器保留数组长度，为内容引入全新的符号值，再用已证明的后置条件约束它。要让调用者依赖未修改区域，需像下面这样明确描述。嵌套在分支、`arena`、`match` 和循环内的修改调用也计入循环的写集合。

```gd
ensures forall(k in 0..len(values), k == i || k == j || values[k] == old(values)[k]);
```

### 元素出现次数

在 `ghost` 条款中，`permutation(a, b)` 表示两个数组长度相等，且任意值的出现次数相同。比如 `[2, 2, 9]` 与 `[9, 2, 2]` 满足这个条件，和 `[2, 9, 9]` 不满足。用下面的后置条件说明一个操作可以改变顺序，但不会丢失或复制元素。

```gd
ghost ensures permutation(values, old(values));
```

两个参数必须同为 `buf`、`vec32`、`vec` 或 `vecf`。比较以实际存储的位模式为准，`buf` 和 `vec32` 会先截断写入值。`vecf` 区分正负零和不同的 NaN 位模式。该谓词只用于静态证明，不能放在量词内部。普通构建不会为它复制数组或计算频率。[反转示例](../examples/proofs/permutation.gd)展示如何把交换的保证传递给整个循环。

验证器对每个输入建立取值到出现次数的映射。单点写入先把旧值减计一次，再把写入后的值加计一次。条件分支选择实际路径上的映射，函数调用和循环归纳引入新的符号内容。初次证明可以让输入的频率任意取值，只有在这个更宽松的问题已经无解时才接受证明。判定路径可行或给出反例时，输入的频率必须精确匹配可见区间的所有元素。短数组可以逐项构造模型，其余情况用从空表逐项累加的量化递推式求解。

## 有界量词

`forall` 与 `exists` 分别表达半开区间上的全称和存在条件，见[查找首个负数和填充数组](../examples/proofs/quantified.gd)。区间使用有符号比较，允许空区间、负下界和嵌套。运行时会短路，验证器则保守地要求任一下标求值都安全。例子 `exists(i in 0..2, i == 0 || 1 / (i - 1) > 0)` 运行时在 0 处成功，验证器仍会拒绝对 1 求值时的零除。

验证器直接编码带位向量下标的量词，不对区间长度设置展开上限。证明有时会先检查一组必要实例。弱化后的条件若已无解，原条件也无解。候选反例仍须完整求解，判定可行性时也只接受满足完整公式的模型。例如，遇到多个契约叠加时，验证器可先求解一个更强的问题，要求所有非空区间都落在 `[0, 16)` 内，并逐项检查其中的每个下标。找到的模型可证实路径可行，没找到时仍需完整求解。试探性查询无结论会回到完整查询，最终超时或 `unknown` 不会被计作证明。

长调用链也可以先单独证明有限展开覆盖了所有可能的下标。验证器保留路径条件和待检查的反例条件，暂时允许量词结果任意取值，检查是否仍有某个区间超出展开范围。对于嵌套量词，内层区间的边界随外层下标重新计算。只有这个越界问题无解时，有限展开才等价于完整问题，既能证明断言，也能给出反例。若无法证明覆盖，仍按原范围求解。

## 循环归纳

```gd
fn transfer(n: i64) -> i64
    requires n >= 0;
    ensures result == n;
{
    var rest = n;
    var moved = 0;
    while rest > 0
        invariant rest >= 0 && rest <= n;
        invariant moved == n - rest;
        decreases rest;
    {
        rest = rest - 1;
        moved = moved + 1;
    }
    return moved;
}
```

1. 在第一次判断条件前证明所有 `invariant`，包括循环一次都不执行的情况。
2. 对循环体可能修改的每个外层变量引入任意新值，包括嵌套循环中的修改。假设不变式成立，检查条件为真时的一次任意迭代。
3. 对正常回到循环头和 `continue` 的路径证明不变式仍成立。有 `decreases` 时，还要证明每次进入循环体时度量非负，并在每条回边上严格变小。
4. 条件为假时可由不变式推出 `rest == 0`，从而得到 `moved == n`。`break` 直接退出，保留退出点状态，不能假设循环条件此时为假。`return` 直接检查函数后置条件。

对于没有显式不变式且以 `i < len(s)` 为首个判断的简单扫描，若循环体仅在顶层用 `i = i + 1` 更新一次下标，验证器会尝试推导下标范围。它分别证明初始状态和回边满足该范围，并把两次检查标为 `inferred invariant`。其他未声明不变式的循环只保留未修改变量的事实和数组长度。没有 `decreases` 时仍检查安全性和正常返回的契约。若所有可达路径都直接跳出循环，验证器也可证明它没有可达回边。证明不依赖循环展开次数。

首次判断若能证明为假，验证器保留循环前的状态，仍检查初始不变式及条件本身的求值安全。`for i in lo..hi` 使用进入循环时保存的边界。验证器证明私有游标满足归纳范围，并在每条回边上用有符号比较证明游标严格递增。有限整数域保证终止，无需求值可能溢出的 `hi - lo`。显式写在 `for` 上的不变式会与自动推导的范围一起检查。循环头用下一个下标检查已处理的前缀，`continue` 也必须保持这些性质。

### 等差求和与整数乘法

[等差求和](../examples/proofs/series.gd)从逐项累加的循环出发，证明任意有符号区间的结果与首项、公差和三角数的公式一致。逆序和空区间得到零。正向区间按无符号约定将 `n = hi - lo` 解释成迭代次数。程序先按奇偶性证明 `triangle(n + 1) == triangle(n) + n`，再用循环不变式证明每次迭代都保持求和公式。这里 `n != -1` 只限制仍要前进一步的计数，最终计数可达到 2⁶⁴−1。证明覆盖源级整数恒等式。不同目标上的寄存器使用和实际指令另做差分测试。

[三次多项式求和](../examples/proofs/polynomial.gd)分三步验证更高次的情形。`cubic_term` 证明即使采样点跨过有符号整数上限，四个相邻点的差分仍可还原任意三次及以下多项式。`accumulate` 用循环不变式证明按下标逐项累加的结果等于闭式，覆盖任意初值、空区间和跨零区间。`polynomial` 核对后端采用的因式分解。三者共用同一个 `closed` 定义。示例中有些函数带后置条件且函数体为空，验证器仍需对所有满足前置条件的实参证明这些等式。

对包含多次符号乘法的整数目标，验证器可以先把乘法放宽为相同输入产生相同输出的任意函数。放宽后仍然无解时，原目标也无解。若有解或求解器无法确定，则用完整的 64 位乘法复核。路径可达性和反例始终使用精确乘法。

### 验证后分块读取

[循环下标证明](../examples/proofs/range_guard.gd)直接用 `u64` 比较距离。`flipped_order` 另行证明翻转双方最高位再做有符号比较与之等价。即使 `lo` 和 `hi` 跨零、迭代次数超过有符号最大值，非空循环中的 `cursor - lo` 按无符号解释仍小于 `hi - lo`。结合首下标和剩余长度的入口判断，就能证明所有 `cursor + bias` 都在界内。证明覆盖 64 位整数关系。编译器对绑定稳定性的分析和指令编码仍须独立测试。

[行数统计](../examples/proofs/line_count.gd)证明了任意输入上读取下标有效、结果介于零和字节数之间，并且结果恰好等于 LF 的个数。循环不变式 `lines == count_if(k in 0..i, data[k] == '\n')` 描述已检查的前缀。把递增语句改为 `lines = 1;` 再验证，就会得到不变式无法保持的反例。

```sh
bin/gordan verify examples/proofs/line_count.gd --allow-io --total \
    --erase-contracts -o build/lines --emit-smt build/lines-proof
printf 'a\nb\n' | build/lines
bin/gordan replay build/lines-proof --binary build/lines
```

普通构建保留前缀检查，长输入可能需要反复扫描。通过证明并显式去除契约后，循环外只剩总长度查询或标量结果，编译器就能按块读取。若程序本身还在其他位置读取内容，编译器会保留完整输入。

[计数模型](../tools/gordan/verify/counts.py)使用 64 位前缀和。对同一条件和相同的外部变量值，每个被访问的下标 `j` 都满足 `P[j+1] = P[j] + (条件成立时为 1，否则为 0)`。非空区间上的结果为 `P[hi] - P[lo]`，空区间为零。这一等式按 64 位回绕运算，区间顺序仍按有符号整数判断。修改数组或捕获的值后，验证器会区分不同版本。

单层 `forall` 或 `exists` 的条件可以使用 `count_if`。例如 `forall(b in 0..len(bins), bins[b] == count_if(j in 0..i, a[j] == b))` 表示每个桶都等于已处理前缀中该值的出现次数。前缀函数以捕获值为参数，同一条件在同一数组版本上可以按桶取值。路径条件、计数上下界和递推约束都随外层下标重新绑定。即使外层是 `exists`，每个候选下标上的计数也必须正确。若计数条件仅比较下标和一个与该下标无关的值，验证器可以直接计算区间中小于、等于或大于该值的元素个数。

在两层或更多量词的条件内、`count_if` 的条件内或 `fold_left` 的单步表达式内使用计数仍会被拒绝。这些位置及单层量词的条件内也不能使用 `fold_left`。

验证器可以先在短区间内找反例。遇到具体数字串等有限输入时，验证器可先单独证明当前公式涉及的每个区间都落在展开范围内，再用逐项约束取代量词。任意一个区间超出范围，或区间大小无法确定时，就不能依靠这条路径给出证明。只在短区间内找不到反例不足以证明一般结论。对于长区间，只有必要条件已不可满足或完整量化公式排除了反例时才接受证明。复杂条件可能导致求解超时。

### 顺序累积

[带初值求和](../examples/proofs/sum.gd)把循环处理到的前缀和 `fold_left` 联系起来。每次迭代前，变量 `sum` 都等于从 `seed` 开始依次加上前 `i` 项的结果。退出时，前缀覆盖整个向量。把循环里的加号改成减号，可以得到不变式无法保持的反例。

```sh
bin/gordan verify examples/proofs/sum.gd --total --erase-contracts \
    -o build/sum --emit-smt build/sum-proof
build/sum
bin/gordan replay build/sum-proof --binary build/sum
```

[顺序累积模型](../tools/gordan/verify/counts.py)令 `P[lo] = seed`，对 `lo <= j < hi` 约束 `P[j+1] = step(j, P[j])`。非空区间返回 `P[hi]`，否则返回初值。每个前缀的类型取自初值。`i64` 和 `u64` 的普通加法都按 64 位回绕，比较和除法保留各自的符号规则。`f64` 按下标顺序逐步舍入，`bool` 也要计算每一步。即使下标和累积变量换名，只要初值、起点、单步规则及其捕获的值相同，就能引用相同的前缀。

验证器采用保守的安全条件。它检查范围内的每个下标和该类型的任意累积值，所以仅靠累积过程保证除数非零或下标合法时，程序可能无法通过验证。单步表达式或其他量词的条件中不能再嵌套计数或累积，这一限制同样适用于展开后的纯函数。空区间仍然需要证明初值的求值安全。

## 直接递归和互相递归

[distance](../examples/proofs/recursion.gd) 使用函数级 `decreases hi - lo;`。验证器先在前置条件下证明入口度量非负。每次递归调用时，它先证明实参满足被调函数的前置条件，且新度量非负、严格小于调用者的入口值，然后才能把被调函数的后置条件作为归纳假设。

[判断奇偶](../examples/proofs/mutual.gd)中，`even(n)` 调用 `odd(n - 1)`，`odd(n)` 又调用 `even(n - 1)`。两者从 0 开始分别给出基例，每条边都严格下降。以下命令只选择了一个入口，验证仍会检查两个函数。

```sh
gordan verify examples/proofs/mutual.gd --function even --total
```

递归环内的函数可以使用不同的表达式，但必须能在同一非负整数尺度上比较。缺少度量时，验证器拒绝该组。把示例中的 `odd(n - 1)` 改成 `odd(n)`，即使另一条边继续下降，这条边也会因度量相等而出现反例。保留契约的程序在运行到这一步时会报告 `function decreases` 错误。

即使证明了终止性，深递归仍可能耗尽机器栈。某些直接尾递归会复用栈帧，详见[架构](architecture.md)。

## 复现失败

[负例](../examples/proofs/counterexamples.gd) 中每个函数都是独立的失败用例。以下命令都应返回非零状态。

```sh
bin/gordan verify examples/proofs/counterexamples.gd --function overflow
bin/gordan verify examples/proofs/counterexamples.gd --function unsafe_division
bin/gordan verify examples/proofs/counterexamples.gd --function overshoot
bin/gordan verify examples/proofs/counterexamples.gd --function stalled
bin/gordan verify examples/proofs/counterexamples.gd --function impossible
```

`overflow` 在 `x = 9223372036854775807` 时回绕，`unsafe_division` 在 `d = 0` 时会触发运行时错误。`overshoot` 每次加 2，无法保持上界。`stalled` 在 1 处反复执行 `continue`，度量没有变小。`impossible` 的两个前置条件没有共同解。

## 证明范围

支持 `i64`、`u64`、`f64`、`bool`、`void` 返回、上述受限序列和聚合类型、常量、局部绑定与赋值、标量运算、分支、循环、提前返回、`arena`、`assert` 和带有递减度量的直接递归与互相递归。拒绝可变全局状态、其他未建模类型、无度量递归、文件操作、`monotonic_ns` 计时以及 `parse_int`、`parse_uint`、`str_uint` 等未建模内置调用。需要验证无符号解析时，可改用 [`std::parse_u64`](stdlib.md#整数)。标准输入输出需要显式选择 `--allow-io`。无条件转移后同一块内的剩余语句也会被拒绝。

证明依赖编译器给出的类型和绑定、验证器的语义编码以及 Z3 的求解结果。结论针对所选函数的 IR。它不覆盖编译器后端、运行时实现、全局初始化、机器栈空间或其他资源耗尽，也不保证契约完整表达了业务意图。
