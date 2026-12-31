# 从类型树到机器码

Gordan 的三条代码生成路径共享前端。区别在于谁把运算翻译成机器指令，谁负责调用约定、运行时和可执行文件。
本文以 Linux x86-64 为例讲解指令选择。其他架构的寄存器和栈帧布局见 [AArch64](arm64.md)、[RISC-V](riscv64.md)、[LoongArch64](loongarch64.md) 和[其余 Linux 架构](linux-abi.md)。在[平台表](targets.md)选择目标，也可以[接入外部后端](backend-plugins.md)。

| 路径 | Gordan 产物 | 机器码和运行时从哪里来 |
| --- | --- | --- |
| 原生直出（Linux x86-64） | [elf.gd](../compiler/elf.gd) 写静态、位置无关的 ELF 可执行文件 | [x86.gd](../compiler/x86.gd) 编码指令，[link.gd](../compiler/link.gd) 按依赖保留汇编运行时，程序直接调用内核 |
| 原生直出（其他 Linux 架构） | [machine.gd](../compiler/machine.gd) 生成静态、位置无关的 ELF 可执行文件 | [AArch64](../compiler/a64_encode.gd)、[RV32](../compiler/rv32_encode.gd)、[RV64](../compiler/rv64_encode.gd)、[LoongArch64](../compiler/la64_encode.gd) 和[另四种架构](linux-abi.md)分别编码指令，自行修补跳转、地址和[内嵌运行时](../runtime/direct.c)的调用 |
| 原生直出（Windows x64、ARM64） | [pe.gd](../compiler/pe.gd) 生成 PE32+ 控制台程序 | [x64](../compiler/x64_encode.gd) 与 [ARM64](../compiler/a64_frame.gd) 编码指令和展开记录，[启动代码](windows.md)使用 Windows 系统库 |
| 原生直出（macOS x86-64、ARM64） | [macho.gd](../compiler/macho.gd) 生成 Mach-O | 直接编码指令，绑定[Darwin 运行时](macos.md)并为每个输出生成 ad hoc 签名 |
| WebAssembly 直出 | [wasm_module.gd](../compiler/wasm_module.gd) 编码 `.wasm` 字节码 | 内嵌[无 libc 的 WASI 命令运行时或零导入库运行时](wasm.md)。执行引擎将虚拟机指令映射到物理机 |
| 原生汇编（Linux、Windows、macOS） | [asm.gd](../compiler/asm.gd) 输出目标汇编 | Gordan 自行选择指令并分配寄存器，目标工具链汇编并链接 [llvm.c](../runtime/llvm.c) 中的公共运行时 |
| LLVM | [llvm_module.gd](../compiler/llvm_module.gd) 写文本 LLVM IR（`.ll`） | 目标工具链选择指令、分配寄存器，再与按同一目标编译的 [llvm.c](../runtime/llvm.c) 链接 |
| C | [portable.gd](../compiler/portable.gd) 写包含运行时的单个 C11 翻译单元 | 目标 C 工具链编译、链接，生成代码已包含 [portable_core.h](../runtime/portable_core.h) 和 [portable_io.h](../runtime/portable_io.h) 的内容 |

九种 Linux 直出目标还可用 [`--debug`](debugging.md) 输出函数符号和 DWARF 4 行表。默认构建省去调试信息和节表。

## 先分清三种表示

1. [main.gd](../compiler/main.gd) 解析源码，实例化泛型，再调用 [check_program](../compiler/check.gd)，得到**内存中的类型树**。
   [tree.gd](../compiler/tree.gd) 用稳定的整数编号索引节点。读 `s[i]` 时，`tag[n]` 是 `E_INDEX`，`left[n]` 指向 `s`，`right[n]` 指向 `i`。
   `ty[n]` 给出结果类型，名字节点的 `binding` 指向声明。后端可据此区分局部变量和同名全局变量。
