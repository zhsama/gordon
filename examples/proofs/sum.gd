/// Include every element exactly once, with signed 64-bit wrapping arithmetic.
fn sum_from(values: vec, seed: i64) -> i64
    ghost ensures result == fold_left(k in 0..len(values), total = seed, total + values[k]);
{
    var sum = seed;
    for i in 0..len(values)
        ghost invariant sum == fold_left(j in 0..i, acc = seed, acc + values[j]);
    {
        sum = sum + values[i];
    }
    return sum;
}

fn main() {
    let values = vec(3);
    values[0] = 3;
    values[1] = 8;
    values[2] = -5;
    assert(sum_from(values, 37) == 43);
    assert(sum_from(vec(0), -9) == -9);
}
