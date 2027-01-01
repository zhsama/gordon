// For a positive non-power-of-two d, choose 2^s < d < 2^(s+1).
// M = ceil(2^(64+s) / d) fits in one unsigned word. Long division keeps
// the remainder below d, so doubling it needs at most the unsigned high bit.
fn reciprocal(d: i64, s: i64) -> i64 {
    var remainder = 1 << s;
    var m = 0;
    var i = 0;
    while i < 64 {
        remainder = remainder + remainder;
        m = m + m;
        if remainder < 0 || remainder >= d {
            remainder = remainder - d;
            m = m + 1;
        }
        i = i + 1;
    }
    return m + 1;
}

fn unsigned_shift_ax(amount: i64) {
    append("\x48\xc1\xe8");
    byte(amount);
}

// A remainder uses the original dividend saved in RCX.
fn remainder_from_quotient(d: i64) {
    if fits32(d) {
        times_const(AX, AX, d);
    } else {
        imm(DX, d);
        multiply(DX);
    }
    pair(0x29, CX, AX);
    mov(AX, CX);
}

// For |x| <= 2^63 the approximation error is strictly below 1/d.
// Hence flooring gives the exact quotient for nonnegative x. For negative
// x the positive rounding error in M makes even exact multiples round
// down, so add one to obtain truncation toward zero.
fn divide_constant(a: i64, divisor: i64, remainder: bool) {
    generate(a);
    var d = divisor;
    if d < 0 {
        d = -d;
    }
    if d == 1 {
        if remainder {
            imm(AX, 0);
        } else if divisor < 0 {
            append("\x48\xf7\xd8");
        }
        return;
    }
    mov(CX, AX);
    var shift = 0;
    if (d & (d - 1)) == 0 {
        // The unsigned magnitude of INT64_MIN is exactly 2^63.
        while (1 << shift) != d {
            shift = shift + 1;
        }
        shift_by(T_SHR, 63, true);
        unsigned_shift_ax(64 - shift);
        pair(0x01, AX, CX);
        shift_by(T_SHR, shift, true);
    } else {
        while (d >> shift) > 1 {
            shift = shift + 1;
        }
        imm(DX, reciprocal(d, shift));
        // IMUL sees M-2^64. Adding x to the signed high half restores M.
        append("\x48\xf7\xea");
        pair(0x01, DX, CX);
        append("\x48\xc1\xfa");
        byte(shift);
        mov(AX, CX);
        unsigned_shift_ax(63);
        pair(0x01, AX, DX);
    }
    if remainder {
        remainder_from_quotient(d);
    } else if divisor < 0 {
        append("\x48\xf7\xd8");
    }
}

fn divide_unsigned_constant(a: i64, d: i64, remainder: bool) {
    generate(a);
    if d < 0 {
        // Divisors at least 2^63 admit only the quotients zero and one.
        imm(CX, d);
        if remainder {
            mov(DX, AX);
            pair(0x29, AX, CX);
            cmov(AX, DX, 2);
        } else {
            pair(0x39, AX, CX);
            setcc(3);
        }
        return;
    }
    var shift = 0;
    while (d >> shift) > 1 {
        shift = shift + 1;
    }
    if (d & (d - 1)) == 0 {
        if remainder {
            if fits32(d - 1) {
                immediate_op(4, AX, d - 1);
            } else {
                imm(CX, d - 1);
                pair(0x21, AX, CX);
            }
        } else if shift != 0 {
            unsigned_shift_ax(shift);
        }
        return;
    }

    // M*d mod 2^64 is the rounding excess e. For e <= 2^s, rounding
    // contributes less than 1/d to x/d even for the largest unsigned x.
    // Otherwise 2e > d, so the one-bit-wider reciprocal is 2M-1.
    let m = reciprocal(d, shift);
    let wider = m * d > (1 << shift);
    if remainder || wider {
        mov(CX, AX);
    }
    imm(DX, if wider { 2 * m - 1 } else { m });
    unsigned_multiply(DX);
    if wider {
        // Add the missing high bit of the reciprocal times x. RCR shifts
        // the full 65-bit sum, including the carry out of RDX.
        pair(0x01, DX, CX);
        append("\x48\xd1\xda");
    }
    mov(AX, DX);
    unsigned_shift_ax(shift);
    if remainder {
        remainder_from_quotient(d);
    }
}

fn emit_division(a: i64, b: i64, remainder: bool) {
    if !scalar_only && tag[b] == E_INT && val[b] != 0 {
        let d = val[b];
        if ty[a] == U64 || (d > 0 && (d & (d - 1)) == 0 && index_max(a, 8) >= 0) {
            divide_unsigned_constant(a, val[b], remainder);
        } else {
            divide_constant(a, val[b], remainder);
        }
        return;
    }
    let rhs = operands(a, b);
    if ty[a] == U64 {
        pair(0x85, rhs, rhs);
        trap_if(CC_EQ, RT_DIVZERO);
        unsigned_division(rhs, remainder);
    } else {
        signed_division(rhs, remainder);
    }
}

// A signed remainder can be negative, but divisibility depends only on the
// low bits. This comparison produces flags without materializing either arm.
fn low_bit_test(n: i64) -> bool {
    let a = left[n];
    if scalar_only || tag[a] != E_BINARY || !zero_literal(right[n]) || (
        val[n] != T_EQ && val[n] != T_NE
    ) {
        return false;
    }
    let b = right[a];
    return (val[a] == '%' && tag[b] == E_INT && val[b] == 2) || (val[a] == '&' && one_literal(b));
}

fn test_odd(reg: i64) {
    // A REX prefix selects SIL/DIL/SPL/BPL instead of the high-byte registers.
    if reg >= 4 {
        byte(0x40 | (reg >> 3));
    }
    byte(0xf6);
    byte(0xc0 | (reg & 7));
    byte(1);
}
