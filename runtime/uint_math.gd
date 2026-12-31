// Shared by the bootstrap compiler's constant folder and 32-bit targets.
// For a positive divisor, twice the quotient of the halved dividend
// underestimates the answer by at most one. Compare the remainder unsigned.
fn uint_quotient(x: i64, y: i64) -> i64 {
    if y < 0 {
        return if x < 0 && x >= y { 1 } else { 0 };
    }
    if x >= 0 {
        return x / y;
    }
    let q = (((x >> 1) & 0x7fffffffffffffff) / y) * 2;
    let r = x - q * y;
    return if r < 0 || r >= y { q + 1 } else { q };
}

fn uint_remainder(x: i64, y: i64) -> i64 {
    return x - uint_quotient(x, y) * y;
}
