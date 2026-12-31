/// A decoded Unicode scalar and its byte width, or two zeros on failure.
/// The error offset is -1 on success and len(s) for missing bytes.
struct Utf8Decode { ok: bool, value: i64, width: i64, error: i64 }

/// Number of complete scalars before the first malformed sequence.
/// On success count covers the entire string and error is -1.
struct Utf8Count { ok: bool, count: i64, error: i64 }

pure fn _utf8_width(value: i64) -> i64 {
    return if value < 0 || (value >= 0xd800 && value <= 0xdfff) || value > 0x10ffff {
        0
    } else if value < 0x80 {
        1
    } else if value < 0x800 {
        2
    } else if value < 0x10000 {
        3
    } else {
        4
    };
}

pure fn _utf8_continuation(b: i64) -> bool {
    return 0x80 <= b && b <= 0xbf;
}

// Valid second bytes keep the scalar in the shortest form and outside the surrogate range.
pure fn _utf8_second(lead: i64, b: i64) -> bool {
    return _utf8_continuation(b) && (lead != 0xe0 || b >= 0xa0) && (lead != 0xed || b <= 0x9f) && (
        lead != 0xf0 || b >= 0x90
    ) && (lead != 0xf4 || b <= 0x8f);
}

pure fn _utf8_span(s: str, start: i64) -> i64 {
    return if start < 0 || start >= len(s) {
        0
    } else if s[start] <= 0x7f {
        1
    } else if s[start] < 0xc2 || s[start] > 0xf4 {
        0
    } else if len(s) - start < 2 || !_utf8_second(s[start], s[start + 1]) {
        -1
    } else if s[start] <= 0xdf {
        2
    } else if len(s) - start < 3 || !_utf8_continuation(s[start + 2]) {
        -2
    } else if s[start] <= 0xef {
        3
    } else if len(s) - start < 4 || !_utf8_continuation(s[start + 3]) {
        -3
    } else {
        4
    };
}

pure fn _utf8_payload(s: str, start: i64, width: i64) -> i64 {
    return if start < 0 || width <= 0 || width > len(s) - start {
        0
    } else if width == 1 {
        s[start]
    } else {
        fold_left(k in 1..width, v = s[start] & (0x7f >> width), (v << 6) | (s[start + k] & 0x3f))
    };
}

// A positive width advances the scan. Otherwise -result is the relative
// offset of the first bad or missing byte, including zero for a bad lead.
fn _utf8_step(s: str, start: i64) -> i64
    requires start >= 0 && start <= len(s);
    ensures result >= -3 && result <= 4;
    ensures result <= len(s) - start && -result <= len(s) - start;
    ensures start != len(s) || result == 0;
    ghost ensures result == _utf8_span(s, start);
    ghost ensures result <= 0 || _utf8_covered(s, start) || forall(
        k in start..start + result,
        _utf8_at(s, k, s[k])
    );
{
    let left = len(s) - start;
    if left == 0 {
        return 0;
    }
    let lead = s[start];
    if lead < 0x80 {
        return 1;
    }
    if lead < 0xc2 || lead > 0xf4 {
        return 0;
    }
    if left < 2 {
        return -1;
    }
    let second = s[start + 1];
    if second < 0x80 || second > 0xbf {
        return -1;
    }
    if lead < 0xe0 {
        return 2;
    }

    // These four lead bytes narrow the second byte's range to exclude
    // overlong forms, surrogates and values above U+10FFFF.
    if (lead == 0xe0 && second < 0xa0) || (lead == 0xed && second >= 0xa0) {
        return -1;
    }
    if (lead == 0xf0 && second < 0x90) || (lead == 0xf4 && second >= 0x90) {
        return -1;
    }
    if left < 3 || (s[start + 2] & 0xc0) != 0x80 {
        return -2;
    }
    if lead < 0xf0 {
        return 3;
    }
    if left < 4 || (s[start + 3] & 0xc0) != 0x80 {
        return -3;
    }
    return 4;
}

/// Decode only the scalar at start. At end of input or on malformed bytes,
/// report the first bad or missing byte without consuming any input.
fn utf8_decode(s: str, start: i64) -> Utf8Decode
    requires start >= 0 && start <= len(s);
    ensures result.ok == (result.width > 0);
    ensures result.width >= 0 && result.width <= 4 && result.width <= len(s) - start;
    ensures result.ok || (result.value == 0 && result.error >= start && result.error <= len(s));
    ensures !result.ok || result.error == -1;
    ghost ensures _utf8_span(s, start) == (
        if result.ok { result.width } else { start - result.error }
    );
    ghost ensures !result.ok || result.width == _utf8_width(result.value);
    ghost ensures !result.ok || result.value == _utf8_payload(s, start, result.width);
{
    let step = _utf8_step(s, start);
    if step <= 0 {
        return Utf8Decode(false, 0, 0, start - step);
    }
    if step == 1 {
        return Utf8Decode(true, s[start], 1, -1);
    }
    var value = s[start] & (0x7f >> step);
    for i in 1..step
        ghost invariant value == fold_left(
            k in 1..i,
            v = s[start] & (0x7f >> step),
            (v << 6) | (s[start + k] & 0x3f)
        );
    {
        value = (value << 6) | (s[start + i] & 0x3f);
    }
    return Utf8Decode(true, value, step, -1);
}