2. [ir.gd](../compiler/ir.gd) 在后端优化前导出**证明用 JSON**，保留类型、源码位置、契约和 `ghost` 标记。
   `--dump-ir` 导出后停止，`--emit-ir` 导出后继续。JSON 是验证器的输入，单独导出它不会执行证明。
3. `--emit-llvm` 输出的 **LLVM IR** 包含函数、基本块和指令。基本块是一段从入口顺序执行、以跳转或返回等指令结束的代码。
   生成器直接读内存中的树，无需读回 JSON。C 和原生路径也各自从这棵树生成代码。

[验证驱动](../tools/gordan/verify/__init__.py)在验证并构建时通过 `--await-proof` 让编译器保留原树，等待证明结果。证明失败就停止生成。
证明成功且显式请求擦除时，`await_proof` 移除函数和循环契约。普通 `assert` 可能执行 I/O，仍要保留，越界等安全检查的语义也不变。
证明的对象是源程序的类型树，指令编码和运行时仍需独立测试。

随后 `codegen` 调用 [optimize](../compiler/fold.gd)，折叠常量并排除仅供证明的子句。
`vec` 紧凑步长、标志位打包和局部对象栈分配限于 Linux x86-64 直出后端。
三条路径都从入口开始，通过 `schedule_function` 将需要生成的函数加入工作队列。

## 用三个下标观察分支和越界检查

在 Linux x86-64 上构建好编译器、确保 `clang-19` 在搜索路径中，然后从仓库根目录执行。
程序有意只检查上界。输入只有一个字节时，留意下标 `1` 和 `-1` 走了哪条路径。

```sh
(
    set -eu
    d=$(mktemp -d)
    trap 'rm -rf "$d"' EXIT
    cat > "$d/read.gd" <<'GD'
fn main() {
    let i = parse_int(arg(1));
    let s = read_stdin();
    println(if i < len(s) { s[i] } else { 0 });
}
GD
    bin/gordanc "$d/read.gd" -o "$d/native"
    bin/gordanc --emit-ir --emit-llvm "$d/read.gd" -o "$d/read.ll" > "$d/tree.json"
    bin/gordanc --emit-c "$d/read.gd" -o "$d/read.c"
    grep -o '"kind":"index"' "$d/tree.json"
    grep -E 'icmp (slt|ult)|@gd_fail|phi i64' "$d/read.ll"
    set -- -std=c11 -O2 -ffp-contract=off -fno-fast-math -fno-strict-aliasing
    clang-19 "$@" "$d/read.ll" runtime/llvm.c -lm -o "$d/llvm"
    clang-19 "$@" "$d/read.c" -lm -o "$d/c"
    for program in native llvm c; do
        for i in 0 1 -1; do
            printf A | "$d/$program" "$i" || echo "exit $?"
        done
    done
)
```

每条路径生成的程序在前两次运行中分别输出 `65` 和 `0`，第三次向标准错误写出 `runtime error: index out of bounds` 并以 `101` 退出。
`0` 读到字节 `A`。`1` 直接走 `else`，提前读取两个分支会在这里误报越界。
`-1` 通过源码中的有符号比较（`icmp slt`），随后被下标的无符号比较（`icmp ult`）拦住。
模块把目标三元组和数据布局交给驱动指定，因此 Clang 可能提示 `overriding the module target triple`。

### 一个分支怎样变成指令

- 原生路径由 [expressions.gd](../compiler/expressions.gd) 的 `condition` 生成比较和条件跳转。
  目标位置尚未确定时，`branch` 把待填的 32 位位移串成链，`resolve` 按下一条指令的地址回填相对距离。
  [calls.gd](../compiler/calls.gd) 的 `generate_choice` 在两臂都只读局部寄存器且条件合适时才用条件移动 `cmov`。
