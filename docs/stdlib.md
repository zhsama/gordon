# Gordon Standard Library

`std` is a local library package inside the repository. Applications declare it in `gordon.toml`; the relative path below applies to `examples/wordcount`, `examples/stats`, and `examples/frequencies`:

```toml
[dependencies]
std = { path = "../../std" }
```

Paths are resolved relative to the declaring package's directory. The compiler places the application and its dependencies in a shared namespace, so functions like `int_parse`, `str_trim`, and `vec_sort` can be called directly. To avoid symbol collisions, qualify your own definitions with a prefix such as `myapp::`. For Unicode text processing, see [UTF-8 validation, decoding, and encoding](utf8.md). Run examples from their package directories—compiling `src/main.gd` standalone does not include package dependencies.

## Running the Examples

Run the following commands from the repository root after building `bin/gordon` and `bin/gordonc`:

```sh
export PATH="$PWD/bin:$PATH"
(cd std && gordon test)
gordon doc std
```

### Counting Newlines, Words, and Bytes

```sh
printf 'hello 世界\nlast' | (cd examples/wordcount && gordon run)
# 1 3 17
(cd examples/wordcount && gordon run -- ../../README.md)
```

`wordcount` accepts one optional file path; omitting it or passing `-` reads stdin. The three output columns are LF count, ASCII-whitespace-delimited non-empty word count, and byte count. A trailing line without LF does not increment the first column. Above, `世界` occupies 6 bytes in UTF-8 and counts as one word.

### Computing the Median of Integers

```sh
printf '%s\n' '6 -4 0 -1' | (cd examples/stats && gordon run)
# count 4
# min -4
# max 6
# median -0.5
```

`stats` reads ASCII-whitespace-delimited decimal integers from stdin. For an even number of samples, it prints the exact integer or half-integer average of the two middle values without overflowing their sum. Empty input, whitespace-only input, malformed tokens, or out-of-range integers report an error to stderr and exit with status 1; for invalid or out-of-range tokens, the reported offset is the 0-based byte offset of the token's first byte.

### Counting Integer Frequencies in Order of First Appearance

```sh
printf '%s\n' '7 -2 7 0 +7 -02' | (cd examples/frequencies && gordon run)
# 7 3
# -2 2
# 0 1
```

`frequencies` reads integers from stdin using the same delimiter rules as `stats` and prints one integer and count per line. `+7` and `7` denote the same integer. Empty or whitespace-only input produces no output. On an invalid or out-of-range integer, the program reports the starting byte offset of the first offending token to stderr, exits with status 1, and emits no partial output.

All three programs exit with status 2 on extra arguments. Under default optimization, `wordcount` reads files and stdin in chunks, whereas `stats` and `frequencies` read the entire input. `stats` allocates one vector entry per integer. `frequencies` counts tokens first to upper-bound the number of distinct integers, then allocates its count map and first-seen queue once. Both integer examples reclaim slices and parse results at the end of each loop iteration.

## Optional Values and Error Handling

`std::Option[T]` represents a value that may be absent: `std::Some(value)` holds a value and `std::None()` represents absence. When failure needs a reason, use `std::Result[T, E]`, where `std::Ok(value)` carries the success value and `std::Err(error)` carries the error. Because the types, variants, and helpers are all `std::`-qualified, applications remain free to define their own unqualified `Option` or `Ok` names.

| Operation | Contract |
| --- | --- |
| `std::is_some(x)`, `std::is_none(x)` | Tests whether an `Option` holds a value or is empty |
| `std::value_or(x, fallback)` | Unwraps `Some`, or returns `fallback` on `None` |
| `std::is_ok(r)`, `std::is_err(r)` | Tests whether a `Result` succeeded or failed |
| `std::ok_or(r, fallback)` | Unwraps `Ok`, or returns `fallback` on `Err` |
| `std::err_or(r, fallback)` | Unwraps `Err`, or returns `fallback` on `Ok` |

