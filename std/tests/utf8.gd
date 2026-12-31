fn check_utf8_round_trip(value: i64) {
    let encoded = utf8_encode(value);
    if value < 0 || value > 0x10ffff || (value >= 0xd800 && value <= 0xdfff) {
        assert(!encoded.ok && encoded.value == "");
        return;
    }
    assert(encoded.ok);
    let decoded = utf8_decode(encoded.value, 0);
    assert(decoded.ok && decoded.value == value);
    assert(decoded.width == len(encoded.value) && decoded.error == -1);
}

fn test_utf8_round_trip() {
    check_utf8_round_trip(I64_MIN);
    check_utf8_round_trip(I64_MAX);
    for value in -1..0x110001 {
        arena {
            check_utf8_round_trip(value);
        }
    }
}

fn check_utf8_scalar(value: i64, bytes: str)
    ghost requires len(bytes) > 0 && len(bytes) == _utf8_span(bytes, 0);
    ghost requires value == _utf8_payload(bytes, 0, len(bytes));
{
    let encoded = utf8_encode(value);
    assert(encoded.ok && encoded.value == bytes);
    let decoded = utf8_decode(bytes, 0);
    assert(decoded.ok && decoded.value == value);
    assert(decoded.width == len(bytes) && decoded.error == -1);
    let total = utf8_count(bytes);
    assert(total.ok && total.count == 1 && total.error == -1);
}

fn test_utf8_scalar_boundaries() {
    check_utf8_scalar(0, "\0");
    check_utf8_scalar(0x7f, "\x7f");
    check_utf8_scalar(0x80, "\xc2\x80");
    check_utf8_scalar(0x7ff, "\xdf\xbf");
    check_utf8_scalar(0x800, "\xe0\xa0\x80");
    check_utf8_scalar(0xd7ff, "\xed\x9f\xbf");
    check_utf8_scalar(0xe000, "\xee\x80\x80");
    check_utf8_scalar(0xfffd, "\xef\xbf\xbd");
    check_utf8_scalar(0xffff, "\xef\xbf\xbf");
    check_utf8_scalar(0x10000, "\xf0\x90\x80\x80");
    check_utf8_scalar(0x10ffff, "\xf4\x8f\xbf\xbf");
}

fn test_utf8_mixed_offsets() {
    let data = "A猫😀\0é";
    let total = check_utf8_count(data, 5, -1);
    assert(utf8_valid(data) && len(data) == 11);
    assert(total.ok && total.count == 5 && total.error == -1);
    let cat = utf8_decode(data, 1);
    assert(cat.ok && cat.value == 0x732b && cat.width == 3);
    let face = utf8_decode(data, 1 + cat.width);
    assert(face.ok && face.value == 0x1f600 && face.width == 4);
    let nul = utf8_decode(data, 8);
    assert(nul.ok && nul.value == 0 && nul.width == 1);
    let last = utf8_decode(data, 9);
    assert(last.ok && last.value == 0xe9 && last.width == 2);
    check_utf8_combining_mark();
}

fn check_utf8_combining_mark() {
    assert(utf8_count("e\xcc\x81").count == 2);
}

fn test_utf8_decode_local_boundaries() {
    let empty = utf8_count("");
    assert(utf8_valid("") && empty.ok && empty.count == 0 && empty.error == -1);
    let data = "\xff猫\xff";
    let cat = utf8_decode(data, 1);
    assert(cat.ok && cat.value == 0x732b && cat.width == 3);
    let middle = utf8_decode(data, 2);
    assert(!middle.ok && middle.width == 0 && middle.error == 2);
    let end = utf8_decode(data, len(data));
    assert(!end.ok && end.value == 0 && end.width == 0 && end.error == len(data));
}

// Once a scan has stopped, every strictly longer scan has already failed.
// Compare both counts in each direction. Equal counts need no runtime iterations.
fn check_utf8_stop(s: str, n: i64, error: i64, other: i64)
    ghost requires n >= 0 && _utf8_stopped(s, _utf8_end(s, n), error);
    ghost ensures other <= n || _utf8_end(s, other) == -1;
{
    if other <= n {
        return;
    }
    var i = n;
    while i < other
        ghost invariant n <= i && (i == other || i < other);
        ghost invariant i == n || _utf8_end(s, i) == -1;
        decreases other - i;
    {
        i = i + 1;
    }
}

fn check_utf8_count(s: str, n: i64, error: i64) -> Utf8Count
    ghost requires n >= 0 && _utf8_stopped(s, _utf8_end(s, n), error);
    ghost ensures result.count == n && result.error == error && result.ok == (error == -1);
{
    let total = utf8_count(s);
    check_utf8_stop(s, n, error, total.count);
    check_utf8_stop(s, total.count, total.error, n);
    return total;
}

fn check_utf8_error(bytes: str, bad: i64)
    ghost requires len(bytes) >= 1 && len(bytes) <= I64_MAX - 4135 - len("猫\0!");
    ghost requires bad >= 0 && _utf8_span(bytes, 0) == -bad;
{
    let prefix = "猫\0!";
    let data = concat(prefix, bytes);
    let start = len(prefix);
    let total = check_utf8_count(data, 3, start + bad);
    let decoded = utf8_decode(data, start);
    assert(!decoded.ok && decoded.value == 0 && decoded.width == 0);
    assert(decoded.error == start + bad);
    assert(!total.ok && total.count == 3 && total.error == start + bad);
    assert(decoded.error == total.error);
    assert(!utf8_valid(data));
}

fn test_utf8_invalid_forms() {
    check_utf8_error("\x80", 0);
    check_utf8_error("\xbf", 0);
    check_utf8_error("\xc0\x80", 0);
    check_utf8_error("\xc1\xbf", 0);
    check_utf8_error("\xe0\x9f\xbf", 1);
    check_utf8_error("\xed\xa0\x80", 1);
    check_utf8_error("\xed\xbf\xbf", 1);
    check_utf8_error("\xf0\x8f\xbf\xbf", 1);
    check_utf8_error("\xf4\x90\x80\x80", 1);
    check_utf8_error("\xf5\x80\x80\x80", 0);
    check_utf8_error("\xff", 0);
}

fn test_utf8_bad_and_missing_continuations() {
    check_utf8_error("\xc2A", 1);
    check_utf8_error("\xe1\x80\xc0", 2);
    check_utf8_error("\xf1\x80\x80\0\xff", 3);
    check_utf8_error("\xc2", 1);
    check_utf8_error("\xe0\xa0", 2);
    check_utf8_error("\xf0\x90\x80", 3);
    check_utf8_error("\xf0\x80", 1);
    check_utf8_error("\xf1\x80A", 2);
}

fn check_utf8_unencodable(value: i64)
    ghost requires value < 0 || value > 0x10ffff || (value >= 0xd800 && value <= 0xdfff);
{
    let encoded = utf8_encode(value);
    assert(!encoded.ok && encoded.value == "");
}

fn test_utf8_encode_rejects_non_scalars() {
    check_utf8_unencodable(I64_MIN);
    check_utf8_unencodable(-1);
    check_utf8_unencodable(0xd800);
    check_utf8_unencodable(0xdfff);
    check_utf8_unencodable(0x110000);
    check_utf8_unencodable(I64_MAX);
}
