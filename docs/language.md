# 从第一个文件学 Gordon

一个程序由一个或多个 `.gd` 文件组成。文件里可以定义函数、常量、全局变量、结构体和枚举。编译器会先收集同一批文件的所有顶层名字，函数可以写在调用它的代码后面。

## 写一个能运行的文件

把下面的完整程序保存为 `prices.gd`，执行 `gordon run prices.gd`，会看到 `42`。

```gordon
fn total(prices: vec) -> i64 {
    var sum = 0;
    for i in 0..len(prices) {
        sum = sum + prices[i];
    }
    return sum;
}

fn main() {
    let prices = vec(3);
    prices[0] = 12;
    prices[1] = 10;
    prices[2] = 20;
    println(total(prices));
}
```

- 程序从 `main` 开始。`fn` 定义函数，括号内写参数，`-> i64` 表示返回整数。没有箭头时函数不返回值。
- `vec(3)` 创建三个初值为零的整数。编号从 0 开始，最后一个编号是 2。
- `let` 创建不能重新赋值的名字。这里 `prices` 始终指向同一组整数，组内的值可以改变。`var sum` 允许每次循环更新总数。
- `0..len(prices)` 包含左端点，不含右端点。这里循环执行三次。
- `return` 把结果交回调用处，`println` 将结果输出并换行。简单语句以分号结尾，花括号后的块不需要分号。

只检查语法和类型用 `gordon check prices.gd`。生成可单独运行的文件用 `gordon build prices.gd -o prices`，随后执行 `./prices`。多个文件一起编译时，把文件名依次传给 `build`。项目模式用 [gordon.toml](packages.md) 管理文件和依赖。

## 基础类型与字面量

