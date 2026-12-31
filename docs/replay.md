# 用 `gordan replay` 复核验证记录

`gordan replay TRACE_DIR [--binary FILE]` 从记录中的类型化 IR 重新生成证明义务，交给本机 Z3 求解，逐项核对[验证器](verification.md)当时的结果。复核时需要 Gordan 的命令行工具、Python 3.11 以上版本、Z3 共享库和可写的临时目录。默认无需原始源码、项目依赖或编译器。

在仓库根目录运行以下命令，可以生成一份包含量词和函数调用的记录，并复核对应产物。

```sh
work=$(mktemp -d)
bin/gordan verify examples/proofs/quantified.gd -o "$work/app" --emit-smt "$work/trace"
bin/gordan replay "$work/trace" --binary "$work/app"
```

传入 `--binary` 时，复核器只读取文件并比较 SHA-256，不执行文件。原验证没有使用 `-o` 时，记录中没有产物摘要，传入 `--binary` 会失败。省略该选项仍可复核全部证明。`executable SHA-256 not checked` 表示既没有读取现有产物，也没有从源码重建。

如果只关心一个入口，可以在生成记录时用 `--function` 选定它。复核会覆盖它直接或间接调用的函数。

```sh
bin/gordan verify examples/proofs/verified.gd --function transfer --total --emit-smt "$work/transfer"
bin/gordan replay "$work/transfer"
```

## 同时核对源码和产物

如果你收到了源码、证明记录和可执行文件，可以一起核对。在仓库根目录沿用上面的 `work` 目录运行以下命令。

```sh
bin/gordan replay "$work/trace" --source examples/proofs/quantified.gd --binary "$work/app"
bin/gordan verify examples/generics --locked --allow-io -o "$work/demo" --emit-smt "$work/generic"
bin/gordan replay "$work/generic" --source examples/generics --locked --binary "$work/demo"
```

`--source` 接受一个项目目录或按原顺序列出的多个源码文件。项目会解析依赖，`--locked` 还会检查现有锁文件是否完整、有效。只使用命令行指定的输入和依赖，不会按记录中的路径查找文件。

复核器调用本机编译器做类型检查，比较完整的类型化 IR，包括各声明的文件名、文件分组和源码位置。可以移动整个目录，也可以换一台机器复核。未进入 IR 的内容，例如末尾注释和未实例化的泛型函数体，不在比较范围内。若需要核对每个源文件的原始字节，还应单独核对源码归档的摘要。

建议把记录和生成它的 SDK 一起保存。升级编译器时，泛型实例化顺序等变化可能改变类型化 IR。即使源码相同，旧记录也可能无法通过 `--source` 比对。用原版 SDK 复核旧记录，再用新版重新证明并写入新目录。

原验证使用了 `-o` 时，只有源码与记录相符、所有证明通过并且脚本与报告完全一致，复核器才会让同一编译进程从这棵类型化树生成临时产物。它沿用记录中的目标、后端和契约消除选项，核对重建文件的 SHA-256 后自动清理临时目录。编译器、运行时、目标工具链或系统库的变化都可能改变产物。即使没有收到原产物，也可以只提供 `--source` 来核对重建结果。加上 `--binary` 才会再读取指定的成品文件。两个文件都不会被执行。

### 验证测试的记录

`gordan verify --tests` 生成版本 4 的记录，包含精确的测试入口列表和可选的单项选择。重放时重新证明每个选中的 `i64` 入口在正常返回时结果为零。加 `--source` 时请传项目目录，工具会重新发现测试并核对入口和源码。无需执行测试文件。

```sh
bin/gordan verify std --tests --function test_int_queue_wrap_and_aliases --total --locked --emit-smt "$work/queue"
bin/gordan replay "$work/queue" --source std --locked
```

### 交叉编译的记录

`report.json` 的版本 1 用于无产物的普通证明和 Linux x86-64 原生直出。版本 2 兼容以前的 C 后端目标记录。未指定线程数的其他可执行文件构建写入版本 3，其中的 `target` 是规范平台名，`backend` 是构建时实际选择的后端。重建不会重新按本机的 `auto` 猜测目标，也不会从记录中执行任意工具路径。

