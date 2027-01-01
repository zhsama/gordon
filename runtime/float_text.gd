const float_text_base: i64 = 1_000_000_000;

// For negative binary exponents use 2^-k = 5^k * 10^-k. Padding with
// decimal zeros makes the later division an integral number of limbs.
fn float_text_power(exponent: i64, padding: i64) -> vec32 {
    // 5^1076 * 10^8 takes at most 85 limbs. Leave one zero limb above it.
    // Base-10^9 limbs fit in 32 bits and must not force a wide user vec layout.
    let power = vec32(86);
    var first = 1;
    for i in 0..padding {
        first = first * 10;
    }
    power[0] = first;
    var n = 1;
    var left = exponent;
    while left != 0 {
        var factor = 1;
        if left >= 29 {
            factor = 1 << 29;
            left = left - 29;
        } else if left <= -12 {
            factor = 244_140_625;  // 5^12
            left = left + 12;
        } else if left > 0 {
            factor = 1 << left;
            left = 0;
        } else {
            for i in 0..-left {
                factor = factor * 5;
            }
            left = 0;
        }
        var carry = 0;
        for i in 0..n {
            let product = power[i] * factor + carry;
            carry = product / float_text_base;
            power[i] = product - carry * float_text_base;
        }
        if carry != 0 {
            power[n] = carry;
            n = n + 1;
        }
    }
    return power;
}

// Return twice floor(m * power / base^skip), plus one for a nonzero
// remainder. Splitting m keeps each limb product within signed i64.
fn float_text_scaled(power: vec32, skip: i64, m: i64) -> i64 {
    let high = m / float_text_base;
    let low = m - high * float_text_base;
    var carry = 0;
    var tail = 0;
    for i in 0..skip {
        let product = power[i] * low + carry;
        let q = product / float_text_base;
        tail = tail | (product - q * float_text_base);
        carry = q + power[i] * high;
    }
    let top = power[skip] + power[skip + 1] * float_text_base;
    let scaled = 2 * (top * m + carry);
    if tail != 0 {
        return scaled + 1;
    }
    return scaled;
}

fn float_text_write(out: buf, negative: bool, digits: str, scale: i64) -> i64 {
    var n = 0;
    if negative {
        out[n] = '-';
        n = n + 1;
    }
    var exponent = scale + len(digits) - 1;
    let scientific = exponent < -4 || exponent >= 16;
    var point = exponent + 1;
    var start = 0;
    var end = len(digits);
    if scientific {
        point = 1;
    } else if point <= 0 {
        start = point - 1;
    } else if point >= end {
        end = point + 1;
    }
    for i in start..end {
        if i == point {
            out[n] = '.';
            n = n + 1;
        }
        if i >= 0 && i < len(digits) {
            out[n] = digits[i];
        } else {
            out[n] = '0';
        }
        n = n + 1;
    }
    if scientific {
        out[n] = 'e';
        if exponent < 0 {
            out[n + 1] = '-';
            exponent = -exponent;
        } else {
            out[n + 1] = '+';
        }
        n = n + 2;
        if exponent >= 100 {
            out[n] = '0' + exponent / 100;
            n = n + 1;
        }
        out[n] = '0' + exponent / 10 % 10;
        out[n + 1] = '0' + exponent % 10;
        n = n + 2;
    }
    return n;
}

/// Format a binary64 bit pattern using Python's shortest round-trip spelling.
fn float_text(bits: i64) -> str {
    let raw = (bits >> 52) & 2047;
    var m = bits & 0x000f_ffff_ffff_ffff;
    if raw == 2047 {
        if m != 0 {
            return "nan";
        }
        if bits < 0 {
            return "-inf";
        }
        return "inf";
    }
    if raw == 0 && m == 0 {
        if bits < 0 {
            return "-0.0";
        }
        return "0.0";
    }

    // In quarter-ulp units both midpoints are integers. Only normal
    // powers of two above the smallest normal have a closer predecessor.
    var lower_gap = 2;
    if raw > 1 && m == 0 {
        lower_gap = 1;
    }
    var binary = raw - 1023;
    var exponent = binary - 54;
    if raw == 0 {
        exponent = -1076;
        binary = -1022;
        var leading = m;
        while leading < (1 << 52) {
            leading = leading << 1;
            binary = binary - 1;
        }
    } else {
        m = m + (1 << 52);
    }

    // This fixed-point log10(2) gives the exact floor for binary exponents
    // -1074..1023. The scaled magnitude lies in [10^17, 2*10^18), leaving
    // a guard digit beyond the 17 needed for round trips. Even twice the
    // upper midpoint fits i64, and at most two power limbs remain above skip.
    var scale = ((binary * 78913) >> 18) - 17;
    var drop = scale;
    if exponent < 0 {
        drop = drop - exponent;
    }
    let skip = (drop + 8) / 9;
    let out = buf(24);
    var size = 0;
    arena {
        let power = float_text_power(exponent, skip * 9 - drop);
        let odd = m & 1;
        // An even significand owns both midpoints. Express the admissible
        // integer coefficients as (lo, hi] so division by ten preserves it.
        var lo = (float_text_scaled(power, skip, 4 * m - lower_gap) - 1 + odd) / 2;
        var hi = (float_text_scaled(power, skip, 4 * m + 2) - odd) / 2;
        let center = float_text_scaled(power, skip, 4 * m);
        var unit = 2;
        while lo / 10 < hi / 10 {
            lo = lo / 10;
            hi = hi / 10;
            unit = unit * 10;
            scale = scale + 1;
        }
        // Round only once. At this precision just one of the adjacent
        // coefficients may be admissible, even if the other is closer.
        var digits = center / unit;
        let delta = center - digits * unit - unit / 2;
        if digits == lo || (digits < hi && (delta > 0 || (delta == 0 && (digits & 1) != 0))) {
            digits = digits + 1;
        }
        size = float_text_write(out, bits < 0, str_int(digits), scale);
    }
    return text(out, size);
}
