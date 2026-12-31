// Gordon port of threeway stdlib benchmark: base64
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/base64.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/base64.grace, bench/blood/std_bench.blood (MIT)
// Classification: Pure-Gordon application port of RFC 4648 Standard Base64 (Gordon `std` only
//   provides hexadecimal encoding/decoding, not Base64).
// Algorithm: Standard RFC 4648 Base64 encode + strict decode (256-entry lookup table, strict
//   length/alphabet/padding/canonical-zero-trailing-bit validation).
// Default workload: n = 33_554_432 (32 MiB) zeroed bytes with b[i] = (i * 13 + 5) & 255 for i += 4096,
//   encode then decode, sum = len(dec) + sum_{j=0, step 4096} dec[j].
// Optional CLI:
//   `base64 [n]`                -- benchmark generator with custom buffer size n
//   `base64 --encode-file PATH` -- emit raw RFC 4648 Base64 encoding of file bytes
//   `base64 --decode-file PATH` -- emit raw decoded bytes of Base64 file (exit 2 if invalid)

const B64_ALPHABET: str = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

struct Base64Result { ok: bool, data: buf }

fn base64_encode_buf(src: buf) -> buf {
    let n = len(src);
    let out_len = ((n + 2) / 3) * 4;
    let out = buf(out_len);
    let alpha = B64_ALPHABET;
    var i = 0;
    var o = 0;
    let limit = n - 2;
    while i < limit {
        let x = (src[i] << 16) | (src[i + 1] << 8) | src[i + 2];
        out[o] = alpha[(x >> 18) & 63];
        out[o + 1] = alpha[(x >> 12) & 63];
        out[o + 2] = alpha[(x >> 6) & 63];
        out[o + 3] = alpha[x & 63];
        i = i + 3;
        o = o + 4;
    }
    let rem = n - i;
    if rem == 1 {
        let b0 = src[i];
        out[o] = alpha[b0 >> 2];
        out[o + 1] = alpha[(b0 & 3) << 4];
        out[o + 2] = '=';
        out[o + 3] = '=';
    } else if rem == 2 {
        let b0 = src[i];
        let b1 = src[i + 1];
        out[o] = alpha[b0 >> 2];
        out[o + 1] = alpha[((b0 & 3) << 4) | (b1 >> 4)];
        out[o + 2] = alpha[(b1 & 15) << 2];
        out[o + 3] = '=';
    }
    return out;
}

fn base64_build_decode_lut() -> vec {
    let lut = vec(256);
    for i in 0..256 {
        lut[i] = -1;
    }
    for i in 0..26 {
        lut['A' + i] = i;
        lut['a' + i] = 26 + i;
    }
    for i in 0..10 {
        lut['0' + i] = 52 + i;
    }
    lut['+'] = 62;
    lut['/'] = 63;
    return lut;
}

fn base64_decode_buf(src: buf, lut: vec) -> Base64Result {
    let m = len(src);
    if m == 0 {
        return Base64Result(true, buf(0));
    }
    if (m & 3) != 0 {
        return Base64Result(false, buf(0));
    }
    var pad = 0;
    if src[m - 1] == '=' {
        pad = 1;
        if src[m - 2] == '=' {
            pad = 2;
        }
    }
    let out_len = (m >> 2) * 3 - pad;
    let out = buf(out_len);
    let full_end = if pad == 0 { m } else { m - 4 };
    var i = 0;
    var o = 0;
    while i < full_end {
        let v0 = lut[src[i]];
        let v1 = lut[src[i + 1]];
        let v2 = lut[src[i + 2]];
        let v3 = lut[src[i + 3]];
        if (v0 | v1 | v2 | v3) < 0 {
            return Base64Result(false, buf(0));
        }
        out[o] = (v0 << 2) | (v1 >> 4);
        out[o + 1] = ((v1 & 15) << 4) | (v2 >> 2);
        out[o + 2] = ((v2 & 3) << 6) | v3;
        i = i + 4;
        o = o + 3;
    }
    if pad == 1 {
        let v0 = lut[src[m - 4]];
        let v1 = lut[src[m - 3]];
        let v2 = lut[src[m - 2]];
        if (v0 | v1 | v2) < 0 || (v2 & 3) != 0 {
            return Base64Result(false, buf(0));
        }
        out[o] = (v0 << 2) | (v1 >> 4);
        out[o + 1] = ((v1 & 15) << 4) | (v2 >> 2);
    } else if pad == 2 {
        let v0 = lut[src[m - 4]];
        let v1 = lut[src[m - 3]];
        if (v0 | v1) < 0 || (v1 & 15) != 0 {
            return Base64Result(false, buf(0));
        }
        out[o] = (v0 << 2) | (v1 >> 4);
    }
    return Base64Result(true, out);
}

fn main() -> i64 {
    let lut = base64_build_decode_lut();
    if argc() == 3 && arg(1) == "--encode-file" {
        let raw = read_file(arg(2));
        let b = buf(len(raw));
        for i in 0..len(raw) {
            b[i] = raw[i];
        }
        let enc = base64_encode_buf(b);
        print(text(enc, len(enc)));
        return 0;
    }
    if argc() == 3 && arg(1) == "--decode-file" {
        let raw = read_file(arg(2));
        let b = buf(len(raw));
        for i in 0..len(raw) {
            b[i] = raw[i];
        }
        let dec = base64_decode_buf(b, lut);
        if !dec.ok {
            return 2;
        }
        print(text(dec.data, len(dec.data)));
        return 0;
    }
    if argc() > 2 {
        return 2;
    }
    let n = if argc() == 2 { parse_int(arg(1)) } else { 33_554_432 };
    if n < 0 {
        return 2;
    }
    let b = buf(n);
    var i = 0;
    while i < n {
        b[i] = (i * 13 + 5) & 255;
        i = i + 4096;
    }
    let encoded = base64_encode_buf(b);
    let dec = base64_decode_buf(encoded, lut);
    if !dec.ok {
        return 2;
    }
    var sum = len(dec.data);
    var j = 0;
    while j < len(dec.data) {
        sum = sum + dec.data[j];
        j = j + 4096;
    }
    println(sum);
    return 0;
}
