const _B64_DIGITS: str = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

/// A failed decode returns an empty buffer.
struct Base64Result { ok: bool, data: buf }

fn _base64_encode(src: buf, dst: buf)
    modifies dst;
{
    let digits = _B64_DIGITS;
    for group in 0..len(dst) / 4 {
        let i = group * 3;
        let o = group * 4;
        if i >= len(src) {
            return;
        }
        let a = src[i];
        let b = if i + 1 < len(src) { src[i + 1] } else { 0 };
        let c = if i + 2 < len(src) { src[i + 2] } else { 0 };
        dst[o] = digits[a >> 2];
        dst[o + 1] = digits[((a & 3) << 4) | (b >> 4)];
        dst[o + 2] = if i + 1 < len(src) { digits[((b & 15) << 2) | (c >> 6)] } else { '=' };
        dst[o + 3] = if i + 2 < len(src) { digits[c & 63] } else { '=' };
    }
}

/// Encode with the standard RFC 4648 alphabet, padding and no line breaks.
fn base64_encode_buf(src: buf) -> buf
    requires len(src) <= (I64_MAX - 4135) / 4 * 3;
    ensures len(result) == (len(src) + 2) / 3 * 4;
{
    let dst = buf((len(src) + 2) / 3 * 4);
    _base64_encode(src, dst);
    return dst;
}

/// Encode the raw bytes of a string using padded RFC 4648 Base64.
fn base64_encode_str(src: str) -> str
    requires len(src) <= (I64_MAX - 4135) / 4 * 3;
    ensures len(result) == (len(src) + 2) / 3 * 4;
{
    let bytes = buf(len(src));
    buf_append(bytes, 0, src);
    let encoded = base64_encode_buf(bytes);
    return text(encoded, len(encoded));
}

fn _base64_size(src: buf) -> i64
    ensures -1 <= result && result <= len(src) / 4 * 3;
    ensures result < 0 || (len(src) % 4 == 0 && result >= len(src) / 4 * 3 - 2);
{
    let n = len(src);
    if n % 4 != 0 {
        return -1;
    }
    let full = n / 4 * 3;
    if n == 0 || src[n - 1] != '=' {
        return full;
    }
    return if src[n - 2] == '=' { full - 2 } else { full - 1 };
}

fn _base64_digit(c: i64) -> i64
    ensures -1 <= result && result <= 63;
{
    if 'A' <= c && c <= 'Z' {
        return c - 'A';
    }
    if 'a' <= c && c <= 'z' {
        return c - 'a' + 26;
    }
    if '0' <= c && c <= '9' {
        return c - '0' + 52;
    }
    if c == '+' {
        return 62;
    }
    if c == '/' {
        return 63;
    }
    return -1;
}

/// Decode canonical padded Base64 into a distinct dst buffer. Return the
/// byte count or -1 for invalid input or insufficient space. Discard any
/// partially written prefix on error.
fn base64_decode_into(src: buf, dst: buf) -> i64
    modifies dst;
    ensures -1 <= result && result <= len(dst);
    ensures result <= len(src) / 4 * 3;
{
    let size = _base64_size(src);
    if size < 0 || size > len(dst) {
        return -1;
    }
    for group in 0..len(src) / 4 {
        let i = group * 4;
        let o = group * 3;
        let a = _base64_digit(src[i]);
        let b = _base64_digit(src[i + 1]);
        let c = if o + 1 < size { _base64_digit(src[i + 2]) } else { 0 };
        let d = if o + 2 < size { _base64_digit(src[i + 3]) } else { 0 };
        if (a | b | c | d) < 0 {
            return -1;
        }
        if (o + 1 == size && (b & 15) != 0) || (o + 2 == size && (c & 3) != 0) {
            return -1;
        }
        dst[o] = (a << 2) | (b >> 4);
        if o + 1 < size {
            dst[o + 1] = (b << 4) | (c >> 2);
        }
        if o + 2 < size {
            dst[o + 2] = (c << 6) | d;
        }
    }
    return size;
}

/// Reject non-alphabet bytes, misplaced or missing padding and nonzero pad bits.
fn base64_decode_buf(src: buf) -> Base64Result
    ensures result.ok || len(result.data) == 0;
    ensures len(result.data) <= len(src) / 4 * 3;
{
    let size = _base64_size(src);
    if size < 0 {
        return Base64Result(false, buf(0));
    }
    let decoded = Base64Result(true, buf(size));
    if base64_decode_into(src, decoded.data) != size {
        return Base64Result(false, buf(0));
    }
    return decoded;
}