- [llvm_expr.gd](../compiler/llvm_expr.gd) 的 `ll_choice` 用 `br` 分流，在汇合点用 `phi` 取实际来路的值。
  本例的真分支又做了越界检查，能到达汇合点的是检查成功的块。因此要记录子表达式结束时的 `ll_here`。
  [llvm.gd](../compiler/llvm.gd) 遵循静态单赋值（SSA），每个 `%r…` 名字只定义一次。不可变局部绑定可以直接引用原操作数。数组长度可以复用创建时求出的值，避免再次求值造成副作用。作为分支条件的比较直接产生 `i1`，存储或传参时才扩展到 `i64`。可变局部值先用入口块中的固定 `alloca` 槽，便于 LLVM 提升为 SSA 值，也避免循环反复扩栈。
- [portable_expr.gd](../compiler/portable_expr.gd) 用 C 的 `if` 控制哪一臂赋给结果临时量。普通调用则逐个保存实参，再发出调用。
  这样即使后一实参修改全局变量，前一实参读到的旧值也不会改变。`&&` 和 `||` 同样只在需要时求右侧。

## 调用约定与栈帧

调用约定规定参数放在哪里、返回值从哪里取、谁保存寄存器。它和数据布局都是应用二进制接口（ABI）的一部分。
栈帧是一次调用在栈上使用的空间。下表中 `RBP` 是帧指针，函数用它定位栈参数和局部变量。
三条路径的用户函数都用一个 64 位字承载一个值，在 LLVM 中写成 `i64`，在 C 中写成 `G`（`uint64_t`）。
布尔值为 0 或 1，引用传地址，`f64` 传原始位。即使目标指针只有 32 位，传递引用的字仍是 64 位。

| Linux x86-64 原生内部约定 | 规则 |
| --- | --- |
| 普通调用，至多 6 个参数 | 依次用 `RDI RSI RDX RCX R8 R9`。结果在 `RAX`。复杂实参可先依次压栈，再逆序弹入寄存器 |
| 普通调用，超过 6 个参数 | **所有参数**按求值顺序压栈。建立帧后最后一个在 `[RBP+16]`，再往上每 8 字节一个。调用者清理参数区 |
| 局部变量 | [liveness.gd](../compiler/liveness.gd)、[frame_alloc.gd](../compiler/frame_alloc.gd) 与 [registers.gd](../compiler/registers.gd) 按活跃区间和调用代价优先分配循环中频繁读取的绑定，互不重叠的寄存器和栈槽均可复用。未分配的局部值用 `[RBP-8×槽号]` |
| 跨调用保存 | 被调用者保存用到的 `RBX R12 R13 R14`。调用者保护已分配的 `R10 R11 R8 R9`。`R15` 指向进程状态及全局区 |
| 临时值 | `RAX`、`RCX` 用于表达式，除法还需要 `RDX`。无需栈槽和栈参数时可省去帧指针，部分[叶函数](../compiler/inline.gd)直接沿用传参寄存器 |

当二元运算左值已在 `RAX` 中，右边的索引和简单整数运算可在 `RCX` 上求值。遇到可能调用其他函数的表达式，编译器先保存左值。检查后置条件时，返回值可复用函数体中已结束生命周期的寄存器，参数和量词绑定占用的寄存器会保留。

[call_fn](../compiler/elf.gd) 在调用前还可用 `RAX` 携带递归 `decreases` 的上次度量，或传入调用者预留的构造结果地址。
C 与 LLVM 路径把度量作为额外形参，以 C 调用约定描述运行时接口。优化器可以为模块内的私有函数重新分配实参位置，外部函数必须遵守目标 ABI。LLVM 的 `@gd_entry` 供运行时调用，`@gd_*` 的声明由 [embed.py](../runtime/embed.py) 从 C 包装函数签名生成。

