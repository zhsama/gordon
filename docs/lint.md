# 用 gordan lint 找出容易写错的代码

`gordan lint` 会指出编译器允许、但可能和你本意不符的写法。它不会执行程序、改写源码或更新锁文件。`gordan build` 和 `gordan check` 仍按原来的规则工作。

[VS Code 扩展](editor.md#诊断和索引范围)会在编辑时对打开的文件运行同一组规则。设定 `"gordan.lint": "unused"` 还能检查未读取的局部变量。

## 试一次

把下面的函数保存为 `score.gd`。

```gordan
fn add_point(score: i64) -> i64 {
    var total = score;
    total = total;
    return total;
}
```

运行 `gordan lint score.gd`，会看到类似的提示。

```text
/home/me/score.gd:3:5: warning[self-assignment]: Assigning 'total' to itself changes nothing. Check the right-hand side.
```

`3:5` 表示第 3 行第 5 列。等号右边还是原来的分数，赋值后一个点也没加。如果目标是加一，把这一行改成 `total = total + 1;`，再运行一次就会看到 `No warnings.`。

## 选择要检查的代码

| 命令 | 检查范围 |
| --- | --- |
| `gordan lint one.gd two.gd` | 把指定文件一起交给编译器，文件之间可以相互调用 |
| `gordan lint` | 从当前目录向上查找项目，检查该包的 `src/` |
| `gordan lint my_app --locked` | 检查指定目录的项目，并要求它的 `gordan.lock` 存在且与依赖一致 |
| `gordan lint --workspace` | 按[工作区](workspaces.md)清单顺序逐个检查所有成员 |
| `gordan lint --package hello` | 只检查名为 `hello` 的成员，可以重复指定 `--package` |

项目模式下，依赖也要通过类型检查，但只显示当前包的警告。依赖包也被选为工作区成员时，会在轮到它时报告自己的警告。项目的 `tests/` 和 `benches/` 不在默认范围内。要检查某个测试文件，可以显式传入它和它用到的全部源码文件。

在虚拟工作区根目录要指定 `--workspace` 或 `--package`，不能同时传入文件或项目路径。`--locked` 只适用于项目和工作区。锁文件缺失或过期时，确认依赖无误后可用 `gordan lock` 更新，工作区可用 `gordan lock --workspace`。

## 能发现哪些问题

| 警告 | 何时提示 | 建议 |
| --- | --- | --- |
| `self-assignment` | 把变量直接赋给自己，如 `x = x;` | 检查等号右边是否写错了名字或漏了运算 |
| `duplicate-condition` | 在同一串 `if`、`else if` 中重复了前面已经判为假的条件 | 核对比较符和变量，提示中有前一次判断的位置 |
| `identical-branches` | 两个分支都只有一条带值的 `return`，而且返回相同的表达式 | 确认两个结果是否本该不同 |
| `discarded-result` | 忽略了 `len`、`argc`、`i64`、`u64`、`add_fits`、`sub_fits` 或 `mul_fits` 的返回值，且参数求值没有副作用或失败风险 | 把结果用于计算、判断或输出，或删除多余调用 |
| `unreachable` | 同一块内的语句已经不可能执行 | 检查 `return`、`break`、`continue`、`exit` 或 `panic` 的位置 |
| `unused-binding` | 加上 `--unused` 后，提示从未被读取的局部 `let` 或 `var` | 核对是否漏用了这个值。即使结果没用到，初始化时的读写操作仍可能需要保留 |

为减少误报，分支比较只考虑字面量、变量、字段、基本运算（除法和取余除外）、各部分都安全的 `if` 表达式和上表中参数同样安全的内置调用。检查按表达式结构比较，忽略多余括号，不推导数学等价关系。整数按类型和值比较，`0xffu64` 和 `255u64` 相同，`255` 和 `255u64` 的类型不同。

遇到可能改变状态的调用或无法判断的条件，就从后面重新开始比较。下标访问可能越界，检查不会建议删除 `a[i] = a[i];`。`len(read_stdin());` 会读取输入，`i64(x / y);` 可能遇到零除数，检查也会保留这两种调用。

不可达代码只提示每段的第一条语句。检查会考虑两边都退出的 `if`、所有分支都退出的 `match` 和 `arena` 块，不推断循环是否一定执行或永不结束。`--unused` 不检查参数、循环下标、匹配绑定和以 `_` 开头的名字。只赋值没有读取也算未使用，循环契约中读取的变量算已使用。

## 在脚本和持续集成中使用

```sh
gordan lint --locked --deny-warnings
gordan lint --workspace --json --deny-warnings > lint.json
```

默认有警告仍返回 0。加上 `--deny-warnings`，会在收集全部警告后返回 1。命令参数错误返回 2。项目解析或编译失败时返回非零，错误写到标准错误，不输出部分报告。

普通警告写到标准错误。`--json` 在标准输出写一个 JSON 对象，即使选中多个成员也只有一份报告。工作区进度仍在标准错误中。没有警告时输出 `{"version": 1, "warnings": []}`。每条警告包含 `code`、`message`、`function`、`file`（绝对路径）、`line`、`column`。行和列从 1 开始，列按 UTF-8 字节计算，与编译器一致。

每组输入只运行一次 `gordanc --dump-ir --lib`，直接使用编译器检查过类型的代码结构和位置。单个函数也能检查，无需 `main`。要确认程序入口有效，请运行 `gordan check`。没有警告也不能保证结果正确，还可以用[测试](packages.md)和[契约验证](verification.md)检查程序行为。
