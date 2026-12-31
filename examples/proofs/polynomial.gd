// A signed half-open range has up to 2^64 - 1 elements. Only the
// division by two needs an unsigned interpretation of the count.
pure fn half(bits: i64) -> i64 {
    return (bits >> 1) & 0x7fffffffffffffff;
}

// Cancel factors of two before multiplying. Three is invertible modulo 2^64.
const INV3: i64 = 0xaaaaaaaaaaaaaaab;

pure fn triangle(n: i64) -> i64 {
    return half(n) * ((n - 1) | 1);
}

pure fn triples(n: i64) -> i64 {
    return triangle(n) * (n - 2) * INV3;
}

pure fn quadruples(n: i64) -> i64 {
    return triangle(half(n)) * ((n - 1) | 1) * ((n - 3) | 1) * INV3;
}

// The verifier proves each empty body's postconditions for arbitrary inputs.
// Keeping shifts out of these identities lets it normalize the products.
fn even_pairs(k: i64, n: i64)
    ensures k * (n + 1) == k * (n - 1) + k + k;
    ensures k * (n - 1) + k * (n - 1) == (k + k) * (n - 1);
{}

fn odd_pairs(k: i64, n: i64)
    ensures (k + 1) * n == k * n + n;
    ensures k * n + k * n == n * (k + k);
{}

// The largest unsigned count has no successor.
fn advance_pairs(n: i64)
    requires n != -1;
    ensures triangle(n + 1) == triangle(n) + n;
    ensures triangle(n) + triangle(n) == n * (n - 1);
{
    let k = half(n);
    if (n & 1) == 0 {
        even_pairs(k, n);
        return;
    }
    odd_pairs(k, n);
}

fn triple_step(n: i64, t: i64)
    ensures (t + n) * (n - 1) * INV3 == t * (n - 2) * INV3 + (n * (n - 1) + t) * INV3;
    ensures (t + t + t) * INV3 == t;
{}

fn advance_triples(n: i64)
    requires n != -1;
    ensures triples(n + 1) == triples(n) + triangle(n);
{
    advance_pairs(n);
    triple_step(n, triangle(n));
}

// For even n = 2k the half count stays fixed. The odd products differ
// by 4 * (n - 1), and 4 * triangle(k) equals k * (n - 2).
fn even_quads(k: i64, n: i64, p: i64)
    ensures p * (n + 1) * (n - 1) * INV3 == p * (n - 1) * (n - 3) * INV3 + (p + p) * 2 * (n - 1) * INV3;
    ensures k * (k - 1) * 2 * (n - 1) * INV3 == k * (n - 1) * (k + k - 2) * INV3;
{}

// For odd n only the half count changes.
fn odd_quads(k: i64, n: i64, p: i64)
    ensures (p + k) * n * (n - 2) * INV3 == p * n * (n - 2) * INV3 + k * n * (n - 2) * INV3;
{}

fn advance_quadruples(n: i64)
    requires n != -1;
    ensures quadruples(n + 1) == quadruples(n) + triples(n);
{
    let k = half(n);
    advance_pairs(k);
    if (n & 1) == 0 {
        even_quads(k, n, triangle(k));
        return;
    }
    odd_quads(k, n, triangle(k));
}

struct Differences { f0: i64, d1: i64, d2: i64, d3: i64 }

pure fn weighted(n: i64, t: i64, u: i64, v: i64, d: Differences) -> i64 {
    return n * d.f0 + t * d.d1 + u * d.d2 + v * d.d3;
}

pure fn closed(n: i64, d: Differences) -> i64 {
    return weighted(n, triangle(n), triples(n), quadruples(n), d);
}

pure fn newton(n: i64, t: i64, u: i64, d: Differences) -> i64 {
    return d.f0 + n * d.d1 + t * d.d2 + u * d.d3;
}

pure fn term(n: i64, d: Differences) -> i64 {
    return newton(n, triangle(n), triples(n), d);
}

fn add_term(n: i64, t: i64, u: i64, v: i64, d: Differences)
    ensures weighted(n + 1, t + n, u + t, v + u, d) == weighted(n, t, u, v, d) + newton(n, t, u, d);
{}

// The base and step hold for any accumulator and forward differences.
fn empty_sum(d: Differences)
    ensures closed(0, d) == 0;
{}

fn advance_sum(n: i64, initial: i64, d: Differences)
    requires n != -1;
    ensures initial + closed(n + 1, d) == initial + closed(n, d) + term(n, d);
{
    advance_pairs(n);
    advance_triples(n);
    advance_quadruples(n);
    add_term(n, triangle(n), triples(n), quadruples(n), d);
}

