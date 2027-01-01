# UTF-8 Validation, Decoding, and Encoding

All functions below are available once you depend on the [standard library](stdlib.md). Gordon's `str` holds arbitrary bytes; all offsets are 0-based byte indices and `len(s)` returns byte length. Scalar counts measure Unicode scalar values—combining marks count individually, and NUL (`\0`) counts as one scalar value.

## Validation and Counting

`utf8_valid(s)` reports whether the entire string is valid UTF-8 (the empty string is valid). To count scalar values or locate the first encoding error, call `utf8_count(s)` directly. Both run in at most one pass with O(1) extra space and allocate nothing per scalar value.

`utf8_count` returns a `Utf8Count` struct. On success, `ok` is `true`, `count` is the total number of scalar values, and `error` is `-1`. On failure, `ok` is `false`, `count` covers only complete scalar values preceding the malformed sequence, and `error` gives the byte offset of the first offending byte. If the trailing bytes form a valid prefix of an incomplete sequence, `error` equals `len(s)`.

```gordon
let data = "猫😀\0";
let total = utf8_count(data);
assert(total.ok && total.count == 3 && len(data) == 8);
assert(utf8_count("e\xcc\x81").count == 2);

let bad = utf8_count("猫\xe2A");
assert(!bad.ok && bad.count == 1 && bad.error == 4);
assert(utf8_count("猫\xe2\x82").error == 5);
```

## Decoding and Encoding Single Scalars

`utf8_decode(s, start)` inspects a single scalar value beginning at byte offset `start` (`0 <= start <= len(s)`; out-of-range offsets trigger a contract failure). On success, `Utf8Decode.value` is the decoded scalar value, `width` is its encoded length in bytes (`1..4`), and `error` is `-1`. On an invalid sequence, a stray continuation byte, or `start == len(s)`, `ok` is `false`, both `value` and `width` are `0`, and `error` follows the same absolute byte-offset rule as `utf8_count`. When iterating, check `ok` first and advance by `width` on success.

`utf8_encode(value)` returns a `BytesResult`. It encodes any integer in `U+0000..U+10FFFF` excluding UTF-16 surrogates (`U+D800..U+DFFF`) into its shortest UTF-8 byte sequence; all other inputs return `BytesResult(false, "")`. Decoding and validation likewise reject overlong encodings, surrogates, and out-of-range code points without skipping bytes or inserting replacement characters.

```gordon
let s = "A😀\0";
let face = utf8_decode(s, 1);
assert(face.ok && face.value == 0x1f600 && face.width == 4);
let nul = utf8_decode(s, 1 + face.width);
assert(nul.ok && nul.value == 0 && nul.width == 1);
assert(utf8_encode(face.value).value == "😀");
assert(!utf8_encode(0xd800).ok);
```

## Checking the Round-Trip Property

Run the following from the repository root:

```sh
bin/gordon verify std --tests --function test_utf8_round_trip --total --locked --timeout-ms 30000
bin/gordon -C std test --locked
```

The first command verifies [`check_utf8_round_trip` in the test suite](../std/tests/utf8.gd). Because the function has no preconditions, the proof covers every `i64` input: every valid scalar value encodes and decodes back from byte 0 to the original value while consuming the exact encoded length, and every invalid input returns failure with `""`.

The second command executes the standard library tests dynamically, including a round-trip loop checking every integer from −1 through `0x110000` inclusive along with `I64_MIN` and `I64_MAX`.
