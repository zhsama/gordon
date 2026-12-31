# UTF-8 校验与编解码

引入[标准库](stdlib.md)后即可使用以下函数。Gordan 的 `str` 可以包含任意字节。所有偏移从 0 开始，`len(s)` 返回字节数。计数单位是 Unicode 标量值，组合标记单独计数，零字节也算一个标量。

## 校验和计数

`utf8_valid(s)` 判断整串是否合法，空串合法。需要计数或定位错误时，直接调用 `utf8_count(s)` 即可。两者最多扫描一遍，使用常量额外空间，扫描过程中不逐个分配解码结果。

`utf8_count` 返回 `Utf8Count`。成功时 `ok` 为真，`count` 是总数，`error` 为 -1。失败时 `ok` 为假，`count` 只含出错序列之前的完整标量，`error` 指向首个违规字节。若已有字节都合法但序列尚未结束，`error` 等于 `len(s)`。

```gordan
let data = "猫😀\0";
let total = utf8_count(data);
assert(total.ok && total.count == 3 && len(data) == 8);
assert(utf8_count("e\xcc\x81").count == 2);

let bad = utf8_count("猫\xe2A");
assert(!bad.ok && bad.count == 1 && bad.error == 4);
assert(utf8_count("猫\xe2\x82").error == 5);
```

## 读写单个标量

`utf8_decode(s, start)` 只检查从 `start` 开始的一个标量。要求 `0 <= start <= len(s)`，越界会触发契约错误。成功时 `Utf8Decode.value` 是标量值，`width` 是占用的 1 到 4 个字节，`error` 为 -1。遇到非法序列、从续字节开始或到达串尾时，`ok` 为假，`value` 和 `width` 都为 0，`error` 与计数采用相同的绝对偏移规则。遍历时先检查 `ok`，成功后再按 `width` 前进。

`utf8_encode(value)` 返回 `BytesResult`。它将 U+0000 到 U+10FFFF 内除代理码点 U+D800 到 U+DFFF 以外的整数编码为最短的 UTF-8 字节串。其他输入返回 `BytesResult(false, "")`。解码和校验也拒绝过长编码、代理码点和超出范围的值，遇错不跳过字节或插入替换字符。

```gordan
let s = "A😀\0";
let face = utf8_decode(s, 1);
assert(face.ok && face.value == 0x1f600 && face.width == 4);
let nul = utf8_decode(s, 1 + face.width);
assert(nul.ok && nul.value == 0 && nul.width == 1);
assert(utf8_encode(face.value).value == "😀");
assert(!utf8_encode(0xd800).ok);
```

## 检查往返性质

在仓库根目录运行以下命令。

```sh
bin/gordan verify std --tests --function test_utf8_round_trip --total --locked --timeout-ms 30000
bin/gordan -C std test --locked
```

第一条命令会检查[测试里的 `check_utf8_round_trip`](../std/tests/utf8.gd)。这个函数没有前置条件，因此证明覆盖任意 `i64` 输入。合法标量编码后，从第一个字节解码必定得到原值，消耗的字节数恰好等于编码长度。非法输入必定返回失败和空串。

第二条命令实际运行标准库测试。其中往返测试逐个检查 −1 到 0x110000（含两端）的整数，也检查 `I64_MIN` 和 `I64_MAX`。
