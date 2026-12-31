# Gordon 标准库

`std` 是仓库里的本地库包。应用只需在自己的 `gordon.toml` 中声明依赖。下面的相对路径适用于 `examples/wordcount`、`examples/stats` 和 `examples/frequencies`。

```toml
[dependencies]
std = { path = "../../std" }
```

路径从声明依赖的包目录算起。编译器将应用和依赖放在同一个命名空间中，可以直接调用 `int_parse`、`str_trim`、`vec_sort` 等函数。请避免重复定义同名符号，可给自己的定义添加 `myapp::` 前缀。处理 Unicode 文本时请参考[UTF-8 校验、解码和编码](utf8.md)。运行示例时进入包目录，单独编译 `src/main.gd` 不会带上依赖。

## 运行示例

以下命令从仓库根目录执行，假设已构建 `bin/gordon` 和 `bin/gordonc`。

```sh
export PATH="$PWD/bin:$PATH"
(cd std && gordon test)
gordon doc std
```

### 统计换行、单词和字节

```sh
printf 'hello 世界\nlast' | (cd examples/wordcount && gordon run)
# 1 3 17
(cd examples/wordcount && gordon run -- ../../README.md)
```

`wordcount` 接受一个文件路径。省略路径或传入 `-` 时读取标准输入。三列依次为 LF 的个数、用 ASCII 空白分隔的非空词段数和字节数。末尾没有 LF 的一行不会增加第一列。这里的“世界”在 UTF-8 中占六个字节，算一个词段。

### 计算整数的中位数

```sh
printf '%s\n' '6 -4 0 -1' | (cd examples/stats && gordon run)
# count 4
# min -4
# max 6
# median -0.5
```

`stats` 从标准输入读取以 ASCII 空白分隔的十进制整数。偶数个样本取中间两数的精确平均值，即使这两个数相加会溢出也能输出正确的整数或半整数。空输入、全空白、非法整数或越界整数会向标准错误报告并返回 1。对于非法或越界的词段，错误位置是该词段首字节从零开始的偏移。

### 按首次出现的顺序统计整数频次

```sh
printf '%s\n' '7 -2 7 0 +7 -02' | (cd examples/frequencies && gordon run)
# 7 3
# -2 2
# 0 1
```

`frequencies` 从标准输入读取整数，分隔规则与 `stats` 相同。每行输出一个整数和出现次数。`+7` 和 `7` 算同一个数。空输入或全空白不输出任何内容。遇到非法或越界整数时，程序向标准错误报告首个出错词段的起始字节偏移，返回 1，不输出部分结果。

三个程序遇到多余参数时均返回 2。默认优化下，`wordcount` 分块读取文件或标准输入，`stats` 和 `frequencies` 读入完整输入。`stats` 为每个整数分配一个向量元素。`frequencies` 先统计词段数，用它作为不同整数个数的上界，一次建好计数映射和记录首次出现顺序的队列。两个整数示例都在每轮循环结束时释放切片和解析结果。

## 可选值和错误处理

`std::Option[T]` 表示值可能缺失，`std::Some(value)` 和 `std::None()` 分别表示有值和无值。需要保留失败原因时，用 `std::Result[T, E]`，其中 `std::Ok(value)` 携带成功值，`std::Err(error)` 携带错误。类型、变体和函数都带 `std::` 前缀，应用可以继续使用自己的 `Option`、`Ok` 等短名。

| 操作 | 约定 |
| --- | --- |
| `std::is_some(x)`、`std::is_none(x)` | 分别判断可选值是否存在、是否缺失 |
| `std::value_or(x, fallback)` | 取出 `Some` 的值，遇到 `None` 时返回 `fallback` |
| `std::is_ok(r)`、`std::is_err(r)` | 分别判断操作是否成功、是否失败 |
| `std::ok_or(r, fallback)` | 取出 `Ok` 的值，遇到 `Err` 时返回 `fallback` |
| `std::err_or(r, fallback)` | 取出 `Err` 的错误，遇到 `Ok` 时返回 `fallback` |

例如，读取重试次数时，配置缺失就采用默认值 3，显式填写的 0 表示不重试，读取失败则保留错误。用 `std::Result[std::Option[i64], str]` 区分这三种情况。

