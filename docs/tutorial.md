# 在 `key=value=2` 里找到第一个等号

假设要把一条配置拆成键和值。`key=value=2` 的键是 `key`，值是 `value=2`，第二个等号得留下。这一课先运行一个[完整项目](../examples/verified_search)，再让 Gordon 检查两件事。有分隔符时，程序在**第一个**分隔符处切分。没有时，它把整个输入留在左边。

## 1. 先试几个输入

在 Linux x86-64 上按[第一次运行](../README.md#第一次运行)准备好仓库里的工具链。验证步骤还需要 Z3 共享库，可用 `gordon doctor` 检查。从仓库根目录开始，后面的命令都在同一个终端执行。

```sh
export PATH="$PWD/bin:$PATH"
cd examples/verified_search
printf 'key=value=2' | gordon run --locked -- 61
```

> 若解包或安装后的 SDK 目录已设为只读，`gordon doctor`/`verify`/`replay`/`bootstrap` 与 `bench_report.py --check` 可直接运行；但执行 `gordon run`/`test`/`build` 会在示例目录内生成 `target/`，请先把 `examples/` 与 `std/` 一起复制到可写目录并保持相对位置。

输出是 `3 4`。从 0 开始编号，第一个等号在位置 3，右边的值从位置 4 开始。

```text
位置   0 1 2 3 4 5 6 7 8 9 10
输入   k e y = v a l u e = 2
```

`|` 把左边的输出交给右边的程序。`printf` 在这里不会多加换行。`--locked` 要求项目依赖与锁文件一致。`--` 后的 `61` 是传给程序的参数，表示 `=` 的十进制字节值。换成 `0` 就能找零字节。

```sh
printf 'key='    | gordon run --locked -- 61
printf 'key'     | gordon run --locked -- 61
printf '雪=白'   | gordon run --locked -- 61
printf 'a\000b'  | gordon run --locked -- 0
```

| 输入 | 输出 | 怎样读 |
| --- | --- | --- |
| `key=` | `3 4` | 找到了，右边为空 |
| `key` | `3 3` | 没找到，两个数都等于输入长度 |
| `雪=白` | `3 4` | UTF-8 里的 `雪` 占三个字节 |
| `a`、零字节、`b` | `1 2` | 零字节也可以是分隔符 |

[入口 `main`](../examples/verified_search/src/main.gd) 先检查参数个数，再用标准库 `int_parse` 读取十进制整数。缺少参数、多给参数、格式错误或超出 0 到 255 时，程序向标准错误写提示，以状态 2 退出。参数有效时，`read_stdin()` 一直读到输入结束，换行也算一个字节。找到和没找到都正常退出，状态为 0。

## 2. 把期望写成测试

打开[测试文件](../examples/verified_search/tests/search.gd)，看第一个函数。

```gordon
fn test_first_separator() {
    let data = "key=value=2";
    let cut = split_once(data, '=', 0, len(data));
    assert(cut.left_end == 3 && cut.right_start == 4);
    assert(slice(data, 0, cut.left_end) == "key");
    assert(slice(data, cut.right_start, len(data)) == "value=2");
}
```

`fn` 定义函数，`let` 给一个值起名字。`len(data)` 是字节数，单引号里的 `'='` 就是整数 61。`split_once` 返回一个 `Split`，这个结构体把两个数放在一起。`cut.left_end` 是左段结束的位置，`cut.right_start` 是右段开始的位置。

`slice(data, 0, 3)` 取出位置 0、1、2 的字节。这样的范围写成 `[0, 3)`，包含开头、排除结尾。于是左右两次 `slice` 正好跳过第一个等号。主程序只输出两个位置，测试里才复制左右两段来检查内容。

`assert` 要求括号里的判断成立，`==` 检查两边是否相等，`&&` 表示两个判断都要成立。先运行这一个测试，再运行所有 `test_` 开头的函数。最后用 `fmt --check` 检查排版，通过时它不会打印内容。

```sh
gordon test --locked first_separator
gordon test --locked
gordon fmt --check
```

整套测试应显示 `6 passed, 0 failed`。其中一个测试把从 0 到 255 的字节依次排好，再逐个查找。即使每个字节都试过，也只试了一种排列。下一步是把任意字节串都应满足的规则写下来。

## 3. 写清楚什么算找对了

看[查找函数](../examples/verified_search/src/search.gd)的声明。`str` 是字节串，`i64` 是有符号 64 位整数，`-> Split` 表示返回两个切分位置。

```gordon
struct Split { left_end: i64, right_start: i64 }

fn split_once(data: str, separator: i64, lo: i64, hi: i64) -> Split
    requires separator >= 0 && separator <= 255;
    requires 0 <= lo && lo <= hi && hi <= len(data);
    decreases hi - lo;
    ensures lo <= result.left_end && result.left_end <= result.right_start && result.right_start <= hi;
    ensures result.left_end == hi || data[result.left_end] == separator;
    ensures result.left_end == hi || result.right_start == result.left_end + 1;
    ensures forall(i in lo..result.left_end, data[i] != separator);
```

这些写在函数上的要求叫**契约**。`requires` 是调用者要保证的事。分隔符必须是一个字节，查找范围 `[lo, hi)` 必须在输入里，允许两端相等。主程序传入 `0` 和 `len(data)`，就会查整个输入。

`ensures` 是函数每次返回都要兑现的承诺。`result` 代表这次返回的值。按顺序读这四行。

1. 两个位置都在范围的边界内，左段终点不超过右段起点。
2. 左段终点要么等于 `hi`，要么那里就是分隔符。`||` 表示“或者”，左边成立时跳过右边，所以不会去读 `data[len(data)]`。
3. 如果找到了，右段从分隔符后一个字节开始。
4. `forall` 读作“每一个”。`lo..result.left_end` 包含 `lo`，排除左段终点。对里面每个位置 `i`，取出的字节 `data[i]` 都不等于分隔符。空范围没有违反这条规则的位置，检查也就通过了。

最后一行同时解决两个问题。命中时，它排除了更早的匹配。左段终点等于 `hi` 时，它覆盖整个查找范围，说明确实没找到，第一行还保证右段起点也等于 `hi`。

## 4. 看一次查找怎样缩小范围

先拿 `a==b` 试一遍。中间位置 2 恰好是等号，但马上返回就错了，因为位置 1 也是等号。下面是函数的主体。`if` 后面的条件成立时才执行花括号里的代码。`return` 交回结果并结束这次调用。

```gordon
if lo == hi {
    return Split(hi, hi);
}
let mid = lo + (hi - lo) / 2;
if exists(i in lo..mid, data[i] == separator) {
    return split_once(data, separator, lo, mid);
}
if data[mid] == separator {
    return Split(mid, mid + 1);
}
return split_once(data, separator, mid + 1, hi);
```

`exists` 读作“至少有一个”。第一次在 `[0, 4)` 里查，`mid` 是 2。左边 `[0, 2)` 有等号，就在这个更小的范围里再调用一次 `split_once`。这叫递归。第二次 `mid` 是 1，左边 `[0, 1)` 只有 `a`，这时才能返回 `1 2`。只有左边和中间都没命中，才需要继续查右边。整个过程不要求输入排好序。

`decreases hi - lo` 要求每次递归的范围长度非负且严格变小。长度为 0 时直接返回，其他时候 `lo <= mid` 且 `mid < hi`。不论往哪边走，剩下的字节都更少，所以一定会停。用 `lo + (hi - lo) / 2` 算中点，也避免了先算 `lo + hi` 可能出现的整数回绕。

```sh
printf 'a==b' | gordon run --locked -- 61
gordon verify --locked --function split_once --total
```

找输出里的 `verified split_once` 和 `termination proved`。验证器检查每次读字节都在界内、每个返回点都满足四条承诺、每次递归都缩小范围。`--total` 要求连终止也得证明。报告里的 `unreachable obligations` 指有些检查在相应分支上不会执行，例如空范围返回时，`||` 右边的读取会被跳过。

**为什么要分半？** Gordon 运行程序时也会检查契约。假设输入有 n 个字节，如果每读一个字节就用 `forall` 重查整个已读前缀，没找到时会检查约 `1 + 2 + … + n` 个位置。这里每层的 `exists` 和 `forall` 各自最多扫过当前范围一次，范围长度之和至多是 `n + n/2 + n/4 + …`，不超过 `2n`。因此即使算上契约，最坏查找时间也是 O(n)。递归深度为 O(log n)，`read_stdin()` 存放整份输入还需 O(n) 空间。

## 5. 读懂一次失败

有人把空范围判断写成了 `lo > hi`。在 `target` 里做一份故意写错的副本，保留原文件。

```sh
mkdir -p target
sed 's/if lo == hi/if lo > hi/' src/search.gd > target/bad-search.gd
gordon verify --total target/bad-search.gd
```

这次应该失败。`cannot prove index bounds` 指向 `data[mid]`。看 `counterexample` 后面的数字，重点是 `lo`、`hi` 和 `len(data)` 三者相等。就拿空输入来说，三个数都是 0，`0 > 0` 不成立，于是程序继续读 `data[0]`，可输入里一个字节也没有。修复方法就是像原文件那样，在 `lo == hi` 时直接返回。

## 6. 验证测试、整个程序并运行产物

```sh
work=$(mktemp -d)
gordon verify --tests --locked --total --timeout-ms 30000 --emit-smt "$work/tests-proof"
gordon replay "$work/tests-proof" --source . --locked
gordon verify --locked --allow-io --total --timeout-ms 30000
mkdir -p target
gordon verify --locked --allow-io --timeout-ms 30000 -o target/verified_search
printf 'key=value=2' | target/verified_search 61
python3 tests/cli.py
```

前两条静态验证全部 6 项 `test_` 入口及其调用的查找与解析函数，并用 `replay --source . --locked` 复核记录。测试不调用标准输入输出，因此不需要 `--allow-io`。调用标准库 `int_parse` 时默认 5 秒单次查询时限接近边界，传 `--timeout-ms 30000` 可留出余量。

接着验证项目入口 `main` 及可达的标准库函数。带 `-o` 的命令从 `main` 开始，只有它和能调用到的函数全部通过验证并证明终止，才会写出可执行文件。直接运行应得到 `3 4`。最后的[命令行测试](../examples/verified_search/tests/cli.py)用 Python 标准库核对实际输出、错误提示所在的通道和退出状态，还试了 100 万字节都不命中的输入。成功时显示 `OK`。

验证 `main` 需要 `--allow-io`，它允许输入内容任意并假设标准读写会成功完成。证明涵盖十进制分隔符解析（`parse_separator` 的 `ghost ensures`）、传给查找函数的字节值范围和切分结果，但没有证明屏幕一定显示了预期文字，或机器一定有足够内存。更多细节见[验证范围与反例](verification.md)与[重放验证记录](replay.md)。
