/// Smallest signed 64-bit integer.
const I64_MIN: i64 = -9223372036854775808;

/// Largest signed 64-bit integer.
const I64_MAX: i64 = 9223372036854775807;

/// Return the smaller integer.
fn int_min(a: i64, b: i64) -> i64
    ensures result <= a && result <= b;
    ensures result == a || result == b;
{
    if a < b {
        return a;
    }
    return b;
}

/// Return the larger integer.
fn int_max(a: i64, b: i64) -> i64
    ensures result >= a && result >= b;
    ensures result == a || result == b;
{
    if a > b {
        return a;
    }
    return b;
}

/// Limit x to the closed interval [lo, hi].
fn int_clamp(x: i64, lo: i64, hi: i64) -> i64
    requires lo <= hi;
    ensures result >= lo && result <= hi;
    ensures x >= lo || result == lo;
    ensures x <= hi || result == hi;
    ensures x < lo || x > hi || result == x;
{
    return int_min(int_max(x, lo), hi);
}

/// Return floor((a + b) / 2) without overflowing, even at the i64 limits.
fn int_midpoint(a: i64, b: i64) -> i64
    ensures a > b || (a <= result && result <= b);
    ensures b > a || (b <= result && result <= a);
    ghost ensures result == (a >> 1) + (b >> 1) + (a & b & 1);
{
    // Shared bits contribute once. Arithmetic shift rounds the rest down.
    return (a & b) + ((a ^ b) >> 1);
}

/// An integer or a failed conversion with ok = false and value = 0.
struct IntResult { ok: bool, value: i64 }

pure fn int::is_sign(b: i64) -> bool {
    return b == '-' || b == '+';
}

/// Test for an optional sign and at least one digit, ignoring overflow.
pure fn int::decimal(s: str) -> bool {
    return len(s) > 0 && (len(s) > 1 || !int::is_sign(s[0])) && forall(
        k in 0..len(s),
        (k == 0 && int::is_sign(s[k])) || ascii_digit(s[k])
    );
}

pure fn int::padding(k: i64, b: i64) -> bool {
    return (k == 0 && int::is_sign(b)) || b == '0';
}

// The parser accumulates negative values so I64_MIN has a representation.
// Comparing the magnitude to powers of ten avoids negating this minimum.
pure fn int::prefix_bound(n: i64, digits: i64) -> bool {
    return n == 0 || (digits > 0 && (digits >= 19 || !_int_places(n, digits + 1)));
}

// For d in 1..19 this means -n >= 10^(d - 1) over the integers.
// The last representable threshold is 10^18. No i64 can have 20 digits.
pure fn _int_places(n: i64, d: i64) -> bool {
    return n <= -1 && d <= 19 && (d <= 1 || n <= -10) && (d <= 2 || n <= -100) && (
        d <= 3 || n <= -1000
    ) && (d <= 4 || n <= -10000) && (d <= 5 || n <= -100000) && (d <= 6 || n <= -1000000) && (
        d <= 7 || n <= -10000000
    ) && (d <= 8 || n <= -100000000) && (d <= 9 || n <= -1000000000) && (
        d <= 10 || n <= -10000000000
    ) && (d <= 11 || n <= -100000000000) && (d <= 12 || n <= -1000000000000) && (
        d <= 13 || n <= -10000000000000
    ) && (d <= 14 || n <= -100000000000000) && (d <= 15 || n <= -1000000000000000) && (
        d <= 16 || n <= -10000000000000000
    ) && (d <= 17 || n <= -100000000000000000) && (d <= 18 || n <= -1000000000000000000);
}

pure fn _int_width(s: str, digits: i64) -> bool {
    return forall(k in 0..len(s), int::padding(k, s[k]) || k >= len(s) - digits);
}

pure fn _int_start(s: str) -> i64 {
    return count_if(k in 0..1, len(s) > 0 && int::is_sign(s[0]));
}

pure fn _int_magnitude(s: str) -> i64 {
    return fold_left(k in _int_start(s)..len(s), v = 0, v * 10 + (s[k] - '0'));
}

pure fn _int_last_fits(n: i64, last: i64, negative: bool) -> bool {
    return n < I64_MAX / 10 || (n == I64_MAX / 10 && (last <= '7' || (negative && last == '8')));
}

