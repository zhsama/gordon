fn test_first_separator() {
    let data = "key=value=2";
    let cut = split_once(data, '=', 0, len(data));
    assert(cut.left_end == 3 && cut.right_start == 4);
    assert(slice(data, 0, cut.left_end) == "key");
    assert(slice(data, cut.right_start, len(data)) == "value=2");
}

fn test_empty_and_missing() {
    let empty = split_once("", '=', 0, 0);
    assert(empty.left_end == 0 && empty.right_start == 0);
    let missing = split_once("key", '=', 0, 3);
    assert(missing.left_end == 3 && missing.right_start == 3);
}

fn test_empty_fields() {
    let first = split_once("==a", '=', 0, 3);
    assert(first.left_end == 0 && first.right_start == 1);
    let last = split_once("key=", '=', 0, 4);
    assert(last.left_end == 3 && last.right_start == 4);
    let only = split_once("=", '=', 0, 1);
    assert(only.left_end == 0 && only.right_start == 1);
}

fn test_half_open_range() {
    let data = "=ab=c=";
    let inside = split_once(data, '=', 1, 5);
    assert(inside.left_end == 3 && inside.right_start == 4);
    let before = split_once(data, '=', 1, 3);
    assert(before.left_end == 3 && before.right_start == 3);
    let empty = split_once(data, '=', 3, 3);
    assert(empty.left_end == 3 && empty.right_start == 3);
}

// Keep the full byte-table invariant in a parameterized helper so path
// feasibility stays small while proving every offset in 0..size.
fn _check_all_byte_values(size: i64)
    requires 0 <= size && size <= 256;
{
    let bytes = buf(size);
    for i in 0..size
        ghost invariant forall(k in 0..i, bytes[k] == k);
    {
        bytes[i] = i;
    }
    let data = text(bytes, len(bytes));
    for byte in 0..size {
        let cut = split_once(data, byte, 0, len(data));
        ghost assert(data[byte] == byte);
        ghost assert(cut.left_end <= byte && data[cut.left_end] == cut.left_end);
        assert(cut.left_end == byte && cut.right_start == byte + 1);
    }
}

fn test_all_byte_values() {
    _check_all_byte_values(256);
}

fn test_separator_argument() {
    assert(parse_separator("0") == 0);
    assert(parse_separator("+061") == '=');
    assert(parse_separator("255") == 255);
    assert(parse_separator("") == -1);
    assert(parse_separator("61x") == -1);
    assert(parse_separator("-1") == -1);
    assert(parse_separator("256") == -1);
    assert(parse_separator("9223372036854775808") == -1);
}