pure fn second(f0: i64, f1: i64, f2: i64) -> i64 {
    return (f2 - f1) - (f1 - f0);
}

pure fn third(f0: i64, f1: i64, f2: i64, f3: i64) -> i64 {
    return second(f1, f2, f3) - second(f0, f1, f2);
}

struct Cubic { a: i64, b: i64, c: i64, d: i64 }

pure fn evaluate(p: Cubic, x: i64) -> i64 {
    return p.a + x * (p.b + x * (p.c + x * p.d));
}

pure fn interpolated(n: i64, t: i64, f0: i64, f1: i64, f2: i64, f3: i64) -> i64 {
    return f0 + n * (f1 - f0) + t * second(f0, f1, f2) + t * (n - 2) * INV3 * third(f0, f1, f2, f3);
}

pure fn sample(p: Cubic, lo: i64, n: i64, t: i64) -> i64 {
    return interpolated(
        n,
        t,
        evaluate(p, lo),
        evaluate(p, lo + 1),
        evaluate(p, lo + 2),
        evaluate(p, lo + 3)
    );
}

// Both expansions agree when twice_t = 2 * triangle(n) = n * (n - 1).
pure fn expanded(p: Cubic, lo: i64, n: i64, twice_t: i64) -> i64 {
    return evaluate(p, lo) + n * (evaluate(p, lo + 1) - evaluate(p, lo)) + twice_t * (
        p.c + (3 * lo + n + 1) * p.d
    );
}

fn expand(p: Cubic, lo: i64, n: i64, t: i64)
    ensures sample(p, lo, n, t) == expanded(p, lo, n, t + t);
    ensures evaluate(p, lo + n) == expanded(p, lo, n, n * (n - 1));
{}

fn coefficients(f0: i64, f1: i64, f2: i64, f3: i64) -> Differences
    ensures result.f0 == f0;
    ensures result.d1 == f1 - f0;
    ensures result.d2 == second(f0, f1, f2);
    ensures result.d3 == third(f0, f1, f2, f3);
{
    let a = f1 - f0;
    let b = f2 - f1;
    let c = f3 - f2;
    return Differences(f0, a, b - a, (c - b) - (b - a));
}

// The samples can cross the signed limit, even for a short range.
fn cubic_term(p: Cubic, lo: i64, n: i64) -> i64
    requires n != -1;
    ensures result == evaluate(p, lo + n);
{
    let d = coefficients(
        evaluate(p, lo),
        evaluate(p, lo + 1),
        evaluate(p, lo + 2),
        evaluate(p, lo + 3)
    );
    advance_pairs(n);
    expand(p, lo, n, triangle(n));
    return term(n, d);
}

// Match the factored products in the machine code emitter.
fn factored(n: i64, t: i64, p: i64, a: i64, b: i64, d: Differences) -> i64
    ensures result == weighted(n, t, t * (n - 2) * INV3, p * a * b * INV3, d);
{
    return n * d.f0 + t * (d.d1 + (n - 2) * INV3 * d.d2) + p * d.d3 * INV3 * a * b;
}

fn polynomial(n: i64, initial: i64, d: Differences) -> i64
    ensures result == initial + closed(n, d);
{
    return initial + factored(n, triangle(n), triangle(half(n)), (n - 1) | 1, (n - 3) | 1, d);
}

fn accumulate(lo: i64, hi: i64, initial: i64, d: Differences) -> i64
    ensures lo > hi || result == initial + closed(hi - lo, d);
    ensures lo <= hi || result == initial;
{
    if lo > hi {
        return initial;
    }
    empty_sum(d);
    var total = initial;
    for i in lo..hi
        ghost invariant i < hi || i == hi;
        ghost invariant total == initial + closed(i - lo, d);
    {
        let n = i - lo;
        advance_sum(n, initial, d);
        total = total + term(n, d);
    }
    return total;
}

fn main() {
    assert(3 * INV3 == 1);
    let cube = Cubic(0, 0, 0, 1);
    let d = coefficients(0, 1, 8, 27);
    assert(cubic_term(cube, 0, 4) == 64);
    assert(polynomial(5, 7, d) == 107);
    assert(accumulate(0, 5, 7, d) == 107);
    assert(accumulate(5, 0, 7, d) == 7);
    assert(polynomial(0, 7, d) == 7);
    empty_sum(d);
    advance_sum(-2, 7, d);
    assert(polynomial(-1, 0, d) == 1);
    assert(quadruples(-1) == 0x4000000000000001);
}
