fn rv_unary(op: i64, t: i64) {
    if t == F64 {
        append("li a1, 1\nslli a1, a1, 63\nxor a0, a0, a1\n");
    } else if op == '-' {
        append("neg a0, a0\n");
    } else if op == '!' {
        append("xori a0, a0, 1\n");
    } else {
        append("not a0, a0\n");
    }
}

fn rv_checked(id: i64, unsigned: bool) {
    let code = overflow_code(unsigned);
    // asm_checked handles unsigned addition and subtraction before dispatch.
    if unsigned {
        append("mulhu a2, a0, a1\n");
        if fit_test(id) {
            append("seqz a0, a2\n");
        } else {
            asm_guard(T_EQ, 2, ASM_ZERO, code);
            append("mul a0, a0, a1\n");
        }
        return;
    }
    let op = checked_operator(id);
    if op == '*' {
        // A fitting signed product has no high bits beyond the sign.
        append("mulh a3, a0, a1\nmul a2, a0, a1\nsrai a0, a2, 63\nxor a0, a0, a3\n");
    } else {
        // Without overflow, x+y < x and x-y > x both mean y < 0.
        if op == '+' {
            append("add a2, a0, a1\nslt a0, a2, a0\n");
        } else {
            append("sub a2, a0, a1\nslt a0, a0, a2\n");
        }
        append("slti a1, a1, 0\nxor a0, a0, a1\n");
    }
    if fit_test(id) {
        append("seqz a0, a0\n");
    } else {
        asm_guard(T_EQ, 0, ASM_ZERO, code);
        asm_move(0, 2);
    }
}

fn rv_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        append("fcvt.d.l ft0, a0, rne\nfmv.x.d a0, ft0\n");
    } else if id == B_SQRT {
        append("fmv.d.x ft0, a0\nfsqrt.d ft0, ft0, rne\nfmv.x.d a0, ft0\n");
    } else if id == B_TO_I64 {
        // FCVT.L.D saturates. Ordered checks reject infinities and NaNs
        // while still admitting exactly -2^63.
        append("fmv.d.x ft0, a0\nli a1, 0x43e0000000000000\nfmv.d.x ft1, a1\n");
        append("flt.d a0, ft0, ft1\nfneg.d ft1, ft1\nfle.d a1, ft1, ft0\nand a0, a0, a1\n");
        asm_guard(T_NE, 0, ASM_ZERO, 4);
        append("fcvt.l.d a0, ft0, rtz\n");
    }
}

fn rv_float_binary(op: i64, a: i64, b: i64) {
    // FMV preserves payload bits. D arithmetic produces canonical NaNs.
    append("fmv.d.x ft0, ");
    asm_reg(a);
    append("\nfmv.d.x ft1, ");
    asm_reg(b);
    byte('\n');
    if op == '+' {
        append("fadd.d ft0, ft0, ft1, rne\n");
    } else if op == '-' {
        append("fsub.d ft0, ft0, ft1, rne\n");
    } else if op == '*' {
        append("fmul.d ft0, ft0, ft1, rne\n");
    } else if op == '/' {
        append("fdiv.d ft0, ft0, ft1, rne\n");
    } else {
        if op == T_EQ || op == T_NE {
            append("feq.d a0, ft0, ft1\n");
            if op == T_NE {
                append("xori a0, a0, 1\n");
            }
        } else if op == '<' {
            append("flt.d a0, ft0, ft1\n");
        } else if op == T_LE {
            append("fle.d a0, ft0, ft1\n");
        } else if op == '>' {
            append("flt.d a0, ft1, ft0\n");
        } else {
            append("fle.d a0, ft1, ft0\n");
        }
        return;
    }
    append("fmv.x.d a0, ft0\n");
}

fn rv_binary(op: i64, t: i64) {
    if t == F64 {
        rv_float_binary(op, 0, 1);
    } else if op == '+' {
        append("add a0, a0, a1\n");
    } else if op == '-' {
        append("sub a0, a0, a1\n");
    } else if op == '*' {
        append("mul a0, a0, a1\n");
    } else if op == '/' || op == '%' || op == ASM_UDIV || op == ASM_UREM {
        asm_guard(T_NE, 1, ASM_ZERO, 2);
        if op == '/' || op == ASM_UDIV {
            append(if op == '/' { "div a0, a0, a1\n" } else { "divu a0, a0, a1\n" });
        } else {
            append(if op == '%' { "rem a0, a0, a1\n" } else { "remu a0, a0, a1\n" });
        }
    } else if op == '&' {
        append("and a0, a0, a1\n");
    } else if op == '|' {
        append("or a0, a0, a1\n");
    } else if op == '^' {
        append("xor a0, a0, a1\n");
    } else if op == T_SHL {
        append("sll a0, a0, a1\n");
    } else if op == T_SHR {
        append("sra a0, a0, a1\n");
    } else if op == ASM_LSR {
        append("srl a0, a0, a1\n");
    } else if op == T_EQ || op == T_NE {
        append("xor a0, a0, a1\n");
        if op == T_EQ {
            append("seqz a0, a0\n");
        } else {
            append("snez a0, a0\n");
        }
    } else {
        let swapped = swapped_order(op);
        let order = if swapped == 0 { op } else { swapped };
        append(if order == ASM_ULT || order == ASM_UGE { "sltu " } else { "slt " });
        append(if swapped == 0 { "a0, a0, a1\n" } else { "a0, a1, a0\n" });
        if order == T_GE || order == ASM_UGE {
            append("xori a0, a0, 1\n");
        }
    }
}
