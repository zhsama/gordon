// Keep the magnitude non-positive so I64_MIN never needs to be negated.
fn _int_digits(n: i64) -> i64
    requires n <= 0;
    ensures result >= 1 && result <= 19;
    ghost ensures result == 1 || _int_places(n, result);
    ghost ensures !_int_places(n, result + 1);
{
    if n > -10000 {
        if n > -100 {
            return if n > -10 { 1 } else { 2 };
        }
        return if n > -1000 { 3 } else { 4 };
    }
    if n > -100000000 {
        if n > -1000000 {
            return if n > -100000 { 5 } else { 6 };
        }
        return if n > -10000000 { 7 } else { 8 };
    }
    if n > -1000000000000 {
        if n > -10000000000 {
            return if n > -1000000000 { 9 } else { 10 };
        }
        return if n > -100000000000 { 11 } else { 12 };
    }
    if n > -10000000000000000 {
        if n > -100000000000000 {
            return if n > -10000000000000 { 13 } else { 14 };
        }
        return if n > -1000000000000000 { 15 } else { 16 };
    }
    if n > -100000000000000000 {
        return 17;
    }
    return if n > -1000000000000000000 { 18 } else { 19 };
}

// Count the sign as a byte and zero as a single digit.
pure fn _int_fits_width(value: i64, room: i64) -> bool {
    return if value < 0 {
        room >= 2 && !_int_places(value, room)
    } else {
        room >= 1 && (room >= 19 || !_int_places(-value, room + 1))
    };
}

pure fn _int_exact_width(value: i64, width: i64) -> bool {
    return _int_fits_width(value, width) && !_int_fits_width(value, width - 1);
}

// Each group starts at a power of ten. Apply signed division to the
// non-positive value to retain the full magnitude of I64_MIN.
pure fn _int_group(n: i64) -> i64 {
    return n / 10 / 10 / 10 / 10 / 10;
}

pure fn _int_digit_group(n: i64, offset: i64) -> i64 {
    return if offset == 0 {
        n
    } else if offset == 1 {
        n / 10
    } else if offset == 2 {
        n / 10 / 10
    } else if offset == 3 {
        n / 10 / 10 / 10
    } else {
        n / 10 / 10 / 10 / 10
    };
}

pure fn _int_ascii(n: i64, index: i64) -> i64 {
    return '0' - (
        if index < 5 {
            _int_digit_group(n, index)
        } else if index < 10 {
            _int_digit_group(_int_group(n), index - 5)
        } else if index < 15 {
            _int_digit_group(_int_group(_int_group(n)), index - 10)
        } else {
            _int_digit_group(_int_group(_int_group(_int_group(n))), index - 15)
        }
    ) % 10;
}

// Prove the signed remainder bounds independently of the buffer and its frame.
fn _int_last_digit(n: i64) -> i64
    requires n <= 0;
    ghost ensures ascii_digit(result);
    ghost ensures (result & 255) == result;
    ghost ensures n <= -10 || result == '0' - n;
    ghost ensures -n == -((n / 10) * 10) + (result - '0');
    ghost ensures result == '0' - n % 10;
    ghost ensures _int_last_fits(-(n / 10), result, n == I64_MIN);
{
    return '0' - n % 10;
}

