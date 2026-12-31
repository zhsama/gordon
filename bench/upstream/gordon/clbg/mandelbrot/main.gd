// CLBG mandelbrot: generates an N x N portable bitmap (PBM P4) to stdout.
// Ported from anomalyco/blood-benchmarks (ea998302e1b75bf83ada955fad752a2c7487bb68)
// benches/clbg-kernels/mandelbrot/{main.blood,c/main.c}.
// Strict 1:1 single-threaded IEEE-754 implementation (no FMA contraction).

const DEFAULT_N: i64 = 4000;
const MAX_N: u64 = 1_000_000_000u64;
const ITER: i64 = 50;
const LIMIT_SQ: f64 = 4.0;

struct ParseU64 { status: i64, value: u64, }

fn parse_u64_strict(s: str) -> ParseU64 {
    let n = len(s);
    if n == 0 {
        return ParseU64(1, 0u64);
    }
    var acc = 0u64;
    var overflow = false;
    let cutoff = 0xffff_ffff_ffff_ffffu64 / 10u64;
    for i in 0..n {
        let ch = s[i];
        if ch < '0' || ch > '9' {
            return ParseU64(1, 0u64);
        }
        let d = u64(ch - '0');
        if acc > cutoff || (acc == cutoff && d > 5u64) {
            overflow = true;
        } else {
            acc = acc * 10u64 + d;
        }
    }
    if overflow {
        return ParseU64(2, 0u64);
    }
    return ParseU64(0, acc);
}

fn main() -> i64 {
    var n = DEFAULT_N;
    if argc() > 1 {
        let raw = arg(1);
        let parsed = parse_u64_strict(raw);
        if parsed.status == 1 {
            eprint("error: invalid N: ");
            eprintln(raw);
            return 2;
        }
        if parsed.status == 2 || parsed.value > MAX_N {
            eprint("error: N out of range: ");
            eprintln(raw);
            return 2;
        }
        n = i64(parsed.value);
    }

    let row_bytes = (n + 7) >> 3;
    let total_bytes = row_bytes * n;
    let out = buf(total_bytes);

    let inv_n = 2.0 / to_f64(n);
    let tail_shift = 8 - (n & 7);
    var pos = 0;

    for y in 0..n {
        let ci = to_f64(y) * inv_n - 1.0;
        var byte_acc = 0;
        var bit_num = 0;
        for x in 0..n {
            let cr = to_f64(x) * inv_n - 1.5;
            var zr = 0.0;
            var zi = 0.0;
            var tr = 0.0;
            var ti = 0.0;
            var i = 0;
            while i < ITER && tr + ti <= LIMIT_SQ {
                zi = 2.0 * zr * zi + ci;
                zr = tr - ti + cr;
                tr = zr * zr;
                ti = zi * zi;
                i = i + 1;
            }
            byte_acc = byte_acc << 1;
            if tr + ti <= LIMIT_SQ {
                byte_acc = byte_acc | 1;
            }
            bit_num = bit_num + 1;
            if bit_num == 8 {
                out[pos] = byte_acc;
                pos = pos + 1;
                byte_acc = 0;
                bit_num = 0;
            } else if x == n - 1 {
                byte_acc = byte_acc << tail_shift;
                out[pos] = byte_acc;
                pos = pos + 1;
                byte_acc = 0;
                bit_num = 0;
            }
        }
    }

    print("P4\n");
    print(n);
    print(" ");
    println(n);
    if total_bytes > 0 {
        print(text(out, total_bytes));
    }
    return 0;
}
