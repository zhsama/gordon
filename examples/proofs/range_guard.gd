pure fn below(a: i64, b: i64) -> bool {
    return u64(a) < u64(b);
}

// Backends with only signed order can flip both sign bits.
fn flipped_order(a: i64, b: i64) -> bool
    ensures result == below(a, b);
{
    return (a ^ 0x8000000000000000) < (b ^ 0x8000000000000000);
}

// The native backends test the same interval in two different ways.
fn accepts(first: i64, trips: i64, size: i64) -> bool
    requires size >= 0 && trips != 0;
    ensures result == (!below(first + trips, first) && !below(size, first + trips));
{
    return below(first, size) && below(trips, size - first + 1);
}

fn step(lo: i64, hi: i64, cursor: i64) -> i64
    requires lo <= cursor && cursor < hi;
    ensures result == cursor - lo && below(result, hi - lo);
{
    return cursor - lo;
}

fn at(first: i64, trips: i64, k: i64, size: i64) -> i64
    requires size >= 0 && below(first, size);
    requires below(k, trips) && below(trips, size - first + 1);
    ensures result == first + k && result >= 0 && result < size;
{
    return first + k;
}

// A successful guard covers every visited index, including wrapped offsets.
fn offset_index(lo: i64, hi: i64, cursor: i64, bias: i64, size: i64) -> i64
    requires size >= 0 && lo <= cursor && cursor < hi;
    requires below(lo + bias, size);
    requires below(hi - lo, size - (lo + bias) + 1);
    ensures result == cursor + bias && result >= 0 && result < size;
{
    return at(lo + bias, hi - lo, step(lo, hi, cursor), size);
}

fn add_offset(i: i64, size: i64, margin: i64, delta: i64) -> i64
    requires i >= 0 && margin >= 0 && size >= 0 && i < size - margin;
    requires delta >= -i && delta <= margin;
    ensures result == i + delta && result >= 0 && result < size;
{
    assert(i + margin >= 0 && i + margin < size);
    return i + delta;
}

// A loop with fixed margins can use the same result without a runtime guard.
fn neighbor(lo: i64, edge: i64, margin: i64, cursor: i64, delta: i64, size: i64) -> i64
    requires lo >= 0 && edge >= 0 && edge <= size && margin >= 0;
    requires cursor >= lo && cursor < edge - margin;
    requires delta >= -lo && (delta <= margin || delta <= size - edge);
    ensures result == cursor + delta && result >= 0 && result < size;
{
    assert(cursor < edge);
    if delta <= margin {
        return add_offset(cursor, edge, margin, delta);
    }
    return add_offset(cursor, size, size - edge, delta);
}

fn main() {
    let low = 0x8000000000000000;
    assert(neighbor(1, 10, 1, 1, -1, 10) == 0);
    assert(neighbor(1, 10, 1, 8, 1, 10) == 9);
    assert(accepts(0, 4, 4));
    assert(!accepts(-1, 2, 4));
    assert(!accepts(0, -1, 4));
    assert(offset_index(low, low + 4, low + 3, low, 4) == 3);
}