// Return the new offset, or the original offset if the entire number does not fit.
fn _int_write(dst: buf, used: i64, value: i64) -> i64
    requires 0 <= used && used <= len(dst);
    modifies dst;
    ensures used <= result && result <= len(dst) && result - used <= 20;
    ghost ensures (result > used) == _int_fits_width(value, len(dst) - used);
    ghost ensures result == used || _int_exact_width(value, result - used);
    ghost ensures forall(k in 0..used, dst[k] == old(dst)[k]);
    ghost ensures forall(k in result..len(dst), dst[k] == old(dst)[k]);
    ghost ensures result == used || (dst[used + (if value < 0 { 1 } else { 0 })] == '0') == (
        value == 0
    );
    ghost ensures forall(
        k in used..result,
        if k == used && value < 0 { dst[k] == '-' } else { ascii_digit(dst[k]) }
    );
    ghost ensures result == used || forall(
        k in used + (if value < 0 { 1 } else { 0 })..result,
        dst[k] == _int_ascii(if value > 0 { -value } else { value }, result - k - 1)
    );
    ghost ensures result == used || fold_left(
        k in used + (if value < 0 { 1 } else { 0 })..result,
        v = 0,
        v * 10 + (dst[k] - '0')
    ) == (if value < 0 { -value } else { value });
    ghost ensures result == used || _int_last_fits(
        fold_left(
            k in used + (if value < 0 { 1 } else { 0 })..result - 1,
            v = 0,
            v * 10 + (dst[k] - '0')
        ),
        dst[result - 1],
        value < 0
    );
{
    var n = if value > 0 { -value } else { value };
    let sign = if value < 0 { 1 } else { 0 };
    let width = _int_digits(n) + sign;
    if width > len(dst) - used {
        return used;
    }
    let first = used + sign;
    let end = used + width;
    var i = end;
    while i > first
        ghost invariant first <= i && i <= end;
        ghost invariant n <= 0;
        ghost invariant i - first <= 1 || _int_places(n, i - first);
        ghost invariant !_int_places(n, i - first + 1);
        ghost invariant i != first + 1 || (n == 0) == (value == 0);
        ghost invariant i != first || (dst[first] == '0') == (value == 0);
        ghost invariant forall(k in 0..i, dst[k] == old(dst)[k]);
        ghost invariant forall(k in i..end, ascii_digit(dst[k]));
        ghost invariant forall(k in end..len(dst), dst[k] == old(dst)[k]);
        ghost invariant i - first <= 19;
        ghost invariant forall(
            k in first..i,
            _int_ascii(n, i - k - 1) == _int_ascii(
                if value > 0 { -value } else { value },
                end - k - 1
            )
        );
        ghost invariant forall(
            k in i..end,
            dst[k] == _int_ascii(if value > 0 { -value } else { value }, end - k - 1)
        );
        ghost invariant fold_left(k in i..end, v = -n, v * 10 + (dst[k] - '0')) == (
            if value < 0 { -value } else { value }
        );
        ghost invariant i == end || _int_last_fits(
            fold_left(k in i..end - 1, v = -n, v * 10 + (dst[k] - '0')),
            dst[end - 1],
            value < 0
        );
        decreases i - first;
    {
        i = i - 1;
        dst[i] = _int_last_digit(n);
        n = n / 10;
    }
    if value < 0 {
        dst[used] = '-';
    }
    return end;
}

/// Format a signed integer as decimal ASCII, without padding or a leading plus.
fn int_format(value: i64) -> str
    ensures 1 <= len(result) && len(result) <= 20;
    ghost ensures _int_exact_width(value, len(result));
    ghost ensures (result[if value < 0 { 1 } else { 0 }] == '0') == (value == 0);
    ghost ensures forall(
        k in 0..len(result),
        if k == 0 && value < 0 { result[k] == '-' } else { ascii_digit(result[k]) }
    );
    ghost ensures forall(
        k in (if value < 0 { 1 } else { 0 })..len(result),
        result[k] == _int_ascii(if value > 0 { -value } else { value }, len(result) - k - 1)
    );
    ghost ensures int::fits(result);
    ghost ensures _int_magnitude(result) == (if value < 0 { -value } else { value });
{
    let dst = buf(20);
    let end = _int_write(dst, 0, value);
    return text(dst, end);
}

/// Fixed-capacity byte writer. Use writer to construct it. Aliases share the cursor and bytes.
struct Writer { data: buf, used: vec }

/// Test whether a Writer maintains its cursor invariant.
pure fn writer_valid(w: Writer) -> bool {
    return len(w.used) == 1 && 0 <= w.used[0] && w.used[0] <= len(w.data);
}

