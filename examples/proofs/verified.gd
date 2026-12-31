const MAX_I64: i64 = 9223372036854775807;

fn increment(x: i64) -> i64
    requires x < MAX_I64;
    ensures result > x;
{
    return x + 1;
}

fn clamp(x: i64, high: i64) -> i64
    requires high >= 0;
    ensures result >= 0 && result <= high;
{
    var y = x;
    if y < 0 {
        y = 0;
    } else if y > high {
        y = high;
    }
    return y;
}

fn next_byte(x: i64) -> i64
    ensures result > 0;
{
    let y = clamp(x, 254);
    assert(y < MAX_I64);
    return increment(y);
}

fn quotient_or_zero(x: i64, d: i64) -> i64
    ensures d != 0 || result == 0;
    ensures d == 0 || result == x / d;
{
    if d == 0 {
        return 0;
    }
    return x / d;
}

fn transfer(n: i64) -> i64
    requires n >= 0;
    ensures result == n;
{
    var rest = n;
    var moved = 0;
    while rest > 0
        invariant rest >= 0 && rest <= n;
        invariant moved == n - rest;
        decreases rest;
    {
        rest = rest - 1;
        moved = moved + 1;
    }
    return moved;
}

fn main() -> i64 {
    assert(MAX_I64 + 1 == -9223372036854775808);
    assert(quotient_or_zero(-9223372036854775808, -1) == -9223372036854775808);
    assert(transfer(100) == 100);
    assert(next_byte(-1) > 0);
    return 0;
}
