# WebAssembly 与 WASI Preview 1

`wasm32-wasip1` 生成一个命令行模块，别名为 `wasm32-wasi`。默认的自建后端把指令和运行时直接写成一个 `.wasm`，构建时不调用 Zig、LLVM 或 JavaScript 引擎。模块需要提供文件、命令行参数和标准流的 WASI Preview 1 宿主。普通浏览器页面可以直接使用下方的[纯计算库](#导出纯计算库)。

## 生成和运行命令行程序

在仓库根目录执行。这里用 Node.js 24.24.0 的 [WASI 接口](https://nodejs.org/docs/latest-v24.x/api/wasi.html)运行。也可以用 `--runner` 显式选择其他[运行器](targets.md#用运行器执行跨目标程序)。

```sh
./gordan build examples/language/events.gd --target wasm32-wasip1 -o build/events.wasm
./gordan run examples/language/events.gd --target wasm32-wasip1
(cd std && ../gordan test --locked --target wasm32-wasip1)
```

第二条命令打印 `waiting`、三个分数和 `rounds 3`。第三条为每个测试单独启动进程。通过 `run` 传参时，把程序参数放在 `--` 之后。

内置的 Node 运行器把命令的工作目录映射到客体的 `.`。测试工作区时，每个成员使用自己的目录。只运行信任的程序，Node 的 WASI 不提供隔离不可信程序的安全保证。运行器不会给客体传入宿主环境变量。

底层命令 `bin/gordanc --emit-wasm -o build/events.wasm examples/language/events.gd` 生成相同模块。也可在 `gordan build` 中加 `--backend llvm` 或 `--backend c`，让 Zig 生成同一目标的程序。两条外部链接路径为 C 代码预留 4 MiB 线性栈。三条路径都支持 `gordan verify -o` 和 `gordan replay`。

## 导出纯计算库

`gordan export --kind wasm` 从指定函数开始生成一个零导入模块。它可以在浏览器、Worker 和 Node.js 中运行，不要求宿主实现 WASI，也不需要 Zig 或 JavaScript 包管理器。用下面的命令可以把[排序和查找](../std/src/vec.gd)放进同一个模块。

```sh
./gordan export std --locked --function vec_sort --function vec_binary_search \
    --kind wasm --verify --timeout-ms 30000 -o build/web-sorted
node examples/interop/sort.mjs build/web-sorted
```

[Node.js 示例](../examples/interop/sort.mjs)打印排序结果 `-8 1 5 5 12` 和第一个 `5` 的下标 `2`。首次导出请使用新目录。移除 `--verify --timeout-ms 30000` 可以只生成接口和程序。编译器始终保留普通契约的运行时检查。

在网页或模块 Worker 中，把输出目录下的 `gordan.mjs` 和 `gordan.wasm` 放在调用模块旁。使用已有的静态文件服务加载它们。

```js
import { instantiate } from "./gordan.mjs"

const response = await fetch(new URL("./gordan.wasm", import.meta.url))
if (!response.ok) throw new Error(`HTTP ${response.status}`)
const { functions } = await instantiate(await response.arrayBuffer())
const values = new BigInt64Array([5n, -8n, 1n, 12n, 5n])
functions.vec_sort(values)
console.log(values.join(" "), functions.vec_binary_search(values, 5n))
```

`instantiate` 也接受已编译的 `WebAssembly.Module`。初始化完成后按源码名同步调用，带命名空间的函数用 `functions["math::scale"]`。绑定从模块的 `gordan.interface` 自定义节读取接口，内容与输出目录里的 `gordan.json` 相同。使用后处理工具时要保留该节。只实例化来自可信来源的模块。

| Gordan 类型 | JavaScript 输入 | JavaScript 返回值 |
| --- | --- | --- |
| `i64` | 有符号 64 位范围内的 `bigint` | `bigint` |
| `u64` | `0n` 到 `0xffffffffffffffffn` 的 `bigint` | 同一范围的 `bigint` |
| `bool`、`f64` | `boolean`、`number` | `boolean`、`number` |
| `void` | 无 | `undefined` |
| `str` | 字符串按 UTF-8 编码，或直接传 `Uint8Array` | 不支持 |
| `buf`、`vec32`、`vec`、`vecf` | `Uint8Array`、`Uint32Array`、`BigInt64Array`、`Float64Array` | 用 `modifies` 指定原地更新的数组 |

- 传入 `u64` 时请使用 `42n` 这样的整数。传入 `42` 会抛出 `TypeError`，传入 `-1n` 或 `1n << 64n` 会抛出 `RangeError`。绑定在调用前检查范围，返回时把 Wasm 的 `i64` 字按无符号数解释。例如全为 1 的 64 位返回值在 `u64` 接口中是 `18446744073709551615n`，在 `i64` 接口中是 `-1n`。
- JavaScript 绑定为每个数组参数分别创建副本，即使传入相同或部分重叠的视图。调用成功后，绑定按函数参数的声明顺序把 `modifies` 指定的数组完整写回。若 `a` 在 `b` 之前声明，即使写成 `modifies b, a`，重叠部分也以 `b` 的副本为准。
- 契约失败时，绑定抛出 `WebAssembly.RuntimeError`，所有视图保持不变，下一次调用自动换用干净的实例。正常调用复用实例和线性内存。Wasm 内部沿用区域分配，JavaScript 对象由宿主管理。
- 导出规则与 [C 接口](interop.md#选取接口)相同。不能声明可变全局量，不能从导出代码读取文件、时钟、命令行或执行其他宿主操作。`--verify` 检查所选入口和依赖，要求证明终止性。若 `staticRequires` 为真，调用方需另行保证源码的 `ghost requires`。上例中的二分查找要求输入有序，因此先排序。
- 其他宿主可直接使用 `gordan.json` 中的 `symbol`。所有参数和返回均为 `i64` 字，浮点传原始位，布尔为 0 或 1，空返回为 0。用 `gd_array(元素个数, 元素字节数)` 分配，传入返回的头地址，数据从头地址后 8 字节开始，采用小端序。字符串的元素大小为 1。超过 64 个显式参数时 `packed` 为真，把所有参数字存入一个宽 8 字节的数组，只传头地址。分配和函数调用都可能使线性内存增长。调用成功后，使用当前的 `memory.buffer` 依次读取 `mutable` 为真的参数，再调用 `gd_reset(0)` 释放区域。陷阱发生时 `gd_error()` 可给出零结尾诊断的地址，0 表示无诊断，随后丢弃实例。直接使用底层接口时，宿主负责提供有效的数组头、长度、类型和互不重叠的存储。

## 命令行模块与调用约定

- [模块生成器](../compiler/wasm_module.gd)使用 [WebAssembly 1.0 二进制格式](https://www.w3.org/TR/2019/REC-wasm-core-1-20191205/#binary-modules)。按发现顺序给可达函数分配编号，保留运行时的函数编号，替换 `gd_entry` 的函数体，追加应用函数。对外只导出 `memory` 和 `_start`，只导入 `wasi_snapshot_preview1` 中的函数。
- [表达式](../compiler/wasm_expr.gd)按源码顺序压栈。语言值用 `i64` 表示，包括布尔值、浮点原始位和零扩展的引用。数组访问先用无符号 64 位比较检查下标，再缩窄到 32 位做地址运算。[数值指令](../compiler/wasm_math.gd)在可能触发虚拟机异常的除法或浮点转整数前检查边界，沿用 Gordan 的诊断和退出码。
- [函数](../compiler/wasm_control.gd)至多有 64 个参数字时直接传参，包含可选的上一轮递归度量。超过这个数量时传一个指向连续参数区的字。被调用方在函数入口逐个读出并释放参数区。直接尾递归可以把实参重新绑定到当前局部变量，再跳到循环开头。
- [区域和快照](../compiler/wasm_effects.gd)把两个 32 位字段组成一个 64 位区域标记。`old` 快照独立分配，在后置条件检查完毕时释放。快照不占用调用方希望保留的返回值空间。
- [运行时](../runtime/wasm.c)在模块原有内存页中保留 64 KiB 的 C 栈。用户全局变量和字符串从原有页末开始排布。[分配器](../runtime/wasm_alloc.h)首次分配时从扩充后的页末开始，按 64 KiB 页申请线性内存。已释放的区域块可以合并、拆分和复用，线性内存高水位不会下降。普通函数的参数、局部值和表达式栈由 Wasm 引擎管理，递归深度仍受引擎限制。

## 重建与复核

日常构建使用 [wasm.json](../runtime/wasm.json) 中的运行时快照。它和种子编译器、其他[运行时快照](seed.md)一样属于自举信任范围。修改 [运行时输入](../runtime/wasm.py) 后，用固定版本 Zig 重新生成并检查，再执行自举。

```sh
python3 runtime/wasm.py --update
python3 runtime/wasm.py --check
./build.py
python3 tools/check_targets.py --target wasm32-wasip1 --backend native --bootstrap --verify --require-run
python3 tools/check_abi.py --target wasm32-wasip1 --backend native --require-run
```

`--check` 会重新构建并逐字节比较快照。普通构建检查输入摘要、模块结构、运行时函数签名和导入模块。摘要用于识别过期文件，单靠它不能证明来源可信。

自举测试在 WASI 内执行目标编译器，比较它和本机编译器为应用、自身生成的 C、LLVM IR、汇编和 Wasm。WASI Preview 1 不提供设置 Linux 执行位的能力，因此在该目标中调用 `write_exe` 会报告写入失败，复核跳过九种 Linux ELF、两种 Windows PE 和两种 macOS Mach-O。单独的[后端测试](../tests/test_wasm.py)还对照 Linux x86-64 程序检查返回状态、字节输出、数值边界与错误顺序。