pure fn _writer_valid(w: Writer) -> bool {
    return writer_valid(w);
}

/// Allocate an empty writer with room for exactly capacity bytes.
fn writer(capacity: i64) -> Writer
    requires 0 <= capacity && capacity <= I64_MAX - 4135;
    ensures len(result.data) == capacity && len(result.used) == 1 && result.used[0] == 0;
{
    return Writer(buf(capacity), vec(1));
}

/// Return the maximum number of bytes.
fn writer_capacity(w: Writer) -> i64
    ensures result == len(w.data);
{
    return len(w.data);
}

/// Return the number of bytes written since construction or the last clear.
fn writer_size(w: Writer) -> i64
    requires writer_valid(w);
    ensures result == w.used[0];
{
    return w.used[0];
}

/// Return the number of unused bytes remaining in the writer.
fn writer_remaining(w: Writer) -> i64
    requires writer_valid(w);
    ensures result == len(w.data) - w.used[0];
{
    return len(w.data) - w.used[0];
}

/// Reset the cursor without erasing or reallocating the underlying buffer.
fn writer_clear(w: Writer)
    requires writer_valid(w);
    modifies w;
    ensures w.used[0] == 0;
    ghost ensures forall(k in 0..len(w.data), w.data[k] == old(w).data[k]);
{
    w.used[0] = 0;
}

/// Copy the written prefix into an immutable string, preserving embedded NUL bytes.
fn writer_text(w: Writer) -> str
    requires writer_valid(w);
    ensures len(result) == w.used[0];
    ghost ensures forall(k in 0..len(result), result[k] == w.data[k]);
{
    return text(w.data, w.used[0]);
}

/// Append the complete string, returning false without changes if it does not fit.
fn writer_append(w: Writer, s: str) -> bool
    requires writer_valid(w);
    modifies w;
    ensures writer_valid(w);
    ghost ensures result == (len(s) <= len(w.data) - old(w).used[0]);
    ghost ensures w.used[0] == old(w).used[0] + (if result { len(s) } else { 0 });
    ghost ensures !result || forall(k in 0..len(s), w.data[old(w).used[0] + k] == s[k]);
    ghost ensures forall(k in 0..old(w).used[0], w.data[k] == old(w).data[k]);
    ghost ensures forall(k in w.used[0]..len(w.data), w.data[k] == old(w).data[k]);
{
    let used = w.used[0];
    if len(s) > len(w.data) - used {
        return false;
    }
    w.used[0] = buf_append(w.data, used, s);
    return true;
}

/// Append the complete string followed by LF, returning false without changes if it does not fit.
fn writer_append_line(w: Writer, s: str) -> bool
    requires writer_valid(w);
    modifies w;
    ensures writer_valid(w);
    ghost ensures result == (
        old(w).used[0] < len(w.data) && len(s) <= len(w.data) - old(w).used[0] - 1
    );
    ghost ensures w.used[0] == old(w).used[0] + (if result { len(s) + 1 } else { 0 });
    ghost ensures !result || forall(k in 0..len(s), w.data[old(w).used[0] + k] == s[k]);
    ghost ensures !result || w.data[old(w).used[0] + len(s)] == '\n';
    ghost ensures forall(k in 0..old(w).used[0], w.data[k] == old(w).data[k]);
    ghost ensures forall(k in w.used[0]..len(w.data), w.data[k] == old(w).data[k]);
{
    let used = w.used[0];
    let free = len(w.data) - used;
    if free == 0 || len(s) > free - 1 {
        return false;
    }
    let end = buf_append(w.data, used, s);
    w.data[end] = '\n';
    w.used[0] = end + 1;
    return true;
}

