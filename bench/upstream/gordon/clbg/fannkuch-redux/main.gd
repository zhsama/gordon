// CLBG fannkuch-redux: indexed-access pancake-flipping permutation loop.
// Ported from anomalyco/blood-benchmarks (ea998302e1b75bf83ada955fad752a2c7487bb68)
// benches/clbg-kernels/fannkuch-redux/{main.blood,c/main.c}.
// Strict 1:1 single-threaded implementation.

const DEFAULT_N: i64 = 10;
const MAX_N: u64 = 1_000_000_000u64;

struct ParseU64 { status: i64, value: u64, }

struct Outcome { checksum: i64, max_flips: i64, }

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

fn fannkuch(n: i64) -> Outcome {
    if n == 0 {
        return Outcome(0, 0);
    }
    let perm = vec(n);
    let perm1 = vec(n);
    let count = vec(n);
    for i in 0..n {
        perm1[i] = i;
    }

    var max_flips = 0;
    var perm_count = 0;
    var checksum = 0;
    var r = n;

    while true {
        while r != 1 {
            count[r - 1] = r;
            r = r - 1;
        }
        for i in 0..n {
            perm[i] = perm1[i];
        }
        var flips = 0;
        while true {
            let k = perm[0];
            if k == 0 {
                break;
            }
            let k2 = (k + 1) >> 1;
            for i in 0..k2 {
                let tmp = perm[i];
                perm[i] = perm[k - i];
                perm[k - i] = tmp;
            }
            flips = flips + 1;
        }
        if flips > max_flips {
            max_flips = flips;
        }
        if (perm_count & 1) == 0 {
            checksum = checksum + flips;
        } else {
            checksum = checksum - flips;
        }

        while true {
            if r == n {
                return Outcome(checksum, max_flips);
            }
            let perm0 = perm1[0];
            var i = 0;
            while i < r {
                let j = i + 1;
                perm1[i] = perm1[j];
                i = j;
            }
            perm1[r] = perm0;
            count[r] = count[r] - 1;
            if count[r] > 0 {
                break;
            }
            r = r + 1;
        }
        perm_count = perm_count + 1;
    }
    return Outcome(checksum, max_flips);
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

    let res = fannkuch(n);
    println(res.checksum);
    print("Pfannkuchen(");
    print(n);
    print(") = ");
    println(res.max_flips);
    return 0;
}
