fn swap(values: vec, i: i64, j: i64)
    requires i >= 0 && i < len(values);
    requires j >= 0 && j < len(values);
    modifies values;
    ghost ensures permutation(values, old(values));
    ghost ensures values[i] == old(values)[j] && values[j] == old(values)[i];
    ghost ensures forall(k in 0..len(values), k == i || k == j || values[k] == old(values)[k]);
{
    let tmp = values[i];
    values[i] = values[j];
    values[j] = tmp;
}

fn reverse(values: vec)
    modifies values;
    ghost ensures permutation(values, old(values));
    ghost ensures forall(k in 0..len(values), values[k] == old(values)[len(values) - 1 - k]);
{
    var i = 0;
    while i < len(values) - i
        invariant i >= 0 && i <= len(values);
        ghost invariant permutation(values, old(values));
        ghost invariant forall(k in i..len(values) - i, values[k] == old(values)[k]);
        ghost invariant forall(k in 0..i, values[k] == old(values)[len(values) - 1 - k]);
        ghost invariant forall(
            k in len(values) - i..len(values),
            values[k] == old(values)[len(values) - 1 - k]
        );
        decreases len(values) - i;
    {
        swap(values, i, len(values) - 1 - i);
        i = i + 1;
    }
}

fn main() {
    let data = vec(5);
    data[0] = 7;
    data[1] = 2;
    data[2] = 7;
    reverse(data);
    assert(data[0] == 0 && data[1] == 0 && data[2] == 7 && data[3] == 2 && data[4] == 7);
}
