# 格式化与 API 文档

## 格式化源码

在包内执行 `gordon fmt` 会递归格式化本包 `src/`、`tests/`、`benches/` 中的 `.gd` 文件。可以指定包目录或一个以上的源文件。只处理显式选择的文件和包，不遍历依赖，也不更新 `gordon.lock`。

```sh
gordon fmt
gordon fmt src/main.gd tests/smoke.gd
gordon fmt --check ./examples/stats
gordon fmt - < src/main.gd
```

- 默认原地修改文件。写入前会检查全部输入的 UTF-8 编码、词法和括号配对。某个输入未通过检查时，所有源文件都保持原样。写入按文件原子替换，多个文件之间没有事务保证。
- `-` 和 `--stdin` 都从标准输入读取，格式化结果写到标准输出。标准输入不能和路径混用。
- `--check` 只检查格式，每行输出一个需要格式化的路径，标准输入显示为 `<stdin>`。全部符合格式时退出码为 0，存在差异或处理失败时为 1。错误诊断写到标准错误，命令行用法错误返回 2。
- 格式化器不做类型检查或完整的语法分析。需要检查程序时另行运行 `gordon check`。

### 排版约定

文件开头的 `use` 声明按原顺序逐条换行，最后一条与后面的定义之间留一个空行。`::` 两侧紧贴名称，`as` 两侧各留一个空格。声明中间的 `//` 注释和注释后的换行会保留。

```gordon
use metric::Point;
use screen::Point as Pixel;

fn screen::project(p: Point) -> Pixel {
    return Pixel(p.x, p.y);
}
```

每层缩进四个空格。函数契约和循环契约各占一行，缩进一级，随后的左花括号与声明或循环对齐。短结构体和枚举可以写在一行内。参数列表、索引、结构体字段列表和枚举变体列表包含行注释或整体超过 100 个字符时会换行。类型参数和类型实参列表也遵循这条规则。函数签名计入返回类型的长度，过长时优先把形参分行。长表达式和字符串没有硬性行宽限制。

```gordon
/// 把 x 限制在闭区间 [0, hi] 内。
fn clamp(x: i64, hi: i64) -> i64
    requires hi >= 0;
    ensures result >= 0 && result <= hi;
{
    if x < 0 {
        return 0;
    } else if x > hi {
        return hi;
    }
    return x;
}
```

条件表达式较短时写成 `return if x < 0 { -x } else { x };`。如果排到行尾会超过 100 个字符，或表达式内含行注释，各分支的值会另起一行并缩进一级。同一条 `else if` 链统一换行。分支的值后不加分号，字段和下标紧跟右花括号，例如 `if ok { a } else { b }[i]`。普通 `if` 语句仍按上例排版。

`match` 的每个分支另起一行，`=>` 两侧各留一个空格。末尾的 `else => { ... }` 与其他分支对齐。枚举变体和匹配分支原有的逗号会保留。范围循环写作 `for i in 0..n`，`..` 两侧不留空格。

```gordon
enum Reply { Missing, Count(i64) }

fn show(reply: Reply) {
    match reply {
        Missing => {},
        Count(n) => {
            for i in 0..n {
                println(i);
            }
        },
    }
}
```

`match` 表达式的分支也各占一行。每个分支的大括号内只有一个表达式，末尾不加分号。短分支写成 `Count(n) => { n }`。如果整行超过 100 个字符，或者分支值包含行注释或嵌套的 `match`，分支值会另起一行并缩进一级。字段和下标紧跟整个 `match` 的右花括号。

```gordon
fn count_or_zero(reply: Reply) -> i64 {
    return match reply {
        Missing => { 0 },
        Count(n) => { n }
    };
}
```

`fold_left(i in 0..n, acc = seed, acc + i)` 也沿用这一范围写法，初值前的 `=` 两侧各留一个空格。换行时，范围、初值和更新表达式各占一行。

格式化器保留注释、字面量及转义序列的原始拼写，包括注释末尾的空格。行尾注释前留两个空格。非空输出使用 LF 换行并以一个换行符结束。输出会重新分词并逐个核对词元的种类和原文。对同一结果再次格式化不会产生差异。

### 泛型

类型参数和类型实参的方括号紧跟名称，逗号后留一个空格。若在调用时显式写出类型实参，`]` 与 `(` 之间不留空格。格式化会保留显式和[推断](language.md#泛型)两种写法。无载荷变体也要写 `()`，如 `None[i64]()`。匹配分支只写变体名和绑定。下标仍写作 `a[i]`。

```gordon
struct data::Pair[A, B] { left: A, right: B }

enum Maybe[T] { Some(T), None }

/// 按条件选择一个值。
fn choose[T](flag: bool, a: T, b: T) -> T {
    if flag {
        return a;
    }
    return b;
}

fn sample(flag: bool) -> i64 {
    let pair = data::Pair[str, i64]("x", 1);
    let item: Maybe[data::Pair[str, i64]] = Some[data::Pair[str, i64]](pair);
    let empty = None[data::Pair[str, i64]]();
    match choose[Maybe[data::Pair[str, i64]]](flag, item, empty) {
        Some(v) => {
            return v.right;
        }
        None => {
            return 0;
        }
    }
}
```

## 生成 Markdown

```sh
gordon doc
gordon doc ./std -o api.md
gordon doc src/main.gd src/math.gd
gordon doc - < src/math.gd
```

`gordon doc` 默认读取当前包的 `src/`，按路径顺序列出文件内的顶层函数、结构体、枚举、常量和全局变量。显式指定多个文件时采用命令行顺序。函数保留签名和契约，省略实现。契约中的 `if` 和 `match` 表达式会保留所有分支。纯函数的 `///` 注释写在 `pure` 上方，生成的签名保留 `pure fn`，例如 `pure fn sorted(xs: vec) -> bool`。生成过程不会编译或执行源码。默认写到标准输出，`-o` 可指定输出文件。

`use` 只在当前文件生效，不会单独生成文档条目。签名、契约、类型定义和全局初始化表达式中的导入名会展开为限定全名。例如[文件导入示例](../examples/language/imports.gd)中的 `fn screen::project(p: Point) -> Pixel` 会显示为 `fn screen::project(p: metric::Point) -> screen::Point`。同名字段、字符串和 `///` 正文保留原文。

每个泛型声明只列出一次。例如上例中 `choose` 的签名是 `fn choose[T](flag: bool, a: T, b: T) -> T`。多行签名会重新排版，参数和返回类型中的命名空间及嵌套类型实参都会保留。可在仓库根目录运行 `gordon doc ./examples/generics` 查看[跨文件示例](../examples/generics)的 API。

紧挨声明、结构体字段或枚举变体上方的连续独立 `///` 行会作为 Markdown 正文。用单独的 `///` 行在正文里分段。空白行、普通 `//` 注释会中断关联，行尾的 `///` 也不会附到下一条声明。没有说明文字的声明仍会列出。
