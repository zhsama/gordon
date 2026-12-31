// CLBG spectral-norm: power iteration on the infinite matrix A(i, j).
// Ported from anomalyco/blood-benchmarks (ea998302e1b75bf83ada955fad752a2c7487bb68)
// benches/clbg-kernels/spectral-norm/{main.blood,c/main.c}.
// Strict 1:1 single-threaded implementation.

const DEFAULT_N: i64 = 2500;
const MAX_N: u64 = 1_000_000_000u64;
const DEC_BASE: i64 = 1_000_000_000;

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

fn write_limb_9(out: buf, pos: i64, value: i64) -> i64 {
    var v = value;
    var i = 8;
    while i >= 0 {
        let q = v / 10;
        out[pos + i] = '0' + (v - q * 10);
        v = q;
        i = i - 1;
    }
    return pos + 9;
}

fn format_limbs_fixed9(neg: bool, limbs: vec, count: i64) -> str {
    let out = buf(count * 9 + 16);
    var pos = 0;
    if neg {
        out[pos] = '-';
        pos = pos + 1;
    }
    if count <= 1 {
        out[pos] = '0';
        pos = pos + 1;
    } else {
        let head = str_int(limbs[count - 1]);
        for i in 0..len(head) {
            out[pos] = head[i];
            pos = pos + 1;
        }
        var idx = count - 2;
        while idx >= 1 {
            pos = write_limb_9(out, pos, limbs[idx]);
            idx = idx - 1;
        }
    }
    out[pos] = '.';
    pos = pos + 1;
    pos = write_limb_9(out, pos, limbs[0]);
    return text(out, pos);
}

// Exact IEEE-754 binary64 fixed-9 formatting matching printf("%.9f") with
// round-half-to-even and no intermediate floating-point scaling.
fn format_f64_fixed9(x: f64) -> str {
    let bits = f64_bits(x);
    let neg = bits < 0;
    let raw = (bits >> 52) & 2047;
    let frac = bits & 0x000f_ffff_ffff_ffff;
    if raw == 2047 {
        if frac != 0 {
            return "nan";
        }
        return if neg { "-inf" } else { "inf" };
    }
    if raw == 0 && frac == 0 {
        return if neg { "-0.000000000" } else { "0.000000000" };
    }

    var m = u64(frac);
    var e = -1074;
    if raw != 0 {
        m = m + (1u64 << 52u64);
        e = raw - 1075;
    }
    let k = e + 9;
    let limbs = vec(40);
    var count = 1;

    if k >= 0 {
        let mi = i64(m);
        limbs[0] = mi % DEC_BASE;
        limbs[1] = mi / DEC_BASE;
        count = if limbs[1] != 0 { 2 } else { 1 };

        var carry = 0;
        for i in 0..count {
            let prod = limbs[i] * 1_953_125 + carry;
            carry = prod / DEC_BASE;
            limbs[i] = prod - carry * DEC_BASE;
        }
        while carry != 0 {
            limbs[count] = carry % DEC_BASE;
            carry = carry / DEC_BASE;
            count = count + 1;
        }

        var rem_k = k;
        while rem_k > 0 {
            let step = if rem_k >= 29 { 29 } else { rem_k };
            let factor = 1 << step;
            rem_k = rem_k - step;
            var c = 0;
            for i in 0..count {
                let prod = limbs[i] * factor + c;
                c = prod / DEC_BASE;
                limbs[i] = prod - c * DEC_BASE;
            }
            if c != 0 {
                limbs[count] = c;
                count = count + 1;
            }
        }
        return format_limbs_fixed9(neg, limbs, count);
    }

    let shift = -k;
    if shift >= 75 {
        return if neg { "-0.000000000" } else { "0.000000000" };
    }

    let m_lo = m & 0xffff_ffffu64;
    let m_hi = m >> 32u64;
    let p_lo = m_lo * 1_953_125u64;
    let p_hi = m_hi * 1_953_125u64 + (p_lo >> 32u64);
    let lo = (p_hi << 32u64) | (p_lo & 0xffff_ffffu64);
    let hi = p_hi >> 32u64;

    var q_hi = 0u64;
    var q_lo = 0u64;
    var round_up = false;
    if shift < 64 {
        let s = u64(shift);
        q_hi = hi >> s;
        q_lo = (hi << u64(64 - shift)) | (lo >> s);
        let mask = (1u64 << s) - 1u64;
        let rem = lo & mask;
        let half = 1u64 << u64(shift - 1);
        round_up = rem > half || (rem == half && (q_lo & 1u64) != 0u64);
    } else if shift == 64 {
        q_lo = hi;
        let half = 1u64 << 63u64;
        round_up = lo > half || (lo == half && (q_lo & 1u64) != 0u64);
    } else {
        let s = u64(shift - 64);
        q_lo = hi >> s;
        let rem_hi = hi & ((1u64 << s) - 1u64);
        let half_hi = 1u64 << u64(shift - 65);
        round_up = rem_hi > half_hi || (rem_hi == half_hi && (lo != 0u64 || (q_lo & 1u64) != 0u64));
    }

    if round_up {
        q_lo = q_lo + 1u64;
        if q_lo == 0u64 {
            q_hi = q_hi + 1u64;
        }
    }

    let q_lo_0 = i64(q_lo % 1_000_000_000u64);
    let q_lo_mid = q_lo / 1_000_000_000u64;
    let q_lo_1 = i64(q_lo_mid % 1_000_000_000u64);
    let q_lo_2 = i64(q_lo_mid / 1_000_000_000u64);
    let qh = i64(q_hi);

    let s0 = q_lo_0 + qh * 709_551_616;
    let c0 = s0 / DEC_BASE;
    limbs[0] = s0 - c0 * DEC_BASE;

    let s1 = q_lo_1 + qh * 446_744_073 + c0;
    let c1 = s1 / DEC_BASE;
    limbs[1] = s1 - c1 * DEC_BASE;

    limbs[2] = q_lo_2 + qh * 18 + c1;
    count = if limbs[2] != 0 { 3 } else if limbs[1] != 0 { 2 } else { 1 };
    return format_limbs_fixed9(neg, limbs, count);
}

