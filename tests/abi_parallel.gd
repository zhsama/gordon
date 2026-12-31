// The two vec arguments alias. A read through the second must see the
// preceding store even when the worker gets its own copy of each pointer.
fn apply(
    data: vec,
    alias: vec,
    words: vec32,
    bytes: buf,
    sums: vecf,
    lo: i64,
    hi: i64,
    guard: bool,
    seed: i64,
    step: i64,
    shift: i64,
    bias: i64,
    scale: f64
) -> i64 {
    let saved = seed * 31 + lo;
    for i in lo..hi {
        if !guard || (i >= 0 && i < len(bytes)) {
            data[i] = (data[i] + i * step) ^ seed;
            words[i] = words[i] + (alias[i] >> shift) + bias;
            bytes[i] = bytes[i] + (words[i] >> 13) + (alias[i] >> 37);
            sums[i] = sums[i] + to_f64(words[i] + bytes[i]) * scale;
        }
    }
    return (saved ^ step) + hi + shift + bias + f64_bits(scale);
}

fn main() -> i64 {
    let n = parse_int(arg(1));
    let lo = parse_int(arg(2));
    let hi = parse_int(arg(3));
    let guard = arg(4) == "guard";
    let seed = parse_int(arg(5));
    let scale = parse_float(arg(6));
    let data = vec(n);
    let words = vec32(n);
    let bytes = buf(n);
    let sums = vecf(n);
    let first = apply(data, data, words, bytes, sums, lo, hi, guard, seed, seed + 17, 7, n, scale);
    println(first);

    for i in 1..n - 1 {
        var x = data[i] ^ first;
        for j in 0..5 {
            x = x * 33 + bytes[i] + j;
        }
        data[i] = x;
    }
    let second = apply(data, data, words, bytes, sums, lo, hi, guard, first, -seed, 19, -n, -scale);
    println(second);
    let mid = n / 2;
    println(data[mid]);
    println(words[mid]);
    println(bytes[mid]);
    println(f64_bits(sums[mid]));
    // Non-identity seeds detect per-slice reinitialization, including on
    // targets that split each partial result across two return registers.
    var total = first;
    var parity = second;
    var product = u64(seed);
    for i in 0..n {
        total = total + data[i];
    }
    for i in 0..n {
        parity = parity ^ (words[i] << (i & 63));
    }
    for i in 0..n {
        product = product * u64(bytes[i] | 1);
    }
    println(total);
    println(parity);
    println(i64(product));
    var hash = first ^ second;
    for i in 0..n {
        hash = (hash ^ data[i]) * 257 + words[i];
        hash = (hash ^ f64_bits(sums[i])) * 65599 + bytes[i];
    }
    println(hash);
    return hash & 255;
}
