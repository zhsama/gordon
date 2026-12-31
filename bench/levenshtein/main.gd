const MAX_LENGTH: i64 = 500;
const BLOCKS: i64 = (MAX_LENGTH + 63) / 64;

struct Texts { symbols: buf, starts: vec }

fn generate(n: i64) -> Texts {
    let symbols = buf(n * MAX_LENGTH);
    let starts = vec(n + 1);
    var state = 42;
    for i in 0..n {
        state = (state * 1103515245 + 12345) & 0x7fffffff;
        let size = 100 + (state >> 16) % 401;
        starts[i + 1] = starts[i] + size;
        for p in starts[i]..starts[i + 1] {
            state = (state * 1103515245 + 12345) & 0x7fffffff;
            symbols[p] = (state >> 16) % 4;
        }
    }
    return Texts(symbols, starts);
}

fn cells(starts: vec) -> i64 {
    var work = 0;
    for i in 0..len(starts) - 1 {
        for j in i + 1..len(starts) - 1 {
            work = work + (starts[i + 1] - starts[i]) * (starts[j + 1] - starts[j]);
        }
    }
    return work;
}

fn distance(texts: Texts, i: i64, j: i64, full: bool) -> i64 {
    let data = texts.symbols;
    let a = texts.starts[i];
    let b = texts.starts[j];
    let height = texts.starts[i + 1] - a + 1;
    let width = texts.starts[j + 1] - b + 1;
    var rows = 2;
    if full {
        rows = height;
    }
    let table = vec32(rows * width);
    for col in 0..width {
        table[col] = col;
    }
    var prev = 0;
    var curr = width;
    for row in 1..height {
        let symbol = data[a + row - 1];
        var left = row;
        var diagonal = row - 1;
        table[curr] = row;
        for col in 1..width {
            let above = table[prev + col];
            var best = left + 1;
            if above < left {
                best = above + 1;
            }
            if symbol != data[b + col - 1] {
                diagonal = diagonal + 1;
            }
            if diagonal < best {
                best = diagonal;
            }
            table[curr + col] = best;
            left = best;
            diagonal = above;
        }
        let old_row = prev;
        prev = curr;
        curr = old_row;
        if full {
            curr = prev + width;
        }
    }
    return table[prev + width - 1];
}

fn masks_for(texts: Texts) -> vec {
    let n = len(texts.starts) - 1;
    let masks = vec(n * BLOCKS * 4);
    for i in 0..n {
        let first = texts.starts[i];
        assert(texts.starts[i + 1] - first <= BLOCKS * 64);
        for p in first..texts.starts[i + 1] {
            let offset = p - first;
            let slot = (i * BLOCKS + offset / 64) * 4 + texts.symbols[p];
            masks[slot] = masks[slot] | (1 << (offset & 63));
        }
    }
    return masks;
}

// Process up to three consecutive 64-row Hyyrö-Myers blocks per column pass so
// the CPU overlaps adjacent columns across blocks, and sum final vertical
// differences once after the loop with count_ones.
fn myers_strip3_first(data: buf, b: i64, n: i64, masks: vec, base: i64, inc: buf, dec: buf) -> i64 {
    var p0 = -1;
    var n0 = 0;
    var p1 = -1;
    var n1 = 0;
    var p2 = -1;
    var n2 = 0;
    for col in 0..n {
        let sym = base + data[b + col];
        let eq0 = masks[sym];
        let d0 = (((p0 & eq0) + p0) ^ p0) | eq0 | n0;
        let hp0 = n0 | ~(p0 | d0);
        let hn0 = p0 & d0;
        let s0 = (hp0 << 1) | 1;
        p0 = (hn0 << 1) | ~(s0 | d0);
        n0 = s0 & d0;

        let c_dec1 = (hn0 >> 63) & 1;
        let eq1 = masks[sym + 4] | c_dec1;
        let d1 = (((p1 & eq1) + p1) ^ p1) | eq1 | n1;
        let hp1 = n1 | ~(p1 | d1);
        let hn1 = p1 & d1;
        let s1 = (hp1 << 1) | ((hp0 >> 63) & 1);
        p1 = ((hn1 << 1) | c_dec1) | ~(s1 | d1);
        n1 = s1 & d1;

        let c_dec2 = (hn1 >> 63) & 1;
        let eq2 = masks[sym + 8] | c_dec2;
        let d2 = (((p2 & eq2) + p2) ^ p2) | eq2 | n2;
        let hp2 = n2 | ~(p2 | d2);
        let hn2 = p2 & d2;
        let s2 = (hp2 << 1) | ((hp1 >> 63) & 1);
        p2 = ((hn2 << 1) | c_dec2) | ~(s2 | d2);
        n2 = s2 & d2;

        inc[col] = (hp2 >> 63) & 1;
        dec[col] = (hn2 >> 63) & 1;
    }
    return count_ones(p0) - count_ones(n0) + count_ones(p1) - count_ones(n1) + count_ones(p2) - count_ones(
        n2
    );
}

