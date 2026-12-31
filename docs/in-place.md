# 在向量中原地插入一个元素

队列里有三个任务 `[42, 17, 23]`，现在要把任务 `8` 插到位置 1。向量有五个槽位，空闲位置里还留着旧数据。调用 [`insert_at(queue, 3, 1, 8)`](../examples/proofs/in_place.gd) 后，队列应当变成 `[42, 8, 17, 23]`，最后一个槽位里的 `99` 也要保留。

| 下标 | 0 | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- | --- |
| 调用前 | 42 | 17 | 23 | -1 | 99 |
| 将新任务写入第一个空位 | 42 | 17 | 23 | 8 | 99 |
| 将区间 `[1, 4)` 向右轮转一格 | 42 | 8 | 17 | 23 | 99 |

## 先验证，再运行

按[验证指南](verification.md)准备好编译器和 Z3 共享库。在仓库根目录执行下面的命令，后面的实验沿用同一个临时目录。

```sh
work=$(mktemp -d)
src=examples/proofs/in_place.gd
bin/gordon verify "$src" --total -o "$work/insert"
"$work/insert"
```

`rotate_right`、`insert_at` 和 `main` 都应显示 `termination proved`。`main` 用断言检查表里最后一行，运行成功时没有输出。验证器还会对两个函数分别做证明，覆盖所有满足前置条件的向量、下标和元素值。

## 从插入的结果读起

`used` 是已有元素个数，`pos` 是插入位置，下标从 0 开始。`requires 0 <= pos && pos <= used && used < len(values);` 允许在开头、中间或末尾插入，也允许队列为空。最后一个不等式保证至少有一个空位。向量容量不变，调用者把有效长度更新为 `used + 1`。

`modifies values;` 允许函数改写向量。`old(values)[k]` 表示进入**当前函数**时位置 `k` 的值。`insert_at` 的四条 `ensures` 合起来规定了每个位置的结果。

| 返回时的位置 | 应有的值 |
| --- | --- |
| `[0, pos)` | 该位置原来的值 |
| `pos` | 新元素 `item` |
| `[pos + 1, used + 1)` | 左邻位置原来的值，即 `old(values)[k - 1]` |
| `[used + 1, len(values))` | 该位置原来的值 |

`forall(k in a..b, 条件)` 要求从 `a` 到 `b` 之前的每个整数都满足条件。比如末尾追加时 `pos == used`，表里的右移区间为空，无需搬动已有元素。

## 两次函数入口，两个快照

```gd
values[used] = item;
rotate_right(values, pos, used + 1);
```

半开区间 `[lo, hi)` 包含 `lo`，排除 `hi`。这里传入 `used + 1`，恰好把刚写入的槽位也包括进来。在上面的例子里，`insert_at` 入口的 `old(values)[3]` 是 `-1`，而 `rotate_right` 入口的 `old(values)[3]` 已经是 `8`。

验证调用者时，验证器只根据 `rotate_right` 的后置条件推断调用后的内容。第一条保证末元素 `8` 到达 `pos`。第二条保证其余元素依次右移，来源都在 `used` 之前，所以仍是插入前的值。第三条保证区间以外的槽位保持不变。

```gd
ensures forall(k in 0..len(values), (lo <= k && k < hi) || values[k] == old(values)[k]);
```

这里的 `||` 表示“或者”。区间内左边已经成立，区间外左边为假，右边的相等关系就必须成立。仅声明 `modifies` 无法给调用者这条保证。

## 为什么要倒着复制

空区间直接返回，避免读取 `hi - 1`。非空时先把最后一个元素保存在 `last` 中，从 `i = hi - 1` 开始向左扫描。例子中先把 `23` 从位置 2 复制到 3，再把 `17` 从 1 复制到 2。若从左往右写，第一步就会覆盖还没读出的 `23`。

每次判断循环条件前，三条 `invariant` 一起描述当前状态。

1. `lo <= i && i < hi` 保证游标在区间内。
2. 除了已经写好的 `[i + 1, hi)`，其余位置仍等于轮转入口时的值。
3. 对已经写好的每个位置 `k`，其值等于入口时位置 `k - 1` 的值。

开始时已写区间为空。只要 `lo < i`，就有 `lo <= i - 1 < i < hi`。因此 `values[i] = values[i - 1]` 既不会越界，也一定能读到左邻的原值。写完后将 `i` 减一，已写区间恰好多出一个正确的位置。这就证明了不变式在任意一次迭代后仍成立。

`decreases i;` 要求进入循环体时 `i` 非负，每轮结束严格变小。循环最终停在 `i == lo`，把 `last` 写回 `values[lo]` 即可。只有一个元素时，这次写回保留原值。报告里的 `unreachable obligations` 包括空区间里不会执行的读取。

## 试着引入错误

以下命令只改临时副本。把 `lo < i` 改成 `lo <= i`，当 `lo == i == 0` 时就会读到下标 `-1`。验证应以非零状态退出，报告 `cannot prove index bounds`。

```sh
sed 's/while lo < i/while lo <= i/' "$src" > "$work/bounds.gd"
bin/gordon verify "$work/bounds.gd" --total
```

还可以分别从原文件复制一份，每次只做一处修改，再运行 `bin/gordon verify 副本路径 --total`。

| 改动 | 验证器发现的问题 |
| --- | --- |
| 把循环里的赋值改成 `values[i] = values[i];` | `cannot prove invariant preservation`。新加入已写区间的元素可能没有右移 |
| 调用轮转时把 `used + 1` 写成 `used` | `insert_at: cannot prove postcondition`。新元素落在轮转区间之外 |
| 删掉 `rotate_right` 保证区间外不变的那条 `ensures` | `insert_at: cannot prove postcondition`。程序仍可正常运行，但调用者失去了证明两侧不变的依据 |

## 原地更新的开销

算法只保存一个元素和一个游标。普通构建会为 `old` 复制入口快照，还会在每轮检查量词。要在证明通过后省去这些运行时契约开销，可执行下面的命令。此时插入使用常量额外空间，搬动 `used - pos` 个已有元素。`main` 的断言和运行时边界检查仍然保留。

```sh
bin/gordon verify "$src" --erase-contracts -o "$work/insert-fast"
"$work/insert-fast"
```
