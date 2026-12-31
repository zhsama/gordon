// The mathematical gap between lo and hi must fit a nonnegative i64.
fn distance(lo: i64, hi: i64) -> i64
    requires 0 <= lo && lo <= hi;
    decreases hi - lo;
    ensures result == hi - lo;
{
    if lo == hi {
        return 0;
    }
    return 1 + distance(lo + 1, hi);
}

fn main() {
    assert(distance(9, 14) == 5);
    assert(distance(0, 0) == 0);
}
