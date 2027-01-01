// Gordon port of threeway stdlib benchmark: sha256
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/sha256.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/sha256.grace, bench/blood/std_bench.blood (MIT)
// Default workload: n = 67_108_864 (64 MiB) zeroed bytes with b[i] = (i * 31 + 17) & 255 for i += 4096.
// Optional CLI:
//   `sha256 [n]`         -- benchmark generator with custom buffer size n
//   `sha256 --file PATH` -- SHA-256 hex digest of arbitrary file bytes (for FIPS 180-4 test vectors)

fn main() -> i64 {
    if argc() == 3 && arg(1) == "--file" {
        println(sha256_str_hex(read_file(arg(2))));
        return 0;
    }
    if argc() > 2 {
        return 2;
    }
    let n = if argc() == 2 { parse_int(arg(1)) } else { 67_108_864 };
    if n < 0 {
        return 2;
    }
    let b = buf(n);
    var i = 0;
    while i < n {
        b[i] = (i * 31 + 17) & 255;
        i = i + 4096;
    }
    let hex = sha256_buf_hex(b);
    println(hex);
    return 0;
}
