/// Exchange two cells. All other cells keep their entry values.
fn swap(values: vec, i: i64, j: i64)
    requires i >= 0 && i < len(values);
    requires j >= 0 && j < len(values);
    modifies values;
    ensures values[i] == old(values)[j];
    ensures values[j] == old(values)[i];
    ensures forall(k in 0..len(values), k == i || k == j || values[k] == old(values)[k]);
{
    let saved = values[i];
    values[i] = values[j];
    values[j] = saved;
}

/// Modify one byte, with the same truncation as a native byte store.
fn increment(data: buf, i: i64)
    requires i >= 0 && i < len(data);
    modifies data;
    ensures data[i] == ((old(data)[i] + 1) & 255);
    ensures forall(j in 0..len(data), j == i || data[j] == old(data)[j]);
{
    data[i] = data[i] + 1;
}

fn main() {
    let v = vec(3);
    v[0] = 12;
    v[1] = 55;
    v[2] = -7;
    swap(v, 0, 2);
    assert(v[0] == -7 && v[1] == 55 && v[2] == 12);
    swap(v, 2, 2);
    assert(v[0] == -7 && v[1] == 55 && v[2] == 12);
    let octets = buf(2);
    octets[0] = 255;
    increment(octets, 0);
    increment(octets, 1);
    assert(octets[0] == 0 && octets[1] == 1);
}
