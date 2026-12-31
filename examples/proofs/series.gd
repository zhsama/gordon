// A signed half-open range can contain up to 2^64 - 1 elements.
// Interpret the count as an unsigned word when dividing it by two.
pure fn half(bits: i64) -> i64 {
    return (bits >> 1) & 0x7fffffffffffffff;
}

// Factor the even operand of n*(n-1) before the wrapping multiply.
pure fn triangle(n: i64) -> i64 {
    return half(n) * ((n - 1) | 1);
}

fn even_step(k: i64, n: i64) -> i64
    requires n == k + k;
    ensures result == k * (n + 1);
    ensures result == k * (n - 1) + n;
{
    return k * (n + 1);
}

fn odd_step(k: i64, n: i64) -> i64
    ensures result == (k + 1) * n;
    ensures result == k * n + n;
{
    return (k + 1) * n;
}

// n == -1 denotes the full unsigned count, which has no successor.
fn advance(n: i64) -> i64
    requires n != -1;
    ensures result == triangle(n + 1);
    ensures result == triangle(n) + n;
{
    let k = half(n);
    if (n & 1) == 0 {
        return even_step(k, n);
    }
    return odd_step(k, n);
}

// Direct machine code can weight the two samples instead of taking a difference.
fn coefficients(first: i64, second: i64, count: i64, pairs: i64) -> i64
    ensures result == first * count + (second - first) * pairs;
{
    return (count - pairs) * first + pairs * second;
}

// Separate the polynomial identity from the shift and parity in triangle.
fn add_term(first: i64, step: i64, n: i64, pairs: i64) -> i64
    ensures result == first * (n + 1) + step * (pairs + n);
    ensures result == first * n + step * pairs + (first + n * step);
{
    return first * n + step * pairs + (first + n * step);
}

fn advance_sum(n: i64, first: i64, step: i64) -> i64
    requires n != -1;
    ensures result == first * (n + 1) + step * triangle(n + 1);
    ensures result == first * n + step * triangle(n) + (first + n * step);
{
    advance(n);
    return add_term(first, step, n, triangle(n));
}

fn series(lo: i64, hi: i64, first: i64, step: i64) -> i64
    ensures lo > hi || result == first * (hi - lo) + step * triangle(hi - lo);
    ensures lo <= hi || result == 0;
{
    if lo > hi {
        return 0;
    }
    var total = 0;
    for i in lo..hi
        ghost invariant total == first * (i - lo) + step * triangle(i - lo);
    {
        let n = i - lo;
        advance_sum(n, first, step);
        total = total + (first + n * step);
    }
    return total;
}

fn main() {
    assert(triangle(0) == 0);
    assert(series(-1, 3, 2, 3) == 26);
    assert(series(5, -1, 2, 3) == 0);
    assert(advance_sum(3, 2, 3) == 26);
    assert(add_term(2, 3, 3, triangle(3)) == 26);
    assert(advance(-2) == 0x8000000000000001);
    assert(coefficients(2, 5, 4, triangle(4)) == 26);
}
