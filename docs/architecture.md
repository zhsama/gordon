# 编译器和自举

## 从源码到可执行文件

```text
*.gd → 词法分析和解析 → 名称绑定、类型和区域检查 → 类型化树
                                              ├→ JSON IR → Z3 验证
                                              └→ 优化 ┬→ Linux 9 种架构 → ELF32 或 ELF64 静态 PIE
                                                     ├→ Windows x64 / ARM64 → PE32+
                                                     ├→ macOS x86-64 / ARM64 → Mach-O
                                                     ├→ WebAssembly → WASI 命令程序或无导入函数库
                                                     ├→ 平台汇编 → 汇编器与链接器
                                                     ├→ LLVM IR → 目标工具链
                                                     └→ C11 源码 → 目标工具链
```

`bin/gordon` 是统一入口。在 Linux x86-64 上，[静态启动器](../bootstrap/launcher.c) 直接将显式文件构建和检查交给 `bin/gordonc`。`gordon run FILE.gd -- 参数` 也由启动器处理，在私有临时目录中编译，继承标准输入输出和参数，等待程序退出后清理文件，返回程序的退出码。启动器和编译器都直接使用 Linux 系统调用。项目命令、格式化、文档、LSP 和验证由 `tools/gordon/` 中的 Python 工具提供，所有类型检查都通过同一原生编译器完成。

[目标表](../tools/gordon/targets.py)登记 CPU、系统、ABI、代码生成与链接方式。`--backend` 决定由哪个后端使用同一棵类型树，`--target` 选择程序的运行环境。内置生成器在编译时注册。通过 [`--backend-plugin`](backend-plugins.md)，外部程序能同时读取类型化树和内置后端产物，不必重新编译 `gordonc`。也可直接导出 LLVM IR、C11 或汇编供独立工具使用。详见[后端实现](backends.md)和[平台支持](targets.md)。

