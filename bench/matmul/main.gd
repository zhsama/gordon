fn fill(matrix: vec32, seed: i64) -> i64 {
    var state = seed;
    for i in 0..len(matrix) {
        state = (state * 1103515245 + 12345) & 0x7fffffff;
        matrix[i] = (state >> 16) % 1000;
    }
    return state;
}

// Every partial sum is at most 2048 * 999 * 999, so it fits in a signed 32-bit cell.
fn multiply(a: vec32, b: vec32, c: vec32, n: i64, naive: bool, block: i64) {
    if naive {
        for i in 0..n {
            let crow = i * n;
            for j in 0..n {
                var dot = 0;
                for k in 0..n {
                    dot = dot + a[crow + k] * b[k * n + j];
                }
                c[crow + j] = dot;
            }
        }
        return;
    }

    for p in 0..len(c) {
        c[p] = 0;
    }
    // Reordered traverses all k in one pass. Optimized reuses a strip of B across rows of A.
    var first = 0;
    while first < n {
        var end = first + block;
        if end > n {
            end = n;
        }
        for i in 0..n {
            let crow = i * n;
            for k in first..end {
                let brow = k * n;
                let scale = a[crow + k];
                for j in 0..n {
                    c[crow + j] = c[crow + j] + scale * b[brow + j];
                }
            }
        }
        first = end;
    }
}

fn print_ms(ns: i64) {
    print(ns / 1_000_000);
    print(".");
    print(slice(str_int(1_000_000 + ns % 1_000_000), 1, 7));
}

fn report(variant: str, n: i64, samples: vec, c: vec32) {
    var checksum = 0;
    for i in 0..len(c) {
        checksum = checksum + c[i];
    }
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
    // Round a half-nanosecond median to the nearest even nanosecond without adding lo and hi.
    let mid = lo + (hi - lo) / 2;
    let median = mid + ((hi - lo) & mid & 1);
    print("RESULT lang=gordon variant=");
    print(variant);
    print(" n=");
    print(n);
    print(" reps=");
    print(reps);
    print(" threads=1 min_ms=");
    print_ms(samples[0]);
    print(" median_ms=");
    print_ms(median);
    print(" checksum=");
    println(checksum);
}

fn benchmark(variant: str, n: i64, reps: i64) {
    let naive = variant == "naive";
    var block = n;
    if variant == "optimized" {
        block = 32;
    }
    let samples = vec(reps);
    let a = vec32(n * n);
    let b = vec32(n * n);
    let c = vec32(n * n);
    let state = fill(a, 42);
    fill(b, state);

    let warmup = monotonic_ns();
    while true {
        multiply(a, b, c, n, naive, block);
        if monotonic_ns() - warmup >= 1_000_000_000 {
            break;
        }
    }
    for r in 0..reps {
        let start = monotonic_ns();
        multiply(a, b, c, n, naive, block);
        let elapsed = monotonic_ns() - start;
        samples[r] = elapsed;
    }
    report(variant, n, samples, c);
}

fn main() -> i64 {
    if argc() != 4 {
        eprintln("usage: matmul naive|reordered|optimized N REPS");
        return 2;
    }
    let variant = arg(1);
    if variant != "naive" && variant != "reordered" && variant != "optimized" {
        eprintln("expected naive, reordered or optimized");
        return 2;
    }
    let n = parse_int(arg(2));
    let reps = parse_int(arg(3));
    if n < 1 || n > 2048 || reps < 1 {
        eprintln("expected 1 <= N <= 2048 and REPS >= 1");
        return 2;
    }
    benchmark(variant, n, reps);
    return 0;
}