fn myers_strip3_mid(data: buf, b: i64, n: i64, masks: vec, base: i64, inc: buf, dec: buf) -> i64 {
    var p0 = -1;
    var n0 = 0;
    var p1 = -1;
    var n1 = 0;
    var p2 = -1;
    var n2 = 0;
    for col in 0..n {
        let sym = base + data[b + col];
        let c_dec0 = dec[col];
        let eq0 = masks[sym] | c_dec0;
        let d0 = (((p0 & eq0) + p0) ^ p0) | eq0 | n0;
        let hp0 = n0 | ~(p0 | d0);
        let hn0 = p0 & d0;
        let s0 = (hp0 << 1) | inc[col];
        p0 = ((hn0 << 1) | c_dec0) | ~(s0 | d0);
        n0 = s0 & d0;

        let c_dec1 = (hn0 >> 63) & 1;
        let eq1 = masks[sym + 4] | c_dec1;
        let d1 = (((p1 & eq1) + p1) ^ p1) | eq1 | n1;
        let hp1 = n1 | ~(p1 | d1);
        let hn1 = p1 & d1;
        let s1 = (hp1 << 1) | ((hp0 >> 63) & 1);
        p1 = ((hn1 << 1) | c_dec1) | ~(s1 | d1);
        n1 = s1 & d1;

        let c_dec2 = (hn1 >> 63) & 1;
        let eq2 = masks[sym + 8] | c_dec2;
        let d2 = (((p2 & eq2) + p2) ^ p2) | eq2 | n2;
        let hp2 = n2 | ~(p2 | d2);
        let hn2 = p2 & d2;
        let s2 = (hp2 << 1) | ((hp1 >> 63) & 1);
        p2 = ((hn2 << 1) | c_dec2) | ~(s2 | d2);
        n2 = s2 & d2;

        inc[col] = (hp2 >> 63) & 1;
        dec[col] = (hn2 >> 63) & 1;
    }
    return count_ones(p0) - count_ones(n0) + count_ones(p1) - count_ones(n1) + count_ones(p2) - count_ones(
        n2
    );
}