/// Append a byte. Return false without changes if full or outside 0..255.
fn writer_append_byte(w: Writer, b: i64) -> bool
    requires writer_valid(w);
    modifies w;
    ensures writer_valid(w);
    ghost ensures result == (0 <= b && b <= 255 && old(w).used[0] < len(w.data));
    ghost ensures w.used[0] == old(w).used[0] + (if result { 1 } else { 0 });
    ghost ensures !result || w.data[old(w).used[0]] == b;
    ghost ensures forall(k in 0..old(w).used[0], w.data[k] == old(w).data[k]);
    ghost ensures forall(k in w.used[0]..len(w.data), w.data[k] == old(w).data[k]);
{
    let used = w.used[0];
    if b < 0 || b > 255 || used == len(w.data) {
        return false;
    }
    w.data[used] = b;
    w.used[0] = used + 1;
    return true;
}

/// Append signed decimal ASCII without a temporary string. On failure nothing changes.
fn writer_append_int(w: Writer, value: i64) -> bool
    requires writer_valid(w);
    modifies w;
    ensures writer_valid(w);
    ghost ensures result == _int_fits_width(value, len(w.data) - old(w).used[0]);
    ghost ensures result || w.used[0] == old(w).used[0];
    ghost ensures !result || _int_exact_width(value, w.used[0] - old(w).used[0]);
    ghost ensures forall(k in 0..old(w).used[0], w.data[k] == old(w).data[k]);
    ghost ensures forall(k in w.used[0]..len(w.data), w.data[k] == old(w).data[k]);
    ghost ensures !result || (w.data[old(w).used[0] + (if value < 0 { 1 } else { 0 })] == '0') == (
        value == 0
    );
    ghost ensures forall(
        k in old(w).used[0]..w.used[0],
        if k == old(w).used[0] && value < 0 { w.data[k] == '-' } else { ascii_digit(w.data[k]) }
    );
    ghost ensures !result || forall(
        k in old(w).used[0] + (if value < 0 { 1 } else { 0 })..w.used[0],
        w.data[k] == _int_ascii(if value > 0 { -value } else { value }, w.used[0] - k - 1)
    );
{
    let used = w.used[0];
    let end = _int_write(w.data, used, value);
    w.used[0] = end;
    return end > used;
}

/// Append signed decimal ASCII followed by LF without a temporary string.
/// On failure nothing changes.
fn writer_append_int_line(w: Writer, value: i64) -> bool
    requires writer_valid(w);
    modifies w;
    ensures writer_valid(w);
    ghost ensures result == (
        old(w).used[0] < len(w.data) && _int_fits_width(value, len(w.data) - old(w).used[0] - 1)
    );
    ghost ensures result || w.used[0] == old(w).used[0];
    ghost ensures !result || _int_exact_width(value, w.used[0] - old(w).used[0] - 1);
    ghost ensures forall(k in 0..old(w).used[0], w.data[k] == old(w).data[k]);
    ghost ensures forall(k in w.used[0]..len(w.data), w.data[k] == old(w).data[k]);
    ghost ensures !result || w.data[w.used[0] - 1] == '\n';
    ghost ensures !result || (w.data[old(w).used[0] + (if value < 0 { 1 } else { 0 })] == '0') == (
        value == 0
    );
    ghost ensures !result || forall(
        k in old(w).used[0]..w.used[0] - 1,
        if k == old(w).used[0] && value < 0 { w.data[k] == '-' } else { ascii_digit(w.data[k]) }
    );
    ghost ensures !result || forall(
        k in old(w).used[0] + (if value < 0 { 1 } else { 0 })..w.used[0] - 1,
        w.data[k] == _int_ascii(if value > 0 { -value } else { value }, w.used[0] - 1 - k - 1)
    );
{
    let used = w.used[0];
    let free = len(w.data) - used;
    if free < 21 {
        if free == 0 {
            return false;
        }
        let n = if value > 0 { -value } else { value };
        let width = _int_digits(n) + (if value < 0 { 1 } else { 0 });
        if width > free - 1 {
            return false;
        }
    }
    let end = _int_write(w.data, used, value);
    w.data[end] = '\n';
    w.used[0] = end + 1;
    return true;
}
