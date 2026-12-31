/// Test for space, horizontal tab, LF, vertical tab, form feed or CR.
pure fn ascii_space(b: i64) -> bool {
    return b == ' ' || (b >= 9 && b <= 13);
}

/// Test for an ASCII decimal digit.
pure fn ascii_digit(b: i64) -> bool {
    return b >= '0' && b <= '9';
}

/// Map ASCII A-Z to a-z and leave all other values unchanged.
fn ascii_lower(b: i64) -> i64
    ghost ensures b < 'A' || b > 'Z' || result == b + 32;
    ghost ensures (b >= 'A' && b <= 'Z') || result == b;
{
    if b >= 'A' && b <= 'Z' {
        return b + ('a' - 'A');
    }
    return b;
}

pure fn _is_hex_digit(b: i64) -> bool {
    return ascii_digit(b) || ((b | 32) >= 'a' && (b | 32) <= 'f');
}

/// Return the value of a hexadecimal digit, or -1 for other bytes.
fn ascii_hex_value(b: i64) -> i64
    ghost ensures -1 <= result && result <= 15;
    ghost ensures (result >= 0) == _is_hex_digit(b);
    // Digits carry their value in the low nibble. A-F and a-f set bit 6 and need 9 added.
    ghost ensures result < 0 || result == (b & 15) + 9 * ((b >> 6) & 1);
{
    if ascii_digit(b) {
        return b - '0';
    }
    let lower = ascii_lower(b);
    if lower >= 'a' && lower <= 'f' {
        return lower - 'a' + 10;
    }
    return -1;
}

/// Write s at offset used in dst and return the next free offset.
/// The entire string must fit. Bytes outside the written range are unchanged.
fn buf_append(dst: buf, used: i64, s: str) -> i64
    requires used >= 0 && used <= len(dst);
    requires len(s) <= len(dst) - used;
    modifies dst;
    ensures result == used + len(s);
    ghost ensures forall(k in 0..len(s), dst[used + k] == s[k]);
    ghost ensures forall(k in 0..used, dst[k] == old(dst)[k]);
    ghost ensures forall(k in result..len(dst), dst[k] == old(dst)[k]);
{
    for i in 0..len(s)
        ghost invariant forall(k in 0..i, dst[used + k] == s[k]);
        ghost invariant forall(k in 0..used, dst[k] == old(dst)[k]);
        ghost invariant forall(k in used + i..len(dst), dst[k] == old(dst)[k]);
    {
        dst[used + i] = s[i];
    }
    return used + len(s);
}

const bytes::HEX_DIGITS: str = "0123456789abcdef";

// Both indices must be safe for any i64, even though callers pass bytes.
pure fn _hex_pair(b: i64, hi: i64, lo: i64) -> bool {
    return hi == bytes::HEX_DIGITS[(b >> 4) & 15] && lo == bytes::HEX_DIGITS[b & 15];
}

/// Encode every byte as two lowercase hexadecimal digits.
fn bytes_hex(s: str) -> str
    requires len(s) <= (I64_MAX - 4135) / 2;
    ensures len(result) == 2 * len(s);
    ghost ensures forall(k in 0..len(result), _is_hex_digit(result[k]));
    ghost ensures forall(k in 0..len(s), _hex_pair(s[k], result[2 * k], result[2 * k + 1]));
{
    let digits = bytes::HEX_DIGITS;
    let out = buf(len(s) * 2);
    for i in 0..len(s)
        ghost invariant forall(k in 0..2 * i, _is_hex_digit(out[k]));
        ghost invariant forall(k in 0..i, _hex_pair(s[k], out[2 * k], out[2 * k + 1]));
    {
        out[2 * i] = digits[s[i] >> 4];
        out[2 * i + 1] = digits[s[i] & 15];
    }
    return text(out, len(out));
}

/// A byte string or a failed conversion with ok = false and an empty value.
struct BytesResult { ok: bool, value: str }

/// Decode pairs of hexadecimal digits of either case. Reject all separators.
fn bytes_unhex(s: str) -> BytesResult
    ensures result.ok || len(result.value) == 0;
    ensures !result.ok || 2 * len(result.value) == len(s);
    ghost ensures result.ok == (len(s) % 2 == 0 && forall(k in 0..len(s), _is_hex_digit(s[k])));
    ghost ensures !result.ok || forall(
        k in 0..len(result.value),
        result.value[k] == ((s[2 * k] & 15) + 9 * ((s[2 * k] >> 6) & 1)) * 16 + (s[2 * k + 1] & 15) + 9 * (
            (s[2 * k + 1] >> 6) & 1
        )
    );
{
    if len(s) % 2 != 0 {
        return BytesResult(false, "");
    }
    let out = buf(len(s) / 2);
    for i in 0..len(out)
        ghost invariant forall(k in 0..2 * i, _is_hex_digit(s[k]));
        ghost invariant forall(
            k in 0..i,
            out[k] == ((s[2 * k] & 15) + 9 * ((s[2 * k] >> 6) & 1)) * 16 + (s[2 * k + 1] & 15) + 9 * (
                (s[2 * k + 1] >> 6) & 1
            )
        );
    {
        let hi = ascii_hex_value(s[2 * i]);
        let lo = ascii_hex_value(s[2 * i + 1]);
        if hi < 0 || lo < 0 {
            return BytesResult(false, "");
        }
        out[i] = hi * 16 + lo;
    }
    return BytesResult(true, text(out, len(out)));
}
