const A64_EQ: i64 = 0;
const A64_NE: i64 = 1;
const A64_HS: i64 = 2;
const A64_LO: i64 = 3;
const A64_MI: i64 = 4;
const A64_VC: i64 = 7;
const A64_HI: i64 = 8;
const A64_LS: i64 = 9;
const A64_GE: i64 = 10;
const A64_LT: i64 = 11;
const A64_GT: i64 = 12;
const A64_LE: i64 = 13;

fn a64_condition(op: i64, floating: bool) -> i64 {
    if op == T_EQ {
        return A64_EQ;
    }
    if op == T_NE {
        return A64_NE;
    }
    if op == ASM_ULT {
        return A64_LO;
    }
    if op == ASM_UGE {
        return A64_HS;
    }
    if op == ASM_UGT {
        return A64_HI;
    }
    if op == ASM_ULE {
        return A64_LS;
    }
    if op == '>' {
        return A64_GT;
    }
    if op == T_GE {
        return A64_GE;
    }
    // Unordered FCMP sets C and V. MI and LS exclude unordered operands.
    if op == '<' {
        if floating {
            return A64_MI;
        }
        return A64_LT;
    }
    if op != T_LE {
        panic("internal error: unknown AArch64 comparison");
    }
    if floating {
        return A64_LS;
    }
    return A64_LE;
}

fn a64_cset(cond: i64, rd: i64) {
    // CSET is CSINC rd, xzr, xzr with the inverse condition.
    emit32(0x9a9f07e0 | rd | ((cond ^ 1) << 12));
}

fn a64_guard(cond: i64, code: i64) {
    let site = a64_bcond(cond);
    asm_fail(code);
    a64_patch_branch(site, offset);
}

fn a64_unary(op: i64, t: i64) {
    if t == F64 {
        emit32(0xd2410000);  // Toggle only the sign bit, preserving NaN payloads.
    } else if op == '-' {
        emit32(0xcb0003e0);
    } else if op == '!' {
        emit32(0xd2400000);
    } else {
        emit32(0xaa2003e0);
    }
}

fn a64_checked(id: i64, unsigned: bool) {
    let op = checked_operator(id);
    let code = overflow_code(unsigned);
    var ok = A64_EQ;
    if op == '+' {
        emit32(0xab010000);
        ok = if unsigned { A64_LO } else { A64_VC };
    } else if op == '-' {
        emit32(0xeb010000);
        ok = if unsigned { A64_HS } else { A64_VC };
    } else if unsigned {
        emit32(0x9bc17c02);  // UMULH x2, x0, x1
        if !fit_test(id) {
            asm_guard(T_EQ, 2, ASM_ZERO, code);
            emit32(0x9b017c00);
            return;
        }
        emit32(0xf100005f);  // CMP x2, #0
    } else {
        // The high half must be the sign extension of the low half.
        emit32(0x9b417c02);  // SMULH x2, x0, x1
        emit32(0x9b017c00);
        emit32(0xeb80fc5f);  // CMP x2, x0, ASR #63
    }
    if fit_test(id) {
        a64_cset(ok, 0);
    } else {
        a64_guard(ok, code);
    }
}

fn a64_float_result() {
    // Canonicalize only arithmetic NaNs. FCMP sets V for unordered pairs.
    emit32(0x1e602000);  // FCMP d0, d0
    emit32(0x9e660000);
    a64_imm(1, 0x7ff8000000000000);
    emit32(0x9a817000);  // CSEL x0, x0, x1, VC
}

fn a64_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        emit32(0x9e620000);
        emit32(0x9e660000);
    } else if id == B_SQRT {
        emit32(0x9e670000);
        emit32(0x1e61c000);
        a64_float_result();
    } else if id == B_TO_I64 {
        // FCVTZS saturates. Require an ordered value in [-2^63, 2^63).
        emit32(0x9e670000);
        a64_imm(1, 0x43e0000000000000);
        emit32(0x9e670021);
        emit32(0x1e612000);
        a64_guard(A64_MI, 4);
        emit32(0x1e614021);  // FNEG d1, d1
        emit32(0x1e612000);
        a64_guard(A64_GE, 4);
        emit32(0x9e780000);
    }
}

fn a64_float_binary(op: i64) {
    emit32(0x9e670000);
    emit32(0x9e670021);
    if op == '+' {
        emit32(0x1e612800);
    } else if op == '-' {
        emit32(0x1e613800);
    } else if op == '*' {
        emit32(0x1e610800);
    } else if op == '/' {
        emit32(0x1e611800);
    } else {
        emit32(0x1e612000);
        a64_cset(a64_condition(op, true), 0);
        return;
    }
    a64_float_result();
}

fn a64_shift(op: i64, dest: i64, a: i64, shift: i64) {
    let regs = (a64_reg(a) << 5) | a64_reg(dest);
    if op == T_SHL {
        // LSL #n aliases UBFM #(-n mod 64), #(63-n).
        emit32(0xd3400000 | (((-shift) & 63) << 16) | ((63 - shift) << 10) | regs);
    } else if op == ASM_LSR {
        emit32(0xd340fc00 | (shift << 16) | regs);
    } else {
        emit32(0x9340fc00 | (shift << 16) | regs);
    }
}

fn a64_integer(op: i64, dest: i64, a: i64, b: i64) {
    let rd = a64_reg(dest);
    let rn = a64_reg(a);
    let rm = a64_reg(b);
    let sources = (rm << 16) | (rn << 5);
    let fields = sources | rd;
    if op == '+' {
        emit32(0x8b000000 | fields);
    } else if op == '-' {
        emit32(0xcb000000 | fields);
    } else if op == '*' {
        emit32(0x9b007c00 | fields);
    } else if op == '/' || op == '%' || op == ASM_UDIV || op == ASM_UREM {
        // Both instructions accept zero divisors. SDIV already wraps INT64_MIN / -1.
        asm_guard(T_NE, b, ASM_ZERO, 2);
        let div = if op == ASM_UDIV || op == ASM_UREM { 0x9ac00800 } else { 0x9ac00c00 };
        if op == '/' || op == ASM_UDIV {
            emit32(div | fields);
        } else {
            // x15 is outside the logical register set. MSUB still needs both inputs.
            let quotient = 15;
            emit32(div | sources | quotient);
            emit32(0x9b008000 | (rm << 16) | (rn << 10) | (quotient << 5) | rd);
        }
    } else if op == '&' {
        emit32(0x8a000000 | fields);
    } else if op == '|' {
        emit32(0xaa000000 | fields);
    } else if op == '^' {
        emit32(0xca000000 | fields);
    } else if op == T_SHL {
        emit32(0x9ac02000 | fields);
    } else if op == T_SHR {
        emit32(0x9ac02800 | fields);
    } else if op == ASM_LSR {
        emit32(0x9ac02400 | fields);
    } else {
        emit32(0xeb00001f | sources);
        a64_cset(a64_condition(op, false), rd);
    }
}