[同一递归环内的调用](../compiler/recursion.gd)从调用者栈帧读取入口度量。两边可以有不同的参数个数和度量槽。互相递归总是使用普通调用。直接尾递归可以先用旧参数算完所有新实参，再重新绑定并跳回入口。
若仍有 `ensures` 或 `modifies` 要处理，或者当前位于需退出的区域内，不能直接套用这个变换。
对照 [statements.gd](../compiler/statements.gd)、[llvm_control.gd](../compiler/llvm_control.gd) 和 [portable_control.gd](../compiler/portable_control.gd) 检查每条返回路径。

### 共享寄存器和栈槽

除 Linux x86-64 直出路径外，原生 CPU 后端共用 [asm_allocate](../compiler/asm.gd)。i686 上所有 XMM 寄存器都可以被调用方改写，局部变量保存在栈上。其余目标按各自可用的寄存器数分配。每次为一个被调用方保存的寄存器挑选一组作用域互不重叠的局部变量。越常在内层循环中使用的变量权重越高。按声明顺序从后往前计算，跳过当前变量和选中它再跳到作用域末尾这两种选择中保留总权重较高的一种。参数、模式绑定和量词状态保守地独占一个寄存器。

没有分到寄存器的块内变量可以复用前一个已结束作用域的栈槽。返回值在退出时仍要经过契约或区域回收，就预留独立槽位。结构体快照各字段仍然连续存放。[回归测试](../tests/test_direct.py)同时检查分支间的复用和嵌套作用域内的活跃值。

[条件生成器](../compiler/asm_expr.gd)直接把比较结果用于跳转。它沿着 `&&` 和 `||` 的短路边生成分支，只在作为普通值传递时才需要产生 0 或 1。遇到浮点数时，通过反转机器分支条件保持 NaN 的无序比较语义。

### x86-64 汇编和平台 ABI

Linux 选择 `--target x86_64-linux-musl` 或 `--target x86_64-linux-gnu` 并指定 `--backend native`，会使用[平台汇编生成器](../compiler/amd64.gd)。这条路径和 Windows、macOS 共享表达式求值、参数暂存、递归度量、返回及清理逻辑。单独查看汇编分别用 `--emit-x86_64`、`--emit-x86_64-windows` 和 `--emit-x86_64-macos`。

| 目标 | 传参和栈 | 调用与恢复 |
| --- | --- | --- |
| Linux x86-64 和 Darwin | 前 6 个字经 `RDI RSI RDX RCX R8 R9` 传递，第 7 个在被调用方的 `[RBP+16]` | 返回值用 `RAX`。用帧指针串起调用链，生成文本汇编时还输出 CFI 展开信息。针对 ELF 和 Mach-O 分开处理符号、常量与零初始化段 |
| Windows x64 | 前 4 个字经 `RCX RDX R8 R9` 传递。每个普通调用都由调用方额外预留 32 字节 | `RBP` 指向固定帧底部。函数记录 SEH 展开信息，在移动 `RSP` 之前探测大栈块。直出版内联探测指令，汇编版调用 MinGW 的辅助函数 |

