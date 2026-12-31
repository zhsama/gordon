# 接入外部代码生成器

`gordan build --backend-plugin PATH` 在**同一次前端处理**中取得两个输入。一份是完成名称绑定、类型检查和泛型实例化后的树，另一份是选定内置后端的输出。插件可以从树重新生成整个程序，也可以修改已有的 LLVM IR、C、汇编、Wasm、PE、Mach-O 或 ELF。链接和最终输出仍由 `gordan build` 负责。

## 试运行一个用 Gordan 写的插件

以下命令在已构建的 Linux x86-64 仓库根目录运行。链接 LLVM 需要本机 Clang 或[托管 Zig](toolchain.md)。只导出 `.ll` 则不需要链接工具。

```sh
mkdir -p build
bin/gordan build examples/backends/calls.gd -o build/calls
bin/gordan build examples/language/events.gd --emit-llvm \
  --backend-plugin build/calls -o build/events.ll
bin/gordan build examples/language/events.gd --backend llvm \
  --backend-plugin build/calls -o build/events
build/events
```

[示例插件](../examples/backends/calls.gd)给每个生成的 Gordan 函数入口加计数器，正常返回时在标准错误流报告总数。当前示例打印 `6`，程序原来的标准输出保持不变。计数发生在 LLVM 内联之前，不计运行时函数、入口包装函数或已经改写成跳转的尾递归。这个演示依赖当前版本的 LLVM 文本布局。

## 进程接口 v1

驱动直接调用本机可执行文件，每个参数都是独立的字符串。Windows 插件要求 `.exe`。没有 shell 展开，标准输入关闭，标准输出和错误输出继承自命令行。

```text
PATH --gordan-backend-v1 TARGET KIND ENTRY TREE_JSON BASE OUTPUT
```

| 参数 | 约定 |
| --- | --- |
| `TARGET` | 最终程序的规范目标名，见 `gordan targets`。只导出中间文件时是单个 `-` |
| `KIND` | `llvm`、`c`、`wasm`，或汇编选项去掉 `--emit-` 后的名称。直接输出 ELF 时为 `x86_64-elf`、`arm64-elf`、`riscv32-elf`、`riscv64-elf`、`loongarch64-elf`、`powerpc64le-elf`、`s390x-elf`、`i686-elf` 或 `armv7-elf`。Windows 程序为 `x86_64-pe` 或 `arm64-pe`，macOS 程序为 `x86_64-macho` 或 `arm64-macho` |
| `ENTRY` | 源码入口，默认 `main`。显式文件构建可以用 `--entry` 设置 |
| `TREE_JSON` | 只读输入。与 `gordanc --dump-ir` 的 JSON 格式一致，优化前导出 |
| `BASE` | 只读输入。内置后端为同一程序生成的完整文件，与 `KIND` 匹配 |
| `OUTPUT` | 在此路径新建单个非空普通文件，格式与 `BASE` 相同。不要创建链接或修改输入 |

`TREE_JSON` 的 `version` 目前为 1，顶层包含 `functions`、`globals`、`structs`、`enums`。函数保留参数、类型、契约和代码位置。字符串字面量按字节映射到 U+0000 到 U+00FF，解析 JSON 后按单字节还原。新节点和内置函数可能随工具链扩展，生成器应拒绝自己不认识的语义。具体字段见[序列化实现](../compiler/ir.gd)。

`if let` 和 `let … else` 已转成 `match`。后者的成功分支包含同一作用域内接下来的语句。`while let` 是以常量真为条件的 `while`，循环体匹配本轮的值，匹配失败时执行 `break`。模式中的 `_` 在 `bindings` 中保留原载荷位置和类型，生成的私有名形如 `$discard178`。不要在源码中引用或依赖编号。带 `"ghost":true` 的契约、绑定和断言只用于证明，不生成运行时求值或读写。

导入的 C 函数带有 `"extern":"C"` 和 `"body":null`，即使没有调用点也保留声明。它的调用可能写入传入的数组，处理方式见[导入接口](extern.md)。普通函数必须有函数体。`--backend-plugin` 不接受同时传入 `--link`。

函数未声明写权限时省略 `modifies` 字段。单参数保留原来的字符串，例如 `"modifies":"x"`。多个参数以声明中的次序序列化为数组，例如 `"modifies":["y","x"]`。后端需一次检查所有可写数组与其他数组实参的重合情况，并对运行时 `old` 使用的每个参数单独保存入口值。仅支持单个参数的插件遇到数组形式应报错退出。

成功退出码为 0。需要链接时，驱动把 `OUTPUT` 交给所选目标的工具链。直出程序按目标检查文件头。输出中间文件时只检查文件形态，语法和链接要在之后使用 `gordan link` 时检查。驱动在插件失败或输出无效时中止，不回退到原来的产物。临时路径只在这次调用中有效。

## 适用范围和信任边界

- 插件路径相对于发起命令的目录解析。支持单文件、项目和工作区。默认项目产物名增加 `.plugin`，每次重新运行插件。
- 只有显式给出 `--backend-plugin` 的构建才执行插件。项目清单和依赖都不能自动启用插件。插件拥有当前用户权限，请只运行可信程序。
- `verify`、`replay` 和安装命令不执行插件。类型检查只能说明输入通过了前端检查，插件可任意改变结果。格式检查也无法证明生成程序的行为。
- 增加新的目标格式或需要直接访问编译器内部结构时，仍需修改[内置后端与目标表](backends.md)。独立实验也可以先导出文件，再用 [`gordan link`](targets.md) 完成链接。