```gordon
fn retries(setting: std::Result[std::Option[i64], str]) -> std::Result[i64, str]
    ensures match setting {
        std::Ok(n) => { std::is_ok(result) && std::ok_or(result, 0) == std::value_or(n, 3) },
        std::Err(e) => { std::is_err(result) && std::err_or(result, "") == e }
    };
{
    return match setting {
        std::Ok(count) => { std::Ok(std::value_or(count, 3)) },
        std::Err(error) => { std::Err(error) }
    };
}

fn main() {
    let missing = retries(std::Ok(std::None()));
    let disabled = retries(std::Ok(std::Some(0)));
    let failed = retries(std::Err("invalid count"));
    assert(std::ok_or(missing, -1) == 3);
    assert(std::ok_or(disabled, -1) == 0);
    assert(std::is_err(failed) && std::err_or(failed, "") == "invalid count");
}
```

上例中，编译器根据 `retries` 的形参和返回类型推断各构造器的类型实参。缺少上下文时写全类型实参，例如 `std::None[i64]()`、`std::Ok[i64, str](0)` 和 `std::Err[i64, str]("invalid")`。

表中的查询和回退函数都是[纯函数](language.md#纯函数)，可用于契约。上例的 `ensures` 保证成功时只对缺失值应用默认值，失败时原样返回错误。三个回退函数可以返回标量、字符串和没有可变数组的结构体或枚举。例如 `std::ok_or(setting, std::Some(7))` 会保留 `Ok(None())` 中的空值，仅在失败时使用 `Some(7)`。调用时两个实参都会求值。需要取出含可变数组的载荷或只在特定分支计算默认值时，请使用 [`match` 表达式](language.md#用-match-求值)。[验证器](verification.md#结构体枚举与区域)不支持载荷中含可变数组的枚举。

## 整数

- `I64_MIN` 和 `I64_MAX` 是有符号 64 位整数的上下界。
- `int_min(a, b)` 和 `int_max(a, b)` 分别取较小值和较大值。`int_clamp(x, lo, hi)` 将值限制在闭区间内，要求 `lo <= hi`。
- `int_midpoint(a, b)` 求数学平均值并向下取整，避免中间加法溢出。例如 `int_midpoint(-3, 0)` 返回 `-2`。
- `int_parse(s)` 接受可选的单个正负号和至少一位 ASCII 十进制数字，允许前导零。它检查完整输入和数值范围，拒绝空白、分隔符、进制前缀和多余字节。失败时返回 `IntResult(false, 0)`，请用 `ok` 区分失败和有效的零。

```gordon
let n = int_parse(str_trim(" +042\n"));
assert(n.ok && n.value == 42);
```

需要区分失败原因时，调用 `std::parse_i64(s)`。它和 `int_parse` 接受相同的输入，返回 `std::Result[i64, std::ParseIntError]`。**格式错误优先**。例如，`9223372036854775808` 是合法十进制数，但超出范围，返回 `std::Err(std::IntOutOfRange())`。末尾再加一个 `x`，整个字符串就不符合十进制格式，返回 `std::Err(std::InvalidIntFormat())`。

对于无符号数，`std::parse_u64(s)` 返回 `std::Result[u64, std::ParseIntError]`。允许一个可选的 `+` 和至少一位 ASCII 数字，前导零的个数不限。`-0`、空白和下划线都属于格式错误。全串格式正确但数值大于 `18446744073709551615` 才返回 `std::IntOutOfRange`。若只需输出，直接把 `u64` 交给 `println` 或用 `str_uint` 得到字节串。

下面的程序读取一个命令行参数。输入 `+0042` 时输出 `42`，解析失败时向标准错误写出具体原因。

```gordon
fn main() -> i64 {
    if argc() != 2 {
        eprintln("请传入一个整数");
        return 2;
    }
    match std::parse_i64(arg(1)) {
        std::Ok(n) => {
            println(n);
            return 0;
        }
        std::Err(error) => {
            match error {
                std::InvalidIntFormat => {
                    eprintln("请输入十进制整数");
                }
                std::IntOutOfRange => {
                    eprintln("整数超出 i64 范围");
                }
            }
            return 1;
        }
    }
}
```

## 字符串和字节

字符串可以包含零字节。长度和位置均按字节计算，起始位置 `start` 必须满足 `0 <= start <= len(s)`。切片的右端点不包含在结果中。违反 `requires` 前置条件会触发运行时契约错误。

| 操作 | 约定 |
| --- | --- |
| `ascii_space(b)` | 识别空格、水平制表、换行、垂直制表、换页、回车 |
| `ascii_digit(b)`、`ascii_hex_value(b)` | 前者判断十进制数字，后者将十六进制数字转换为 0 到 15，其他输入返回 -1 |
| `ascii_lower(b)`、`str_ascii_lower(s)` | 仅将 ASCII 大写字母转成小写，其余字节保持原样 |
| `str_skip_space(s, start)`、`str_word_end(s, start)` | 从指定位置起分别找首个非空白字节、首个空白字节，找不到时返回 `len(s)` |
| `str_trim(s)`、`str_word_count(s)` | 去掉首尾 ASCII 空白、统计连续非空白词段，两者都按上述空白规则处理 |
| `str_count_byte(s, b)` | 统计指定字节出现的次数，要求 `0 <= b <= 255`，结果等于 `count_if(i in 0..len(s), s[i] == b)` |
| `str_match_at(s, needle, start)` | 判断指定位置是否完整匹配，余下字节不足时返回 `false` |
| `str_starts_with(s, prefix)`、`str_ends_with(s, suffix)` | 判断前缀和后缀，空串总能匹配 |
| `str_find(s, needle, start)` | 从指定位置起找首次匹配，找不到返回 -1，空串返回 `start` |

连续分词时，每轮先跳过空白，再取出一个非空词段。

```gordon
let data = "  one\ttwo ";
var start = str_skip_space(data, 0);
while start < len(data) {
    let end = str_word_end(data, start);
    println(slice(data, start, end));
    start = str_skip_space(data, end);
}
```

`buf_append(dst, used, s)` 从 `used` 开始写入全部字节，返回下一次写入的偏移。调用前须保证偏移在缓冲区范围内，剩余空间能容纳完整的 `s`。内置函数 `text` 复制已写入的前缀，之后修改缓冲区不会影响这份字符串。

```gordon
let dst = buf(8);
var used = buf_append(dst, 0, "id=");
used = buf_append(dst, used, str_int(42));
assert(text(dst, used) == "id=42");
```

`bytes_hex(s)` 把每个字节编码为两位小写十六进制数字，输入长度至多为 `(I64_MAX - 4135) / 2`，给分配元数据、对齐和页取整留出空间。`bytes_unhex(s)` 接受偶数位大小写十六进制数字，包括空串，不接受分隔符或前缀。成功时 `BytesResult.value` 是解码后的字节串，失败时 `ok` 为 `false` 且 `value` 为空串。

## 十进制格式化和固定容量写入器

`int_format(value: i64) -> str` 返回 1 到 20 个 ASCII 字节。零写成 `"0"`，负数带一个减号，正数不带加号，数字没有前导零。支持从 `I64_MIN` 到 `I64_MAX` 的全部整数。输出格式与内置的 `str_int` 相同。当前验证器尚未支持 `str_int`，需要通过 `gordon verify` 的代码可以调用 `int_format`。

拼接多段内容时，先用 `writer(capacity)` 创建一个空的 `Writer`。容量以字节计，要求 `0 <= capacity <= I64_MAX - 4135`。所有追加操作成功时返回 `true`。如果剩余空间不足，返回 `false`，长度和整个缓冲区（含未写入尾部）都保持原样。每次调用独立生效，后续失败会保留之前成功写入的内容。

| 操作 | 约定 |
| --- | --- |
| `writer_append(w, s)` | 追加字符串的全部字节，保留内嵌的零字节。空串总能成功 |
| `writer_append_line(w, s)` | 原子追加字符串的全部字节及一个 LF，空间不足时返回 `false` 且不修改内容 |
| `writer_append_byte(w, b)` | 追加单个字节。若 `b` 超出 0 到 255，返回 `false` 且不修改内容 |
| `writer_append_int(w, value)` | 直接写入与 `int_format(value)` 相同的十进制表示，无需临时字符串 |
| `writer_append_int_line(w, value)` | 原子写入十进制整数及一个 LF，空间不足时返回 `false` 且不修改内容 |
| `writer_size(w)`、`writer_capacity(w)`、`writer_remaining(w)` | 分别返回已写入字节数、总容量和剩余可用字节数 |
| `writer_valid(w)` | 纯谓词，供已验证调用方在辅助函数契约中声明 `Writer` 游标有效（`_writer_valid` 保留为兼容别名） |
| `writer_text(w)` | 将已写入部分复制为独立的不可变字符串，保留写入器的内容和位置 |
| `writer_clear(w)` | 将长度重置为零，保留容量。底层字节不会被擦除 |

```gordon
let w = writer(7);
assert(writer_append(w, "id="));
assert(writer_append_int(w, -42));
assert(!writer_append(w, "!!"));
assert(writer_append_byte(w, 0));
let line = writer_text(w);
writer_clear(w);
assert(writer_append_int(w, 7));
assert(writer_text(w) == "7");
assert(line == "id=-42\0");
```

构造后，追加和清空都复用原有存储，不分配堆内存。赋值和传参共享缓冲区和位置，请通过上述接口操作。循环中只需短期使用快照时，可以在外层创建写入器，在每轮内层 `arena` 中调用 `writer_text` 并使用结果。

内置 `print`、`println`、`eprint` 和 `eprintln` 始终直接写出，不引入全局静默缓冲，以保持交互提示、管道流式输出以及陷阱、`panic`、`exit` 前输出的即时可见性。需要减少大量多行输出的系统调用开销时，可由调用方显式持有固定容量 `Writer`，在 `arena` 内按需刷出并清空，使单次快照和缓冲区占用均受 `capacity` 限制；若单行本身超过容量，则在刷空当前缓冲后直接回退到 `println`（或 `eprintln`）：

```gordon
fn flush_stdout(w: Writer)
    requires writer_valid(w);
    modifies w;
    ensures writer_valid(w) && w.used[0] == 0;
{
    if writer_size(w) > 0 {
        arena {
            print(writer_text(w));
        }
        writer_clear(w);
    }
}

fn emit_line(w: Writer, line: str)
    requires writer_valid(w);
    modifies w;
    ensures writer_valid(w);
{
    if !writer_append_line(w, line) {
        flush_stdout(w);
        if !writer_append_line(w, line) {
            println(line);
        }
    }
}
```

调用方必须显式管理刷新时机：在调用 `read_stdin` 等待交互输入前、切换到另一输出流（如 `eprintln`/`eprint`）前、调用 `exit` 前、进入可能触发运行时陷阱或 `panic` 的操作前，以及程序正常退出前，均需先调用刷出函数。如果在刷出前发生陷阱或 `panic`，尚停留在 `Writer` 缓冲区内的字节不会自动写出，将随进程异常终止而丢失（而直接调用未缓冲的 `print`/`println`/`eprint`/`eprintln` 会在异常前立即可见）。`Writer` 本身不直接执行 I/O，因此标准库仍可不加 `--allow-io` 通过 `gordon verify std --locked --total`。

`Writer` 主要适用于高频写出大量短行或中等长度行（如整数或数十至数百字节文本），使每次刷出合并多行以减少系统调用。若单行本身达到数 KiB、特别是接近或超过 `capacity / 2` 时，单次刷出几乎无法合并多行，反而会增加拷贝开销；此时应调大 `capacity` 或直接用 `println` 写出（超过 `capacity` 的超长行在刷空缓冲后已直接回退 `println`）。需要静态验证的循环中，建议像上文 `emit_line` 一样把追加与刷出封装进带 `ensures writer_valid(w);` 的小辅助函数，便于验证器保持快速稳定。

验证器证明了追加的成功条件、长度变化、写入区间以外的字节不变，以及字符串、单字节和快照的逐字节复制。整数输出的契约覆盖精确长度、符号、每一位的十进制值和无前导零。验证器从最低位开始，按向零取整的除法核对每次写入的 ASCII 字节。计算始终在非正数范围内进行，因而可以表示 `I64_MIN`。

对任意 `i64` 值 `n`，验证器证明了 `int_parse(int_format(n))` 的 `ok` 为 `true` 且 `value` 等于 `n`，包括 `I64_MIN`。证明同时检查了十进制数字的累积值和末位是否能安全纳入，排除了溢出后回绕到原值的情况。见[任意输入的往返证明](../tests/test_int_contracts.py)和[边界测试](../std/tests/writer.gd)。

## 定宽整数与字节序

解析文件中的整数时，按文件格式选择 `_le`（小端，低位字节在前）或 `_be`（大端，高位字节在前）。两者都允许非对齐偏移，与机器字节序无关。[字节序测试](../std/tests/binary.gd)用 `fold_left` 逐个移入字节，验证两种 64 位无符号读取在任意合法偏移都与这个简单定义一致。

| 字段 | 小端读写 | 大端读写 | 数值类型与范围 |
| --- | --- | --- | --- |
| 2 字节 | `binary::read_u16_le`、`binary::write_u16_le` | `binary::read_u16_be`、`binary::write_u16_be` | `i64`，0 到 65535 |
| 4 字节 | `binary::read_u32_le`、`binary::write_u32_le` | `binary::read_u32_be`、`binary::write_u32_be` | `i64`，0 到 4294967295 |
| 8 字节 | `binary::read_i64_le`、`binary::write_i64_le` | `binary::read_i64_be`、`binary::write_i64_be` | `i64`，−2⁶³ 到 2⁶³−1 |
| 8 字节 | `binary::read_u64_le`、`binary::write_u64_le` | `binary::read_u64_be`、`binary::write_u64_be` | `u64`，0 到 2⁶⁴−1 |

读取函数接受 `(s: str, offset: i64)`，返回表中的数值类型。写入函数依次接受 `dst: buf`、`offset: i64` 和同类型的字段值，只覆盖该字段，返回紧随其后的字节偏移。偏移从零开始。写入 16 位或 32 位无符号字段时，负数或超出上限的值会触发前置条件错误，不会静默截断。写入 64 位字段时保留全部位，例如 `-1` 与 `0xffff_ffff_ffff_ffffu64` 分别经对应类型的写入函数都会得到八个 `0xff`。

读写前须保证字段完整落在输入或缓冲区内，否则会触发前置条件错误。解析可能截断的文件时，先用 `binary::fits(len(s), offset, count)` 检查剩余字节。任一参数为负时返回 `false`。检查使用剩余长度，避免直接计算 `offset + count` 溢出。

```gordon
let dst = buf(7);
dst[0] = 'G';
let next = binary::write_u16_le(dst, 1, 0x1234);
let end = binary::write_u32_be(dst, next, 0x8000_0001);
let data = text(dst, end);
assert(data == "G\x34\x12\x80\0\0\x01");
if binary::fits(len(data), 3, 4) {
    assert(binary::read_u32_be(data, 3) == 0x8000_0001);
}
```

静态契约规定每个字节对字段值的贡献，并保证写入范围外的字节不变。按同一位宽和字节序读回写入的值，结果等于原值，见[往返测试](../std/tests/binary.gd)。

## 整数向量

`vec_sort(values)` 原地按有符号整数升序排列，采用堆排序，时间复杂度为 O(n log n)，额外空间为 O(1)。保留原顺序时先调用 `vec_clone(values)` 创建独立副本。`vec_is_sorted(values)` 检查非递减顺序，空向量和单元素向量均满足要求。

大向量还可以选择 [`vec_radix_sort(values)`](../std/src/radix.gd)。它同样原地按有符号整数升序排列，能处理最小负数、最大正数和重复元素。算法会先检查有序性。长度超过 24 时，先尝试每项最多移动 4 步的插入排序。若仍未完成，就按高位分桶，每个桶重新计算有效位宽，跳过相同的高位。最后的插入排序若有元素要移动超过 24 步，便改用堆排序。最多同时保留 16 层桶表，每层两张表，每张至多 256 个 `i64`。这些表使用局部 `arena`，额外空间与向量长度无关。两种排序都不保证相等元素的相对顺序。

在已排序的向量上，两个查找函数都只需 O(log n) 时间。它们用 [ghost 前置条件](verification.md#只用于证明的契约)声明有序要求，运行时不会先扫描向量检查顺序。验证器证明 `vec_lower_bound` 左侧的值都小于目标值，从返回位置起的值都不小于目标值。`vec_binary_search` 还证明了第一个命中位置以及缺失时的返回值。

- `vec_lower_bound(values, key)` 返回首个大于或等于目标值的下标。若所有元素都较小，返回 `len(values)`。
- `vec_binary_search(values, key)` 返回首个等于目标值的下标，未命中时返回 -1。

单独维护最大堆时，`vec_sift_down(values, root, size)` 在向量前 `size` 个元素中下沉指定节点。要求 `0 <= root < size <= len(values)`，两个子树都已满足最大堆性质。

## 证明标准库的契约和终止性

在仓库根目录运行 `bin/gordon verify std --locked --total -j 4 --timeout-ms 30000`，一次验证整个标准库（当前覆盖 159 个函数：127 个 `verified`、32 个 `checked`；加 `--tests` 覆盖 255 个函数：203 个 `verified`、52 个 `checked`，含 46 个测试入口）。成功表示所有函数在满足前置条件时都能终止，已检查的数组读写、分配大小和除法安全，声明的后置条件成立。`checked` 表示没有需要证明的义务，例如只做标量比较的函数。没有写入契约的性质仍要靠测试检查。

按[验证指南](verification.md)准备好 Z3 共享库，在仓库根目录执行以下命令。`--function` 同时检查入口调用的函数，`--total` 要求它们都能证明终止。每个入口都应显示 `termination proved`。

```sh
for fn in vec_sort vec_radix_sort vec_is_sorted str_word_count str_trim str_ascii_lower \
          str_find str_starts_with str_ends_with; do
    bin/gordon verify std --locked --total --timeout-ms 30000 --function "$fn"
done
```

### 十进制整数

`int::decimal(s)` 只检查可选正负号和至少一位 ASCII 数字的格式。`int::fits(s)` 还要求整个数落在有符号 64 位范围内。这两个纯函数都能直接用于契约。`std::parse_i64(s)` 的契约保证成功当且仅当 `int::fits(s)` 成立。成功值遵循下述累积规则。失败时，`int::decimal(s)` 为真表示超出范围，为假表示格式错误。

验证器证明了对任意字节串，`int_parse(s).ok` 与 `int::fits(s)` 等价。去掉符号和前导零，最多 18 位一定能表示，超过 19 位一定溢出。恰好 19 位时，先比较末位之前的数值和 `922337203685477580`。相等时，正数末位最多为 7，负数末位最多为 8。这解释了为何 `-9223372036854775808` 成功而同样大小的正数失败。

成功时，返回值符合[顺序累积](verification.md#顺序累积)规则。从零开始，对符号后的每个数字依次计算 `n * 10 + (s[k] - '0')`，负数最后取反。这个等式使用 64 位回绕语义。符号、奇偶性和何时恰为零也有独立契约。失败时数值字段为零。见[调用方的证明及边界测试](../tests/test_int_contracts.py)。

### 堆排序

`vec_sort` 和 `vec_sift_down` 都用 `modifies values;` 声明写权限。证明覆盖直接交换元素、经调用更新向量时的访问安全，以及两处调用的下标和堆大小前置条件。下沉时，每次交换都移向下标更大的子节点，`size - i` 严格减小。遇到 `break` 直接退出。建堆和取出堆顶的两个循环分别递减起始下标和堆大小。普通构建每步只检查常数个条件，无需复制向量或扫描整个堆，仍使用 O(1) 额外空间。

`vec_sift_down` 证明了原根值仍在有效范围内，根值不减，根到第一个孩子之前除根以外的各位置、根之前和 `size` 起的后缀都不变。`vec_sift_down` 和 `vec_sort` 还通过 [`permutation`](verification.md#元素出现次数) 证明每个值的出现次数都保持不变。若下沉前下标大于 `root` 的各父节点满足堆序，下沉后从 `root` 开始的各父节点都满足堆序。`vec_sort` 还证明了对任意 `0 <= i <= j < len(values)`，排序后 `values[i] <= values[j]`，所以可以直接调用 `vec_binary_search`。这些性质同时在[标准库测试](../std/tests/vec.gd)中检查具体输入。`vec_is_sorted` 一次遍历只比较相邻元素，证明了返回真当且仅当任意两个按下标先后排列的元素都非递减。调用者可以在 `if vec_is_sorted(values)` 的分支内直接调用 `vec_binary_search`。`vec_clone` 证明了返回向量独立分配、长度相同、每项的值与原向量相同。

### 基数排序

`vec_radix_sort` 的公开契约与 `vec_sort` 一样，保证两两有序、元素有来源且各值的出现次数保持不变。证明覆盖提前返回、短距离移动、分桶后收尾和触及步数上限后的回退。分桶时用 `forall` 和 `count_if` 证明每个桶的计数等于已扫描区间中相应数位的出现次数。分配元素只用交换，因而即使提前停止也保留全部输入值。每次递归至少减少 4 个待处理的位。

证明覆盖公开结果、访问边界、分配大小和终止性。它并未断言分桶结束时每一项都在目标桶内，或每次都能走完快速路径。最终有序性由插入阶段或堆排序保证。最多 16 层及最坏 O(n log n) 的时间估计来自算法分析。

### 计数和查找

`str_skip_space` 与 `str_word_end` 证明扫描到首个不匹配的字节或恰好到达末尾，途中不会跳过更早的停止位置。

设 `n = len(s)`。当某个字节非空白，且在串首或紧跟一个空白字节时，它正好是一个词段的起点。`str_word_count` 证明了返回值等于这些位置的精确个数，也证明了 `0 <= result <= n - n / 2`，即最多有 ⌈n/2⌉ 个词段。这个上界写法避免了 `n + 1` 溢出。计数不变式只参与静态证明，普通构建只扫描一遍。

```gordon
ghost ensures result == count_if(
    k in 0..len(s),
    (k == 0 || ascii_space(s[k - 1])) && !ascii_space(s[k])
);
```

`str_find` 对长度 1、2 的查找串直接走单字节和双字节扫描；更长查找串先直接检查起点 `start`（首尾相符即核验并返回，降低密集早命中开销），其余位置默认用首尾字节筛选候选并逐字节核验。遇到连续密集误匹配或较长前缀误匹配（`mis >= 64`）并越过指数退避窗口时，函数在近端与远端各取 64 字节样本，择优切换内部探针偏移；若持续误匹配且未触发重选，对不少于 3 字节的失配前缀（`mis >= 3` 且 `needle[0]` 与 `needle[mis - 1]` 均不等于失配处文本字节）扫描查找串前缀，确认失配处的文本字节未出现时整段越过不可能匹配的起点。这些启发式只影响排除候选的效率，保留的候选仍逐字节核实，最坏耗时仍与文本长度和查找串长度的乘积成正比。`str_find` 证明了空串返回 `start`。对非空查找串，成功时逐字节匹配，且之前不存在更早的匹配。返回 -1 时，从 `start` 起没有匹配。`str_match_at`、`str_starts_with` 和 `str_ends_with` 证明了完整的逐字节匹配条件。

### 复制字符串

`str_trim` 和 `str_ascii_lower` 要求 `len(s) <= I64_MAX - 4135`，即单个字节序列的分配上限 2⁶³−4136，已给长度字段、对齐、块头和页取整留出空间。验证器允许外部输入长达 `I64_MAX` 字节，因此验证调用者时要先证明输入符合分配上限。

两者证明了访问、切片和分配大小合法且循环终止。`str_trim` 的结果不长于输入，结果为空当且仅当输入全是空白。非空结果两端都不是空白，保留的连续片段逐字节等于结果，片段前后的字节全是空白。`str_ascii_lower` 证明了长度不变、每个大写 ASCII 字母变为相应小写字母、其他字节不变。`buf_append` 证明了写入位置、写入内容、未覆盖区域保持不变和返回的下一位置。`bytes_hex` 证明了结果长度翻倍，`bytes_unhex` 证明了成功时长度减半、失败时结果为空。静态契约还证明了每个编码字符与相应的高位或低位数字一致。解码成功当且仅当输入长度为偶数且全部字符是十六进制数字，输出的每个字节由相应的两位数字组成。证明不保证机器有足够内存。

运行 `gordon verify std --tests --function test_hex_all_bytes --total --locked` 可检查[往返性质](../std/tests/text.gd)。其中 `_hex_roundtrip` 对满足上述长度上限的任意字节串证明，先编码再解码一定成功，且得到原串。测试入口还用从 0 到 255 的连续字节检查开头、结尾、大小写和空串。

## 固定容量的整数容器

`int_map(n)` 和 `int_queue(n)` 创建空容器并预分配全部存储。容量固定，允许为零。构造后，下列操作只读写已有存储，返回整数或布尔值，不再分配堆内存。键、值和队列元素均支持从 `I64_MIN` 到 `I64_MAX` 的所有整数。

验证器证明了容器操作保持长度和容量范围。队列的契约还给出每次操作后的精确状态。入队只写入当前队尾，满时所有槽位和状态都不变。出队返回原队首并前移下标，在末尾回绕，空时返回备用值且状态不变。这些性质对满足前置条件的任意队列状态成立。

映射的契约覆盖初始化时所有槽位为空、查询命中的键值依据、写入成功后的键值和计数变化、删除成功时原键存在且计数减一，以及增删失败时所有槽位和计数不变。查找和删除最多绕表一圈。即使手工构造了没有空槽的表，查找也能返回。若写入成功，紧接着用同一键查找一定命中，并且对任意备用值都读回刚写入的值。覆盖已命中的键一定成功，计数不变，满表也成立。证明覆盖任意碰撞和回绕，使用从该键的散列位置开始、遇到空槽即停止的查找顺序。

一次成功写入至多改变一个槽位。若该槽位原先已被占用，其键必须与写入键相同。因此，写入其他键后，原先能查到的键仍能读回原值。对于容量至少为 2 的空映射，依次写入任意两个不同的键都能成功，大小变为 2。两个键从同一位置开始探测时也成立。

计数为正时，删除能命中的键一定成功。若该键原先只占一个槽位，成功删除后就不再出现。删除不会占用原先的空槽。其他键原有的每个键值对仍存放在某个已占用的槽位中，删除后这些键的每个键值对也都来自原表。[映射有效性](../std/src/collections.gd)要求每个键只占一个槽，从它的散列位置到所在槽的探测路径上没有空槽。空表满足这两个条件。若原表有效，写入后仍有效。若原表还至少有一个空槽，删除后也仍有效，保留下来的每个键仍能查到。手工改写底层数组时需要自己维护这些前提。

[滑动窗口](../std/tests/collections.gd)从七个连续键开始，每轮删除最早的键，添加下一个键，再检查删除结果、大小和全部七个值。可以运行 `gordon verify std --tests --function test_int_map_sliding_window --total --locked --timeout-ms 30000` 验证整个循环。另见[碰撞与覆盖的调用示例](../tests/test_collection_contracts.py)。

### 整数映射 IntMap

| 操作 | 约定 |
| --- | --- |
| `int_map_capacity(m)`、`int_map_size(m)` | 分别返回最多能存放的不同键数和当前键数 |
| `int_map_contains(m, key)` | 键存在时返回 `true` |
| `int_map_get_or(m, key, fallback)` | 键存在时返回对应的值，缺失时返回调用者给定的 `fallback`，不插入键 |
| `int_map_put(m, key, value)` | 插入或更新成功返回 `true`。满表仍可更新已有键，插入新键返回 `false` 且保持原状 |
| `int_map_remove(m, key)` | 删除成功返回 `true` 并腾出一个名额，键缺失时返回 `false` |

如果 `fallback` 本身也可能是有效值，用 `int_map_contains` 区分键缺失和存入该值两种情况。

```gordon
let m = int_map(1);
assert(int_map_put(m, -7, 0));
assert(int_map_contains(m, -7));
assert(!int_map_put(m, 8, 1));
assert(int_map_put(m, -7, int_map_get_or(m, -7, 0) + 1));
assert(int_map_remove(m, -7));
assert(int_map_put(m, 8, 1));
```

映射为 `n` 个键预留 `2 * n + 1` 个槽，每槽有两个整数和一个占用标记字节。碰撞时向后查找，到末尾后从头继续。删除时回移查找路径经过空位的条目，不积累删除标记。在散列均匀时，查找、插入、更新和删除的期望时间为 O(1)，大量键碰撞时最坏为 O(n)。读取容量和大小始终为 O(1)。

### 先进先出队列 IntQueue

队列使用长度为 `n` 的环形向量，所有操作均为 O(1)。

- `int_queue_capacity(q)` 返回容量，`int_queue_size(q)` 返回当前元素个数。
- `int_queue_push(q, value)` 在队尾追加元素，成功返回 `true`。队满时返回 `false`，保留队中所有元素。
- `int_queue_pop_or(q, fallback)` 移除并返回队首元素。队空时返回 `fallback`。需要区分空队列与有效值时，在出队前检查 `int_queue_size(q)`。

### 容量和生命周期

令 `L = INT_COLLECTION_VEC_LIMIT`，即 `(I64_MAX - 8192) / 8`。映射要求 `0 <= n <= (L - 1) / 2`，队列要求 `0 <= n <= L`。越界会触发前置条件错误。这个上限为长度、对齐和分配器开销预留了空间。实际可用容量还取决于系统内存和地址空间，分配失败会触发运行时错误。

请通过上述函数构造和操作容器，避免直接修改结构体字段中的向量或缓冲区。赋值和传参会共享底层存储，包括大小和队首位置。需要独立容器时重新构造。容器的所有引用在创建它的 `arena` 内都有效。编译器可回收已不再使用的临时分配，未回收的存储最晚留到进程结束。删除或出队只腾出可复用的位置。下例在内层 `arena` 结束后仍能读取外层队列的修改。

```gordon
let q = int_queue(2);
arena {
    let alias = q;
    assert(int_queue_push(alias, I64_MIN));
}
assert(int_queue_size(q) == 1);
assert(int_queue_pop_or(q, 0) == I64_MIN);
```
