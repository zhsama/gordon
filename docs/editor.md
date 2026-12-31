# 编辑器支持

先解压[主机发行包](distribution.md)或按仓库构建说明生成 `bin/gordon` 和 `bin/gordonc`，并安装 Python 3.11 或更高版本。Windows 使用 `bin\gordon.exe` 和 `bin\gordonc.exe`。在仓库根目录执行以下命令，让从这个终端启动的编辑器能找到工具链。

```sh
export PATH="$PWD/bin:$PATH"
gordon lsp --help
```

`gordon lsp` 通过标准输入和输出交换 LSP 消息。直接启动后它会等待编辑器连接。其他支持 LSP 的编辑器也可以把启动命令设置为 `["gordon", "lsp"]`，文件扩展名为 `.gd`，语言标识为 `gordon`。

在 Linux 上还可以在终端[用 GDB 调试](debugging.md)带源码行号和函数名的程序。

## VS Code

扩展要求 VS Code 1.91 或更高版本。使用 Node.js 22 或更高版本和 npm，从仓库根目录[打包并安装本地扩展](https://code.visualstudio.com/api/working-with-extensions/publishing-extension#packaging-extensions)。

```sh
cd editors/vscode
npm ci --ignore-scripts
npx --yes @vscode/vsce@4.1.1 package --allow-missing-repository --skip-license --out gordon.vsix
code --install-extension ./gordon.vsix
```

如果此前安装过旧版 `gordan.gordan` 扩展，请先卸载以免与 `.gd` 文件关联冲突。扩展仅读取 `gordon.path` 和 `gordon.lint`，不会自动沿用旧的 `gordan.*` 设置或静默调用旧的 `gordan` 可执行文件。

开发扩展时，在上述 `npm ci` 完成后可从仓库根目录执行 `node tests/test_editor.js`。它会用独立配置启动 VS Code，在临时工作区测试命令、错误定位、语义高亮和跨文件导航。需要图形环境、可用的 `code` 命令和 Z3。

在受信任的本地工作区打开 `.gd` 文件，右下角应显示 **Gordon**。用 F12 跳到定义，Shift+F12 查找引用，F2 重命名。输入 `[` 查看类型参数提示，输入 `(` 或 `,` 查看调用参数提示，用“格式化文档”应用与 `gordon fmt` 一致的格式。

用 [examples/names](../examples/names) 试试类型提示和跨文件查找。把这个目录作为工作区打开，再打开 [src/main.gd](../examples/names/src/main.gd)。

1. 在 `let paper = Point(7, 4);` 中，`paper` 后面会显示 `: metric::Point`。这段提示只在编辑器里显示，保存时不会写进文件。看不到提示时，检查 [`editor.inlayHints.enabled`](https://github.com/microsoft/vscode/blob/1.91.0/src/vs/editor/common/config/editorOptions.ts#L2783-L2793) 是否设为 `"on"`。
2. 按 [Ctrl+T](https://github.com/microsoft/vscode/blob/1.91.0/src/vs/workbench/contrib/search/browser/searchActionsSymbol.ts#L20-L29) 搜索 `Point`，可以看到两个库各自的定义。输入 `metric::Point` 缩小范围，按回车跳到声明。

如果从桌面启动的 VS Code 找不到命令，在**用户设置**中填写可执行文件的绝对路径，然后执行“开发人员: 重新加载窗口”。路径中无需附加 `lsp` 参数。

```json
{
  "gordon.path": "/absolute/path/to/gordon/bin/gordon"
}
```

若同时使用 Godot，建议在 Gordon 项目的工作区设置里添加 `"files.associations": { "*.gd": "gordon" }`，避免与 GDScript 的扩展名冲突。

### 验证、构建和测试

按 Ctrl+Shift+P，输入 `Gordon`。以下命令在 VS Code 任务终端中运行，使用与语言服务相同的 `gordon.path`。保存文件不会触发任务。

| 命令 | 范围 |
| --- | --- |
| **Gordon: Verify File** | 只验证当前 `.gd` 文件。如果引用了其他文件里的定义，请用项目验证。 |
| **Gordon: Verify Current Function** | 用 `--function` 验证光标所在的函数及其直接或间接调用的函数。泛型函数会检查当前编译单元内的所有具体实例。项目 `src/` 下的文件会载入整个项目和依赖，其他文件单独载入。 |
| **Gordon: Verify Project** | 验证项目根包的所有函数，以及它们直接或间接调用的依赖函数。若还要验证未使用的依赖函数，请在终端执行 `gordon verify --all`。 |
| **Gordon: Build Project** | 运行 `gordon build`，生成可执行文件或检查库。 |
| **Gordon: Test Project** | 运行 `gordon test`，编译并执行项目的 `test_` 测试。 |

项目命令从当前文件向上查找最近的 `gordon.toml`（为配合旧工程迁移，扩展也会监视并识别遗留 `gordan.toml`/`gordan.lock` 以刷新诊断和提示保存），查找到该文件所属的工作区文件夹为止。没有打开文件时，命令使用工作区文件夹本身，多根工作区会提示选择。任务读取磁盘内容，遇到未保存的目标文件或项目内的源码、清单、锁文件时会提示先保存。项目外的本地依赖也请先保存。

验证需要 Z3。可打开 `examples/proofs/counterexamples.gd`，把光标放进 `overflow`，执行 **Gordon: Verify Current Function**，在“问题”面板中点击错误跳到反例位置。扩展内置任务直接解析 `gordon` 原始输出，并将 CLI 的 UTF-8 字节列转换为编辑器 UTF-16 位置，避免长中文路径在终端换行或同行含多字节字符时位置偏移。在 `.vscode/tasks.json` 中也可编写 `"type": "gordon"` 的自定义任务（复用 `gordon.path` 与同样的错误定位，无需再指定 `"problemMatcher": "$gordon"`）；若在普通 `shell`/`process` 任务中使用 `"problemMatcher": "$gordon"`，仍按终端文本和 CLI UTF-8 字节列匹配。需要 `--total`、`--allow-io`、`--locked` 或 `-o` 时，可在自定义任务或终端按[验证指南](verification.md)运行。取消 `"type": "gordon"` 任务时，扩展会向任务进程组发送终止信号（终端 `Ctrl+C` 发送 `SIGINT`，关闭任务发送 `SIGTERM` 并在未退出时升级为 `SIGKILL`）；但若通过自定义 `gordon.path` 调用第三方包装脚本，且其派生的孙进程同时忽略终止信号并关闭全部标准流（stdin/stdout/stderr），父进程退出后任务关闭事件会立即触发，扩展无法继续向该已脱离标准流的孙进程补发 `SIGKILL`，需由用户自行清理。

## Neovim 0.11 及以上

将下列配置加入 `init.lua`。使用内置的[文件类型检测](https://github.com/neovim/neovim/blob/v0.11.0/runtime/doc/lua.txt#L2475)和 [LSP 客户端](https://github.com/neovim/neovim/blob/v0.11.0/runtime/doc/lsp.txt#L793)，不需要额外插件。此示例将所有 `.gd` 文件识别为 Gordon。

```lua
vim.filetype.add({ extension = { gd = "gordon" } })
vim.lsp.config("gordon", {
  cmd = { "gordon", "lsp" },
  filetypes = { "gordon" },
  root_markers = { "gordon.toml", ".git" },
})
vim.lsp.enable("gordon")
```

打开文件后用 `:checkhealth vim.lsp` 检查连接。按 K 查看悬停信息，插入模式下按 Ctrl-X 再按 Ctrl-O 请求补全。可用 `:lua vim.lsp.buf.definition()` 跳转，用 `:lua vim.lsp.buf.format()` 格式化。

执行 `:lua vim.lsp.inlay_hint.enable(true, { bufnr = 0 })` 为当前文件[开启类型提示](https://github.com/neovim/neovim/blob/v0.11.0/runtime/doc/lsp.txt#L1797-L1810)。用 `:lua vim.lsp.buf.workspace_symbol("Point")` 搜索[工作区符号](https://github.com/neovim/neovim/blob/v0.11.0/runtime/doc/lsp.txt#L1603-L1612)，用 `:copen` 查看结果。

## 语义高亮

打开[泛型示例](../examples/generics/src/main.gd)。在 `demo::Pair[str, i64]` 中，`demo` 是命名空间，`Pair` 是结构体，`str` 和 `i64` 是内置类型。构造结构体和枚举变体时，编辑器也能区分 `Pair`、`Some` 和函数 `flip`。VS Code 的颜色由主题决定，若看不到区别，可用“开发人员: 检查编辑器令牌和作用域”查看分类，或检查 [`editor.semanticHighlighting.enabled`](https://code.visualstudio.com/api/language-extensions/semantic-highlight-guide#enablement-of-semantic-highlighting)。

服务器支持 [LSP 3.18 语义令牌](https://github.com/microsoft/language-server-protocol/blob/gh-pages/_specifications/lsp/3.18/language/semanticTokens.md)的全文和范围请求（`textDocument/semanticTokens/full`、`textDocument/semanticTokens/range`）。两者都按当前未保存的源码解析名称，用 `declaration` 标记声明，用 `readonly` 标记参数、常量、字段以及 `let`、循环、模式匹配和量词引入的只读绑定。只读绑定仍可引用可写数组。

注释、字面量、控制流关键字和无法解析的名称保留 TextMate 语法高亮。关闭语义高亮或语言服务未启动时，VS Code 也可使用原有语法高亮。

在 `let mask: u64 = 0xffu64;` 中，编辑器把冒号后的 `u64` 标为内置类型，把 `0xffu64` 整体标为数字。在 `let bits = i64(mask);` 中，`i64` 是内置转换函数。悬停可查看它的签名，`bits` 后面会提示 `: i64`。反向转换使用 `u64(bits)`，两种转换都保留原来的 64 位。

[`extern "C" fn`](extern.md) 支持签名提示、补全、悬停和跳转到 Gordon 声明。语言服务器不重命名外部 C 函数，以免破坏和 C 实现的链接。

## 文件级导入

在 [examples/names/src](../examples/names/src) 下新建 `width.gd`，把 `use` 写在所有定义之前。输入 `use metric::` 时，服务器会补全可见的限定名。

```gd
use metric::Point;
use metric::x as distance;

fn width() -> i64 {
    let p = Point(7, 4);
    return distance(p);
}
```

在 `distance` 上按 F12 会跳到 `metric::x`，悬停和签名提示也显示原名。输入 `p.` 可以补全字段。查找引用会同时找到导入、短名和限定名，调用层级会把两种写法的调用归到同一个函数。别名只在当前文件生效，编辑尚未保存的导入时也会更新。只有导入语法里的 `use` 和 `as` 会标为关键字，`fn use()` 和 `fn as()` 仍是普通函数。

按 F2 时，光标位置决定改名范围。

- 在 `distance` 上改名只更新本文件的别名及其引用。在构造调用 `Point(7, 4)` 中把 `Point` 改成 `PaperPoint`，导入会变为 `use metric::Point as PaperPoint;`。同名字段不受影响。
- 在原声明或 `use` 中的限定名上改名会更新[跨包引用](#跨包查找引用和重命名)，并保留各文件使用的短名。例如把 `metric::Point` 改成 `metric::Position`，上面的导入会变为 `use metric::Position as Point;`。

如果已有文件用 `use` 导入了某个声明，重命名该声明时仍需提供含 `::` 的限定名。导入不完整、目标不明确或新名字会与可见顶层声明、同文件别名、局部绑定或类型参数冲突时，服务器会拒绝重命名并说明原因。

### 快速修复未解析的短名

删掉上例中的 `use metric::Point;`，把光标放在 `Point(7, 4)` 的 `Point` 上，在 VS Code 中按 Ctrl+.，或在 Neovim 中执行 `:lua vim.lsp.buf.code_action()`。选择 **Import metric::Point** 可在文件开头补回导入，选择 **Replace with metric::Point** 只把这一次调用改成 `metric::Point(7, 4)`。

服务器按当前文件所在包和已有依赖的[索引范围](#诊断和索引范围)查找候选，优先读取未保存的源码。同名候选按完整名称逐项列出，请根据用途选择。若目标已用其他别名导入，或短名与文件中其他作用域的绑定冲突，只提供单处替换。泛型的类型实参留在引用处，例如 `Box[i64]` 对应 `use model::Box;`。

支持 [LSP 3.18 代码操作](https://github.com/microsoft/language-server-protocol/blob/gh-pages/_specifications/lsp/3.18/language/codeAction.md)字面量的客户端可通过 `textDocument/codeAction` 请求 `quickfix`。服务器只返回当前文件的文本编辑，是否应用由客户端决定。快速修复不会联网、添加依赖、修改锁文件、保存源码或运行程序。

## 泛型补全与导航

打开 [examples/generics](../examples/generics)，在 [main.gd](../examples/generics/src/main.gd) 中查看 `demo::flip[str, i64](order)`。把光标停在函数名上，签名显示返回类型 `demo::Pair[i64, str]`。输入 `row.` 时，补全列表会显示 `left: i64` 和 `right: str`。函数、结构体和枚举变体也支持从实参推断类型。比如 `demo::Some(label)` 的载荷类型来自 `label`。

把同一文件中的 `let note: str = demo::value_or(demo::None(), "no note");` 改成 `let note = demo::value_or(demo::None(), "no note");`，编辑器仍会为 `note` 提示 `str`。两个形参共用类型参数 `T`，第二个实参 `"no note"` 确定了 `T`。把光标停在第一个实参的构造器上，可以看到 `demo::None[str]() -> demo::Maybe[str]`。

在同一个表达式里，类型标注、赋值目标和函数返回类型可以确定部分类型参数，嵌套调用的实参可以补全其余参数。`if` 和 `match` 的结果分支也能互相提供类型。

算术和位运算的结果与操作数同型，类型提示可以沿着运算链传递，包括一元 `-` 和 `~`。`checked_*` 和 `*_fits` 的两个实参可以互相确定类型。比较时，两个操作数也能互相确定类型，比较结果的 `bool` 不会传给它们。例如，在 `demo::None() == demo::Some(1)` 中，编辑器会为 `None` 显示 `demo::None[i64]`。

单独写 `let missing = demo::None();` 时，后续语句不能补全这里的类型。可以写成 `demo::None[str]()`，也可以给 `missing` 标注 `demo::Maybe[str]`。遇到冲突或信息不足时，悬停和签名提示会保留泛型声明。

在 [types.gd](../examples/generics/src/types.gd) 中重命名 `demo::value_or[T]` 的 `T`，只会修改本函数内的类型引用。其他声明的同名类型参数、同名变量和数组下标不受影响。`match` 分支直接写 `demo::Some(value)` 或 `demo::None`，服务器会根据被匹配值的类型提示载荷类型。

### 匹配表达式

在 [examples/generics/src](../examples/generics/src) 下新建 `quantity.gd`，试试用 `match` 的结果初始化变量。

```gd
fn quantity(m: demo::Maybe[demo::Pair[str, i64]]) -> i64 {
    let row = match m {
        demo::Some(pair) => { pair },
        demo::None => { demo::Pair("", 0) }
    };
    return row.right;
}
```

`row` 和 `pair` 都会提示为 `demo::Pair[str, i64]`。输入 `row.` 时可以补全 `left: str` 和 `right: i64`，也可以直接在 `match` 的右花括号后输入 `.`。在 `pair` 上按 F2 只会修改这个分支的绑定和引用。

输入下一个模式时，补全会排除已匹配的变体，包括用别名写的变体。也可以把上例的 `demo::None` 换成 `else`，用最后一个分支处理其余所有变体。匹配表达式和匹配语句都可以只写一个 `else` 分支。它不能绑定载荷，且至少要覆盖一个尚未匹配的变体。写完该分支，编辑器就不再为这个 `match` 推荐后续变体。

分支缺失、重复、`else` 不可达或结果类型不一致时，服务器会省略整个表达式的类型提示。分支里已经能确定类型的绑定仍可用于字段补全。重命名某个变体时，`else` 保持原样。

### 枚举条件模式

在同一目录新建 `first.gd`，试试用 `if let` 选择分支，用 `let-else` 提前返回。

```gd
use demo::Some as Present;

fn first(a: demo::Maybe[demo::Pair[str, i64]], b: demo::Maybe[demo::Pair[str, i64]]) -> i64 {
    if let Present(row) = a {
        return row.right;
    }
    let Present(row) = b else {
        return 0;
    };
    return row.right;
}
```

两个 `row` 都会提示为 `demo::Pair[str, i64]`。在其中一个上按 F2，只会修改这一处绑定和它的引用。第一个 `row` 只在成功分支中可见，后续的 `else if let` 和 `else` 都看不到它。第二个 `row` 从 `};` 之后可见，直到所在块结束。失败分支必须退出当前路径。

`while let Present(row) = a` 只在循环体内引入 `row`，循环头的 `invariant`、`ghost invariant` 和 `decreases` 都看不到它。这三种模式只能写在语句中。空载荷变体在 `if let` 和 `while let` 中可写成 `demo::None`，在 `let-else` 中要写成 `demo::None()`。

编辑模式时，服务器根据等号右侧的类型补全变体和导入别名。在 `Present` 上按 F12 会跳到 `demo::Some` 的声明。和 `match` 一样，载荷位置可以重复写 `_` 来丢弃值。每个 `_` 仍占一个位置，但没有类型提示，也不能跳转或重命名。

## 调用层级

把光标放在函数声明或调用处的函数名上。在 VS Code 中按 [Shift+Alt+H](https://github.com/microsoft/vscode/blob/1.91.0/src/vs/workbench/contrib/callHierarchy/browser/callHierarchy.contribution.ts#L163-L239) 查看调用层级，再按一次切换方向。在 Neovim 中用 [`:lua vim.lsp.buf.incoming_calls()`](https://github.com/neovim/neovim/blob/v0.11.0/runtime/doc/lsp.txt#L1541-L1551) 查找谁调用了这个函数，用 `:lua vim.lsp.buf.outgoing_calls()` 查看它调用的函数。

例如，在 [main.gd](../examples/generics/src/main.gd) 的 `demo::value_or` 上查看传入调用，可以找到 `main` 和 [test_missing_and_zero_are_different](../examples/generics/tests/values.gd)。每个函数各调用了两次。服务器按声明分组，保留每处调用的位置，显式指定和自动推断的泛型实例都归到同一声明。

服务器实现 [LSP 3.17 调用层级](https://github.com/microsoft/language-server-protocol/blob/gh-pages/_specifications/lsp/3.17/language/callHierarchy.md)（`textDocument/prepareCallHierarchy`、`callHierarchy/incomingCalls`、`callHierarchy/outgoingCalls`）。每次展开一层，优先读取未保存的源码，按[跨包引用范围](#跨包查找引用和重命名)查找调用方。结果包含递归调用、契约中的函数调用和有 Gordon 声明的 C 函数。内置操作、结构体和枚举构造、无法唯一解析的调用会被省略。若编辑后函数改名或声明位置发生变化，请从新位置重新打开调用层级。

## 诊断和索引范围

- 服务器按所在的 `gordon.toml` 解析 `src/` 和本地依赖。检查 `tests/` 或 `benches/` 中的文件时，还会载入对应的测试或基准目录。其他位置的文件单独检查。
- 编辑时，已打开的源文件使用内存内容的临时副本。服务器在后台调用一次编译器，将诊断映射回原文件和 UTF-16 位置。它不会运行程序、写入源码或更新锁文件。
- VS Code 默认启用[代码检查](lint.md)。`gordon.lint` 可设为 `on`、`unused` 或 `off`。前两种模式使用 `gordonc --dump-ir --lib`，类型检查通过后仅显示已打开文件的警告。`unused` 还会检查从未读取的局部变量。`off` 使用 `gordonc --check --lib`，只显示编译错误。其他客户端默认关闭额外检查，可在初始化参数中传 `"initializationOptions": { "lint": "on" }`，在 Neovim 中对应 `init_options = { lint = "on" }`。
- 定义、引用、悬停、文档符号、补全和重命名使用轻量级词法索引。索引区分局部作用域，并根据类型标注、构造调用和函数返回类型识别结构体字段。语法不完整或类型无法推断时，部分结果可能缺失。
- 类型提示（`textDocument/inlayHint`）显示请求范围内省略类型的局部 `let`、`var` 和 `for`、`match`、[枚举条件模式](#枚举条件模式)、`forall`、`exists`、`count_if`、`fold_left` 引入的名字。已写明类型或索引无法确定类型时会省略提示。类型检查以编译器诊断为准。
- 输入 `ghost` 和空格后，普通函数的语句位置会提示 `let` 和 `assert`，循环头会提示 `invariant`。悬停可查看 `ghost let` 绑定的类型。声明之后，编辑器只在当前块及其子块的 `ghost let` 初值、`ghost assert` 和 `ghost invariant` 表达式中补全该名字。普通 `assert` 和 `decreases` 不能读取它。
- 在 `let total = fold_left(i in 0..4, acc = 0, acc + i);` 中，`total`、`i` 和 `acc` 都会提示为 `i64`。`i` 和 `acc` 只在最后的表达式中可见，重命名不会改动上下界或初值中的同名引用。
- 工程符号检索（`workspace/symbol`）按名称片段匹配，忽略大小写。可以搜索顶层声明、结构体字段和枚举变体。服务器按请求读取工作区根包或[虚拟工作区成员](workspaces.md)的 `src/`、`tests/`、`benches/` 和本地依赖的 `src/`。没有根清单时，从打开的 `.gd` 文件及其所属包开始查找，不会遍历整个工作区寻找项目。检索和提示都优先使用已打开源码的未保存内容。

## 跨包查找引用和重命名

修改共享库的公开名称前，建议在编辑器里打开[虚拟工作区根目录](workspaces.md)，或把各个调用方的包目录加入工作区。服务器从这些根包、清单列出的成员和已打开源文件所属的包出发，按路径依赖查找引用。它不会扫描相邻目录寻找其他调用方。

对于声明在 `src/` 中的顶层名称和结构体字段，从库定义、应用调用处、测试或基准发起查询，范围相同。服务器会检查声明所在包、直接或间接依赖它的包（包括中间库）各自的 `src/`、`tests/` 和 `benches/`，即使文件没有打开。各包独立解析，测试和基准也分开解析。只在测试中声明的辅助函数不会影响基准中的同名函数。

按 F2 后请预览修改。遇到清单或相关源码无法载入、词法错误、括号不匹配、声明有歧义或新名称冲突时，服务器会拒绝整次重命名。共享源码中的引用如果只能借助调用方提供的定义才能解析，也会阻止重命名。

普通本地路径库中的符号可以重命名。包内符合 `vendor/包名-版本/` 或 `vendor/包名/` 布局的[依赖副本](packages.md)可查找引用，重命名若要改动副本就会被拒绝。服务器不会更新锁文件。保存并核对库的修改后，在受影响的调用包执行 `gordon lock`，再用 `--locked` 检查和测试。`gordon lock --workspace` 可一次更新所有成员的锁文件，未列为成员的中间库需要单独更新。
