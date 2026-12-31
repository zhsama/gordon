var cursor: i64 = 1;

fn next_word() -> i64 {
    cursor = cursor + 1;
    return parse_int(arg(cursor));
}

fn roundtrip(x: i64) -> i64 {
    return parse_int(str_int(x));
}

fn four(a: i64, b: i64, c: i64, d: i64) -> i64 {
    return a + 3 * b + 5 * c + 7 * d;
}

fn five(a: i64, b: i64, c: i64, d: i64, e: i64) -> i64 {
    return four(a, b, c, d) + 9 * e;
}

fn six(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64) -> i64 {
    let x = roundtrip(a);
    let y = roundtrip(b);
    return five(x, y, c, d, e) + 11 * f;
}

fn seven(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64) -> i64 {
    return six(a, b, c, d, e, f) + 13 * g;
}

fn eight(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64, h: i64) -> i64 {
    return seven(a, b, c, d, e, f, g) + 15 * h;
}

fn nine(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64, h: i64, i: i64) -> i64 {
    return eight(a, b, c, d, e, f, g, h) + 17 * i;
}

fn twelve(
    a: i64,
    b: i64,
    c: i64,
    d: i64,
    e: i64,
    f: i64,
    g: i64,
    h: i64,
    i: i64,
    j: i64,
    k: i64,
    l: i64
) -> i64 {
    return nine(a, b, c, d, e, f, g, h, i) + 19 * j + 21 * k + 23 * l;
}

// All sixteen words survive a recursive call with a different parameter order.
fn rotate(
    depth: i64,
    a: i64,
    b: i64,
    c: i64,
    d: i64,
    e: i64,
    f: i64,
    g: i64,
    h: i64,
    i: i64,
    j: i64,
    k: i64,
    l: i64,
    m: i64,
    n: i64,
    o: i64,
    p: i64
) -> i64
    decreases depth;
{
    var child = 0;
    if depth > 0 {
        child = rotate(depth - 1, b, c, d, e, f, g, h, i, j, k, l, m, n, o, p, a);
    }
    let head = twelve(a, b, c, d, e, f, g, h, i, j, k, l);
    return (child ^ head) * 257 + four(m, n, o, p);
}

struct Row { label: str, raw: f64, data: vec, stamp: u64 }

enum Maybe[T] { Empty, Some(T) }

fn value_or[T](choice: Maybe[T], fallback: T) -> T {
    match choice {
        Empty => {
            return fallback;
        }
        Some(value) => {
            return value;
        }
    }
}

fn scale(raw: f64, x: i64) -> f64 {
    return raw * to_f64(roundtrip((x & 255) + 1));
}

fn pack(
    x: i64,
    key: str,
    wide: vec,
    enabled: bool,
    narrow: vec32,
    floats: vecf,
    bytes: buf,
    suffix: str,
    raw: f64,
    seed: u64
) -> Maybe[Row] {
    wide[1] = x;
    narrow[1] = x;
    bytes[1] = x;
    floats[0] = scale(raw, x);
    floats[1] = raw;
    if !enabled {
        return Empty[Row]();
    }
    let word = fold_left(i in 0..len(key), acc = seed, (acc << 8u64) | u64(key[i]));
    return Some[Row](Row(concat(key, suffix), raw, wide, word));
}

fn main() -> i64 {
    let depth = parse_int(arg(1));
    let fingerprint = rotate(
        depth,
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word(),
        next_word()
    );
    println(fingerprint);
    cursor = 1;
    println(
        nine(
            cursor,
            next_word(),
            cursor,
            four(next_word(), cursor, next_word(), cursor),
            cursor,
            next_word(),
            cursor,
            next_word(),
            cursor
        )
    );
    let wide = vec(2);
    let narrow = vec32(2);
    let floats = vecf(2);
    let bytes = buf(2);
    let key = read_stdin();
    let choice = pack(
        fingerprint,
        key,
        wide,
        depth > 0,
        narrow,
        floats,
        bytes,
        str_int(depth),
        f64_from_bits(next_word()),
        parse_uint(str_uint(~u64(fingerprint)))
    );
    let row = value_or[Row](choice, Row("empty", -0.0, vec(2), ~0u64));
    println(row.label);
    println(f64_bits(row.raw));
    println(row.data[1]);
    println(wide[1]);
    println(narrow[1]);
    println(bytes[1]);
    println(f64_bits(floats[0]));
    println(f64_bits(floats[1]));
    println(row.stamp / 7u64);
    let bits = row.stamp ^ ~0u64;
    let turned = rotl(bits, u64(fingerprint));
    println(turned);
    println(rotr(i64(turned), depth));
    println(reverse_bits(bits));
    println(swap_bytes(bits));
    println(count_ones(bits));
    println(leading_zeros(bits));
    println(trailing_zeros(bits));
    eprintln(cursor);
    return fingerprint;
}
