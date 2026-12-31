const decimal_infinity: i64 = 0x7ff0000000000000;
const decimal_base: i64 = 1000000000;

// Each binary64 midpoint is an integer below 2^54 times a power of two
// from -1075 through 970. Even (2^54 - 1) * 5^1075 has only 768 digits.
// Beyond that prefix a nonzero tail can only break an exact tie upward.
const decimal_limit: i64 = 768;

// The low bit is the rounding bit once the leading bit reaches position
// 53. At scale 1075 the same unit also covers subnormals and zero.
fn decimal_round(whole: i64, scale: i64, tail: bool) -> i64 {
    var m = whole;
    var shift = scale;
    var sticky = tail;
    while m >= 1 << 54 {
        sticky = sticky || (m & 1) != 0;
        m = m >> 1;
        shift = shift - 1;
    }
    if shift < -970 {
        return decimal_infinity;
    }
    // Adding the implicit bit and any rounding carry also handles transitions
    // to the next exponent, including the smallest normal and infinity.
    var bits = ((1075 - shift) << 52) + (m >> 1);
    if (m & 1) != 0 && (sticky || (bits & 1) != 0) {
        bits = bits + 1;
    }
    return bits;
}

// For short inputs compute floor(m * 10^power * 2^shift) without allocating.
// A remainder below 5^k can safely grow by 62 - 3*k bits before division.
fn decimal_short(m: i64, power: i64, shift: i64) -> i64 {
    var n = power;
    var value = m;
    while n > 0 {
        value = value * 5;
        n = n - 1;
    }
    var left = shift + power;
    if n == 0 {
        return decimal_round(value << left, shift, false);
    }
    var divisor = 1;
    while n < 0 {
        divisor = divisor * 5;
        n = n + 1;
    }
    var q = m / divisor;
    var rem = m - q * divisor;
    while left > 0 {
        var step = 62 + 3 * power;
        if step > left {
            step = left;
        }
        rem = rem << step;
        let part = rem / divisor;
        q = (q << step) + part;
        rem = rem - part * divisor;
        left = left - step;
    }
    return decimal_round(q, shift, rem != 0);
}

// Multiply little-endian base-10^9 limbs by 2^shift, or by 5^(-shift)
// when the compensating power of ten is already in the decimal point.
fn decimal_scale(words: vec32, used: i64, shift: i64) {
    var size = used;
    var left = shift;
    while left != 0 {
        var factor = 1;
        if left > 0 {
            var step = left;
            if step > 29 {
                step = 29;
            }
            factor = 1 << step;
            left = left - step;
        } else if left <= -12 {
            factor = 244140625;
            left = left + 12;
        } else {
            while left < 0 {
                factor = factor * 5;
                left = left + 1;
            }
        }
        var carry = 0;
        var i = 0;
        while i < size {
            let product = words[i] * factor + carry;
            carry = product / decimal_base;
            words[i] = product - carry * decimal_base;
            i = i + 1;
        }
        if carry != 0 {
            words[size] = carry;
            size = size + 1;
        }
    }
}

fn decimal_long(s: str, first: i64, count: i64, order: i64, shift: i64, tail: bool) -> i64 {
    var digits = count;
    if digits > decimal_limit {
        digits = decimal_limit;
    }
    var power = order + 1 - digits;
    if shift < 0 {
        power = power + shift;
    }
    // Pad to put the decimal point on a limb boundary. At most 159 limbs
    // are fractional, and the scaled whole part fits in two more.
    var fraction = 0;
    if power < 0 {
        fraction = (8 - power) / 9;
    }
    let words = vec32(fraction + 2);
    let padding = fraction * 9 + power;
    let total = digits + padding;
    var i = first;
    var left = total;
    while left > 0 {
        var d = 0;
        if left > padding {
            let c = s[i];
            i = i + 1;
            if c == '.' || c == '_' {
                continue;
            }
            d = c - '0';
        }
        left = left - 1;
        let j = left / 9;
        words[j] = words[j] * 10 + d;
    }
    decimal_scale(words, (total + 8) / 9, shift);
    let whole = words[fraction + 1] * decimal_base + words[fraction];
    i = 0;
    while i < fraction {
        if words[i] != 0 {
            return decimal_round(whole, shift, true);
        }
        i = i + 1;
    }
    return decimal_round(whole, shift, tail);
}

// Parse an unsigned decimal in [lo, hi). Return the nearest binary64 bits
// (ties to even), positive infinity on overflow or -1 on invalid syntax.
fn decimal_bits(s: str, lo: i64, hi: i64) -> i64 {
    var first = lo;
    var count = 0;
    var mantissa = 0;
    var tail = false;
    var point = false;
    var fraction = 0;
    var exponent = false;
    var negative = false;
    var magnitude = 0;
    var digit = false;
    var i = lo;
    while i < hi {
        let c = s[i];
        i = i + 1;
        if c < '0' || c > '9' {
            if !digit {
                return -1;
            }
            digit = false;
            if c == '_' {
                continue;
            }
            if !point && !exponent && c == '.' {
                point = true;
            } else if !exponent && (c == 'e' || c == 'E') {
                exponent = true;
                if i < hi && (s[i] == '+' || s[i] == '-') {
                    negative = s[i] == '-';
                    i = i + 1;
                }
            } else {
                return -1;
            }
            continue;
        }
        digit = true;
        if exponent {
            // Leave room for cancellation by the entire significand.
            if magnitude <= hi - lo + 324 {
                magnitude = magnitude * 10 + c - '0';
            }
            continue;
        }
        if point {
            fraction = fraction + 1;
        }
        if count == 0 {
            if c == '0' {
                continue;
            }
            first = i - 1;
        }
        count = count + 1;
        if count <= 18 {
            mantissa = mantissa * 10 + c - '0';
        } else if count > decimal_limit && c != '0' {
            tail = true;
        }
    }
    if !digit {
        return -1;
    }
    if negative {
        magnitude = -magnitude;
    }
    let power = magnitude - fraction;
    let order = count - 1 + power;
    if count == 0 || order < -324 {
        return 0;
    }
    if order > 308 {
        return decimal_infinity;
    }
    // 217706 / 65536 approximates log2(10) within 0.001 bits over this
    // range. Scaling leaves 54 to 59 bits unless limited by subnormal spacing.
    var shift = 54 - ((order * 217706) >> 16);
    if shift > 1075 {
        shift = 1075;
    }
    // These bounds keep the mantissa in i64 and shift + power nonnegative.
    if count <= 18 && power >= -18 && order <= 16 {
        return decimal_short(mantissa, power, shift);
    }
    return decimal_long(s, first, count, order, shift, tail);
}