这里传递的字包括按原始位表示的 `f64` 和可能的隐藏度量。对外连接的运行时入口也使用整数字参数。与直接传递 C 的 `double` 有差别。参阅 [System V AMD64 ABI](https://gitlab.com/x86-psABIs/x86-64-ABI)、[Apple x86-64 约定](https://developer.apple.com/documentation/xcode/writing-64-bit-intel-code-for-apple-platforms)、[Windows x64 调用约定](https://learn.microsoft.com/en-us/cpp/build/x64-calling-convention?view=msvc-170)与[函数序言和尾声](https://learn.microsoft.com/en-us/cpp/build/prolog-and-epilog?view=msvc-170)。

[平台回归](../tests/test_amd64_platforms.py)用宽参数、栈探测、递归、数组快照及浮点边界检查这条路径。在 Linux 上对照 ELF 和 Mach-O 的指令编码，并运行 ELF。Windows PE 通过 Wine 运行。Mach-O 的实际加载和运行仍需 macOS 环境。

## 内存、清理与失败顺序

- 字符串和数组的前 8 字节是长度。常规数据区地址为 `base + 8 + i × 元素宽度`。
  [types.gd](../compiler/types.gd) 给出 `str/buf`、`vec32`、`vec/vecf` 的宽度，分别是 1、4、8 字节。窄写截断，窄读零扩展。
  原生路径确认所有写入都能放进 32 位无符号数时，可用 [storage_width](../compiler/flags.gd) 将 `vec` 存取步长缩为 4 字节，所有别名必须一致。
  结构体每字段一字，枚举先放变体编号，再放载荷。
- `a[i] = f()` 先确定并检查目的地址，再调用 `f`。越界时 `f` 的输出不能出现，`f` 改写全局引用也不能改变本次写入位置。
  需要 `old` 时，在函数入口保存数组快照，后置条件使用完再释放。详见[原地更新](in-place.md)。
- [`modifies` 的别名检查](../compiler/distinct.gd)按数组类型分组。只检查涉及可写字段的地址对，允许只读实参互相重叠。小组直接比较，宽记录在栈上暂存地址并通过循环比较，使代码大小随字段数量线性增长。运行时比较次数最坏仍为平方级。
- [regions.gd](../compiler/regions.gd) 沿反向调用边传播引用可能逃逸到全局的效果，`plan_scopes` 判断哪些函数或循环可自动回收。
  `arena` 保存分配游标，退出时回退。`continue` 经过循环回边及其递减检查，`break` 跳过回边，两者和 `return` 都要清理离开的区域。
  LLVM 预留两个 `i64` 存放标记，由 C 包装层复制实际的 `GMark`，避免在 IR 中假定目标指针宽度和结构体传参方式。
- 语言规定的运行时失败（trap）要保留首个错误、之前的输出和退出码。Linux x86-64 直出路径跳到 [runtime.s](../runtime/runtime.s) 的错误入口，
  LLVM 在失败块调用 `gd_fail` 后以 `unreachable` 结束，C 调用 `g_fail`。本例的错误码参数 `1` 表示越界，进程退出码是 `101`。

## 数字语义决定指令选择

| 语言要求 | 实现时的约束 |
| --- | --- |
| `i64` 普通加减乘按 2⁶⁴ 回绕 | C 用无符号 `uint64_t` 运算，LLVM 的 `add/sub/mul` 不附加无溢出承诺。移位量取低 6 位，右移补符号位 |
| `add_fits` 返回布尔值，`checked_add` 溢出时报错 | [checked.gd](../compiler/checked.gd) 按类型读取溢出或进位标志，不能换成不设置标志的 `lea`。[llvm_math.gd](../compiler/llvm_math.gd) 取 `llvm.sadd.with.overflow` 或 `llvm.uadd.with.overflow` 的标志位 |
| 有符号除法向零截断，除零报错 | `MIN = −2⁶³`。`MIN / -1` 得 `MIN`，余数为 0。原生对除数 −1 用取负，LLVM 对这一对操作数把除数改为 1，避免 `sdiv/srem` 未定义行为 |
| `f64` 按 binary64 逐步舍入 | [float.gd](../compiler/float.gd) 和另两条路径将算术 NaN 统一为 `0x7ff8000000000000`。位转换保持位模式，取负只翻符号位。`to_i64` 只接受 `[−2⁶³, 2⁶³)` 内的数，拒绝 NaN |

## 为什么按平台分层

主机运行编译器，目标机运行产物。CPU 决定可用指令，操作系统和 ABI 还决定文件格式、启动、系统调用和链接方式。
例如原生 ELF 入口从栈取参数，C 运行时在 Windows 上处理宽字符命令行。生成同一套算术指令无法解决这些差异。
[目标驱动](../tools/gordan/targets.py)用 `Target` 记录目标三元组、ABI 和别名，用 `Backend` 记录输出形式、链接步骤与适用目标。
生成中间文件、链接成功、在目标环境执行、在该平台自举（用编译器编译自身）需要分别给出证据。

## 从其他编译器借鉴什么

以下资料与本机核对的版本一致。独立 Clang/LLVM 为 19.1.7，`rustc -Vv` 显示其内置 LLVM 为 23.1.8，`zig cc --version` 显示 Clang 22.1.8。

- Rust 1.101.0 的 [MIR 函数体](https://github.com/rust-lang/rust/blob/1.101.0/compiler/rustc_middle/src/mir/mod.rs)用基本块和局部声明表达控制流，[codegen_mir](https://github.com/rust-lang/rust/blob/1.101.0/compiler/rustc_codegen_ssa/src/mir/mod.rs) 按具体实例生成代码。
  Gordan 共享类型树，分支和清理由各生成器展开。若多个后端反复漏掉同一条退出路径，值得先把这条控制流规则集中表达。
- Zig 0.17.1 的 [std.Target](https://ziglang.org/documentation/0.17.1/std/#std.Target) 区分可带默认值的 `Query` 和已确定的 CPU、系统、ABI、对象格式等信息。
  新增目标时应先明确这些属性，再决定沿用现有生成器还是增加指令编码。
- LLVM 19.1.7 的 [CodeGenerator](https://github.com/llvm/llvm-project/blob/llvmorg-19.1.7/llvm/docs/CodeGenerator.rst) 分开讨论指令选择、寄存器分配和栈帧生成。
  Gordan 直出路径把这些决定放在树遍历和编码中。LLVM 路径交给下游处理，仍须遵守 [LangRef](https://raw.githubusercontent.com/llvm/llvm-project/llvmorg-19.1.7/llvm/docs/LangRef.rst) 的调用约定和算术前提。
- Go 1.27.3 的[内部 ABI 规范](https://github.com/golang/go/blob/go1.27.3/src/cmd/compile/abi-internal.md)区分内部约定与汇编接口，通过包装函数衔接。
  对于 [`extern "C" fn`](extern.md)，自建汇编生成器重新按目标 C ABI 展开参数和选择浮点寄存器。Gordan 函数间的调用保持原有布局。

## 增加后端的检查清单

先从仓库根目录运行 `python3 -m unittest discover -s tests -p 'test_codegen.py' -v`，确认现有路径的结果。
在[跨后端测试](../tests/test_codegen.py)中接入新路径并复用 `check_cases`。检查输出中是否有因工具缺失而跳过的测试。

- [ ] 写清目标 CPU、指针宽度、字节序、ABI、栈对齐、文件格式和运行时依赖。先让空入口能返回指定退出码。
- [ ] 在 `codegen` 接入生成器，复用类型检查、证明决策与可达函数遍历。在目标驱动登记输出和链接方式，把新增源码及运行时文件加入[发布清单](../build.py)。
- [ ] 先实现标量路径。用 [abi.gd](../tests/abi.gd) 和 [check_abi.py](../tools/check_abi.py) 的独立模型检查 6/7 参数边界、递归、混合值及实参副作用。
- [ ] 用上面的下标实验和[条件表达式测试](../tests/test_conditional.py)覆盖分支嵌套、未选分支会失败以及检查失败后的控制流。
- [ ] 对照[整数差分测试](../tests/test_differential.py)和[浮点测试](../tests/test_float.py)，分别测常量与动态输入，覆盖极值、超宽移位、NaN 和负零。
- [ ] 测试嵌套区域的提前退出、回收后重新分配的零值、别名和入口快照。分别核对保留契约和验证后擦除契约的行为。
- [ ] 扩展 [check_targets.py](../tools/check_targets.py) 的格式及运行用例，逐字节比较标准输出、标准错误和退出码。缺少执行环境时明确标注仅检查了格式。
- [ ] 加入批量或向量路径后，和标量版本比较空输入、短尾、重叠缓冲区及首个错误，再报告性能。