fn eval_a(i: i64, j: i64) -> f64 {
    let s = i + j;
    let denom = ((s * (s + 1)) >> 1) + i + 1;
    return 1.0 / to_f64(denom);
}

fn eval_a_times_u(n: i64, u: vecf, au: vecf) {
    for i in 0..n {
        var sum = 0.0;
        for j in 0..n {
            sum = sum + eval_a(i, j) * u[j];
        }
        au[i] = sum;
    }
}

fn eval_at_times_u(n: i64, u: vecf, atu: vecf) {
    for i in 0..n {
        var sum = 0.0;
        for j in 0..n {
            sum = sum + eval_a(j, i) * u[j];
        }
        atu[i] = sum;
    }
}

fn eval_ata_times_u(n: i64, u: vecf, atau: vecf, tmp: vecf) {
    eval_a_times_u(n, u, tmp);
    eval_at_times_u(n, tmp, atau);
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
            eprint("error: N out of range (max 1000000000): ");
            eprintln(raw);
            return 2;
        }
        n = i64(parsed.value);
    }

    let u = vecf(n);
    let v = vecf(n);
    let tmp = vecf(n);
    for i in 0..n {
        u[i] = 1.0;
    }
    for iter in 0..10 {
        eval_ata_times_u(n, u, v, tmp);
        eval_ata_times_u(n, v, u, tmp);
    }

    var vbv = 0.0;
    var vv = 0.0;
    for i in 0..n {
        let vi = v[i];
        vbv = vbv + u[i] * vi;
        vv = vv + vi * vi;
    }
    println(format_f64_fixed9(sqrt(vbv / vv)));
    return 0;
}
