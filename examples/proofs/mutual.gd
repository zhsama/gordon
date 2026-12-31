// Both functions use the same nonnegative scale. Each call around the
// cycle decreases it, so the two postconditions can be proved together.
fn even(n: i64) -> bool
    requires n >= 0;
    decreases n;
    ensures result == ((n & 1) == 0);
{
    if n == 0 {
        return true;
    }
    return odd(n - 1);
}

fn odd(n: i64) -> bool
    requires n >= 0;
    decreases n;
    ensures result == ((n & 1) == 1);
{
    if n == 0 {
        return false;
    }
    return even(n - 1);
}

fn main() {
    assert(even(0));
    assert(even(42));
    assert(!odd(10));
    assert(odd(99));
}
