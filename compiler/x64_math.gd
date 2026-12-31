fn x64_condition(op: i64) -> i64 {
    if op == ASM_ULT {
        return 2;  // JB
    }
    if op == ASM_UGE {
        return 3;
    }
    if op == ASM_ULE {
        return 6;
    }
    if op == ASM_UGT {
        return 7;
    }
    let cc = compare_code(op);
    if cc == 0 {
        panic("internal error: unknown x86-64 comparison");
    }
    return cc;
}

fn x64_branch(op: i64, a: i64, b: i64) -> i64 {
    let lhs = x64_reg(a);
    if b == ASM_ZERO {
        pair(0x85, lhs, lhs);
    } else {
        pair(0x39, lhs, x64_reg(b));
    }
    return branch(x64_condition(op), 0);
}

fn x64_branch_imm(op: i64, a: i64, value: i64) -> i64 {
    immediate_op(7, x64_reg(a), value);
    return branch(x64_condition(op), 0);
}

fn x64_unary(op: i64, t: i64) {
    if t == F64 {
        append("\x48\x0f\xba\xf8\x3f");  // BTC preserves the NaN payload.
    } else if op == '-' {
        append("\x48\xf7\xd8");
    } else if op == '!' {
        immediate_op(6, AX, 1);
    } else {
        append("\x48\xf7\xd0");
    }
}

fn x64_divide(op: i64) {
    asm_guard(T_NE, 1, ASM_ZERO, 2);
    let ordinary = x64_branch_imm(T_NE, 1, -1);
    // IDIV would trap on MIN / -1. NEG wraps and the remainder is zero.
    if op == '/' {
        x64_unary('-', I64);
    } else {
        imm(AX, 0);
    }
    let done = branch(ALWAYS, 0);
    resolve(ordinary, offset);
    mov(CX, x64_reg(1));  // CQO overwrites RDX, the Win64 divisor.
    append("\x48\x99\x48\xf7\xf9");
    if op == '%' {
        mov(AX, DX);
    }
    resolve(done, offset);
}

fn x64_checked(id: i64, unsigned: bool) {
    let op = checked_operator(id);
    if unsigned && op == '*' {
        unsigned_multiply(x64_reg(1));
    } else {
        x64_binary(op, I64);
    }
    let cc = if unsigned { CC_NO_CARRY } else { CC_FITS };
    if fit_test(id) {
        setcc(cc);
    } else {
        let ok = branch(cc, 0);
        asm_fail(overflow_code(unsigned));
        resolve(ok, offset);
    }
}

fn x64_float_intrinsic(id: i64) {
    if id != B_TO_I64 {
        float_unary(id);
        return;
    }
    // CVTTSD2SI returns MIN on invalid input. CMP against one overflows
    // only for MIN, whose sole valid input is exactly -2^63.
    float_operand(0, AX);
    mov(CX, AX);
    append("\xf2\x48\x0f\x2c\xc0");
    immediate_op(7, AX, 1);
    let ordinary = branch(CC_FITS, 0);
    imm(DX, 0xc3e0000000000000);
    pair(0x39, CX, DX);
    let ok = branch(CC_EQ, ordinary);
    asm_fail(4);
    resolve(ok, offset);
}

fn x64_float_flags(op: i64, a: i64, b: i64) -> i64 {
    float_operand(0, x64_reg(a));
    float_operand(1, x64_reg(b));
    // Reverse < and <= so JA and JAE exclude unordered pairs in either direction.
    if op == '<' || op == T_LE {
        append("\x66\x0f\x2e\xc8");
    } else {
        append("\x66\x0f\x2e\xc1");
    }
    if op == T_EQ || op == T_NE {
        // UCOMISD sets both ZF and PF on unordered pairs. Test ZF && !PF.
        append("\x0f\x94\xc0\x0f\x9b\xc1\x84\xc8");
        return CC_NE ^ bit(op == T_NE);
    }
    return if op == T_LE || op == T_GE { 3 } else { 7 };
}

fn x64_float_branch(op: i64, a: i64, b: i64, when: bool) -> i64 {
    // Skip the following jump when the comparison differs from 'when'.
    return branch(x64_float_flags(op, a, b) ^ bit(when), 0);
}

fn x64_float_binary(op: i64) {
    if compare_code(op) != 0 {
        setcc(x64_float_flags(op, 0, 1));
        return;
    }
    float_operand(0, AX);
    float_operand(1, x64_reg(1));
    if op == '+' {
        append("\xf2\x0f\x58\xc1");
    } else if op == '-' {
        append("\xf2\x0f\x5c\xc1");
    } else if op == '*' {
        append("\xf2\x0f\x59\xc1");
    } else {
        append("\xf2\x0f\x5e\xc1");
    }
    float_result();
}

fn x64_binary(op: i64, t: i64) {
    let group = arithmetic_group(op);
    let rhs = x64_reg(1);
    if t == F64 {
        x64_float_binary(op);
    } else if group >= 0 {
        pair(group * 8 + 1, AX, rhs);
    } else if op == '*' {
        multiply(rhs);
    } else if op == '/' || op == '%' {
        x64_divide(op);
    } else if op == ASM_UDIV || op == ASM_UREM {
        asm_guard(T_NE, 1, ASM_ZERO, 2);
        mov(CX, rhs);
        unsigned_division(CX, op == ASM_UREM);
    } else if op == T_SHL || op == T_SHR || op == ASM_LSR {
        mov(CX, rhs);
        shift_by(op, 0, false);
    } else {
        pair(0x39, AX, rhs);
        setcc(x64_condition(op));
    }
}
