// Gordon port of threeway stdlib benchmark: crc32c
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/crc32c.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/crc32c.grace, bench/blood/std_bench.blood (MIT)
// Default workload: n = 100_000_000 zeroed bytes with b[i] = (i * 19 + 7) & 255 for i += 4096.
// Optional CLI:
//   `crc32c [n]`         -- benchmark generator with custom buffer size n
//   `crc32c --file PATH` -- CRC-32C of arbitrary file bytes (for RFC 3720 test vectors)

fn main() -> i64 {
    if argc() == 3 && arg(1) == "--file" {
        println(crc32c_str(read_file(arg(2))));
        return 0;
    }
    if argc() > 2 {
        return 2;
    }
    let n = if argc() == 2 { parse_int(arg(1)) } else { 100_000_000 };
    if n < 0 {
        return 2;
    }
    let b = buf(n);
    var i = 0;
    while i < n {
        b[i] = (i * 19 + 7) & 255;
        i = i + 4096;
    }
    let c = crc32c_buf(b);
    println(c);
    return 0;
}
