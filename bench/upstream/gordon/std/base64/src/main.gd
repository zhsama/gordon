// Gordon port of threeway stdlib benchmark: base64
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/base64.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/base64.grace, bench/blood/std_bench.blood (MIT)
// Default workload: n = 33_554_432 (32 MiB) zeroed bytes with b[i] = (i * 13 + 5) & 255 for i += 4096,
//   encode then decode, sum = len(dec) + sum_{j=0, step 4096} dec[j].
// Optional CLI:
//   `base64 [n]`                -- benchmark generator with custom buffer size n
//   `base64 --encode-file PATH` -- emit raw RFC 4648 Base64 encoding of file bytes
//   `base64 --decode-file PATH` -- emit raw decoded bytes of Base64 file (exit 2 if invalid)

fn main() -> i64 {
    if argc() == 3 && arg(1) == "--encode-file" {
        print(base64_encode_str(read_file(arg(2))));
        return 0;
    }
    if argc() == 3 && arg(1) == "--decode-file" {
        let raw = read_file(arg(2));
        let b = buf(len(raw));
        for i in 0..len(raw) {
            b[i] = raw[i];
        }
        let dec = base64_decode_buf(b);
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
    let decoded = base64_decode_into(encoded, b);
    if decoded < 0 {
        return 2;
    }
    var sum = decoded;
    var j = 0;
    while j < decoded {
        sum = sum + b[j];
        j = j + 4096;
    }
    println(sum);
    return 0;
}