For example, when loading a retry setting, a missing value should default to 3, an explicit 0 means no retries, and a read failure preserves the error. `std::Result[std::Option[i64], str]` separates all three cases:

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

Here, the compiler infers constructor type arguments from `retries`'s parameter and return types. Where context is absent, supply explicit type arguments such as `std::None[i64]()`, `std::Ok[i64, str](0)`, and `std::Err[i64, str]("invalid")`.

Every query and fallback helper in the table is a [pure function](language.md#pure-functions) usable directly in contracts. In the example above, `ensures` guarantees that the default applies only to a missing value and that errors pass through untouched. The three `*_or` helpers work with scalars, strings, and structs or enums containing no mutable arrays; for instance, `std::ok_or(setting, std::Some(7))` preserves `None()` inside `Ok(None())` and substitutes `Some(7)` only on `Err`. Both arguments evaluate eagerly at the call site. To extract payloads containing mutable arrays or compute a fallback lazily, use a [`match` expression](language.md#evaluating-with-match). The [verifier](verification.md#structs-enums-and-arenas) does not support enums whose payloads contain mutable arrays.

## Integers

- `I64_MIN` and `I64_MAX` are the minimum and maximum signed 64-bit integers.
- `int_min(a, b)` and `int_max(a, b)` return the lesser and greater value. `int_clamp(x, lo, hi)` clamps `x` to `[lo, hi]` and requires `lo <= hi`.
- `int_midpoint(a, b)` computes the exact mathematical average rounded toward −∞ without overflowing `a + b` (for example, `int_midpoint(-3, 0)` returns `-2`).
- `int_parse(s)` accepts an optional single `+` or `-` sign followed by at least one ASCII decimal digit (leading zeros allowed). It validates the full string and signed 64-bit range, rejecting whitespace, separators, base prefixes, and trailing bytes. Failure returns `IntResult(false, 0)`; check `ok` rather than `value` to distinguish failure from zero.

```gordon
let n = int_parse(str_trim(" +042\n"));
assert(n.ok && n.value == 42);
```

When callers need to distinguish failure causes, use `std::parse_i64(s)`. It accepts the same inputs as `int_parse` and returns `std::Result[i64, std::ParseIntError]`. **Format errors take precedence**: `9223372036854775808` is valid decimal syntax that overflows `i64`, so it returns `std::Err(std::IntOutOfRange())`; appending `x` invalidates the decimal syntax of the whole string, returning `std::Err(std::InvalidIntFormat())`.

For unsigned integers, `std::parse_u64(s)` returns `std::Result[u64, std::ParseIntError]`. It accepts an optional `+` and at least one ASCII digit with arbitrary leading zeros; `-0`, whitespace, and underscores are format errors, and only syntactically valid inputs exceeding `18446744073709551615` return `std::IntOutOfRange`. For formatting, pass `u64` directly to `println` or convert to a string with `str_uint`.

The program below parses one command-line argument, printing `42` for `+0042` or writing the specific parse failure to stderr:

```gordon
fn main() -> i64 {
    if argc() != 2 {
        eprintln("expected one integer argument");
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
                    eprintln("expected a decimal integer");
                }
                std::IntOutOfRange => {
                    eprintln("integer out of i64 range");
                }
            }
            return 1;
        }
    }
}
```

## Strings and Bytes

Strings may contain NUL bytes. Lengths and indices are measured in bytes, starting offsets `start` must satisfy `0 <= start <= len(s)`, and slices are half-open. Violating a `requires` precondition triggers a runtime contract trap.

| Operation | Contract |
| --- | --- |
| `ascii_space(b)` | Matches space, horizontal tab, LF, vertical tab, form feed, and CR |
| `ascii_digit(b)`, `ascii_hex_value(b)` | Tests decimal digits; converts hex digits to `0..15` (returns `-1` otherwise) |
| `ascii_lower(b)`, `str_ascii_lower(s)` | Lowercases ASCII uppercase letters only, leaving all other bytes unchanged |
| `str_skip_space(s, start)`, `str_word_end(s, start)` | Finds the first non-whitespace or first whitespace byte from `start`, returning `len(s)` if none |
| `str_trim(s)`, `str_word_count(s)` | Trims leading/trailing ASCII whitespace; counts contiguous non-whitespace words using the same rule |
| `str_count_byte(s, b)` | Counts occurrences of byte `b` (`0 <= b <= 255`); equals `count_if(i in 0..len(s), s[i] == b)` |
| `str_match_at(s, needle, start)` | Tests whether `needle` matches at `start`; returns `false` if fewer than `len(needle)` bytes remain |
| `str_starts_with(s, prefix)`, `str_ends_with(s, suffix)` | Tests prefix and suffix equality; the empty string always matches |
| `str_find(s, needle, start)` | Finds the earliest match from `start` (`-1` if absent; returns `start` for empty `needle`) |

To tokenize sequentially, skip whitespace and then advance to the end of each word:

```gordon
let data = "  one\ttwo ";
var start = str_skip_space(data, 0);
while start < len(data) {
    let end = str_word_end(data, start);
    println(slice(data, start, end));
    start = str_skip_space(data, end);
}
```

`buf_append(dst, used, s)` copies all bytes of `s` starting at `used` and returns the new offset. The caller must ensure `used` is within `dst` and enough room remains for all of `s`. Built-in `text` snapshots the written prefix into an immutable string unaffected by later buffer mutations.

```gordon
let dst = buf(8);
var used = buf_append(dst, 0, "id=");
used = buf_append(dst, used, str_int(42));
assert(text(dst, used) == "id=42");
```

`bytes_hex(s)` encodes each byte as two lowercase hex digits; input length is capped at `(I64_MAX - 4135) / 2` to leave room for allocation metadata, alignment, and page rounding. `bytes_unhex(s)` accepts any even-length string of upper- or lowercase hex digits (including `""`) with no separators or prefixes. On success `BytesResult.value` holds the decoded bytes; on failure `ok` is `false` and `value` is `""`.

## Decimal Formatting and Fixed-Capacity Writers

`int_format(value: i64) -> str` returns 1 to 20 ASCII bytes: `"0"` for zero, a leading `-` for negative values, no `+` for positive values, and no leading zeros. It supports the entire `I64_MIN..I64_MAX` range with the same output format as built-in `str_int`. Because the verifier does not yet model `str_int`, verified code should call `int_format`.

To assemble multiple pieces of output without intermediate allocations, allocate a fixed-capacity `Writer` with `writer(capacity)` (`0 <= capacity <= I64_MAX - 4135` bytes). Every append returns `true` on success. If remaining capacity is insufficient, it returns `false` and leaves both the length and the entire buffer (including the unwritten tail) unchanged. Each call succeeds or fails independently, preserving everything written by earlier calls.

| Operation | Contract |
| --- | --- |
| `writer_append(w, s)` | Appends all bytes of `s`, preserving embedded NUL bytes; empty strings always succeed |
| `writer_append_line(w, s)` | Atomically appends `s` followed by LF; returns `false` without mutating `w` if space is insufficient |
| `writer_append_byte(w, b)` | Appends one byte; returns `false` without mutating `w` if `b` is outside `0..255` |
| `writer_append_int(w, value)` | Writes the exact decimal representation of `int_format(value)` directly without a temporary string |
| `writer_append_int_line(w, value)` | Atomically writes a decimal integer followed by LF; returns `false` without mutating `w` if space is insufficient |
| `writer_size(w)`, `writer_capacity(w)`, `writer_remaining(w)` | Returns written byte count, total capacity, and remaining free bytes |
| `writer_valid(w)` | Pure predicate for verified callers asserting cursor validity in helper contracts (`_writer_valid` retained as a compatibility alias) |
| `writer_text(w)` | Copies the written prefix into an independent immutable string without changing `w`'s contents or cursor |
| `writer_clear(w)` | Resets length to 0 while keeping capacity; underlying buffer bytes are not zeroed |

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

After construction, appending and clearing reuse the existing storage with no heap allocation. Assignment and parameter passing alias the underlying buffer and cursor; manipulate `Writer` values only through the API above. In loops that only need short-lived snapshots, allocate the `Writer` outside the loop and call `writer_text` inside an inner `arena`.

Built-in `print`, `println`, `eprint`, and `eprintln` always write directly without implicit global buffering, keeping interactive prompts, piped streaming output, and pre-trap/`panic`/`exit` messages immediately visible. When writing many lines and amortizing syscall overhead matters, hold an explicit fixed-capacity `Writer`, flush inside an `arena`, and fall back to `println` (or `eprintln`) after flushing if a single line exceeds `capacity`:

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

Callers are responsible for flushing explicitly: flush before calling `read_stdin` for interactive input, before switching to another output stream (`eprint`/`eprintln`), before calling `exit`, before any operation that may trap or `panic`, and before normal program exit. Any bytes still buffered in a `Writer` when a trap or `panic` occurs are not flushed automatically and will be lost on abnormal termination (unlike unbuffered `print`/`println`/`eprint`/`eprintln`, which become visible immediately). Because `Writer` itself performs no I/O, `gordon verify std --locked --total` continues to pass without `--allow-io`.

`Writer` is designed for high-frequency emission of short or medium lines (such as integers or lines of tens to hundreds of bytes) where each flush coalesces many lines into one syscall. If individual lines span several KiB—especially approaching or exceeding `capacity / 2`—buffering coalesces little and only adds copy overhead; either raise `capacity` or write directly with `println` (lines longer than `capacity` already fall back to `println` after flushing). Inside verified loops, wrap append-and-flush logic in small helpers with `ensures writer_valid(w);` as in `emit_line` above to keep verification fast and stable.

The verifier proves append success conditions, length updates, framing of bytes outside the written slice, and byte-for-byte copying for strings, single bytes, and snapshots. Integer formatting contracts cover exact length, sign, every decimal digit, and absence of leading zeros; the implementation extracts digits from least significant upward using truncating division in the non-positive domain so `I64_MIN` is represented without overflow.

For every `i64` value `n` (including `I64_MIN`), the verifier proves that `int_parse(int_format(n))` returns `ok == true` and `value == n`, verifying digit accumulation and final-digit range checks to rule out wraparound back to `n`. See the [round-trip proof over arbitrary inputs](../tests/test_int_contracts.py) and [boundary tests](../std/tests/writer.gd).

## Fixed-Width Integers and Byte Order

When reading or writing binary formats, pick `_le` (little-endian, least significant byte first) or `_be` (big-endian, most significant byte first) according to the format specification. All routines accept unaligned offsets and are independent of host endianness. The [byte-order tests](../std/tests/binary.gd) check both 64-bit unsigned readers against a simple `fold_left` byte-shift specification at arbitrary valid offsets.

| Width | Little-Endian | Big-Endian | Type and Range |
| --- | --- | --- | --- |
| 2 bytes | `binary::read_u16_le`, `binary::write_u16_le` | `binary::read_u16_be`, `binary::write_u16_be` | `i64`, `0..65535` |
| 4 bytes | `binary::read_u32_le`, `binary::write_u32_le` | `binary::read_u32_be`, `binary::write_u32_be` | `i64`, `0..4294967295` |
| 8 bytes | `binary::read_i64_le`, `binary::write_i64_le` | `binary::read_i64_be`, `binary::write_i64_be` | `i64`, −2⁶³ to 2⁶³−1 |
| 8 bytes | `binary::read_u64_le`, `binary::write_u64_le` | `binary::read_u64_be`, `binary::write_u64_be` | `u64`, `0` to 2⁶⁴−1 |

Readers take `(s: str, offset: i64)` and return the table's numeric type. Writers take `(dst: buf, offset: i64, value)`, overwrite only that field, and return the byte offset immediately following it. Offsets are 0-based. Writing a negative or out-of-range value to a 16- or 32-bit unsigned field triggers a precondition failure rather than silently truncating. Writing a 64-bit field preserves all 64 bits: both `-1` (`write_i64_*`) and `0xffff_ffff_ffff_ffffu64` (`write_u64_*`) produce eight `0xff` bytes.

The field must fit completely within the input or buffer, or a precondition error fires. When parsing potentially truncated inputs, guard reads with `binary::fits(len(s), offset, count)`, which returns `false` on any negative argument and checks remaining length without risking `offset + count` overflow:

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

Static contracts specify each byte's exact contribution to the field value and guarantee framing outside the written range. Reading back a written value at the same width and endianness always yields the original value; see the [round-trip tests](../std/tests/binary.gd).

## Integer Vectors

`vec_sort(values)` sorts signed integers in ascending order in place using heapsort in O(n log n) time and O(1) extra space. Call `vec_clone(values)` first if you need an independent copy. `vec_is_sorted(values)` tests non-decreasing order (empty and single-element vectors return `true`).

For large vectors, [`vec_radix_sort(values)`](../std/src/radix.gd) also sorts signed integers ascending in place, handling `I64_MIN`, `I64_MAX`, and duplicates. It first checks whether the vector is already sorted. For lengths above 24, it attempts insertion sort capped at 4 moves per element; if still unfinished, it partitions by most-significant digits, recomputing effective bit width per bucket to skip shared high bits. If the final insertion pass needs more than 24 moves for an element, it falls back to heapsort. At most 16 recursion levels of bucket tables are live simultaneously—two tables per level of at most 256 `i64` entries each—allocated in local `arena` blocks, so extra space is independent of vector length. Neither sort guarantees stability for equal keys.

On sorted vectors, both search functions run in O(log n) time. They declare sortedness via [ghost preconditions](verification.md#proof-only-contracts), avoiding a linear validation pass at runtime. The verifier proves that every element left of `vec_lower_bound`'s return index is strictly less than `key` and every element from that index onward is greater than or equal to `key`; `vec_binary_search` additionally proves earliest-match positioning and the `-1` miss case.

- `vec_lower_bound(values, key)` returns the first index `i` with `values[i] >= key`, or `len(values)` if all elements are smaller.
- `vec_binary_search(values, key)` returns the first index `i` with `values[i] == key`, or `-1` if absent.

For maintaining a max-heap directly, `vec_sift_down(values, root, size)` sifts `root` down within the prefix `0..size`. It requires `0 <= root < size <= len(values)` and that both subtrees already satisfy the max-heap property.

## Proving Standard Library Contracts and Termination

From the repository root, `bin/gordon verify std --locked --total -j 4 --timeout-ms 30000` verifies the entire standard library in one command (currently 159 functions: 127 `verified`, 32 `checked`; adding `--tests` covers 255 functions: 203 `verified`, 52 `checked`, including 46 test entry points). Success means every function terminates on inputs satisfying its preconditions, checked array accesses, allocation sizes, and divisions are safe, and declared postconditions hold. `checked` denotes functions with no proof obligations (such as pure scalar comparisons). Properties not stated in contracts remain verified by tests.

With the Z3 shared library configured per the [verification guide](verification.md), you can also verify individual entries from the repository root (`--function` verifies all reachable callees as well, and `--total` requires `termination proved` for each):

```sh
for fn in vec_sort vec_radix_sort vec_is_sorted str_word_count str_trim str_ascii_lower \
          str_find str_starts_with str_ends_with; do
    bin/gordon verify std --locked --total --timeout-ms 30000 --function "$fn"
done
```

### Decimal Integers

`int::decimal(s)` checks syntax only (optional sign plus at least one ASCII digit); `int::fits(s)` additionally requires the numeric value to lie within `i64`. Both are pure functions usable in contracts. `std::parse_i64(s)`'s contract states that it succeeds if and only if `int::fits(s)` holds, returning the accumulated value below; on failure, `int::decimal(s)` distinguishes `IntOutOfRange` (true) from `InvalidIntFormat` (false).

The verifier proves that for any byte string, `int_parse(s).ok` is equivalent to `int::fits(s)`. After stripping the sign and leading zeros, at most 18 digits always fit and more than 19 digits always overflow; for exactly 19 digits, the prefix before the final digit is compared against `922337203685477580`, and on equality the last digit may be at most `7` for positive values and `8` for negative values—capturing why `-9223372036854775808` succeeds while `+9223372036854775808` fails.

On success, the return value satisfies [sequential folding](verification.md#sequential-folding): starting from 0, fold each post-sign digit by `n * 10 + (s[k] - '0')` under 64-bit wrapping semantics, then negate for negative inputs. Independent contracts also characterize sign, parity, and exact zero. On failure, the numeric field is 0. See [caller proofs and boundary tests](../tests/test_int_contracts.py).

### Heapsort

Both `vec_sort` and `vec_sift_down` declare `modifies values;`. Proofs cover direct swaps, indexed updates across calls, and the index/heap-size preconditions at both call sites. During sifting, each swap moves to a larger child index, strictly decreasing `size - i`, while `break` exits immediately. The heap-build and extraction loops strictly decrease the starting index and heap size respectively. Ordinary builds check only O(1) conditions per step—without cloning the vector or scanning the heap—preserving O(1) auxiliary space.

`vec_sift_down` proves that the original root value remains in range, the root never decreases, positions between `root` and its first child (excluding `root`) as well as the prefix before `root` and suffix from `size` onward are preserved, and—together with `vec_sort`—that element multiplicities are preserved via [`permutation`](verification.md#element-multiplicity). If every parent beyond `root` satisfies heap order before sifting, every parent from `root` onward satisfies it afterward. `vec_sort` further proves `values[i] <= values[j]` for all `0 <= i <= j < len(values)`, allowing callers to pass the sorted vector straight to `vec_binary_search`. Concrete inputs are also tested in [standard library vector tests](../std/tests/vec.gd). `vec_is_sorted` scans adjacent pairs once and proves equivalence with pairwise non-decreasing order, so `if vec_is_sorted(values)` suffices to call `vec_binary_search`. `vec_clone` proves independent allocation, equal length, and element-wise equality.

### Radix Sort

`vec_radix_sort` exposes the same public contract as `vec_sort`: pairwise sortedness, element provenance, and multiplicity preservation (`permutation`). Proofs cover early returns, short-distance insertion, post-bucketing cleanup, and fallback to heapsort when the move limit is hit. During bucketing, `forall` and `count_if` prove that each bucket count equals the occurrences of its digit in the scanned prefix. Rearrangement uses swaps only, preserving all input elements even on early exit, and each recursive call retires at least 4 bits.

Verification covers the public postconditions, bounds safety, allocation sizes, and termination. It does not claim that every item lands in its target bucket after partitioning or that the fast path always completes; final sortedness is guaranteed by insertion sort or the heapsort fallback. The 16-level stack bound and O(n log n) worst-case time bound come from algorithmic analysis.

### Counting and Searching

`str_skip_space` and `str_word_end` prove that scanning stops at the first non-matching byte or `len(s)` without skipping any earlier stopping position.

Let `n = len(s)`. A byte begins a word precisely when it is non-whitespace and either lies at index 0 or immediately follows a whitespace byte. `str_word_count` proves its return value equals the exact count of such positions and satisfies `0 <= result <= n - n / 2` (i.e., at most ⌈n/2⌉ words, written to avoid `n + 1` overflow). Counting invariants are ghost-only; ordinary builds make a single linear pass.

```gordon
ghost ensures result == count_if(
    k in 0..len(s),
    (k == 0 || ascii_space(s[k - 1])) && !ascii_space(s[k])
);
```

`str_find` uses specialized 1- and 2-byte scans for short needles. Longer needles check `start` directly and filter subsequent candidates by first and last bytes; when a mismatch occurs after a long prefix, the loop remembers the mismatching byte offset and checks it first next time. Repeated false positives trigger [resampling and skipping impossible starts](find.md). These filters eliminate only provably non-matching candidates and still verify every byte before returning; worst-case runtime remains O(`len(s) * len(needle)`).

`str_find` proves that empty needles return `start`, non-empty hits match byte-for-byte with no earlier occurrence, and `-1` proves no occurrence exists from `start` onward. `str_match_at`, `str_starts_with`, and `str_ends_with` prove full byte-for-byte matching.

### Copying Strings

`str_trim` and `str_ascii_lower` require `len(s) <= I64_MAX - 4135`—the single-allocation byte-string ceiling of 2⁶³−4136 after reserving space for the length header, alignment, block header, and page rounding. Because the verifier models external inputs up to `I64_MAX` bytes, verified callers must establish this bound first.

Both prove bounds safety, valid slice/allocation sizes, and termination. `str_trim` proves the result is no longer than `s`, is empty iff `s` is all whitespace, has non-whitespace endpoints when non-empty, equals a contiguous slice of `s` byte-for-byte, and leaves only whitespace before and after that slice. `str_ascii_lower` proves preserved length, lowercasing of ASCII uppercase letters, and preservation of all other bytes. `buf_append` proves write range, copied bytes, untouched surrounding bytes, and returned offset. `bytes_hex` proves doubled length and exact high/low nibbles; `bytes_unhex` proves success iff input length is even and every byte is a hex digit, halving length on success (each output byte equal to its two hex digits) and returning `""` on failure. Proofs do not guarantee available host memory.

Run `gordon verify std --tests --function test_hex_all_bytes --total --locked` to check the [hex round-trip proof](../std/tests/text.gd). `_hex_roundtrip` proves that any byte string within the allocation ceiling encodes and decodes back to itself; the test entry also exercises bytes `0..255`, endpoints, casing, and the empty string.

## Fixed-Capacity Integer Containers

`int_map(n)` and `int_queue(n)` preallocate all storage for a fixed capacity `n` (zero allowed). Once constructed, every operation below reads and writes only the preallocated arrays, returns `i64` or `bool`, and performs no heap allocation. Keys, values, and queue entries all span the full `I64_MIN..I64_MAX` range.

The verifier proves that every operation preserves length and capacity invariants. Queue contracts additionally specify the exact post-state of every call: pushing writes only the current tail slot and leaves all slots and state unchanged when full; popping returns the previous head, advances modulo capacity, and returns `fallback` with unchanged state when empty. These hold for any valid queue state.

Map contracts cover empty initialization, key/value lookup witnesses, key/value/count updates on successful insertion, key presence and count decrement on successful removal, and full state preservation on failed insertion or removal. Lookup and removal scan at most one full wrap around the table, so lookup terminates even on a manually corrupted full table with no empty slots. Immediately looking up a key after a successful `put` always hits and returns the stored value regardless of `fallback`; overwriting an existing key always succeeds without changing size, even when the map is full. Proofs cover arbitrary collisions and wraparound along the linear probe sequence starting at the key's hash slot and stopping at the first empty slot.

Each successful `put` modifies at most one slot, and if that slot was occupied its key must equal the inserted key—so inserting other keys preserves lookup results for all previously present keys. Inserting any two distinct keys sequentially into an empty map of capacity at least 2 always succeeds and yields size 2, even if both keys hash to the same starting slot.

When size is positive, removing a present key always succeeds. If that key occupied a single slot, it is absent afterward. Removal never occupies a previously empty slot, every surviving key's entry remains stored in some occupied slot, and every remaining entry came from the prior table. [Map validity](../std/src/collections.gd) requires each key to occupy at most one slot with no empty slots along the probe chain from its hash position to its slot: an empty map is valid, `put` preserves validity, and `remove` preserves validity and reachability of all remaining keys whenever at least one empty slot exists. Code that mutates the underlying arrays directly must maintain these invariants manually.

The [sliding window test](../std/tests/collections.gd) starts with seven consecutive keys and on each step removes the oldest, inserts the next, and checks the removal status, size, and all seven values. Verify the entire loop with `gordon verify std --tests --function test_int_map_sliding_window --total --locked --timeout-ms 30000`, and see [collision and overwrite caller proofs](../tests/test_collection_contracts.py).

### Integer Map (IntMap)

| Operation | Contract |
| --- | --- |
| `int_map_capacity(m)`, `int_map_size(m)` | Returns maximum distinct key capacity and current entry count |
| `int_map_contains(m, key)` | Returns `true` if `key` is present |
| `int_map_get_or(m, key, fallback)` | Returns the value for `key`, or `fallback` if absent, without inserting |
| `int_map_put(m, key, value)` | Returns `true` on insert or update; full maps still allow updating existing keys, while new keys return `false` unchanged |
| `int_map_remove(m, key)` | Removes `key`, frees one slot of capacity, and returns `true`, or `false` if absent |

When `fallback` could also be a stored value, call `int_map_contains` to distinguish absence from a stored value matching `fallback`.

```gordon
let m = int_map(1);
assert(int_map_put(m, -7, 0));
assert(int_map_contains(m, -7));
assert(!int_map_put(m, 8, 1));
assert(int_map_put(m, -7, int_map_get_or(m, -7, 0) + 1));
assert(int_map_remove(m, -7));
assert(int_map_put(m, 8, 1));
```

A map for `n` keys allocates `2 * n + 1` slots, each storing two `i64` values and one occupancy byte. Collisions probe linearly with wraparound; deletion back-shifts displaced entries past the vacated slot rather than leaving tombstones. Under uniform hashing, lookup, insertion, update, and removal take O(1) expected time and O(n) worst-case time under heavy collision; capacity and size are always O(1).

### FIFO Queue (IntQueue)

`IntQueue` uses a circular vector of length `n`; all operations run in O(1) time.

- `int_queue_capacity(q)` returns the capacity; `int_queue_size(q)` returns the current item count.
- `int_queue_push(q, value)` appends `value` to the back and returns `true`, or returns `false` unchanged when full.
- `int_queue_pop_or(q, fallback)` removes and returns the front element, or returns `fallback` when empty. Check `int_queue_size(q)` beforehand to distinguish an empty queue from a stored value matching `fallback`.

### Capacity and Lifetimes

Let `L = INT_COLLECTION_VEC_LIMIT`, defined as `(I64_MAX - 8192) / 8`. Maps require `0 <= n <= (L - 1) / 2` and queues require `0 <= n <= L`; exceeding these bounds triggers a precondition failure. The limit reserves space for length fields, alignment, and allocator overhead; usable capacity still depends on available host memory and address space, and failed allocations trap at runtime.

Always construct and manipulate containers through the functions above rather than mutating their internal vector or buffer fields directly. Assignment and parameter passing share the underlying storage, including size and head indices; construct a fresh container when you need an independent copy. Container references remain valid throughout the enclosing `arena`. The compiler may reclaim unused temporary allocations, while unreclaimed storage lives until process exit at the latest; removing or popping elements simply frees existing slots for reuse. In the example below, updates pushed through an alias inside an inner `arena` remain visible afterward:

```gordon
let q = int_queue(2);
arena {
    let alias = q;
    assert(int_queue_push(alias, I64_MIN));
}
assert(int_queue_size(q) == 1);
assert(int_queue_pop_or(q, 0) == I64_MIN);
```
