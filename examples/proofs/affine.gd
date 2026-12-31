/// Calibrate sensor readings in place. Bit comparisons distinguish signed zeros
/// and work even for NaNs, which never compare equal.
fn affine(values: vecf, scale: f64, bias: f64)
    modifies values;
    ghost ensures forall(
        k in 0..len(values),
        f64_bits(values[k]) == f64_bits(scale * old(values)[k] + bias)
    );
{
    // Before i, readings are calibrated. From i onward, they still match old(values).
    for i in 0..len(values)
        ghost invariant forall(
            k in 0..i,
            f64_bits(values[k]) == f64_bits(scale * old(values)[k] + bias)
        );
        ghost invariant forall(k in i..len(values), f64_bits(values[k]) == f64_bits(old(values)[k]));
    {
        values[i] = scale * values[i] + bias;
    }
}

fn main() {
    let readings = vecf(17);
    let missing = 0.0 / 0.0;
    readings[0] = 16.0;
    readings[1] = 20.0;
    readings[2] = missing;
    readings[16] = 25.0;
    affine(readings, 0.5, -10.0);
    assert(readings[0] == -2.0);
    assert(f64_bits(readings[1]) == f64_bits(0.0));
    assert(f64_bits(readings[2]) == f64_bits(missing));
    assert(readings[16] == 2.5);
}