fn myers_strip3_last(
    data: buf,
    b: i64,
    n: i64,
    masks: vec,
    base: i64,
    inc: buf,
    dec: buf,
    valid: i64
) -> i64 {
    var p0 = -1;
    var n0 = 0;
    var p1 = -1;
    var n1 = 0;
    var p2 = -1;
    var n2 = 0;
    for col in 0..n {
        let sym = base + data[b + col];
        let c_dec0 = dec[col];
        let eq0 = masks[sym] | c_dec0;
        let d0 = (((p0 & eq0) + p0) ^ p0) | eq0 | n0;
        let hp0 = n0 | ~(p0 | d0);
        let hn0 = p0 & d0;
        let s0 = (hp0 << 1) | inc[col];
        p0 = ((hn0 << 1) | c_dec0) | ~(s0 | d0);
        n0 = s0 & d0;

        let c_dec1 = (hn0 >> 63) & 1;
        let eq1 = masks[sym + 4] | c_dec1;
        let d1 = (((p1 & eq1) + p1) ^ p1) | eq1 | n1;
        let hp1 = n1 | ~(p1 | d1);
        let hn1 = p1 & d1;
        let s1 = (hp1 << 1) | ((hp0 >> 63) & 1);
        p1 = ((hn1 << 1) | c_dec1) | ~(s1 | d1);
        n1 = s1 & d1;

        let c_dec2 = (hn1 >> 63) & 1;
        let eq2 = masks[sym + 8] | c_dec2;
        let d2 = (((p2 & eq2) + p2) ^ p2) | eq2 | n2;
        let hp2 = n2 | ~(p2 | d2);
        let hn2 = p2 & d2;
        let s2 = (hp2 << 1) | ((hp1 >> 63) & 1);
        p2 = ((hn2 << 1) | c_dec2) | ~(s2 | d2);
        n2 = s2 & d2;
    }
    return count_ones(p0) - count_ones(n0) + count_ones(p1) - count_ones(n1) + count_ones(
        p2 & valid
    ) - count_ones(n2 & valid);
}

fn myers_strip2_last(
    data: buf,
    b: i64,
    n: i64,
    masks: vec,
    base: i64,
    inc: buf,
    dec: buf,
    valid: i64
) -> i64 {
    var p0 = -1;
    var n0 = 0;
    var p1 = -1;
    var n1 = 0;
    for col in 0..n {
        let sym = base + data[b + col];
        let c_dec0 = dec[col];
        let eq0 = masks[sym] | c_dec0;
        let d0 = (((p0 & eq0) + p0) ^ p0) | eq0 | n0;
        let hp0 = n0 | ~(p0 | d0);
        let hn0 = p0 & d0;
        let s0 = (hp0 << 1) | inc[col];
        p0 = ((hn0 << 1) | c_dec0) | ~(s0 | d0);
        n0 = s0 & d0;

        let c_dec1 = (hn0 >> 63) & 1;
        let eq1 = masks[sym + 4] | c_dec1;
        let d1 = (((p1 & eq1) + p1) ^ p1) | eq1 | n1;
        let hp1 = n1 | ~(p1 | d1);
        let hn1 = p1 & d1;
        let s1 = (hp1 << 1) | ((hp0 >> 63) & 1);
        p1 = ((hn1 << 1) | c_dec1) | ~(s1 | d1);
        n1 = s1 & d1;
    }
    return count_ones(p0) - count_ones(n0) + count_ones(p1 & valid) - count_ones(n1 & valid);
}

fn myers_strip1_last(
    data: buf,
    b: i64,
    n: i64,
    masks: vec,
    base: i64,
    inc: buf,
    dec: buf,
    valid: i64
) -> i64 {
    var p0 = -1;
    var n0 = 0;
    for col in 0..n {
        let sym = base + data[b + col];
        let c_dec0 = dec[col];
        let eq0 = masks[sym] | c_dec0;
        let d0 = (((p0 & eq0) + p0) ^ p0) | eq0 | n0;
        let hp0 = n0 | ~(p0 | d0);
        let hn0 = p0 & d0;
        let s0 = (hp0 << 1) | inc[col];
        p0 = ((hn0 << 1) | c_dec0) | ~(s0 | d0);
        n0 = s0 & d0;
    }
    return count_ones(p0 & valid) - count_ones(n0 & valid);
}

