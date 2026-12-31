/// Keep the arithmetic proof separate from the quantified array properties.
fn midpoint(lo: i64, hi: i64) -> i64
    requires 0 <= lo && lo < hi;
    ensures lo <= result && result < hi;
{
    return lo + ((hi - lo) >> 1);
}

/// Return the first index with value >= key, or the length if there is none.
fn lower_bound(values: vec, key: i64) -> i64
    requires forall(i in 0..len(values), forall(j in i..len(values), values[i] <= values[j]));
    ensures 0 <= result && result <= len(values);
    ensures forall(i in 0..result, values[i] < key);
    ensures forall(i in result..len(values), values[i] >= key);
{
    var lo = 0;
    var hi = len(values);
    while lo < hi
        invariant 0 <= lo && lo <= hi && hi <= len(values);
        invariant forall(i in 0..lo, values[i] < key);
        invariant forall(i in hi..len(values), values[i] >= key);
        decreases hi - lo;
    {
        let mid = midpoint(lo, hi);
        if values[mid] < key {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    return lo;
}

/// Return the first occurrence of key, or -1 exactly when it is absent.
fn binary_search(values: vec, key: i64) -> i64
    requires forall(i in 0..len(values), forall(j in i..len(values), values[i] <= values[j]));
    ensures result == -1 || (0 <= result && result < len(values) && values[result] == key);
    ensures forall(i in 0..result, values[i] < key);
    ensures (result == -1) == forall(i in 0..len(values), values[i] != key);
{
    let pos = lower_bound(values, key);
    if pos < len(values) && values[pos] == key {
        return pos;
    }
    return -1;
}

fn main() {
    let values = vec(4);
    values[0] = -7;
    values[3] = 5;
    assert(binary_search(values, 0) == 1);
    assert(lower_bound(values, 2) == 3);
    assert(binary_search(values, 2) == -1);
}
