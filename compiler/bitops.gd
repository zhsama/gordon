var uses_bits: bool = false;

fn bit_intrinsic(id: i64) -> bool {
    return id >= B_COUNT_ONES && id <= B_ROTR;
}

fn bit_counting(id: i64) -> bool {
    return id >= B_COUNT_ONES && id <= B_TRAILING_ZEROS;
}

fn rotation(id: i64) -> bool {
    return id == B_ROTL || id == B_ROTR;
}

// The low half of each adjacent pair of groups is selected by this mask.
fn bit_mask(width: i64) -> i64 {
    if width == 1 {
        return 0x5555555555555555;
    }
    if width == 2 {
        return 0x3333333333333333;
    }
    if width == 4 {
        return 0x0f0f0f0f0f0f0f0f;
    }
    if width == 8 {
        return 0x00ff00ff00ff00ff;
    }
    if width == 16 {
        return 0x0000ffff0000ffff;
    }
    return 0xffffffff;
}

fn bit_value(id: i64, value: i64, amount: i64) -> i64 {
    var x = value;
    if rotation(id) {
        let k = if id == B_ROTL { amount } else { -amount };
        return (x << k) | unsigned_value(T_SHR, x, -k);
    }
    if bit_counting(id) {
        var n = 0;
        if id == B_COUNT_ONES {
            while x != 0 {
                x = x & (x - 1);
                n = n + 1;
            }
        } else {
            let mask = if id == B_LEADING_ZEROS { 0x8000000000000000 } else { 1 };
            while n < 64 && (x & mask) == 0 {
                x = if id == B_LEADING_ZEROS { x << 1 } else { x >> 1 };
                n = n + 1;
            }
        }
        return n;
    }
    var width = if id == B_SWAP_BYTES { 8 } else { 1 };
    while width < 64 {
        let mask = bit_mask(width);
        x = ((x & mask) << width) | ((x >> width) & mask);
        width = width * 2;
    }
    return x;
}
