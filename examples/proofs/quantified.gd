/// Return the first negative index, or -1 if all elements are nonnegative.
fn first_negative(values: vec) -> i64
    ensures result >= -1 && result < len(values);
    ensures result < 0 || values[result] < 0;
    ensures forall(j in 0..result, values[j] >= 0);
    ensures result != -1 || forall(j in 0..len(values), values[j] >= 0);
{
    var i = 0;
    while i < len(values)
        invariant i >= 0 && i <= len(values);
        invariant forall(j in 0..i, values[j] >= 0);
        decreases len(values) - i;
    {
        if values[i] < 0 {
            return i;
        }
        i = i + 1;
    }
    return -1;
}

/// The quantified invariant describes exactly the prefix already written.
fn fill(n: i64)
    requires n >= 0 && n <= 1000000;
{
    let values = vec(n);
    var i = 0;
    while i < n
        invariant i >= 0 && i <= n;
        invariant forall(j in 0..i, values[j] == j + 1);
        decreases n - i;
    {
        values[i] = i + 1;
        i = i + 1;
    }
    assert(forall(j in 0..n, values[j] == j + 1));
}

fn main() {
    let values = vec(4);
    values[2] = -1;
    values[3] = -2;
    assert(exists(i in 0..len(values), values[i] < 0));
    assert(first_negative(values) == 2);
    fill(32);
}