pure fn _int_can_finish(s: str) -> bool {
    return len(s) > 0 && _int_last_fits(
        fold_left(k in _int_start(s)..len(s) - 1, v = 0, v * 10 + (s[k] - '0')),
        s[len(s) - 1],
        s[0] == '-'
    );
}

/// Accept exactly the optionally signed ASCII decimals that fit a signed 64-bit integer.
pure fn int::fits(s: str) -> bool {
    return int::decimal(s) && _int_width(s, 19) && _int_can_finish(s);
}

/// Parse an optional sign and one or more decimal ASCII digits.
/// Reject whitespace, trailing bytes and values outside the i64 range.
/// Leading zeros do not count towards the 18 digits guaranteed to fit.
fn int_parse(s: str) -> IntResult
    ensures result.ok || result.value == 0;
    ensures len(s) != 0 || !result.ok;
    ghost ensures !result.ok || int::decimal(s);
    ghost ensures !result.ok || (s[0] == '-' && result.value == -_int_magnitude(s)) || (
        s[0] != '-' && result.value == _int_magnitude(s)
    );
    ghost ensures result.ok || !_int_width(s, 18) || !int::decimal(s);
    ghost ensures result.value == 0 || (result.value < 0) == (len(s) > 0 && s[0] == '-');
    // Keep the last byte explicit so repeated calls can reject trailing junk
    // without instantiating the quantified syntax rule.
    ghost ensures !result.ok || ascii_digit(s[len(s) - 1]) && (result.value & 1) == (
        s[len(s) - 1] & 1
    );
    ghost ensures !result.ok || (result.value == 0) == forall(k in 0..len(s), int::padding(k, s[k]));
    ghost ensures !result.ok || !forall(k in 0..len(s) - 1, int::padding(k, s[k])) || (
        result.value == s[len(s) - 1] - '0' || result.value == '0' - s[len(s) - 1]
    );
    ghost ensures result.ok == int::fits(s);
{
    var i = 0;
    let negative = len(s) > 0 && s[0] == '-';
    if negative || (len(s) > 0 && s[0] == '+') {
        i = 1;
    }
    if i == len(s) {
        return IntResult(false, 0);
    }

    // Accumulate negative values because the magnitude of I64_MIN cannot fit.
    // Both limits have the same quotient. Only the last digit differs.
    let cutoff = I64_MIN / 10;
    var last_digit = I64_MAX % 10;
    if negative {
        last_digit = -(I64_MIN % 10);
    }
    var n = 0;
    while i < len(s)
        invariant i >= 0 && i <= len(s);
        invariant len(s) > 0;
        ghost invariant i > 0 || !int::is_sign(s[0]);
        ghost invariant n <= 0 && (negative || n >= -I64_MAX);
        ghost invariant forall(k in 0..i, (k == 0 && int::is_sign(s[k])) || ascii_digit(s[k]));
        ghost invariant i == 0 || (i == 1 && int::is_sign(s[0])) || (n & 1) == (s[i - 1] & 1);
        ghost invariant (n == 0) == forall(k in 0..i, int::padding(k, s[k]));
        ghost invariant i == 0 || (i == 1 && int::is_sign(s[0])) || !forall(
            k in 0..i - 1,
            int::padding(k, s[k])
        ) || n == '0' - s[i - 1];
        // A 19-digit input needs a separate check for its final digit.
        // Conversely, each nonzero digit sets a lower bound on the
        // magnitude of every prefix that contains it.
        ghost invariant !_int_width(s, 18) || int::prefix_bound(n, i - (len(s) - 18));
        ghost invariant i == len(s) || !_int_width(s, 19) || int::prefix_bound(n, i - (len(s) - 19));
        ghost invariant forall(k in 0..i, int::padding(k, s[k]) || _int_places(n, i - k));
        ghost invariant i != len(s) || _int_can_finish(s);
        ghost invariant _int_start(s) <= i;
        ghost invariant n == -fold_left(k in _int_start(s)..i, v = 0, v * 10 + (s[k] - '0'));
        decreases len(s) - i;
    {
        let b = s[i];
        let digit = b - '0';
        if !ascii_digit(b) || n < cutoff || (n == cutoff && digit > last_digit) {
            return IntResult(false, 0);
        }
        n = n * 10 - digit;
        i = i + 1;
    }
    if !negative {
        n = -n;
    }
    return IntResult(true, n);
}