// The two buffers carry horizontal differences (+1 and -1) between 3-block (192-row) strips.
fn myers(texts: Texts, i: i64, j: i64, masks: vec, inc: buf, dec: buf) -> i64 {
    let data = texts.symbols;
    let m = texts.starts[i + 1] - texts.starts[i];
    let b = texts.starts[j];
    let n = texts.starts[j + 1] - b;
    if m == 0 {
        return n;
    }
    if n == 0 {
        return m;
    }
    let words = (m + 63) / 64;
    let base_i = i * BLOCKS * 4;
    let rem_bits = m & 63;
    var valid = -1;
    if rem_bits != 0 {
        valid = (1 << rem_bits) - 1;
    }
    var score = n;
    var blk = 0;
    if words > 3 {
        score = score + myers_strip3_first(data, b, n, masks, base_i, inc, dec);
        blk = 3;
        while blk + 3 < words {
            score = score + myers_strip3_mid(data, b, n, masks, base_i + blk * 4, inc, dec);
            blk = blk + 3;
        }
    } else {
        for col in 0..n {
            inc[col] = 1;
            dec[col] = 0;
        }
    }
    let rem = words - blk;
    if rem == 1 {
        return score + myers_strip1_last(data, b, n, masks, base_i + blk * 4, inc, dec, valid);
    }
    if rem == 2 {
        return score + myers_strip2_last(data, b, n, masks, base_i + blk * 4, inc, dec, valid);
    }
    return score + myers_strip3_last(data, b, n, masks, base_i + blk * 4, inc, dec, valid);
}

fn run(texts: Texts, variant: str) -> i64 {
    let n = len(texts.starts) - 1;
    var total = 0;
    if variant == "optimized" {
        arena {
            let masks = masks_for(texts);
            var max_len = 0;
            for i in 0..n {
                let size = texts.starts[i + 1] - texts.starts[i];
                if size > max_len {
                    max_len = size;
                }
            }
            let inc = buf(max_len);
            let dec = buf(max_len);
            for i in 0..n {
                for j in i + 1..n {
                    total = total + myers(texts, i, j, masks, inc, dec);
                }
            }
        }
    } else {
        let full = variant == "naive";
        for i in 0..n {
            for j in i + 1..n {
                arena {
                    total = total + distance(texts, i, j, full);
                }
            }
        }
    }
    return total;
}

fn print_ms(ns: i64) {
    print(ns / 1_000_000);
    print(".");
    print(slice(str_int(1_000_000 + ns % 1_000_000), 1, 7));
}

fn report(variant: str, n: i64, samples: vec, work: i64, checksum: i64) {
    let reps = len(samples);
    for i in 1..reps {
        let value = samples[i];
        var j = i;
        while j > 0 && samples[j - 1] > value {
            samples[j] = samples[j - 1];
            j = j - 1;
        }
        samples[j] = value;
    }
    let lo = samples[(reps - 1) / 2];
    let hi = samples[reps / 2];
    // Round ties to even without overflowing lo + hi.
    let mid = lo + (hi - lo) / 2;
    let median = mid + ((hi - lo) & mid & 1);
    print("RESULT lang=gordon variant=");
    print(variant);
    print(" n=");
    print(n);
    print(" reps=");
    print(reps);
    print(" threads=1 work=");
    print(work);
    print(" min_ms=");
    print_ms(samples[0]);
    print(" median_ms=");
    print_ms(median);
    print(" checksum=");
    println(checksum);
}

fn benchmark(variant: str, n: i64, reps: i64) {
    let texts = generate(n);
    let work = cells(texts.starts);
    let samples = vec(reps);
    let warmup = monotonic_ns();
    while true {
        run(texts, variant);
        if monotonic_ns() - warmup >= 1_000_000_000 {
            break;
        }
    }
    var checksum = 0;
    for r in 0..reps {
        let start = monotonic_ns();
        checksum = run(texts, variant);
        let elapsed = monotonic_ns() - start;
        samples[r] = elapsed;
    }
    report(variant, n, samples, work, checksum);
}

fn main() -> i64 {
    if argc() != 4 {
        eprintln("usage: levenshtein naive|tworow|optimized N REPS");
        return 2;
    }
    let variant = arg(1);
    if variant != "naive" && variant != "tworow" && variant != "optimized" {
        eprintln("expected naive, tworow or optimized");
        return 2;
    }
    let n = parse_int(arg(2));
    let reps = parse_int(arg(3));
    // Keep even the maximum work, N * (N - 1) / 2 * 500^2, within i64.
    if n < 2 || n > 8_589_935 || reps < 1 {
        eprintln("expected 2 <= N <= 8589935 and REPS >= 1");
        return 2;
    }
    benchmark(variant, n, reps);
    return 0;
}