| 部分 | 实现和关键约束 |
| --- | --- |
| 词法与语法 | [scan.gd](../compiler/scan.gd)、[names.gd](../compiler/names.gd)、[parse.gd](../compiler/parse.gd)。标识符驻留在同一张表中，语法树使用稳定整数编号。[节点表](../compiler/tree.gd) 用 `vec32` 保存节点、类型和局部槽位编号，超过编号空间时会报错，常量与源位置保留 64 位。表达式按优先级解析，位置保留文件、行和字节列 |
| 文件内名称 | [imports.gd](../compiler/imports.gd) 在读取类型、表达式和模式时把 `use` 短名解析为完整名称，保留引用处的源码位置。离开文件即清空它引入的映射，收齐程序声明后统一检查目标与冲突。这样别名与完整名称共用相同的泛型实例和验证目标 |
| 文件内导入和匹配的设计参考 | [Rust 的 use 声明](https://doc.rust-lang.org/reference/items/use-declarations.html)和[匹配表达式](https://doc.rust-lang.org/reference/expressions/match-expr.html)。Gordon 限定每次导入一个顶层定义，`match` 要求穷尽枚举变体，允许末尾用 `else` 覆盖剩余变体。[模式检查](../compiler/patterns.gd)将语句块和返回值两种形式的作用域检查放在一起 |
| 按变体解包 | [blocks.gd](../compiler/blocks.gd) 与 [patterns.gd](../compiler/patterns.gd) 在解析时把条件解包转成匹配，失败退出的声明把同一块中剩余的语句放入成功分支。语法设计参考 Rust 的 [if let](https://doc.rust-lang.org/reference/expressions/if-expr.html)、[while let](https://doc.rust-lang.org/reference/expressions/loop-expr.html) 和 [let-else](https://doc.rust-lang.org/reference/statements.html)。Gordon 限定为单层枚举变体。 |
| 结构相等 | [equality.gd](../compiler/equality.gd) 按具体类型生成纯比较函数，遵循 [Rust 1.101 的 PartialEq 派生规则](https://doc.rust-lang.org/1.101.0/std/cmp/trait.PartialEq.html)中逐字段和同变体载荷比较的约定。Gordon 自动派生，拒绝递归或包含可变数组的类型。验证 IR 保留逐字段比较。对展开后可能很大的值，各后端在单次比较中用[临时表](../runtime/equality.gd)按类型和左右引用复用共享子图的比较结果。首次遇到同一对象的两个引用仍会检查字段，保留 NaN 的语义 |
| 泛型 | [infer.gd](../compiler/infer.gd) 将已知结果类型与返回类型统一，再从实参推断其余类型参数。[generics.gd](../compiler/generics.gd) 为每组具体类型建立唯一编号。[specialize.gd](../compiler/specialize.gd) 复制模板并代入类型，先登记签名，再将函数体加入同一轮检查。递归调用重用已登记的实例 |
| 声明和类型 | [check.gd](../compiler/check.gd)、[types.gd](../compiler/types.gd)。先登记全部顶层定义，再检查签名和函数体。控制流检查有返回值的函数能否意外走到末尾 |
| 控制流 | [range.gd](../compiler/range.gd) 为范围生成私有游标与上界，用户代码前先推进游标。`continue` 仍能前进。[patterns.gd](../compiler/patterns.gd) 保证变体匹配穷尽且不重复 |
| 内存寿命 | [regions.gd](../compiler/regions.gd) 通过反向调用边传播“可能向全局写引用”的效果，递归环也受检查。[statements.gd](../compiler/statements.gd) 在所有离开区域的控制转移上恢复分配位置 |
| 临时对象 | [records.gd](../compiler/records.gd) 利用已经传播到所有调用者的区域检查结果，排除经返回值、别名、全局变量或尾调用带出对象的路径。每个函数最多为结构体、枚举和定长数组共享预留 32 个八字节槽。结构体和枚举按参数求值顺序写入栈帧，数组在每次构造时重新清零。`--stats` 中的 `stack_values` 和 `stack_arrays` 分别统计生成的对象与数组构造点，`--scalar` 关闭这两项优化 |
| 原地更新 | [effects.gd](../compiler/effects.gd) 检查 `modifies` 和 `old` 的位置及类型。需要入口内容时，[快照](../runtime/snapshots.s) 独立于用户分配的区域，并在返回时释放 |
| 证明入口 | [ir.gd](../compiler/ir.gd) 在后端优化前输出类型化树，验证器使用 64 位位向量和数组，通过[前缀递推](../tools/gordon/verify/counts.py)描述计数与顺序累积。用 `gordon verify -o` 时，`--emit-ir --await-proof` 让编译器在同一次解析后等待验证结果。只有证明成功且显式要求 `--erase-contracts` 才移除纯契约，保留普通断言和下标检查的语义 |
| 优化 | [fold.gd](../compiler/fold.gd) 保持回绕和短路语义，保留可能触发错误的求值点。[inline.gd](../compiler/inline.gd) 内联小叶函数，可按求值顺序用 `RDI`、`RSI` 暂存最多两个尚未入寄存器的实参。用作条件的谓词可直接生成分支。[bounds.gd](../compiler/bounds.gd) 用不可变长度和半开区间消除重复检查 |
| x86-64 机器码 | [liveness.gd](../compiler/liveness.gd)、[frame_alloc.gd](../compiler/frame_alloc.gd)、[registers.gd](../compiler/registers.gd)、[loop_promo.gd](../compiler/loop_promo.gd)、[expressions.gd](../compiler/expressions.gd)、[select.gd](../compiler/select.gd)、[x86.gd](../compiler/x86.gd)。按活跃区间与调用代价将循环中频繁使用的局部变量分配到寄存器，合并不可变的范围上界别名，并复用互不重叠的寄存器和栈槽。纯表达式可直接写入目标寄存器，2/4/8 比例加减与移位可用单条 `LEA` 完成。满足 `inline_budget` 无调用白名单且不含重卷序列的最内层单出口循环还可借用 `RSI`、`RDI` 提升局部临时值或溢出的外层变量，并在退出时写回修改过的变量。其他值保存在当前栈帧。无需栈槽且参数都能用寄存器传递时，可以省去帧指针 |
| x86-64 链接 | [elf.gd](../compiler/elf.gd) 从入口遍历可达函数，修补相对地址，写出无需解释器的 ELF。[link.gd](../compiler/link.gd) 保留运行时入口及它们依赖的代码和数据 |
| 共享指令生成 | [asm.gd](../compiler/asm.gd) 和 [asm_calls.gd](../compiler/asm_calls.gd) 共享实参排列、局部变量分配与调用框架。[AArch64](arm64.md)、[RV64GC](riscv64.md)、[RV32GC](linux-abi.md#三种-32-位目标)、[LoongArch64](loongarch64.md)、[PowerPC64LE、s390x、i686、ARMv7](linux-abi.md) 和 [Windows、macOS x86-64](../compiler/amd64.gd) 各自实现指令、寻址与栈帧 |
| 其他 Linux 架构链接 | [machine.gd](../compiler/machine.gd) 将原生指令、常量和[独立运行时](runtime.md)组合成无动态加载器的 Linux ELF，按[文件格式、地址宽度](../compiler/elf32.gd)与目标字节序修补跳转和数据地址 |
| [Windows 链接](windows.md) | [pe.gd](../compiler/pe.gd) 合并 x64、ARM64 的程序与[系统运行时](../runtime/windows.c)，写出可执行文件和异常展开信息 |
| Wasm32 编码 | [wasm_module.gd](../compiler/wasm_module.gd) 把参数、局部变量、[控制流](../compiler/wasm_control.gd)和[数值运算](../compiler/wasm_math.gd)写成 [WASI 模块](wasm.md)，无需外部工具 |
| [导入 C 函数](extern.md) | [extern.gd](../compiler/extern.gd) 检查类型并生成头文件与 C 调用。[LLVM](../compiler/llvm_extern.gd) 和[汇编](../compiler/asm_extern.gd)将序列逐一展开成数据指针和元素数 |
| 导出 C ABI | [library.gd](../compiler/library.gd) 为所选函数生成外部 C 签名、检查和数组复制。[调用上下文](../runtime/library.h)在各线程独立捕获失败，释放区域和旧值快照 |
| 跨平台代码生成 | [llvm_module.gd](../compiler/llvm_module.gd) 直接写出 LLVM IR，[portable.gd](../compiler/portable.gd) 写出 C11。运行时将 Gordon 字值与目标系统的参数类型相互转换 |

类型推断参考 [Go 的类型统一规则](https://go.dev/ref/spec#Type_unification)和 [Rust 编译器对推断变量的处理](https://rustc-dev-guide.rust-lang.org/type-inference.html)。已知结果能确定全部参数时，编译器直接把实例化后的形参类型传给嵌套调用。实参和结果需要互相补充时，[局部推断](../compiler/constraints.gd)为每次调用创建独立的类型变量，将形参与实参、各分支返回值和同型操作数连接起来。外层声明必须相同，再逐个合并内层参数。存在冲突、信息不足或推导出无限类型都会报错。

如果每个类型参数都已由一个直接实参确定，嵌套调用按源代码顺序逐个检查，无需创建联合约束。例如 `take(first(1), fixed(second(2)))` 中，`first(1)` 自己就能确定 `T`。普通表达式的检查结果会保留，避免重复登记调用边、引用或模式绑定的栈槽。求解完成后，按源代码中嵌套调用的后序生成实例，释放这一组推断变量。显式和推断调用共用实例。未使用的模板也会检查调用所需的类型参数能否在形参或返回类型中找到。具体运算和契约留到有实际类型时检查。延迟生成的实例保留调用链的展开深度，防止递归地构造更深的类型。

纯函数的形状在解析时检查，返回类型在泛型实例化后检查。编译器复用[反向调用边](../compiler/regions.gd)，从不再调用其他纯函数的叶节点开始，逐层消去调用关系。最后仍有未处理调用的纯函数依赖递归，不能用于定义契约。纯函数在 IR 上标记为 `"pure":true`。只出现在 ghost 子句里的调用不会增加被调用函数的机器码可达性。

AArch64、RV64 和 LoongArch64 直出时，[表达式生成器](../compiler/asm_expr.gd)可以直接把局部变量所在的寄存器传给[三操作数指令](../compiler/asm_ops.gd)。对 `a[i] = a[i] + x` 这样的[数组更新](../compiler/asm_control.gd)，先检查目标下标。只有两次访问指向相同位置、右侧不能改写它且地址可保留时，才复用地址。[传参](../compiler/asm_calls.gd)可以延迟装入字面量和局部变量，仍按源码顺序处理全局读取、函数调用和可能失败的操作。

[证明查询](../tools/gordon/verify/trials.py)把求解分成三个阶段。先用完整条件蕴含的较弱条件尝试排除反例，再用有限范围或已有模型寻找具体反例或可达路径，最后回到原始定义。弱条件无解才能排除反例。缩小输入范围找到的解必须满足完整条件，只有额外证明范围覆盖全部可行输入后，才可用有限展开排除反例。求解超时不算证明成功。

### 观察编译过程

从仓库根目录运行以下命令。

```sh
bin/gordon check examples/proofs/recursion.gd --dump-ir > build/recursion.json
bin/gordon build bench/scan/main.gd --stats -o build/scan
bin/gordon build bench/scan/main.gd --scalar -o build/scan-scalar
build/scan 2097155
build/scan-scalar 2097155
readelf -lW build/scan
```

`--stats` 在标准错误输出语法节点数、生成的函数数、向量化循环数、共享直方图数、已省略的下标检查数、内联调用数及输出字节数。`--scalar` 禁用向量化、批量计数、隐式范围消除和叶函数内联，供差分测试使用。`--sse2` 和 `--avx2` 为自动选择的指令集设置上限。所有配置都保留语言规定的可观察错误与契约。

[位运算](../compiler/bitops.gd)的语义参考 [Rust 的 64 位整数操作](https://doc.rust-lang.org/std/primitive.u64.html#method.count_ones)。Gordon 的计数返回 `i64`，旋转的两个参数同型。[指令选择](../compiler/asm_bits.gd)优先使用目标 CPU 基线已有的指令，例如 AArch64 的 `RBIT` 和 `CLZ`。x86-64 基线使用 `BSF`、`BSR` 和零输入修正，通用路径用[分组移位和掩码](../compiler/bit_lower.gd)实现计数和翻转。[LLVM 后端](../compiler/llvm_math.gd)直接发出 [LLVM 19 的位运算内置函数](https://releases.llvm.org/19.1.0/docs/LangRef.html#llvm-ctpop-intrinsic)，前导零和末尾零计数明确指定零输入有定义。

[相邻字节读写](../compiler/packed.gd)在 Linux、Windows 和 macOS 的 x86-64 与 AArch64 直出后端生效。用按位或和左移从同一个 `str` 或 `buf` 组装 2、4 或 8 字节的整数时，编译器检查每一位移对应的下标，允许大端、小端和非对齐访问。反向操作可以把连续语句里从同一整数拆出的字节合并写入 `buf`。只合并没有调用副作用、下标来源一致、每个字节恰好出现一次的片段，保留首尾两端的边界检查或静态证明。按位存储的标记数组仍按逻辑下标逐位读取。`--stats` 的 `packed_reads` 和 `packed_writes` 记录合并次数。`--debug` 保留每条写语句的断点，`--scalar` 关闭两种合并。

Linux x86-64 直出后端在[常量除法](../compiler/quotients.gd)中对 `u64` 单独选择指令。大于等于 2⁶³ 的除数只可能产生 0 或 1 的商。较小的 2 的幂可直接移位。对于其余非零常量 `d`，令 `s = floor(log₂ d)`、`M = ceil(2^(64+s)/d)`。若舍入误差 `M·d − 2^(64+s)` 不超过 `2^s`，乘积高半部右移 `s` 位就是商。否则使用多一位的倒数 `2M−1`，加回被除数并用带进位循环右移保留第 65 位。余数由原数减去商与除数的积得到。相关的乘高位与补加策略可对照 [LLVM 19.1.7 的常量除法实现](https://github.com/llvm/llvm-project/blob/llvmorg-19.1.7/llvm/lib/Support/DivisionByConstantInfo.cpp#L67-L145)。动态除数和 `--scalar` 保留带除零检查的除法。

[reroll.gd](../compiler/reroll.gd) 处理某些带低位掩码的整数递推。将固定乘数左移后，乘积的低位结果位于寄存器高位，可同时右移得到下一轮需要的两种值。初始值仍按有符号规则右移。生成器拒绝会覆盖临时寄存器的调用和带检查的循环头。`shifted_loops` 记录这类转换的数量。

[flags.gd](../compiler/flags.gd) 会检查所有函数内对 `vec` 的写入。初值为零，如果每次写入都保持值在 0 到 2³²−1 之间，就用四字节步长存取，全程序所有别名共享该布局。`compact_vec=1` 表示启用。无法判断任何一处写入时仍用八字节步长。逻辑长度、申请空间大小、入口快照大小不变，读取窄值时零扩展。批量求和、复制和跨步填充使用同一实际步长。

[多项式求和](../compiler/series.gd)把 `for i in lo..hi { sum = sum + (a*i*i+b); }` 和等价的 `fold_left` 化成固定次数的整数运算。`i64` 和 `u64` 都按 64 位回绕，求和项中的 `u64(i)` 和 `i64(x)` 不改变位模式。自建后端（包括 Wasm）、LLVM 和 C 共用同一分析。上下界和初值仍按源码顺序各求值一次，空区间保持原值。求和项可以是关于下标的至多三次多项式，允许回绕的加减乘、取负、按位取反和移位量与下标无关的左移。项内读取累加变量、调用函数、访问数组或做除法时保留循环。需要执行的循环契约、提前退出和 `--scalar` 同样阻止转换。`--stats` 中的 `series` 记录转换次数。

对于非空区间，按无符号数解释的 `n = hi - lo` 最多为 2⁶⁴−1。设首项为 `a`、第二项为 `b`，令 `t = n*(n-1)/2`。Linux x86-64 直出保留 128 位乘积，除以二后再取低 64 位。其他路径先把偶数因子除以二，计算 `(n 的无符号右移一位) * ((n - 1) | 1)`。结果按 64 位回绕，`a*n + (b-a)*t` 与 `(n-t)*a + t*b` 等价。可运行[归纳证明](../examples/proofs/series.gd)核对这两个公式。

对于二次和三次多项式，编译器最多采样 `lo` 起的四个连续点，取相邻差值，再对差值作差。第 `j` 阶差分的第一项乘以组合数 `C(n, j+1)`，各项相加即得总和。即使区间比采样点数短，多出的系数也为零。组合数的计算参考 [LLVM 19.1.7 ScalarEvolution](https://github.com/llvm/llvm-project/blob/llvmorg-19.1.7/llvm/lib/Analysis/ScalarEvolution.cpp#L801-L850) 对整数回绕的处理。Gordon 对低阶公式先消去分母中的 2，再用回绕乘法除去 3。令 `h` 为 `n` 无符号右移一位，`o = (n - 1) | 1`，则 `C(n, 3) = t * (n - 2) / 3`，`C(n, 4) = C(h, 2) * o * (o - 2) / 3`。这里除以 3 用乘以 `0xaaaaaaaaaaaaaaab` 实现，因为该数乘 3 的低 64 位等于 1。[可运行的证明](../examples/proofs/polynomial.gd)分别核对四点插值、逐项累加的循环不变式和上述因式分解。

[边界分析](../compiler/bounds.gd)根据不可变绑定和循环端点消除不必要的检查。例如 `for i in 1..len(s)-1` 里，`s[i-1]`、`s[i]` 和 `s[i+1]` 三个访问都安全。左端从 1 开始，右端保留一个元素，短于 3 的字符串不会进入循环。自建机器码、汇编、Wasm、C 和 LLVM 共用这一判断。`--stats` 的 `proven_indices` 统计省去逐次检查的访问点，包括由运行时入口判断保护的访问。

对于固定长度的查找表，编译器也会从下标表达式推导取值范围。例如 `buf` 读出的字节和 `x & 255` 都可以安全索引 256 个槽位。位计数结果包含 64，需要 65 个槽位。有符号负数取余可能为负，只有知道被除数非负且除数为正时才用余数的上界。分析沿不可变绑定最多追踪八层，保留无法确定的检查。相关做法可对照 [Go 的 SSA 范围分析](https://go.dev/src/cmd/compile/internal/ssa/prove.go)。

无法静态确定时，编译器会为部分短小的最内层 `for i in lo..hi` 循环生成两个版本。上下界只求值一次。非空时，用已捕获的游标计算 `a[i]`、`a[start+i-1]` 等访问的首下标。首下标允许按 64 位回绕。Linux x86-64 检查首下标加无符号迭代次数无进位且不超过数组长度。其余直接生成机器码或汇编的后端在 [asm_control.gd](../compiler/asm_control.gd) 中使用无符号比较，先判断首下标小于数组长度，再判断迭代次数不超过剩余长度。[范围证明](../examples/proofs/range_guard.gd)验证两种判定等价，以及通过判定的每个下标都在界内。只有基址和偏移在整个循环内稳定时才能使用此检查。同一数组的相同下标读写共用检查，元素访问顺序保持不变。入口检查失败时从头执行带逐次检查的版本，因此提前退出、先前的写入和首次错误都保留原语义。`--stats` 的 `versioned_ranges` 统计生成入口范围守卫的循环数（含双版本与单副本直陷路径），`--scalar` 关闭此优化。

Linux x86-64 还支持正步长仿射下标（如 `a[base + i * 4]` 或循环不变量步长 `a[base + i * stride]`）的范围版本化：先排除负步长与无符号乘法溢出，再检查末下标不进位且严格小于数组长度。为避免极短迭代次数的入口守卫开销，跨步循环在入口按无符号迭代次数设定最小门槛（纯 2 的幂步长为 4，含非 2 的幂或动态步长为 16），低于门槛直接进入受检循环，并在同一步长或相邻同下标访问间复用跨度与上界检查（跨度复用按访问出现顺序扫描，不重排非相邻步长）。检查通过后，仅单位步长访问会在暂存寄存器空闲时把 `a[start+i]` 的固定偏移并入基址，以保持 [carry_element](../compiler/reductions.gd) 的单位步长不变量。只缓存地址，每轮都能看到其他引用刚写入的元素。对 `a[i] = a[i-1] + b[i]` 这样的单次写入，只有目标和前一项都已确认在界内，编译器才会把上次的结果留在寄存器中。空区间不读取前一项。`buf` 和 `vec32` 每次仍按元素宽度保存，传递到下一轮的值只参与低位不依赖高位的回绕整数或位运算。

在 Linux x86-64 上，[bounds.gd](../compiler/bounds.gd) 还会把同一数组、同常量步长且同基址表达式的至多 32 个仿射访问合并为至多 8 组 `[min_d, max_d]` 区间守卫。对非并行、无契约、不含提前退出或除余/溢出检查/调用等先发陷阱且受保护访问均无条件执行的循环，若仅含单位步长，或循环体在 129–512 节点内且仅含 2 的幂常量步长，入口守卫失败直接触发越界陷阱而不再复制慢速循环体（超过 128 节点时跳过内层寄存器提升）。对已确认在界内的常量偏移访问，当常量偏移在 `[-128, 128]` 内且字节位移 `8 + d * width` 落入有符号 8 位位移范围时，[expressions.gd](../compiler/expressions.gd) 与 [x86.gd](../compiler/x86.gd) 直接将偏移折叠进 SIB `disp8` 寻址（`--scalar` 关闭上述优化）。

[reductions.gd](../compiler/reductions.gd) 识别连续字节和整数求和、字节匹配计数以及相同下标的数组复制。用绑定身份检查数据依赖，局部变量放在栈上时也可生效。运行时先检查完整区间，无效区间和不足整块的尾部交给原循环，保留第一次越界的错误。SSE2 和 AVX2 路径均先把 `vec32` 元素零扩展到 64 位再累加，`vec` 则按 64 位回绕相加。SSE2 和 AVX2 的字节匹配计数都在单个字节累计超过 255 次之前归并为宽整数。AVX2 处理完 128 字节一组的主体后，剩余完整的 16 字节块交给 SSE2。

[SSE2 归约](../compiler/sse_reduce.gd)覆盖 Windows 和 macOS x86-64 以及 Linux i686 直出目标。它与 [ARM64 NEON](../compiler/neon_reduce.gd) 共用区间检查和标量尾部。两者都能处理连续整数求和以及字节相等、不等计数，包括 `fold_left` 和 `count_if`。每次读两个未对齐的 16 字节块。i686 先按完整的 64 位下标检查区间，再用 32 位地址计算。三个目标只使用调用约定都允许改写的 `xmm0..xmm5`，避免保存额外寄存器。

[数组自动向量化](vectorization.md)分析最内层范围循环中的整数或浮点表达式、同下标读写和整数求和。根据每个值最后一次出现的位置，在 Linux x86-64 上分配 YMM 或 ZMM 寄存器，在 ARM64 直出目标上分配 NEON 寄存器。满足高位约束时，改用 32 位分量计算，累加前再加宽。运行时先检查所有数组的访问区间，再处理整批元素和标量尾部。

[quantifiers.gd](../compiler/quantifiers.gd) 按顺序各计算一次 `fold_left` 的下界、上界和初值。对 `x + a[i]` 或 `a[i] + x`，若 `a` 是局部绑定的 `buf`、`str`、`vec` 或 `vec32`，且下标就是当前迭代变量，编译器复用上述批量求和及带检查的尾部循环。当累积值为 `u64` 时，`x + u64(a[i])` 也可以使用相同的批量运算。位存储缓冲区按值为 1 的标记计数。加减与累加器无关的安全多项式时，复用多项式求和。两种优化分别计入 `vector_loops` 和 `series`，均在输出证明 IR 后进行。`--scalar` 和其他递推保持逐项求值。

复制要求源和目标元素等宽，两个下标都必须是同一个循环变量。两个引用可能指向同一个对象，此时只在两个区间检查均通过后跳过写入。像 `dst[i] = src[i-1]` 这样的循环保留逐项读写顺序。`--stats` 的 `copies` 可用来检查批量复制次数。

[madd.gd](../compiler/madd.gd) 对 `vec32` 上的逐项乘加和乘减生成[批量操作](../runtime/madd.s)，例如 `a[p+i] = a[p+i] + factor * b[q+i]`。存入数组时只保留低 32 位，在乘法后先截断不会影响最终结果。运行时先检查两个完整区间。当两个引用指向同一数组，且之后的读取会依赖之前的写入时，保留逐项循环。其余情况按处理器能力选择 SSE2、AVX2 或 AVX-512，剩下不足 16 项的尾部仍逐个处理。`--stats` 中的 `madd_loops` 是具备批量路径的循环数。

[float.gd](../compiler/float.gd) 使用 SSE2 实现双精度浮点运算。常量求值与目标程序遵守相同的舍入和 NaN 规则。浮点 I/O 用 Gordon 实现。编译器从内嵌源码载入这些函数，用用户源码中不可用的标识符隔离名称，最终只链接可达的代码。纯整数程序无需链接浮点格式化和解析例程。

`vecf` 的连续乘加与乘减也能使用批量操作。各通道先乘再加，每步分别舍入，算术 NaN 在写回前统一规范化。普通浮点累加器仍按源程序的顺序求和。

[rows.gd](../compiler/rows.gd) 识别两种嵌套循环。一种把多行数据加权累加到同一目标向量，另一种逐列计算点积，且只在最后把各列的和写入 `vec32`。源行按固定正步长推进，系数来自连续的 `vec32`。[运行时](../runtime/rows.s) 在任何写入前检查所有访问区间、索引乘法是否回绕，以及目标是否与任一输入共享存储。若无法重排、行数不足两行、宽度小于 32 或处理器缺少 AVX2，则执行原循环。通过检查后，点积从零开始，加权累加从目标原值开始。每块目标元素保存在寄存器中，依次累加各行，最后统一写回。尾部逐列处理。编译统计的 `row_loops` 记录提供这条路径的循环数。

若加权累加外还有一层独立的目标行循环，编译器会尝试合并四行。目标和系数的行首下标分别为外层下标乘以固定行距，可以共用同一个行首。每行使用相同的源区域和求和区间。带有契约、额外操作或依赖行号的内层边界会阻止合并。此时仍可逐行优化。

合并要求至少四个目标行、每行至少 32 列、每列至少八项。运行时先检查所有区间非负、行距为正、目标行互不重叠、目标与输入不共享存储、下标无溢出且访问均在界内。两个只读输入可以共用存储。只有参与分块的每个输入值都等于某个有符号 16 位数按模 2³² 表示的结果，才使用配对乘加。该条件等价于把输入加上 32768 后取低 32 位，结果小于 65536。目标值不受此限制。任一检查失败时，从原位置执行逐行循环。

运行时每次取至多 32 项，在 4 KiB 临时栈空间中按列打包相邻两项，供多组目标行复用。AVX2 每组处理 16 列。支持 AVX-512 VNNI 且至少有 64 列时，每组处理 64 列，并把至多 256 行系数打包成连续的有符号 16 位数，供各列块复用。这一步最多额外使用 16 KiB 栈空间。每次乘加按低 32 位回绕，保留目标原值。

剩余 17 到 63 列时，VNNI 从行末向前取完整的 64 列。剩余 1 到 16 列交给 AVX2，不足 16 列时从行末向前取完整的 16 列。两种重叠块都只写回尚未累加的列。未配对的一项交给单行内核，最后不足四行由原循环处理。每次调用独立检查和打包，不保存跨调用的结果。

[fills.gd](../compiler/fills.gd) 识别从 0 开始、只写一个字节的仿射循环。对于 `c + a*i + b*(i >> s)` 一类表达式，当 `s >= 4`，每个对齐的 16 字节块共享相同的移位项。用 SSE2 按模 256 递推块内各字节，剩余元素使用原表达式。含副作用、可能陷阱或依赖旧元素的表达式保留原循环。

[search.gd](../compiler/search.gd) 处理 `forall`、`exists` 的字节比较，以及命中即返回或跳出的搜索。范围循环和每次只将局部下标加一的 `while` 循环都可以参与。它只跳过已知不会进入分支的连续字节。对 `&&`，只有前面的无副作用条件能参与筛选。比如标准库的 `str_find` 会同时核对两个字节条件，从掩码中第一个可能匹配的位置恢复逐项求值。SSE2 每次筛选 16 个候选位置，较长区间的 [AVX2 和 AVX-512 路径](../compiler/search_avx.gd)分别筛选 32 个和 64 个。候选位置上的完整比较仍由原程序执行。两侧偏移及无符号加法进位都要通过运行时保护，超出范围或不足一组的部分按原顺序检查，保留短路和错误位置。

[word_search.gd](../compiler/word_search.gd) 对两个等宽整数数组的逐项比较使用 AVX2，每次读取 4 个有符号 64 位值或 8 个零扩展的 32 位值。两个下标可有不同的常量偏移，例如判断相邻元素是否有序。两边的访问都通过范围检查后，才跳过整组不匹配的元素。第一组可能匹配的元素仍按原顺序逐项计算，所以分支中的函数调用、数组写入和退出时的下标保持不变。没有 AVX2 时使用原循环。

[histogram.gd](../compiler/histogram.gd) 针对常量范围中至少 32 次的完整字节计数查询，检查帮助函数只读取整个序列，查询批次中没有别名写入、改变序列的调用或提前退出。满足条件时用一次扫描构造 256 个计数器，循环逐个查表。使用约 2 KiB 临时栈空间，不改变源数据。

在 Linux x86-64 上，[select.gd](../compiler/select.gd) 可以在条件表达式、`while` 入口和条件跳转后的第一条赋值复用刚比较过的整数值。例如 `if a[i] < b[i] { a[i] } else { b[i] }` 只读取各数组一次，用条件移动选出结果。编译器检查局部绑定、表达式结构及求值路径。若右侧调用可能改变左侧的数组元素，分支内会重新读取左值。写入目标仍有独立的下标检查。若局部下标由 `var p = i*2;` 产生，紧接着比较 `a[p]` 和 `a[p+1]` 并更新 `p`，步幅和元素宽度合适时，两次取值可直接用 `i` 作比例寻址。只有证明两个下标都在同一个对齐组内，才用一次边界检查覆盖两次读取。

Linux x86-64 直出后端可将 `bins[data[i]] = bins[data[i]] + 1` 之类的[原地更新](../compiler/expressions.gd)编译为一条带内存操作数的加减或位运算指令。目标地址按原顺序求值和检查一次，另一操作数允许通过别名读取目标。若下标会产生副作用、另一操作数可能修改目标或使用 `--scalar`，则保留原先的求值步骤。

[periods.gd](../compiler/periods.gd) 进一步检查填充和查询是否只使用同一个未逃逸的私有缓冲区。若能证明填入的低八位按周期重复，只需填充一个周期并按完整重复次数和余数构造直方图。保留原始长度的分配和检查。

对形如 `c + a*i + b*(i >> s)` 的字节写入，把 i 写成 `t*B + r`，其中 B = 2ˢ。固定 r 时，每块的字节值按 `a*B + b` 递增。令 g 为这个步长与 256 的最大公因数。在 256/g 个块里，每个 r 都恰好遍历自己所属的模 g 剩余类。当 g = 1，或 a 为奇数且 g 整除 B 时，所有字节出现次数相同。[计数例程](../runtime/scan.s)据此直接初始化完整周期的 256 个计数器，只处理剩余前缀。无法证明均匀性时仍按实际字节计数。

[masks.gd](../compiler/masks.gd) 与 [predicates.gd](../compiler/predicates.gd) 将无副作用的字节比较、布尔组合和计数转成掩码。参数是当前字节、无待检查契约且只返回一个简单比较表达式的函数也能参与转换。可在 SSE2、[AVX2](../compiler/avx2.gd) 和 [AVX-512](../compiler/avx512.gd) 路径间选择。SSE2 和 AVX2 各用独立的字节计数器保存每个条件的命中次数，每批至多 128 个向量，用字节绝对差求和指令归并，防止溢出。AVX2 在寄存器足够且各目标字节的低四位互不冲突时，能用一次查表和比较生成跨块的布尔状态。若输入内容只被一个循环使用且读取和归约之间无可观察操作，[streams.gd](../compiler/streams.gd) 还会把读取和计算分块执行，跨块保留计数和上一个布尔状态。若归约封装在一个单参数函数中，会先检查该函数的全部调用点，确认每次都直接传入文件或标准输入的读取结果。只要有一次传入普通字符串，就保留原字符串调用方式。短读和不足整块的尾部都按源程序处理。

对于整段输入，`count_if` 的单字节相等或不等计数、`fold_left` 的回绕字节求和也能分块执行。求和的初值只求一次。循环里的字节求和与条件计数可以共享同一次扫描。如果初值依赖输入长度，或重排表达式可能改变报错、分配或输入输出顺序，就保留普通求值。详见[向量化示例](vectorization.md#分块处理输入)。

跨字节保留布尔状态时，AVX-512 路径可以用 `VPSHUFB` 查表处理由多个 ASCII 单字节或区间组成的分类条件。只有不同候选字节的低四位互不冲突时才会生成这条路径。查表后仍比较完整字节，避免把高位为 1 的输入误计入。每轮最多处理四条 64 字节的缓存行，按顺序传递上一字节的状态。运行时单独检测 `ANDN` 所需的 BMI1，缺少指令时沿用较窄的向量或标量路径。

[flags.gd](../compiler/flags.gd) 对只通过下标和长度使用、含跨步标记循环且所有写入都为 1 的私有零缓冲区使用位存储。逃逸、别名、其他写值或引用计数饱和都会阻止转换。[运行时](../runtime/flags.s) 保留逻辑长度，按字批量更新标记并支持匹配计数和索引求和。支持 AVX2 时，足够长的区间还能复用周期位掩码，每次处理 256 个标记位，保留起始和末尾的未命中位。

对足够长的跨步写入，[分块队列](../runtime/flag_queue.s)立即更新前 262,144 位，其余部分可以延后，按每块 32 KiB 的顺序合并。置位满足交换律和幂等性，已被首条等差序列覆盖的写入可以略去，但循环退出时仍返回原步长对应的游标。每次下标读取和区间归约都检查待处理的起始位置，可能相交时先完成写入。队列属于各自数组，最多容纳 512 条记录，满时主动处理。区域结束后没有能再读取这些数据的引用。

[reroll.gd](../compiler/reroll.gd) 检查同一变量的连续赋值，包括包在单参数叶函数中的表达式。若计算树相同且至多有一个常量按等差数列变化，可转为按原顺序计算的循环，减少机器码体积。

取参和结果使用内部约定。对部分直接构造返回值的函数，调用者通过 `rax` 提供可选的结果存储地址，接收方额外使用一个栈槽保存它。传入零地址保留普通分配，从参数或已有对象直接返回的路径仍然返回原地址。这个约定与函数级 `decreases` 互斥。至多六个参数放在整数参数寄存器中，超过六个时所有参数按求值顺序压栈。[递归分析](../compiler/recursion.gd)在已有反向调用图上用显式栈计算强连通分量。同一分量内，若调用双方都声明了函数级 `decreases`，调用者会把自己的入口度量传给被调函数。其他调用传入无符号最大值，只检查入口度量非负。直接尾调用自身，且无需保留区域或检查后置条件时，先计算全部新参数再复用当前栈帧。普通递归仍会消耗机器栈。

导出类型树时，[IR 生成器](../compiler/ir.gd)用 64 KiB 缓冲区分块写出 JSON。只有逐块复制的临时字节串在写完后回收。泛型实例名直接在[名字池](../compiler/names.gd)的空闲尾部拼接，遇到已有名字时按完整字节确认相等，不重复分配。

## 第一次引导

在没有预装 Gordon 的[受支持主机](seed.md)执行 `python3 build.py`，Windows 使用 `python build.py`。

1. [embed.py](../runtime/embed.py) 用 GNU binutils 或已校验的 x86-64 运行时快照生成 `build/runtime.gd`，含 x86-64 运行时机器码、重定位信息、[跨架构 Linux 运行时快照](seed.md)、[Windows PE](windows.md)、[macOS Mach-O](macos.md) 和 [WebAssembly](wasm.md) 运行时快照、嵌入的 C 运行时、LLVM 接口声明与浮点转换例程。
2. [种子翻译器](seed.md) 将受信任的编译器源码子集转换为 C。[引导脚本](../tools/gordon/source_build.py) 调用本机 C 编译器或 Zig 生成 `build/stage0`。Windows 各阶段带 `.exe` 后缀。
3. `stage0` 读取全部 `compiler/*.gd` 和运行时常量，生成完全原生的 `stage1`。后者继续编译同一份源码生成 `stage2`，接着生成 `stage3`。
4. 构建脚本逐字节比较三个原生阶段，只有相等才替换 `bin/gordonc`。引导种子不参与日常用户程序的构建。

固定点表明编译器能够重建相同的自己。它不能排除三个阶段共同拥有的错误。测试还使用独立整数模型、边界和失败用例、运行时汇编测试及宿主工具链交叉检查。

## Linux x86-64 上不调用外部工具的再自举

已生成 `bin/gordonc` 并保留 `build/runtime.gd` 后，以下命令即使不给编译器可用的 `PATH` 也能工作。文件顺序应和构建脚本的字典序一致。

```sh
export LC_ALL=C
PATH=/nonexistent bin/gordonc compiler/*.gd build/runtime.gd -o build/rebuilt
PATH=/nonexistent build/rebuilt compiler/*.gd build/runtime.gd -o build/again
cmp bin/gordonc build/rebuilt
cmp build/rebuilt build/again
PATH=/nonexistent build/again examples/language/events.gd -o build/events
build/events
```

修改汇编或 `runtime/*.gd` 后需要重新运行 `./build.py` 生成新的运行时常量。修改语法并希望编译器自身使用新特性时，需要同步扩充种子支持，或在已存在的原生编译器上分阶段演进。

## 检查与分发

以下以 Linux x86-64 为例。其他主机的测试范围和安装位置见[分发指南](distribution.md)。

- `./build.py test` 从源码重新构建，运行 Python 集成和差分测试、标准库测试、全库终止性与契约证明以及可重放的示例。
- 运行 `./build.py` 后，可选用 `python3 tools/check_x86.py --qemu /path/to/qemu-x86_64`。该[离线测试](../tools/check_x86.py)用本机和三个模拟 CPU 分别完成三阶段自举，并对照独立参考值检查算术、数组、位图、字节归约和流式读入。模拟配置包括仅支持 SSE2 的基线，以及有或没有 BMI2 和 POPCNT 的 AVX2。脚本不会下载 QEMU。
- `./build.py dist` 通过测试后创建 `build/gordon-0.1.0-linux-x86_64.tar.gz` 和同名 `.sha256` 文件。归档成员按固定顺序添加，时间和所有者信息固定。构建工具版本或源码变化仍可能影响内容。
- `./build.py install --prefix DIR` 与 `./build.py upgrade --prefix DIR` 将工具链放在 `DIR/lib/gordon-0.1.0-linux-x86_64`，在 `DIR/bin` 建立命令链接；加 `--from PATH` 可直接安装或升级预构建归档或已解压的只读 SDK 而无需 C 编译器，失败自动回滚。项目内的 `gordon install` 用于安装用户程序。

编辑器和命令行的行为见[项目指南](packages.md)、[验证指南](verification.md)和[编辑器配置](editor.md)。
