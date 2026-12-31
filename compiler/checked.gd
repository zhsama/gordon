// The predicate and the trapping operation share a representability test.
fn integer_intrinsic(id: i64) -> bool {
    return id >= B_ADD_FITS && id <= B_CHECKED_MUL;
}

fn fit_test(id: i64) -> bool {
    return id >= B_ADD_FITS && id <= B_MUL_FITS;
}

fn checked_operator(id: i64) -> i64 {
    if id == B_ADD_FITS || id == B_CHECKED_ADD {
        return '+';
    }
    if id == B_SUB_FITS || id == B_CHECKED_SUB {
        return '-';
    }
    return '*';
}

fn overflow_code(unsigned: bool) -> i64 {
    return if unsigned { 11 } else { 3 };
}

fn fits_unsigned(op: i64, x: i64, y: i64, r: i64) -> bool {
    if op == '+' {
        return unsigned_value(T_GE, r, x) != 0;
    }
    if op == '-' {
        return unsigned_value(T_GE, x, y) != 0;
    }
    return x == 0 || uint_quotient(r, x) == y;
}

fn fits_signed(op: i64, x: i64, y: i64, r: i64) -> bool {
    if op == '+' {
        return ((x ^ r) & (y ^ r)) >= 0;
    }
    if op == '-' {
        return ((x ^ y) & (x ^ r)) >= 0;
    }
    // MIN / -1 wraps rather than trapping and cannot detect this product.
    if x == -1 && y == 0x8000000000000000 {
        return false;
    }
    return x == 0 || r / x == y;
}

fn fold_checked(n: i64) {
    let a = left[n];
    let b = link[a];
    if tag[b] != E_INT {
        return;
    }
    let op = checked_operator(val[n]);
    let r = binary_value(op, val[a], val[b]);
    let ok = if ty[a] == U64 {
        fits_unsigned(op, val[a], val[b], r)
    } else {
        fits_signed(op, val[a], val[b], r)
    };
    if fit_test(val[n]) {
        set_literal(n, bit(ok));
    } else if ok {
        set_literal(n, r);
    }
}

// ADD and SUB set both OF and CF. Only the full-width unsigned MUL
// tests the high half correctly for u64. LEA would lose both flags.
fn checked_flags(n: i64) -> i64 {
    let a = left[n];
    let b = link[a];
    let op = checked_operator(val[n]);
    let unsigned = ty[a] == U64;
    if unsigned && op == '*' {
        unsigned_multiply(operands(a, b));
    } else if tag[b] == E_INT && fits32(val[b]) {
        generate(a);
        if op == '*' {
            times_const(AX, AX, val[b]);
        } else {
            immediate_op(arithmetic_group(op), AX, val[b]);
        }
    } else {
        let rhs = operands(a, b);
        if op == '*' {
            multiply(rhs);
        } else {
            pair(arithmetic_group(op) * 8 + 1, AX, rhs);
        }
    }
    return if unsigned { CC_NO_CARRY } else { CC_FITS };
}

fn asm_checked(id: i64, unsigned: bool) {
    let op = checked_operator(id);
    // RV64 and LoongArch lack carry flags. After addition the wrapped
    // sum must be >= y. For subtraction the same comparison precedes x-y.
    if unsigned && (asm_arch == ASM_RV64 || asm_arch == ASM_LA64) && op != '*' {
        if op == '+' {
            asm_binary('+', U64);
        }
        if fit_test(id) {
            asm_binary(ASM_UGE, U64);
        } else {
            asm_guard(ASM_UGE, 0, 1, overflow_code(unsigned));
            if op == '-' {
                asm_binary('-', U64);
            }
        }
        return;
    }
    if asm_narrow() && op == '*' {
        if unsigned {
            asm_runtime(if fit_test(id) { "umul_fits" } else { "checked_umul" });
        } else {
            asm_runtime(if fit_test(id) { "mul_fits" } else { "checked_mul" });
        }
        return;
    }
    if asm_direct && asm_arch == ASM_X64 {
        x64_checked(id, unsigned);
    } else if asm_arch == ASM_X64 {
        amd64_checked(id, unsigned);
    } else if asm_direct && asm_arch == ASM_RV64 {
        rv64_checked(id, unsigned);
    } else if asm_arch == ASM_LA64 {
        la64_checked(id, unsigned);
    } else if asm_arch == ASM_PPC64 {
        ppc64_checked(id, unsigned);
    } else if asm_arch == ASM_S390X {
        s390x_checked(id, unsigned);
    } else if asm_arch == ASM_X32 {
        x32_checked(id, unsigned);
    } else if asm_arch == ASM_A32 {
        a32_checked(id, unsigned);
    } else if asm_arch == ASM_RV32 {
        rv32_checked(id, unsigned);
    } else if asm_direct {
        a64_checked(id, unsigned);
    } else if asm_arch == ASM_RV64 {
        rv_checked(id, unsigned);
    } else {
        arm_checked(id, unsigned);
    }
}