// The lead of a multibyte scalar covers at most three following bytes.
pure fn _utf8_covered(s: str, i: i64) -> bool {
    return i <= len(s) && (
        (i >= 1 && s[i - 1] >= 0xc2) || (i >= 2 && s[i - 2] >= 0xe0) || (i >= 3 && s[i - 3] >= 0xf0)
    );
}

pure fn _utf8_at(s: str, k: i64, b: i64) -> bool {
    return if _utf8_covered(s, k) {
        k > 0 && k <= len(s) && _utf8_second(s[k - 1], b)
    } else {
        b < 0x80 || (b >= 0xc2 && b <= 0xf4)
    };
}

pure fn _utf8_valid_prefix(s: str, end: i64) -> bool {
    return end <= len(s) && forall(k in 0..end, _utf8_at(s, k, s[k]));
}

// After the first failed advance, no longer prefix can be valid.
pure fn _utf8_advance(pos: i64, step: i64) -> i64 {
    return if step > 0 { pos + step } else { -1 };
}

pure fn _utf8_end(s: str, n: i64) -> i64 {
    return fold_left(k in 0..n, pos = 0, _utf8_advance(pos, _utf8_span(s, pos)));
}

pure fn _utf8_stopped(s: str, pos: i64, error: i64) -> bool {
    return if error == -1 {
        pos == len(s)
    } else {
        pos >= 0 && pos < len(s) && pos <= error && error == pos - _utf8_span(s, pos)
    };
}

/// Count scalars in one pass. On failure return the valid prefix count
/// and the absolute offset of the first bad or missing byte.
fn utf8_count(s: str) -> Utf8Count
    ensures result.count >= 0 && result.count <= len(s);
    ensures result.ok == (result.error == -1);
    ensures result.ok || (result.count <= result.error && result.error <= len(s));
    ensures len(s) != 0 || (result.ok && result.count == 0);
    ghost ensures len(s) == 0 || (result.ok && result.count == 1) == (_utf8_span(s, 0) == len(s));
    ghost ensures _utf8_stopped(s, _utf8_end(s, result.count), result.error);
    ghost ensures result.ok || result.error == len(s) || !_utf8_at(s, result.error, s[result.error]);
    ghost ensures result.ok == (_utf8_valid_prefix(s, len(s)) && !_utf8_covered(s, len(s)));
{
    var i = 0;
    var count = 0;
    while i < len(s)
        invariant i >= 0 && i <= len(s);
        invariant count >= 0 && count <= i;
        ghost invariant _utf8_valid_prefix(s, i);
        ghost invariant !_utf8_covered(s, i);
        ghost invariant i == _utf8_end(s, count);
        ghost invariant (count == 0) == (i == 0);
        ghost invariant i == 0 || _utf8_span(s, 0) <= i && (count == 1) == (_utf8_span(s, 0) == i);
        decreases len(s) - i;
    {
        let step = _utf8_step(s, i);
        if step <= 0 {
            return Utf8Count(false, count, i - step);
        }
        i = i + step;
        count = count + 1;
    }
    return Utf8Count(true, count, -1);
}

/// Test whether the entire byte string is well-formed UTF-8.
fn utf8_valid(s: str) -> bool
    ensures len(s) != 0 || result;
    ghost ensures result == (_utf8_valid_prefix(s, len(s)) && !_utf8_covered(s, len(s)));
{
    arena {
        return utf8_count(s).ok;
    }
}

/// Encode one Unicode scalar in its shortest form. Reject surrogates and
/// out-of-range integers with ok = false and an empty string.
fn utf8_encode(value: i64) -> BytesResult
    ensures result.ok == (value >= 0 && value <= 0x10ffff && (value < 0xd800 || value > 0xdfff));
    ensures result.ok || len(result.value) == 0;
    ensures !result.ok || (len(result.value) >= 1 && len(result.value) <= 4);
    ghost ensures len(result.value) == _utf8_width(value);
    ghost ensures !result.ok || _utf8_span(result.value, 0) == len(result.value);
    ghost ensures !result.ok || _utf8_payload(result.value, 0, len(result.value)) == value;
{
    if value < 0 || value > 0x10ffff || (value >= 0xd800 && value <= 0xdfff) {
        return BytesResult(false, "");
    }
    let out = buf(4);
    if value < 0x80 {
        out[0] = value;
        return BytesResult(true, text(out, 1));
    }
    if value < 0x800 {
        out[0] = 0xc0 | (value >> 6);
        out[1] = 0x80 | (value & 0x3f);
        return BytesResult(true, text(out, 2));
    }
    if value < 0x10000 {
        out[0] = 0xe0 | (value >> 12);
        out[1] = 0x80 | ((value >> 6) & 0x3f);
        out[2] = 0x80 | (value & 0x3f);
        return BytesResult(true, text(out, 3));
    }
    out[0] = 0xf0 | (value >> 18);
    out[1] = 0x80 | ((value >> 12) & 0x3f);
    out[2] = 0x80 | ((value >> 6) & 0x3f);
    out[3] = 0x80 | (value & 0x3f);
    return BytesResult(true, text(out, 4));
}
