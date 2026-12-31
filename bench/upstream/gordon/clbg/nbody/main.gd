// CLBG nbody: 5-body solar system symplectic Euler integration.
// Ported from anomalyco/blood-benchmarks (ea998302e1b75bf83ada955fad752a2c7487bb68)
// benches/clbg-kernels/nbody/{main.blood,c/main.c}.
// Strict 1:1 single-threaded Structure-of-Arrays (SoA) implementation.

const PI: f64 = 3.141592653589793;
const SOLAR_MASS: f64 = 4.0 * PI * PI;
const DAYS_PER_YEAR: f64 = 365.24;
const DEFAULT_N: u64 = 5_000_000u64;
const DEC_BASE: i64 = 1_000_000_000;

struct ParseU64 { status: i64, value: u64, }

struct System { x: vecf, y: vecf, z: vecf, vx: vecf, vy: vecf, vz: vecf, mass: vecf, }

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

    // Decompose q_hi * 2^64 + q_lo into base 10^9 limbs using
    // 2^64 = 18 * 10^18 + 446_744_073 * 10^9 + 709_551_616.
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

fn init_system() -> System {
    let x = vecf(5);
    let y = vecf(5);
    let z = vecf(5);
    let vx = vecf(5);
    let vy = vecf(5);
    let vz = vecf(5);
    let mass = vecf(5);

    x[0] = 0.0;
    x[1] = 4.84143144246472090e+00;
    x[2] = 8.34336671824457987e+00;
    x[3] = 1.28943695621391310e+01;
    x[4] = 1.53796971148509165e+01;

    y[0] = 0.0;
    y[1] = -1.16032004402742839e+00;
    y[2] = 4.12479856412430479e+00;
    y[3] = -1.51111514016986312e+01;
    y[4] = -2.59193146099879641e+01;

    z[0] = 0.0;
    z[1] = -1.03622044471123109e-01;
    z[2] = -4.03523417114321381e-01;
    z[3] = -2.23307578892655734e-01;
    z[4] = 1.79258772950371181e-01;

    vx[0] = 0.0;
    vx[1] = 1.66007664274403694e-03 * DAYS_PER_YEAR;
    vx[2] = -2.76742510726862411e-03 * DAYS_PER_YEAR;
    vx[3] = 2.96460137564761618e-03 * DAYS_PER_YEAR;
    vx[4] = 2.68067772490389322e-03 * DAYS_PER_YEAR;

    vy[0] = 0.0;
    vy[1] = 7.69901118419740425e-03 * DAYS_PER_YEAR;
    vy[2] = 4.99852801234917238e-03 * DAYS_PER_YEAR;
    vy[3] = 2.37847173959480950e-03 * DAYS_PER_YEAR;
    vy[4] = 1.62824170038242295e-03 * DAYS_PER_YEAR;

    vz[0] = 0.0;
    vz[1] = -6.90460016972063023e-05 * DAYS_PER_YEAR;
    vz[2] = 2.30417297573763929e-05 * DAYS_PER_YEAR;
    vz[3] = -2.96589568540237556e-05 * DAYS_PER_YEAR;
    vz[4] = -9.51592254519715870e-05 * DAYS_PER_YEAR;

    mass[0] = SOLAR_MASS;
    mass[1] = 9.54791938424326609e-04 * SOLAR_MASS;
    mass[2] = 2.85885980666130812e-04 * SOLAR_MASS;
    mass[3] = 4.36624404335156298e-05 * SOLAR_MASS;
    mass[4] = 5.15138902046611451e-05 * SOLAR_MASS;

    return System(x, y, z, vx, vy, vz, mass);
}

fn offset_momentum(s: System) {
    var px = 0.0;
    var py = 0.0;
    var pz = 0.0;
    for i in 0..5 {
        px = px + s.vx[i] * s.mass[i];
        py = py + s.vy[i] * s.mass[i];
        pz = pz + s.vz[i] * s.mass[i];
    }
    s.vx[0] = -px / SOLAR_MASS;
    s.vy[0] = -py / SOLAR_MASS;
    s.vz[0] = -pz / SOLAR_MASS;
}

fn energy(s: System) -> f64 {
    var e = 0.0;
    for i in 0..5 {
        e = e + 0.5 * s.mass[i] * (s.vx[i] * s.vx[i] + s.vy[i] * s.vy[i] + s.vz[i] * s.vz[i]);
        for j in i + 1..5 {
            let dx = s.x[i] - s.x[j];
            let dy = s.y[i] - s.y[j];
            let dz = s.z[i] - s.z[j];
            let dist = sqrt(dx * dx + dy * dy + dz * dz);
            e = e - (s.mass[i] * s.mass[j]) / dist;
        }
    }
    return e;
}

fn advance_steps(s: System, n: u64, dt: f64) {
    let x = vecf(5);
    let y = vecf(5);
    let z = vecf(5);
    let vx = vecf(5);
    let vy = vecf(5);
    let vz = vecf(5);
    let mass = vecf(5);
    for i in 0..5 {
        x[i] = s.x[i];
        y[i] = s.y[i];
        z[i] = s.z[i];
        vx[i] = s.vx[i];
        vy[i] = s.vy[i];
        vz[i] = s.vz[i];
        mass[i] = s.mass[i];
    }

    var step = 0u64;
    while step < n {
        for i in 0..5 {
            let xi = x[i];
            let yi = y[i];
            let zi = z[i];
            let mi = mass[i];
            for j in i + 1..5 {
                let dx = xi - x[j];
                let dy = yi - y[j];
                let dz = zi - z[j];
                let dsquared = dx * dx + dy * dy + dz * dz;
                let distance = sqrt(dsquared);
                let mag = dt / (dsquared * distance);
                let mjm = mass[j] * mag;
                let mim = mi * mag;
                vx[i] = vx[i] - dx * mjm;
                vy[i] = vy[i] - dy * mjm;
                vz[i] = vz[i] - dz * mjm;
                vx[j] = vx[j] + dx * mim;
                vy[j] = vy[j] + dy * mim;
                vz[j] = vz[j] + dz * mim;
            }
        }
        for i in 0..5 {
            x[i] = x[i] + dt * vx[i];
            y[i] = y[i] + dt * vy[i];
            z[i] = z[i] + dt * vz[i];
        }
        step = step + 1u64;
    }

    for i in 0..5 {
        s.x[i] = x[i];
        s.y[i] = y[i];
        s.z[i] = z[i];
        s.vx[i] = vx[i];
        s.vy[i] = vy[i];
        s.vz[i] = vz[i];
    }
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
        if parsed.status == 2 {
            eprint("error: N out of range: ");
            eprintln(raw);
            return 2;
        }
        n = parsed.value;
    }

    let s = init_system();
    offset_momentum(s);
    let e0 = energy(s);
    advance_steps(s, n, 0.01);
    let e1 = energy(s);
    println(format_f64_fixed9(e0));
    println(format_f64_fixed9(e1));
    return 0;
}
