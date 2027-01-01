// Castagnoli in reflected bit order. Each table entry consumes one byte.
fn _crc32c_table() -> vec32
    ensures len(result) == 256;
{
    let table = vec32(256);
    for i in 0..256 {
        var c = i;
        for bit in 0..8 {
            c = (c >> 1) ^ (if (c & 1) == 0 { 0 } else { 0x82f63b78 });
        }
        table[i] = c;
    }
    return table;
}

fn _crc32c[T](data: T) -> i64
    ensures 0 <= result && result <= 0xffff_ffff;
{
    arena {
        let table = _crc32c_table();
        var crc = 0xffff_ffff;
        for i in 0..len(data) {
            crc = (crc >> 8) ^ table[(crc ^ data[i]) & 255];
        }
        return (~crc) & 0xffff_ffff;
    }
}

/// Return the unsigned CRC-32C of all bytes with initial and final XOR 0xffffffff.
fn crc32c_buf(data: buf) -> i64
    ensures 0 <= result && result <= 0xffff_ffff;
{
    return _crc32c(data);
}

/// Compute CRC-32C over the raw bytes, including any embedded NULs.
fn crc32c_str(data: str) -> i64
    ensures 0 <= result && result <= 0xffff_ffff;
{
    return _crc32c(data);
}
