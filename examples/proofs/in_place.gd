/// Rotate [lo, hi) one place to the right, leaving all other cells unchanged.
fn rotate_right(values: vec, lo: i64, hi: i64)
    requires 0 <= lo && lo <= hi && hi <= len(values);
    modifies values;
    ensures lo == hi || values[lo] == old(values)[hi - 1];
    ensures forall(k in lo + 1..hi, values[k] == old(values)[k - 1]);
    ensures forall(k in 0..len(values), (lo <= k && k < hi) || values[k] == old(values)[k]);
{
    if lo == hi {
        return;
    }
    var i = hi - 1;
    let last = values[i];
    // Moving backwards keeps each source intact until it has been copied.
    while lo < i
        invariant lo <= i && i < hi;
        invariant forall(k in 0..len(values), (i < k && k < hi) || values[k] == old(values)[k]);
        invariant forall(k in i + 1..hi, values[k] == old(values)[k - 1]);
        decreases i;
    {
        values[i] = values[i - 1];
        i = i - 1;
    }
    values[lo] = last;
}

/// Insert into the used prefix. The caller tracks its new length, used + 1.
fn insert_at(values: vec, used: i64, pos: i64, item: i64)
    requires 0 <= pos && pos <= used && used < len(values);
    modifies values;
    ensures values[pos] == item;
    ensures forall(k in 0..pos, values[k] == old(values)[k]);
    ensures forall(k in pos + 1..used + 1, values[k] == old(values)[k - 1]);
    ensures forall(k in used + 1..len(values), values[k] == old(values)[k]);
{
    values[used] = item;
    rotate_right(values, pos, used + 1);
}

fn main() {
    let queue = vec(5);
    queue[0] = 42;
    queue[1] = 17;
    queue[2] = 23;
    queue[3] = -1;
    queue[4] = 99;
    insert_at(queue, 3, 1, 8);
    assert(queue[0] == 42 && queue[1] == 8);
    assert(queue[2] == 17 && queue[3] == 23 && queue[4] == 99);
}
