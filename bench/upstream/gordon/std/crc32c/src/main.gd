// Gordon port of threeway stdlib benchmark: crc32c
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/crc32c.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/crc32c.grace, bench/blood/std_bench.blood (MIT)
// Classification: Pure-Gordon application port (Gordon `std` does not provide CRC-32C).
// Algorithm: Standard Castagnoli CRC-32C (reflected polynomial 0x82F63B78, init 0xFFFFFFFF,
//   final XOR 0xFFFFFFFF) implemented via portable slicing-by-8 lookup tables over the full buffer.
// Default workload: n = 100_000_000 zeroed bytes with b[i] = (i * 19 + 7) & 255 for i += 4096.
// Optional CLI:
//   `crc32c [n]`         -- benchmark generator with custom buffer size n
//   `crc32c --file PATH` -- CRC-32C of arbitrary file bytes (for RFC 3720 test vectors)

const CRC32C_POLY: i64 = 0x82f63b78;
const MASK32: i64 = 0xffff_ffff;

fn crc32c_build_tables() -> vec32 {
    let t = vec32(8 * 256);
    for i in 0..256 {
        var c = i;
        for k in 0..8 {
            if (c & 1) != 0 {
                c = (c >> 1) ^ CRC32C_POLY;
            } else {
                c = c >> 1;
            }
        }
        t[i] = c;
    }
    for s in 1..8 {
        let prev_off = (s - 1) * 256;
        let cur_off = s * 256;
        for i in 0..256 {
            let c = t[prev_off + i];
            t[cur_off + i] = (c >> 8) ^ t[c & 255];
        }
    }
    return t;
}

fn crc32c_buf(data: buf, tables: vec32) -> i64 {
    let n = len(data);
    var crc = MASK32;
    var i = 0;
    let limit = n - 7;
    while i < limit {
        let c0 = (crc ^ data[i]) & 255;
        let c1 = ((crc >> 8) ^ data[i + 1]) & 255;
        let c2 = ((crc >> 16) ^ data[i + 2]) & 255;
        let c3 = ((crc >> 24) ^ data[i + 3]) & 255;
        crc = tables[1792 + c0] ^ tables[1536 + c1] ^ tables[1280 + c2] ^ tables[1024 + c3] ^ tables[
            768 + data[i + 4]
        ] ^ tables[512 + data[i + 5]] ^ tables[256 + data[i + 6]] ^ tables[data[i + 7]];
        i = i + 8;
    }
    while i < n {
        crc = (crc >> 8) ^ tables[(crc ^ data[i]) & 255];
        i = i + 1;
    }
    return (crc ^ MASK32) & MASK32;
}

fn main() -> i64 {
    let tables = crc32c_build_tables();
    if argc() == 3 && arg(1) == "--file" {
        let raw = read_file(arg(2));
        let b = buf(len(raw));
        for i in 0..len(raw) {
            b[i] = raw[i];
        }
        println(crc32c_buf(b, tables));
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
    let c = crc32c_buf(b, tables);
    println(c);
    return 0;
}