| 类型 | 值、创建方式与约束 |
| --- | --- |
| `i64` | 有符号 64 位整数，范围从 −2⁶³ 到 2⁶³−1。十进制 `1_000`、十六进制 `0xff` 和单字节 `'A'` 都是整数 |
| `u64` | [无符号 64 位整数](#无符号整数)，范围从 0 到 2⁶⁴−1。例如 `42u64`、`0xffu64` |
| `f64` | 64 位双精度浮点数。例如 `1.0`、`6.02e23` 和 `-2e-4` |
| `bool` | 只有 `true` 与 `false`，条件必须是布尔表达式 |
| `str` | 不可变字节串。字符串内可写 UTF-8 文本、任意转义字节和零字节 |
| `buf` | `buf(n)` 创建 n 个零字节。读取结果在 0 到 255 之间，写入取整数低 8 位 |
| `vec32` | `vec32(n)` 创建 n 个零值，每项占 4 字节。写入取整数低 32 位，读取返回 0 到 4,294,967,295 之间的 `i64` |
| `vec` | `vec(n)` 创建 n 个零值 `i64`。长度固定，元素可改 |
| `vecf` | `vecf(n)` 创建 n 个 `+0.0`，每项都是 `f64` |
| `void` | 函数没有返回值，不能创建这种类型的变量 |

整数的下划线只能分隔数字。没有后缀时类型为 `i64`，正十进制上界是 `9223372036854775807`，负十进制下界是 `-9223372036854775808`。十六进制按 64 位位模式解释，例如 `0xffff_ffff_ffff_ffff` 等于 −1。

字符串用双引号，单字节常量用单引号。两者都支持 `\n`、`\r`、`\t`、`\0`、`\\`、`\"`、`\'` 和恰好两位十六进制的 `\xHH`。字节串不保证是合法 UTF-8，`len("雪")` 等于 3，`'雪'` 会触发编译错误。标识符由 ASCII 字母、数字和下划线组成，开头不能是数字，区分大小写。`//` 注释到行尾，`///` 可以生成 [API 文档](format.md)。

## 名称与导入

顶层类型、函数、枚举变体、全局变量和常量可用 `::` 组成限定名，例如 `metric::Point` 和 `net::event::value`。各段紧贴分隔符。文件名和包名不会自动创建前缀。程序可以直接使用完整名称，也可以在文件开头写 `use`，为当前文件引入短名。

```gordon
use metric::Point;
use pixels::Point as Pixel;
use metric::x;

fn main() {
    let paper = Point(7, 4);
    let screen = Pixel(14, 8);
    assert(pixels::x(screen) == 2 * x(paper));
}
```

示例依赖[两个分别定义 Point 的库](../examples/names)。`use` 只改变名称的写法，依赖由 [`gordon.toml`](packages.md) 决定。也可以直接运行 `gordon verify examples/language/imports.gd --total`，查看[同一文件里使用导入和泛型枚举](../examples/language/imports.gd)的完整示例。

- `use` 写在所有定义之前。每条导入指定一个完整名称，默认短名是最后一段。`as` 后可指定单个标识符。可为同一目标指定多个不同别名。
- 类型和枚举变体单独导入。例如 `use message::Sample;` 可以让你写 `Sample[i64]`，若还想在构造和匹配时写 `Value`，需要另写 `use message::Value;`。导入声明本身不写类型实参。
- 编译器会检查每一条导入，包括没有用到的导入。短名不能是保留字、内置函数名、已有顶层定义或本文件的另一条导入名。本文件里的参数、类型参数、局部变量和模式绑定也不能遮蔽它。字段名可与短名相同。`use` 和 `as` 在其他位置仍可用作标识符。
- 短名只在当前文件有效。其他文件可以为不同目标使用同一个短名。命令行选择函数、生成 API 文档和查看验证报告时使用完整名称。

## 绑定与值

```gordon
const PAGE: i64 = 4 * 1024;
var visited: buf = buf(PAGE);

fn main() {
    let alias = visited;
    alias[0] = -1;
    assert(visited[0] == 255);
    let copy = text(visited, 1);
    visited[0] = 0;
    assert(copy == "\xff");
}
```

局部变量必须初始化，可以省略类型，也可以写 `var n: i64 = 0;`。参数、`let`、循环变量和匹配绑定不可重新赋值。不允许在仍可见的局部变量或参数之上声明同名局部变量。不同块可以复用名字。局部变量可以遮蔽全局变量。

全局声明必须标注类型。`const` 使用编译期可以求值的标量或字符串表达式。`var` 还可用 `buf(常量)`、`vec32(常量)`、`vec(常量)` 初始化。不允许循环依赖、负长度或超出运行时可表示范围的全局分配。

整数、浮点数和布尔值按值传递。其他数据按引用传递。赋值和传参不会自动复制容器。要保存一份字节快照，用 `text` 或 `slice`，`vec` 可用标准库的 `vec_clone`。`vec32`、`vec` 和 `vecf` 是三种不同类型，没有隐式转换。把 −1 写入 `vec32` 再读出会得到 `4294967295`，要保留负数时使用 `vec`。

## 运算与求值顺序

下表从低到高列出优先级。同级二元运算从左结合，可以用括号改变组合方式。

| 级别 | 运算符 |
| ---: | --- |
| 1、2 | 逻辑或 `\|\|`、逻辑与 `&&` |
| 3、4、5 | 按位或 `\|`、异或 `^`、按位与 `&` |
| 6 | `==`、`!=` |
| 7 | `<`、`<=`、`>`、`>=` |
| 8 | `<<`、`>>` |
| 9 | `+`、`-` |
| 10 | `*`、`/`、`%` |
| 11 | 一元逻辑非 `!`、取负 `-`、按位取反 `~` |
| 12 | 调用、下标、字段访问 |

- 两种整数的加、减、乘和取负都按模 2⁶⁴ 回绕。除数为零会终止程序。`i64` 除法向零截断，余数和被除数同号或为零。最小有符号整数除以 −1 得到原值，余数为 0。
- 要求结果在操作数的类型范围内时，两个参数须同为 `i64` 或同为 `u64`。可用 `checked_add`、`checked_sub`、`checked_mul`，溢出时程序报错退出。要自己处理溢出，可先调用 `add_fits`、`sub_fits` 或 `mul_fits`。用法见[金额计算示例](checked-math.md)。
- `i64` 右移填符号位，`u64` 右移填零。左右移都只使用移位量的低六位。同一类型的整数可以比较大小。`==` 和 `!=` 要求两侧类型相同。`i64`、`u64` 和 `bool` 直接比较值，`str` 比较全部字节，`f64` 遵守下文的浮点比较规则。结构体和枚举按[字段与变体](#结构体枚举和分支)比较。
- 函数参数与二元操作数从左向右求值。`&&` 和 `||` 短路。下标赋值先确定目标对象和下标并检查范围，再计算右侧。赋值是语句，不能嵌入其他表达式。
- 下标要满足 `0 <= i && i < len(data)`。负数或等于长度的下标都会失败。比较两个边界时要写出两个条件再用 `&&` 连接。

## 无符号整数

需要使用最高位表示数值时，用 `u64`。十进制和十六进制字面量后直接写小写 `u64`，最大值是 `18_446_744_073_709_551_615u64`。算术、位运算、移位和比较的两个操作数必须同型。`x >> 1u64` 适用于 `u64`，`x >> 1` 适用于 `i64`。

```gordon
fn main() {
    let word = 0x8000_0000_0000_002au64;
    assert(word >> 63u64 == 1u64);
    assert(word & 0xffu64 == 42u64);
    assert(word / 2u64 == 0x4000_0000_0000_0015u64);
    assert(i64(word) < 0);
    println(u64(-1));
}
```

这段程序打印 `18446744073709551615`。`u64(x)` 接受 `i64`，`i64(x)` 接受 `u64`，二者只改变同一组位的解释。`u64` 比较和除余按非负值计算。`0u64 - 1u64` 回绕到最大值。数组下标、长度、循环和量词的边界、递减度量仍使用 `i64`。把无符号值用作下标前，先检查 `x < u64(len(a))`，再访问 `a[i64(x)]`。

[包头示例](../examples/proofs/packet.gd)把 8、24、32 位三个字段装进一个字，证明了两种顺序的往返转换。要按文件规定的字节序读写，使用标准库的[定宽整数接口](stdlib.md#定宽整数与字节序)。

## 位计数与重排

这些内置函数接受 `i64` 或 `u64`，都按 64 个二进制位处理，包括负数的符号位。可在常量、纯函数、契约和量词中使用。

| 调用 | 结果 | 示例 |
| --- | --- | --- |
| `count_ones(x)` | 为 1 的位数，类型为 `i64` | `count_ones(-1) == 64` |
| `leading_zeros(x)`、`trailing_zeros(x)` | 从最高位或最低位开始的连续零位数，类型为 `i64`。输入 0 时均为 64 | `trailing_zeros(40u64) == 3` |
| `swap_bytes(x)` | 将八个字节倒序排列，保留各字节内的位序 | `swap_bytes(1u64) == 0x0100000000000000u64` |
| `reverse_bits(x)` | 将全部 64 位倒序排列 | `reverse_bits(1u64) == 0x8000000000000000u64` |
| `rotl(x, k)`、`rotr(x, k)` | 循环左移或右移，移出一端的位从另一端补入 | `rotl(1, -1) == rotr(1, 1)` |

后四个函数的结果与 `x` 同型。旋转量 `k` 也必须与 `x` 同型，只取低 6 位。例如 `rotl(x, 64u64)` 保留原值，`rotl(x, 65u64)` 等于左转一位。各参数仍从左到右计算一次。需要反转每个字节内部的位序，同时保留各字节的位置时，可以组合两次重排，见[可验证的位序转换](../examples/proofs/bitops.gd)。

## 浮点数

小数运算用 `f64`。例如 `1 / 4` 是整数除法，结果为 `0`，`1.0 / 4.0` 的结果是 `0.25`。整数和浮点数不会自动混用。`to_f64(3)` 得到 `3.0`，`to_i64(-3.9)` 向零截断为 `-3`。

```gordon
fn main() {
    let side = vecf(2);
    side[0] = 3.0;
    side[1] = 4.0;
    let diagonal = sqrt(side[0] * side[0] + side[1] * side[1]);
    println(diagonal);
}
```

该程序打印 `5.0`。浮点字面量必须以十进制数字开头，包含小数部分或指数。小数点后必须有数字。指数用 `e` 或 `E`，后接可选的正负号和数字。下划线只可写在两个数字之间。字面量超出可舍入的有限范围会报错，极小的数可能舍入成零。

- 运算遵循 IEEE 754 binary64。加、减、乘、除和平方根分别舍入到最近值，恰好在中点时选择尾数末位为偶数的一侧。乘后相加会舍入两次。不能对浮点数取余或做位运算。
- 正零和负零比较相等。非零有限数除以零得到相应符号的无穷大。零除以零或负数开平方得到 NaN。只要有一个操作数是 NaN，`!=` 为真，其他比较均为假。可以用 `x != x` 判断 NaN。
- `f64_bits` 和 `f64_from_bits` 保留所有位。取负只翻转符号位。算术产生的 NaN 统一使用 `0x7ff8000000000000`。打印和解析 NaN 文本不保证保留原始位模式。
- `to_f64` 可能损失大整数的低位。只有 −2⁶³ ≤ x < 2⁶³ 时 `to_i64(x)` 才能成功，否则程序报错退出。可用[颜色通道示例](../examples/proofs/color.gd)学习如何提前证明这项条件。

## 函数与控制流

可执行入口为 `fn main()` 或 `fn main() -> i64`，不接受参数。省略返回值时成功退出码为 0，整数返回值的低 8 位是进程退出码。程序参数通过 `argc()`、`arg(i)` 读取。函数可以前向调用或互相递归。有返回类型的函数不能沿着可继续执行的路径走到末尾。`if` 条件为字面量 `true` 或 `false` 时，只有实际选中的分支影响返回和循环退出的判断，两个分支仍然都要通过类型检查。

```gordon
fn first_positive(values: vec) -> i64 {
    for i in 0..len(values) {
        if values[i] <= 0 {
            continue;
        }
        return i;
    }
    return -1;
}
```

`if` 后可写 `else if`、`else`。`while` 每轮先判断条件。`for i in lo..hi` 只在进入循环前按顺序计算一次两端，按升序每次加一，`lo >= hi` 时执行零次，不会在最大整数处回绕。`break` 退出最内层循环，`continue` 进入下一轮。`return` 退出当前函数。

## 调用 C 函数

```gordon
extern "C" fn calibrate(samples: str, values: vecf, gain: f64, offset: f64) -> f64;
```

`extern "C" fn` 以分号结束，实现在外部文件中。参数可以是 `i64`、`u64`、`f64`、`str` 和四种数组，返回类型限于 `i64`、`u64`、`f64`、`void`。字符串只读，数组允许写回。导入函数不能是纯函数，不能出现在契约和量词中。见[可运行示例与借用规则](extern.md)。

## 纯函数

同一个判断要在程序和契约里重复使用时，可以定义 `pure fn`。例如[十进制首位](../examples/proofs/pure.gd)先给单个数字的判断取名，再用它约束整个字符串。

```gordon
pure fn is_digit(b: i64) -> bool {
    return b >= '0' && b <= '9';
}

pure fn is_decimal(s: str) -> bool {
    return len(s) != 0 && forall(i in 0..len(s), is_digit(s[i]));
}
```

调用 `is_decimal("314")` 得到 `true`，空串和 `"3.14"` 都得到 `false`。可在函数前写 `requires is_decimal(s);`，验证器会使用这个定义证明后续读取 `s[0]` 是安全的。普通构建也执行这条前置条件。如果条件只供证明，可以写 `ghost requires is_decimal(s);`。

纯函数的函数体必须只有一条 `return 表达式;`。它可以返回 `bool`、`i64`、`u64`、`f64`、`str`，也可以从实参中选出已有的不可变结构体或枚举。返回类型的任何字段或变体载荷中都不能出现可变数组。表达式可以读取参数、字段、数组元素和常量，也可使用量词、`len`、数值内置函数和其他纯函数。禁止读取可变全局变量、分配、构造、I/O 和直接或间接递归。纯函数本身不带契约，支持命名空间、泛型和类型推断。数组内容有变化时，下次调用会读到新值。

`pure` 只限制函数体。普通调用位置的实参仍按从左到右的顺序各求值一次。纯函数中的下标、除法和转换也可能失败，使用 `gordon verify` 会检查它的定义对任意合法参数都安全。读取可能为空的数组时，可先用 `len(a) > 0 && ...` 保护下标。

## 条件表达式

`if` 可以直接产生一个值。条件必须是 `bool`，两个分支的类型必须相同且不能是 `void`。每个分支里写一个表达式，末尾不加分号。可以用 `else if` 串联条件，最后必须有 `else`。原有的 `if` 语句仍可省略 `else`。

```gd
pure fn divide_or(x: i64, d: i64, fallback: i64) -> i64 {
    return if d == 0 { fallback } else { x / d };
}
```

条件只求值一次，随后只执行选中的分支。上例在 `d == 0` 时不会执行除法。编译时检查两个分支的类型和可用操作，即使条件是常量。若选中的是数组、结构体或字符串，结果保留原来的引用。整个表达式可以继续取下标、访问字段或参与运算。

## 结构体、枚举和分支

结构体用声明顺序构造。字段不可重新赋值，字段中引用的缓冲区或向量可以修改。即使字段完全相同，不同名字的结构体也不能互换。

枚举值只属于其中一种变体。无载荷的变体构造时仍要写括号，匹配时可省略。所有变体名都在顶层命名空间。每个 `match` 只计算一次被匹配的表达式。列出的变体不能重复，绑定的名字个数必须与载荷个数一致。可以列出全部变体，也可以在最后写 `else => { ... }` 处理其余变体。`else` 不绑定载荷。如果已列出全部变体，再写 `else` 会报错。

比较两个相同类型的结构体时，`==` 按声明顺序比较字段，遇到第一个差异就返回 `false`。枚举先比较变体，再比较该变体的载荷。`!=` 取相反结果。两侧表达式从左到右各求值一次。即使两边是同一个值，只要参与比较的字段含 NaN，`==` 也会返回 `false`。递归类型、可变数组，以及任一字段或变体中含有可变数组的类型不能直接比较。

```gordon
struct Point { x: i64, y: i64 }
enum Position { Unknown, Known(Point) }

fn horizontal(p: Position) -> i64 {
    match p {
        Unknown => { return 0; }
        Known(point) => { return point.x; }
    }
}

fn main() {
    let pos = Known(Point(7, 9));
    assert(pos == Known(Point(7, 9)) && pos != Unknown());
    println(horizontal(pos));
}
```

### 用 match 求值

在表达式里使用 `match` 时，每个分支的大括号里写一个表达式，末尾不加分号。分支之间可用逗号分隔。所有分支都要返回同一种非 `void` 类型。编译器也会检查运行时不会选中的分支。每次只计算一次匹配对象，只执行选中的表达式。模式绑定只在当前分支有效。

```gordon
enum Span { Empty, Width(i64) }

pure fn width(s: Span) -> i64 {
    return match s {
        Width(n) => { n },
        else => { 0 }
    };
}
```

以 `match` 开头的语句仍在各分支执行语句块。在 `let`、`return`、函数实参、量词或契约中可以直接使用值形式。需要在语句左侧选择一个数组再写入时，写成 `(match s { ... })[i] = value;`。纯函数和契约里的分支同样遵守[纯度限制](#纯函数)。完整的[区间长度示例](../examples/proofs/interval.gd)用 `ensures match result` 描述返回的每种情况。

### 按变体解包

只关心一个变体时，可以用 `if let`。需要沿着成功路径继续计算时，用 `let … else`。下面两种写法都只计算一次输入。

```gordon
enum Read { Item(i64, i64), End }

fn report(item: Read) {
    if let Item(value, _) = item {
        println(value);
    } else {
        println("end");
    }
}

fn next_position(item: Read) -> i64 {
    let Item(_, after) = item else { return -1; };
    return after;
}
```

- `if let` 的绑定只在成功分支可见。可以省略 `else`，也能接 `else if let`。只有前面的匹配失败，才会计算下一条分支的输入。
- `let … else { … };` 的绑定在当前块剩余部分可见。失败分支必须退出当前路径，例如 `return`、循环内的 `break` 或 `continue`、调用 `panic` 或 `exit`，也可以进入没有出口的 `while true`。如果失败分支可能继续往下走，编译时会报错。无载荷的变体在这里需要括号，例如 `let End() = item else { return; };`。普通的 `let end = item;` 会绑定整个值。
- `while let Item(value, after) = read_at(data, i) { … }` 在每次迭代前重新计算输入，匹配失败时退出。最后一次调用发生的修改仍然有效。`continue` 返回到循环头。循环不变式和递减度量在计算输入前检查，只能使用循环头可见的名字。
- 以上三种都是语句，只支持一层变体模式。`match` 和这三种模式都能用多个 `_` 跳过不需要的载荷。`_` 不引入绑定，外层同名变量仍可见。其余名字不可重复，也不能和可见局部变量重名。匹配单变体枚举时，显式 `else` 不可达，编译器会报错。

[完整例子](../examples/proofs/bindings.gd)用这三种写法找出向量中第一个非零元素，证明成功时更早的元素全为零，失败时整个向量为零。

```sh
bin/gordon verify examples/proofs/bindings.gd --total
bin/gordon run examples/proofs/bindings.gd
```

## 泛型

当几种类型都要执行同一个操作时，可以用一个名字代表将来要填入的类型。声明把类型参数放在名字后的方括号中。调用时，编译器可以从实参和已知的结果类型推断类型。下面两次调用中，`T` 分别代表整数和字符串。

```gordon
fn choose[T](first: bool, a: T, b: T) -> T {
    if first {
        return a;
    }
    return b;
}

fn main() {
    println(choose(true, 42, 0));
    println(choose[str](false, "left", "right"));
}
```

`choose(true, 42, 0)` 和 `choose[i64](true, 42, 0)` 使用同一个函数实例。`choose(true, 42, "no")` 会报错，两个 `T` 必须一致。

函数、结构体和枚举可以有多个类型参数。`Pair("apples", 12)` 推断出 `Pair[str, i64]`。把这对值再传给 `Some`，接收 `Maybe[Pair[A, B]]` 的函数就能推断 `A` 和 `B`。模式匹配从被匹配的枚举取得类型，分支里写 `Some(value)` 和 `None`。

变体 `None` 没有载荷。标注了结果类型时，可以直接写 `None()`。下面的 `empty()` 也没有实参，编译器从 `saved` 的类型得知它需要返回 `Maybe[str]`。

```gordon
enum Maybe[T] { Some(T), None }

fn empty[T]() -> Maybe[T] {
    return None();
}

fn main() {
    let saved: Maybe[str] = empty();
    let n = if true { Some(42) } else { None() };
    println(match n { Some(x) => { x }, None => { 0 } });
}
```

- `let`、`var` 的类型标注、赋值目标、函数返回类型和已确定的形参类型都会提供提示。`if` 和 `match` 会把外层提示传到每个结果分支。提示不会转换类型，`let n: Maybe[i64] = Some(true);` 会报错。
- 在同一次调用里，多个实参可以互相提供类型。假设函数签名为 `value_or[T](v: Maybe[T], fallback: T) -> T`，则 `value_or(None(), 42)` 中的 `42` 确定了 `T` 为 `i64`。返回类型只确定部分参数时，也可以用实参补全其余参数。
- `if` 和 `match` 的不同结果分支可以合起来确定类型。上例中 `Some(42)` 使另一侧的 `None()` 成为 `Maybe[i64]`。若有 `enum Reply[T, E] { Ok(T), Err(E) }`，表达式 `if ready { Ok(1) } else { Err("busy") }` 的两个分支各确定一个参数，结果为 `Reply[i64, str]`。
- 算术和按位运算符、旋转与重排函数的操作数与结果同型。三个位计数函数固定返回 `i64`，它们的返回上下文无法确定输入类型。比较运算的两侧互相约束，例如 `None() == Some(1)`。比较的 `bool` 结果无法确定操作数的类型。`checked_*` 和 `*_fits` 的实参也必须同型。类型检查保持运行时从左到右的求值顺序，分支仍只执行选中的一侧。
- 类型推断只使用当前表达式及其上下文。`let n = None();` 和 `None() == None()` 仍然缺少信息。可以标注 `let n: Maybe[i64] = None();` 或显式调用 `None[i64]()`。后续语句、泛型函数体和 `fold_left` 的步进表达式都不会用来补全缺失的类型。

[跨文件项目](../examples/generics)把这三种声明组合使用，`demo::Maybe[demo::Pair[str, i64]]` 表示可能缺少的一对值。在仓库根目录运行下面的命令。

```sh
(cd examples/generics && ../../bin/gordon run --locked)
bin/gordon verify examples/generics --function 'demo::flip[str,i64]' --total
```

- `Pair[str, i64]` 和 `Pair[i64, str]` 是不同类型。调用时要么省略所有方括号内的类型，要么完整写出。类型标注中的泛型必须带齐类型实参。类型参数只能填类型，不能传值或传 `void`。
- 编译器解析所有模板，检查类型名和泛型实参数量。对类型参数的具体操作、返回值和契约在用到该组合时检查。例如使用 `a == b` 的模板可以传入两个字符串或两个 `Point`，传入两个 `buf` 会报错。只声明模板不会自动验证所有可能的类型。
- 同一批文件中，相同的声明和类型组合只展开一次。运行时无需传类型信息。可递归使用同一个具体版本。若不断套入新类型，例如从 `f[T]` 递归调用 `f[Box[T]]`，展开深度超过 64 层会报错。单个展开名上限是 65,535 字节。
- `gordon doc` 展示原始模板。`gordon verify` 只证明报告中列出的具体函数。使用 `--function demo::value_or` 检查当前程序中该函数的所有具体实例。只检查其中一个时，使用不带空格的具体名称并用引号保护方括号。数组写权限、区域和验证类型限制同样适用于展开后的函数。

## 不用 GC 的内存管理

Gordon 没有垃圾回收器。标量直接复制，字符串、数组和结构体通过引用传递。要明确规定一批临时对象最多存活多久，可以把一次处理放进 `arena`。退出这个块会统一回收块内的分配，包括被调用函数产生的对象。

在 Linux x86-64 直出后端上，编译器可以把不会逃逸的小结构体、枚举和已知长度的小数组放到栈上。在能排除引用逃逸的情况下，它还会在每轮循环结束或函数返回时回收一批临时对象。其他分配留到外层 `arena` 结束，最晚留到进程退出。需要限制内存上界时仍推荐显式标出区域。

```gordon
fn main() {
    var bytes = 0;
    for i in 0..1000 {
        arena {
            let line = concat("item ", str_int(i));
            bytes = bytes + len(line);
        }
    }
    println(bytes);
}
```

在 `arena` 内可以将标量写回外层，也可以修改外层数组的整数元素。编译器拒绝在块内返回引用、给外层变量赋引用，或调用可能把引用存到全局的函数。检查偏保守，即使引用来自某个长寿命对象也可能被拒绝。正常离开、`break`、`continue` 和 `return` 都会回收离开的区域。更多细节见[原生运行时](runtime.md)。

## 契约

```gordon
fn successor(x: i64) -> i64
    requires x < 9223372036854775807;
    ensures result > x;
{
    return x + 1;
}
```

`requires` 约束调用参数，`ensures` 约束每次正常返回的结果，`result` 在后置条件中代表返回值。契约可以使用[纯函数](#纯函数)、`len`、`i64` 和 `u64` 位转换、`checked_*` 和 `*_fits` 整数运算、`sqrt`、`to_i64`、`to_f64`、`f64_bits` 和 `f64_from_bits`。下文介绍 `old`、量词与排列关系的使用范围。可以在函数体中用 `assert` 检查中间结果。

如果一个条件只供静态证明使用，可以在 `requires`、`ensures` 或 `invariant` 前加 `ghost`。例如 [vec_clone](../std/src/vec.gd) 用 `ghost ensures forall(k in 0..len(values), result[k] == values[k]);` 说明每项都被复制。编译器照常检查类型，`gordon verify` 必须证明它。普通构建不会执行这条条件。只在 `ghost` 中使用 `old` 也无需分配快照。函数体内可以用 `ghost let total = a + b;` 记录中间值，用 `ghost assert(a + b == total);` 检查后续更新保持了这个和。两条语句都只参与证明，绑定也只能在证明表达式中使用。需要在未经验证的程序中拦截错误输入时，请保留普通 `requires`。参见[只用于证明的契约](verification.md#只用于证明的契约)。

`forall(i in lo..hi, 条件)` 判断每个下标是否都满足条件，`exists` 判断是否至少有一个满足。两端从左到右各求值一次，范围左闭右开，按有符号整数递增。空区间和逆序区间的 `forall` 为真、`exists` 为假。运行时遇到第一个决定结果的下标就结束。变量只在条件中可见，不能命名为 `result`。量词可以嵌套，也可用在契约外的函数体中，仍受调用限制。示例见[查找首个负数](../examples/proofs/quantified.gd)。

`count_if(i in lo..hi, 条件)` 按相同的范围规则统计满足条件的下标个数，返回 `i64`。空区间返回 0。它要检查区间内的每一个下标，内部的 `&&` 和 `||` 仍然短路。计数按 64 位回绕，所以从最小整数到最大整数（不含）全都匹配时，返回 −1。下面的表达式返回 2。

```gordon
let text_bytes = "a\nb\n";
let lines = count_if(i in 0..len(text_bytes), text_bytes[i] == '\n');
```

### 顺序累积

`fold_left(i in lo..hi, acc = seed, step)` 从初值 `seed` 开始，对每个下标依次计算 `step`，前一步的结果作为下一步的 `acc`。先从左到右各计算一次 `lo`、`hi` 和 `seed`。若 `lo >= hi`，直接返回 `seed`。范围的两端和下标都是 `i64`。初值决定累积值的类型，可以是 `i64`、`u64`、`f64` 或 `bool`，单步结果和最终结果都必须与它同型。浮点数按下标顺序逐步舍入。布尔累积也逐项计算，若希望命中后就停止，可用 `exists` 或 `forall`。下标和累积值是只在 `step` 中可见的只读变量，名称不能重复、遮蔽外层局部变量或使用 `result`。表达式中的调用限制与量词一致。

```gordon
let digits = "123";
let value = fold_left(k in 0..len(digits), n = 0, n * 10 + (digits[k] - '0'));
assert(value == 123);

let bytes = "\x80\x01";
let word = fold_left(i in 0..len(bytes), n = 0u64, (n << 8u64) | u64(bytes[i]));
assert(word == 32769u64);
```

运行时可以嵌套这些表达式。静态验证支持在单层 `forall` 或 `exists` 的条件中使用 `count_if`，计数范围和条件均可引用外层下标。更深层的条件、计数条件和累积步骤仍不能嵌入计数。静态验证也不支持在这些条件或步骤中嵌入 `fold_left`。可运行的证明见[精确行数统计](../examples/proofs/line_count.gd)与[带初值求和](../examples/proofs/sum.gd)。

每个函数可以写一条 `modifies`，用逗号列出允许修改的参数，例如 `modifies a, b;`。每个名字只写一次。参数可以是 `buf`、`vec32`、`vec`、`vecf`，也可以是一层直接含有数组的结构体，其余字段限于整数、浮点数、布尔值和字符串。

后置条件和循环不变式中的 `old(a)[i]` 读取这次函数入口的值。下标 `i` 在检查时求值。例如[栈示例](../examples/proofs/stack.gd)中的 `old(s).size[0]` 表示调用前的栈大小。普通构建会检查可写参数中的各数组彼此独立，也不与其他参数及它们的直接字段共享，静态验证还会检查写权限。函数可以同时返回值，后置条件中可一起约束 `result`、更新后的数组和入口快照。只写 `modifies` 不会自动证明其他元素不变，需显式声明要保留的内容。

```gordon
fn clear_first(a: vec)
    requires len(a) > 0;
    modifies a;
    ensures a[0] == 0;
    ensures forall(i in 1..len(a), a[i] == old(a)[i]);
{
    a[0] = 0;
}
```

同时修改两列数据时，`old(a)` 和 `old(b)` 分别指向本次调用开始时两列的内容。[交换前缀](../examples/proofs/swap_prefix.gd)用这两个快照证明交换结果和未改动的尾部。

`while` 和 `for` 均可声明多条 `invariant` 和一条 `decreases`。第一次判断条件前和每次回到循环头时都检查不变式。进入循环体时度量必须非负，正常回到循环头或执行 `continue` 时必须严格变小。`break` 和 `return` 没有回边。

`for` 的下标在区间两端求值完成后才进入作用域。循环头的契约里，它表示下一次要处理的位置。循环体里，它是本轮固定的下标。正常遍历非空区间时，最后一次不变式检查会看到右端点。若区间为空，只用左端点检查一次。可直接利用这个含义表达“已处理过的部分”，例如下面的计数上界。

```gordon
var count = 0;
for i in 0..len(data)
    invariant count >= 0 && count <= i;
{
    if data[i] == '\n' {
        count = count + 1;
    }
}
```

`for` 的终止性由区间推进保证，无需另写 `decreases`。如果显式写了递减度量，编译器和验证器都会检查它。

函数上的 `decreases` 在入口求值一次，结果必须是非负 `i64`。在[直接递归](../examples/proofs/recursion.gd)或[互相递归](../examples/proofs/mutual.gd)中，当调用双方都写了 `decreases`，且沿调用关系能从被调函数回到调用者时，被调函数的新度量必须严格小于调用者的入口值。普通构建遇到没有度量的函数会跳过该条边的比较，仍检查有度量的入口。静态验证要求递归环中每个函数都声明度量。不同递归环之间的单向调用不比较度量。

普通构建保留运行时检查。循环每次回边都检查整个前缀时，总成本可能达到平方级。`gordon verify -o 文件 --erase-contracts` 可在证明通过后去掉纯契约，详见[验证指南](verification.md)。

仅用于静态证明的 [`permutation(a, b)`](verification.md#元素出现次数) 判断两个同类型数组的元素及其出现次数是否一致。它在 `ghost` 契约中使用，不能嵌在量词中。浮点数组按存储位模式比较。

## 内置函数

| 调用 | 可观察行为 |
| --- | --- |
| `print(x)`、`println(x)` | 输出一个 `i64`、`u64`、浮点数、布尔值或字节串，后者补一个 LF |
| `eprint(x)`、`eprintln(x)` | 同上，写到标准错误 |
| `assert(ok)`、`panic(message)`、`exit(code)` | 断言失败或主动报错时以 101 退出，`exit` 使用指定退出码 |
| `argc()`、`arg(i)` | 参数个数含程序自身，`arg(0)` 为启动路径参数 |
| `monotonic_ns()` | 返回单调时钟的 `i64` 纳秒读数。用两次读数之差测量经过的时间，连续读数允许相等。不能用于日期换算或契约证明 |
| `read_file(path)`、`read_stdin()` | 读至 EOF，返回完整 `str` |
| `write_file(path, data)`、`write_exe(path, data)` | 前者直接写入，后者以可执行模式创建临时文件并替换目标。WASI Preview 1 上 `write_exe` 报写入失败，Windows 上替换运行中的程序可能受系统锁限制 |
| `same_file(a, b)` | 两个路径指向同一文件时为真，无法取得文件信息时为假 |
| `buf(n)`、`vec32(n)`、`vec(n)`、`vecf(n)`、`len(data)` | 创建容器，或读取字节串、缓冲区及向量的长度 |
| `text(data, n)` | 复制缓冲区前 n 个字节为不可变的 `str` |
| `slice(s, lo, hi)`、`concat(a, b)` | 复制半开区间或拼接两个字符串 |
| `i64(x)`、`u64(n)` | 分别把 `u64` 按原位模式解释为 `i64`，或把 `i64` 解释为 `u64` |
| [位计数与重排](#位计数与重排) | 统计置位和连续零位，按字节或位翻转，循环移位 |
| `to_f64(n)`、`to_i64(x)`、`sqrt(x)` | `i64` 转浮点、浮点转 `i64`、求平方根 |
| `f64_bits(x)`、`f64_from_bits(n)` | 在 `f64` 和 `i64` 间按位转换 |
| `str_float(x)`、`parse_float(s)` | 输出能回读同一有限值的最短有效数字。解析接受可选的单个正负号、十进制整数或浮点数，也接受 `inf`、`nan`，不允许空白。无效或溢出的十进制输入会终止程序 |
| `str_uint(n)`、`parse_uint(s)` | `u64` 转十进制或严格解析。允许一个可选的 `+` 和至少一位 ASCII 数字。负号、空白、分隔符和溢出会终止程序。要处理错误可用 [`std::parse_u64`](stdlib.md#整数) |
| `str_int(n)`、`parse_int(s)` | `i64` 转十进制或严格解析。解析只允许可选负号及至少一位数字，格式错误或溢出会终止程序。处理用户输入推荐标准库的 `int_parse` |

运行时错误会向标准错误输出原因，并以状态 101 退出。编译器的 `路径:行:列` 从 1 开始，列按 UTF-8 字节计算。编辑器通过 LSP 将位置转换为 UTF-16 单位。
