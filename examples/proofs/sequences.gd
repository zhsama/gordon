fn byte_at(s: str, i: i64) -> i64
    requires i >= 0 && i < len(s);
    ensures result == s[i];
    ensures result >= 0 && result <= 255;
{
    return s[i];
}

fn lookup_or(values: vec, i: i64, fallback: i64) -> i64
    ensures i < 0 || i >= len(values) || result == values[i];
    ensures (i >= 0 && i < len(values)) || result == fallback;
{
    if i >= 0 && i < len(values) {
        return values[i];
    }
    return fallback;
}

fn first_or_zero(data: buf) -> i64
    ensures len(data) != 0 || result == 0;
    ensures len(data) == 0 || result == data[0];
{
    if len(data) == 0 {
        return 0;
    }
    return data[0];
}

fn fill_last(n: i64, value: i64) -> i64
    requires n > 0 && n <= 1024;
    ensures result == (value & 255);
{
    let data = buf(n);
    var i = 0;
    while i < n
        invariant i >= 0 && i <= n;
        invariant i == 0 || data[i - 1] == (value & 255);
        decreases n - i;
    {
        data[i] = value;
        i = i + 1;
    }
    return data[n - 1];
}

fn test_sequences() -> i64 {
    let s = "中\0\xff";
    assert(len(s) == 5);
    assert(byte_at(s, 0) == 0xe4);
    assert(byte_at(s, 3) == 0);
    assert(byte_at(s, 4) == 255);
    assert(s == "\xe4\xb8\xad\x00\xff");
    assert(first_or_zero(buf(0)) == 0);
    let data = buf(1);
    assert(data[0] == 0);
    data[0] = -1;
    assert(first_or_zero(data) == 255);
    assert(fill_last(8, 257) == 1);
    let values = vec(1);
    values[0] = -9223372036854775808;
    assert(lookup_or(values, 0, 7) == -9223372036854775808);
    assert(lookup_or(values, -1, 7) == 7);
    assert(lookup_or(values, len(values), 7) == 7);
    return 0;
}