使用 `verify -o` 显式指定 [`--workers N`](parallel.md) 时，报告使用版本 5，同时记录 `target`、`backend` 和 `workers`。即使指定的是 `--workers 1`，重建也会传递原值。版本 4 保留给[测试证明](verification.md)。

仅重放记录或使用 `--binary` 时，不需要交叉编译器。使用 `--source` 重建时要准备兼容的[目标工具链](targets.md)。跨机逐字节比对建议两端显式指定同一版本的 `GORDAN_ZIG`，并取消会优先选择系统编译器的 `GORDAN_CC` 和 `GORDAN_CLANG`。

重放时可用 `-j 4` [并行验证](verification.md#并行验证)。例如原证明使用 `-j 1`，现在有四个核可用，就可以执行 `gordan replay -j 4 trace --source std --locked`。并行度不写入记录，也不会放宽任何一项比对。

## 复核范围

1. 校验 `report.sha256` 中的报告摘要，再用 `report.json` 中的 `program_sha256` 核对 `program.json` 的原始字节。请完整复制记录目录，保留文件名、编码和换行。缺少这些字段的旧记录需要重新生成。
2. 按报告中的 `roots` 顺序验证各入口及其调用。`null` 表示 IR 中的全部函数。复用记录的每次查询时限和 `--allow-io` 假设。记录要求 `--total` 时，所有相关函数都必须证明终止。带产物摘要的记录还要求以 `main` 为唯一入口、证明终止且没有可变全局变量。
3. 在临时目录生成新脚本，逐字节比较每个 `.smt2` 文件，包括源位置、义务标签、可行性查询、量词相关查询和求解结果。只向 Z3 提交重新生成的查询。记录内的脚本仅作比对，不会执行。脚本按深度优先遍历进入函数的顺序编号，统计按依赖优先的验证顺序排列，与实际线程的完成先后无关。
4. 比较每个函数的契约数量、按类别统计的证明义务、不可达义务数和终止性。未要求 `--total` 的记录可通过复核并显示 `partial correctness only`，此时程序仍可能不终止。

同一条可行性查询可以有多个合法模型。对需要复用候选数组的函数，报告中的 `models` 只记录后续查询实际用过的数值，按使用顺序写成定宽的小写十六进制。复核器从当前类型和声明顺序生成所有名字、下标和约束，检查位宽后填入候选值，再用精确语义重新求解。候选值只能用于寻找可行路径或反例。某个候选不可行时仍需检查其他可能性，不能据此判定路径不可达。默认不使用候选的函数省略此字段。独立生成的记录可能选择不同的数值。

采用短外层区间试探的函数会记录 `"compact_models": true`，采用稀疏折叠归纳或扩展稀疏候选的函数会记录 `"sparse_folds": true`，采用固定被除数可行性试探的函数会记录 `"pinned_divisions": true`。没有相应标记的旧记录会按原来的查询顺序重建。两种记录都要重新求解并逐字节比对脚本，修改标记后重新计算报告摘要也不能跳过检查。

报告中的 `contracts_erased` 必须为布尔值。只有记录了产物摘要时才允许为 `true`。此时输出会提示原构建使用了 `--erase-contracts`，复核仍检查 IR 中的完整契约，不判断机器码中具体移除了哪些检查。

成功退出码为 0，记录不完整、文件多余、摘要或复核结果不一致、验证失败时为 1，参数错误时为 2。记录目录和可选产物的路径不能经过符号链接，记录文件和产物必须是没有其他硬链接的普通文件。记录中的源码路径仅用于定位和标记：终端输出的 `precondition of ...` 等义务标签会保留原构建机路径，但 `replay --source` 只核对本地源码的可重定位类型化 IR，不读取旧路径。验证器版本变化、求解器行为差异或超时也可能导致复核失败。

## 信任边界

复核仍依赖当前验证器对类型化 IR 的解释和 Z3 的判断。默认模式不做源码类型检查。加上 `--source` 可确认本机编译器能从指定源码得到相同的类型化 IR 和记录中的产物，仍无法证明代码生成过程正确。摘要能发现不一致，但任何能替换整套记录的人都可以重新计算摘要。若需确认来源，请通过可信渠道另行核对报告摘要。处理不受信任的记录时应限制资源，每次查询的时限由记录指定，不能限制整个复核过程的耗时和内存。
