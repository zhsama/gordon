# 证明订单金额不会溢出

[结算示例](../examples/proofs/checked_math.gd)以分为单位，用整数记录金额。每件 325 分，买 3 件，加 125 分运费，共 1100 分。余额 1000 分时，允许透支 100 分就能付款，禁止透支则不能。计算时要先排除溢出，否则扣款后余额可能从负数回绕成正数。

## 选择溢出行为

两个操作数必须同为 `i64` 或同为 `u64`。数学结果超出 `[-2⁶³, 2⁶³ − 1]` 就是有符号溢出，超出 `[0, 2⁶⁴ − 1]` 就是无符号溢出。

| 普通运算，返回原类型 | 判断结果能否表示，返回 `bool` | 检查后返回原类型 |
| --- | --- | --- |
| `x + y` | `add_fits(x, y)` | `checked_add(x, y)` |
| `x - y` | `sub_fits(x, y)` | `checked_sub(x, y)` |
| `x * y` | `mul_fits(x, y)` | `checked_mul(x, y)` |

以最小值 `lo = -9223372036854775808` 为例，`lo - 1` 按模 2⁶⁴ 回绕成 `9223372036854775807`。`sub_fits(lo, 1)` 返回 `false`，可以据此拒绝扣款。执行 `checked_sub(lo, 1)` 会报告 `runtime error: signed integer overflow` 并以 101 退出。结果可表示时，普通运算和带检查的运算都返回精确值。

对无符号偏移量，`0u64 - 1u64` 会回绕成 `18446744073709551615u64`。`sub_fits(0u64, 1u64)` 返回 `false`，`checked_sub(0u64, 1u64)` 则报告 `runtime error: unsigned integer overflow` 并以 101 退出。把两个参数都换成 `i64` 后，相减得到的 `-1` 在范围内。

## 证明每一步

- `subtotal` 用 `if` 检查单价、数量非负且 `mul_fits` 成立。只有成功分支才执行 `checked_mul`。失败返回 `-1`，与合法的零元订单有别。
- `with_shipping` 用 `requires add_fits(goods, shipping);` 约束调用者。验证器在函数内据此证明 `checked_add` 安全，再证明总额等于商品小计加运费且不低于小计。调用处还要证明两个金额非负，因而不能直接传入失败值 `-1`。
- `can_debit` 用短路求值保护减法。只有 `amount >= 0 && sub_fits(balance, amount)` 成立，才会计算 `checked_sub(balance, amount) >= minimum`。`can_debit` 和 `subtotal` 都是纯函数，不能声明前置条件，需要对所有参数安全。

每次 `checked_*` 调用都有独立的证明义务。`add_fits(x * y, fee)` 只检查加法，乘积可能已经回绕。要先证明乘法安全，再用得到的小计检查加法。

在[包头示例](../examples/proofs/packet.gd)中，`frame_end` 用 `u64` 计算下一帧的起点。有效包头的载荷长度最多为 2³² − 1 字节，因此再加 8 字节的包头总能表示。起点本身可以很大，调用方还需满足 `requires add_fits(start, 8u64 + h.bytes);`。`bin/gordon verify examples/proofs/packet.gd --total` 会证明两次加法都安全，而且下一帧一定从更大的偏移量开始。

## 验证、复核和运行

按[验证指南](verification.md)准备编译器和 Z3，在仓库根目录执行以下命令。

```sh
work=$(mktemp -d)
src=examples/proofs/checked_math.gd
bin/gordon verify "$src" --total --emit-smt "$work/trace"
bin/gordon replay "$work/trace" --source "$src"
bin/gordon run "$src"
```

4 个函数都应报告 `termination proved`。[复核](replay.md)会比对源码生成的类型化 IR。程序成功时无输出。

Linux x86-64 原生后端用溢出标志检查有符号运算，用进位或借位检查无符号加减。无符号乘法通过检查完整乘积的高 64 位是否为零来判断结果能否表示。要省去 `with_shipping` 运行时的前后置条件检查，可以执行 `bin/gordon verify "$src" --erase-contracts -o "$work/order"`。生成的程序仍保留断言和 `checked_*` 的溢出检查。

在临时副本中删掉加法前提，可以看到 `cannot prove checked_add overflow check` 和反例。

```sh
sed '/requires add_fits/d' "$src" > "$work/unguarded.gd"
bin/gordon verify "$work/unguarded.gd" --total
```

两个非负数相加也会溢出，例如最大小计再加 1 分。求解器可能给出其他超出上限的组合。即使 `main` 中的订单很小，验证器仍要覆盖满足剩余前提的所有订单。
