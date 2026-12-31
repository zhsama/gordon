# 证明二分查找返回第一次出现的位置

在 `[-7, 0, 0, 5]` 里查找 `0`，第一次探测就会在下标 2 命中。此时直接返回会漏掉下标 1。[示例](../examples/proofs/binary_search.gd)先用 `lower_bound` 找到第一个大于或等于 `key` 的位置，再由 `binary_search` 判断是否相等。

| 查找值 | `lower_bound` | `binary_search` |
| --- | --- | --- |
| `0` | 1 | 1 |
| `2` | 3 | -1 |
| `6` | 4 | -1 |

## 验证和运行

按[验证指南](verification.md)准备好编译器和 Z3 共享库，在仓库根目录执行以下命令。

```sh
work=$(mktemp -d)
src=examples/proofs/binary_search.gd
bin/gordon verify "$src" --total --timeout-ms 30000 -o "$work/checked"
"$work/checked"
bin/gordon verify "$src" --total --timeout-ms 30000 --erase-contracts -o "$work/search"
"$work/search"
```

两次验证都应报告 `midpoint`、`lower_bound`、`binary_search` 和 `main` 的 `termination proved`。两个程序运行成功时均无输出。这里给每次求解查询 30 秒。Z3 4.8.12 在证明 `hi - lo` 严格递减时可能超过默认的 5 秒。超时或 `unknown` 只表示未能判定。

## 分界为什么正确

设 `n = len(values)`。两个查找函数只要求向量非递减，允许重复值。

```gd
requires forall(i in 0..len(values), forall(j in i..len(values), values[i] <= values[j]));
```

这条前置条件直接给出任意两个有序下标之间的大小关系。向量长度在验证器允许的范围内任取，`key` 可以是任意 `i64`。验证器对符号输入做循环归纳，`main` 中的四个元素只用于演示。

循环保持 `0 <= lo <= hi <= n`。每次判断循环条件前，三个半开区间满足以下关系。

| 区间 | 已知性质 |
| --- | --- |
| `[0, lo)` | 每个元素都小于 `key` |
| `[lo, hi)` | 仍需判断 |
| `[hi, n)` | 每个元素都大于或等于 `key` |

初始时两侧为空。进入循环后 `lo < hi`，`midpoint` 用 `lo + ((hi - lo) >> 1)` 计算中点。差值为正，右移一位等价于除以 2 后向下取整。加回 `lo` 后结果仍小于 `hi`，避免了直接相加两个端点可能造成的溢出。验证器单独证明 `lo <= mid < hi`，因此 `values[mid]` 可读，`mid + 1` 也不会超过 `hi`。

- 若 `values[mid] < key`，有序性保证直到 `mid` 的所有元素都小于 `key`，可以令 `lo = mid + 1`。
- 否则，从 `mid` 起的所有元素都大于或等于 `key`，可以令 `hi = mid`。相等时也走这一支，继续寻找更早的匹配。

两个分支都使非负的 `hi - lo` 严格变小。这正是 `decreases` 要证明的终止条件。退出时 `lo == hi`，中间区间为空，左右两侧的性质给出 `lower_bound` 的全部后置条件。空向量的分界为 0，所有元素都小于目标时分界为 `n`。

## 为什么恰好在缺失时返回 -1

令 `pos` 为分界。短路条件 `pos < len(values) && values[pos] == key` 只在下标有效时读取。命中时，所有更早的元素都严格小于目标。若 `pos == n`，整个向量都小于目标。剩下的情况是 `values[pos] > key`，有序性保证后面也没有匹配。

因此返回非负下标时必须指向第一次出现的位置。下面的布尔等式还要求缺失与返回 `-1` 双向等价，排除了有匹配却报告缺失的实现。

```gd
ensures (result == -1) == forall(i in 0..len(values), values[i] != key);
```

报告中的 `unreachable obligations` 包括空区间中不会执行的读取。例如，初始化时左右两侧都为空。返回 `-1` 时，前缀 `0..result` 也为空，第一条后置条件中的 `||` 会短路，避免读取 `values[-1]`。

可以在临时副本上把比较改成 `<=`。此时程序会跳过相等元素，验证应失败并报告 `lower_bound: cannot prove invariant preservation`。

```sh
sed 's/values\[mid\] < key/values[mid] <= key/' "$src" > "$work/skip.gd"
bin/gordon verify "$work/skip.gd" --total --timeout-ms 30000
```

## 运行成本和证明范围

保留契约时，非递减检查会比较 `n(n + 1) / 2` 对元素。`binary_search` 和它调用的 `lower_bound` 都会检查这条前置条件。每次检查循环不变式至多读取 `n` 个元素，检查后置条件也只需线性时间。一次查找的总耗时为 **O(n²)**。

`--erase-contracts` 在证明成功后去掉这些运行时契约，保留 `assert` 和语言安全检查。设本轮宽度为 `w`，下一轮宽度为 `⌊w/2⌋` 或 `w - ⌊w/2⌋ - 1`，至多为原来的一半。对已经构造好的向量，一次查找耗时 **O(log n)**，额外空间 **O(1)**。调用方仍须保证输入有序。

复杂度来自上述算法分析。验证器证明了类型化 IR 上的契约、访问安全和终止性，未验证渐近成本、编译器后端、运行时实现或资源是否充足。证明只覆盖本示例及其调用，不会给标准库中独立实现的查找函数增加保证。
