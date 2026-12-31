fn arm_unary(op: i64, t: i64) {
    if t == F64 {
        append("eor x0, x0, #0x8000000000000000\n");
    } else if op == '-' {
        append("neg x0, x0\n");
    } else if op == '!' {
        append("eor x0, x0, #1\n");
    } else {
        append("mvn x0, x0\n");
    }
}

fn arm_checked(id: i64, unsigned: bool) {
    let op = checked_operator(id);
    let code = overflow_code(unsigned);
    var ok = "eq";
    if op == '+' {
        append("adds x0, x0, x1\n");
        ok = if unsigned { "lo" } else { "vc" };
    } else if op == '-' {
        append("subs x0, x0, x1\n");
        ok = if unsigned { "hs" } else { "vc" };
    } else if unsigned {
        append("umulh x2, x0, x1\n");
        if !fit_test(id) {
            asm_guard(T_EQ, 2, ASM_ZERO, code);
            append("mul x0, x0, x1\n");
            return;
        }
        append("cmp x2, #0\n");
    } else {
        // A signed product fits iff the high half is the sign extension
        // of the low half, including for INT64_MIN times -1.
        append("smulh x2, x0, x1\nmul x0, x0, x1\ncmp x2, x0, asr #63\n");
    }
    if fit_test(id) {
        append("cset x0, ");
        append(ok);
        byte('\n');
    } else {
        arm_guard(ok, code);
    }
}

fn arm_compare(op: i64, floating: bool) {
    if floating {
        append("fcmp d0, d1\n");
    } else {
        append("cmp x0, x1\n");
    }
    append("cset x0, ");
    arm_condition(op, floating, false);
    byte('\n');
}

fn arm_condition(op: i64, floating: bool, invert: bool) {
    // Unordered FCMP sets C and V. MI and LS exclude unordered pairs,
    // whereas signed LT and LE would accept them.
    if floating && op == '<' {
        append(if invert { "pl" } else { "mi" });
    } else if floating && op == T_LE {
        append(if invert { "hi" } else { "ls" });
    } else if invert {
        arm_condition(asm_inverse(op), false, false);
    } else if op == T_EQ {
        append("eq");
    } else if op == T_NE {
        append("ne");
    } else if op == '>' {
        append("gt");
    } else if op == T_GE {
        append("ge");
    } else if op == ASM_ULT {
        append("lo");
    } else if op == ASM_UGE {
        append("hs");
    } else if op == ASM_UGT {
        append("hi");
    } else if op == ASM_ULE {
        append("ls");
    } else if op == '<' {
        append("lt");
    } else {
        append("le");
    }
}

fn arm_branch_flags(op: i64, floating: bool, invert: bool) {
    append("b.");
    arm_condition(op, floating, invert);
    append(" 1f\n");
}

fn arm_branch(op: i64, a: i64, b: i64) {
    if b == ASM_ZERO && a != ASM_SP && (op == T_EQ || op == T_NE) {
        append(if op == T_EQ { "cbz " } else { "cbnz " });
        asm_reg(a);
        append(", 1f\n");
    } else {
        append("cmp ");
        asm_pair_regs(a, b);
        byte('\n');
        arm_branch_flags(op, false, false);
    }
}

fn arm_branch_imm(op: i64, a: i64, value: i64) {
    append("cmp ");
    asm_reg(a);
    append(", #");
    json_integer(value);
    byte('\n');
    arm_branch_flags(op, false, false);
}

fn arm_float_branch(op: i64, a: i64, b: i64, invert: bool) {
    append("fmov d0, ");
    asm_reg(a);
    append("\nfmov d1, ");
    asm_reg(b);
    append("\nfcmp d0, d1\n");
    arm_branch_flags(op, true, invert);
}

fn arm_float_result() {
    // Only arithmetic canonicalizes NaNs. Moves preserve the payload.
    append("fcmp d0, d0\nfmov x0, d0\nmov x1, #0x7ff8000000000000\ncsel x0, x0, x1, vc\n");
}

fn arm_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        append("scvtf d0, x0\nfmov x0, d0\n");
    } else if id == B_SQRT {
        append("fmov d0, x0\nfsqrt d0, d0\n");
        arm_float_result();
    } else if id == B_TO_I64 {
        // FCVTZS saturates. Check [-2^63, 2^63) before conversion and
        // reject NaNs via ordered comparisons.
        append("fmov d0, x0\nmov x1, #0x43e0000000000000\nfmov d1, x1\nfcmp d0, d1\n");
        arm_guard("mi", 4);
        append("fneg d1, d1\nfcmp d0, d1\n");
        arm_guard("ge", 4);
        append("fcvtzs x0, d0\n");
    }
}

fn arm_float_binary(op: i64) {
    append("fmov d0, x0\nfmov d1, x1\n");
    if op == '+' {
        append("fadd d0, d0, d1\n");
    } else if op == '-' {
        append("fsub d0, d0, d1\n");
    } else if op == '*' {
        append("fmul d0, d0, d1\n");
    } else if op == '/' {
        append("fdiv d0, d0, d1\n");
    } else {
        arm_compare(op, true);
        return;
    }
    arm_float_result();
}

fn arm_binary(op: i64, t: i64) {
    if t == F64 {
        arm_float_binary(op);
    } else if op == '+' {
        append("add x0, x0, x1\n");
    } else if op == '-' {
        append("sub x0, x0, x1\n");
    } else if op == '*' {
        append("mul x0, x0, x1\n");
    } else if op == '/' || op == '%' || op == ASM_UDIV || op == ASM_UREM {
        append("cmp x1, #0\n");
        arm_guard("ne", 2);
        append(if op == ASM_UDIV || op == ASM_UREM { "udiv " } else { "sdiv " });
        if op == '/' || op == ASM_UDIV {
            append("x0, x0, x1\n");
        } else {
            append("x2, x0, x1\nmsub x0, x2, x1, x0\n");
        }
    } else if op == '&' {
        append("and x0, x0, x1\n");
    } else if op == '|' {
        append("orr x0, x0, x1\n");
    } else if op == '^' {
        append("eor x0, x0, x1\n");
    } else if op == T_SHL {
        append("lsl x0, x0, x1\n");
    } else if op == T_SHR {
        append("asr x0, x0, x1\n");
    } else if op == ASM_LSR {
        append("lsr x0, x0, x1\n");
    } else {
        arm_compare(op, false);
    }
}
