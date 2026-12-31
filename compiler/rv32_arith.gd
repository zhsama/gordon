fn rv32_unary(op: i64, t: i64) {
    if t == F64 {
        // Negation preserves signaling NaNs and their payloads.
        rv32_li(RV_T0, 0x80000000);
        rv_emit(RV_XOR, RV_A1, RV_A1, RV_T0);
    } else if op == '-' {
        rv_emit(RV_SLTU, RV_T0, RV_ZERO, RV_A0);
        rv_emit(RV_SUB, RV_A0, RV_ZERO, RV_A0);
        rv_emit(RV_SUB, RV_A1, RV_ZERO, RV_A1);
        rv_emit(RV_SUB, RV_A1, RV_A1, RV_T0);
    } else if op == '!' {
        rv_emit(RV_XORI, RV_A0, RV_A0, 1);
    } else {
        rv_emit(RV_XORI, RV_A0, RV_A0, -1);
        rv_emit(RV_XORI, RV_A1, RV_A1, -1);
    }
}

fn rv32_add_sub(op: i64, hi: i64) {
    if op == '+' {
        rv_emit(RV_ADD, RV_A0, RV_A0, RV_A2);
        rv_emit(RV_SLTU, RV_T0, RV_A0, RV_A2);
        rv_emit(RV_ADD, hi, RV_A1, RV_A3);
        rv_emit(RV_ADD, hi, hi, RV_T0);
    } else {
        rv_emit(RV_SLTU, RV_T0, RV_A0, RV_A2);
        rv_emit(RV_SUB, RV_A0, RV_A0, RV_A2);
        rv_emit(RV_SUB, hi, RV_A1, RV_A3);
        rv_emit(RV_SUB, hi, hi, RV_T0);
    }
}

fn rv32_checked(id: i64, unsigned: bool) {
    let op = checked_operator(id);
    rv32_add_sub(op, RV_T1);
    // At bit 63 carry is majority(x, y, ~r) and borrow is majority(r, y, ~x).
    // For either case majority(a, b, ~p) = ((a ^ p) | (b ^ p)) ^ p.
    let pivot = if op == '+' { RV_T1 } else { RV_A1 };
    rv_emit(RV_XOR, RV_T0, RV_A1, RV_T1);
    rv_emit(RV_XOR, RV_T2, RV_A3, pivot);
    if unsigned {
        rv_emit(RV_OR, RV_T0, RV_T0, RV_T2);
        rv_emit(RV_XOR, RV_T0, RV_T0, pivot);
    } else {
        rv_emit(RV_AND, RV_T0, RV_T0, RV_T2);
    }
    if fit_test(id) {
        rv_emit(RV_SRAI, RV_A0, RV_T0, 31);
        rv_emit(RV_ADDI, RV_A0, RV_A0, 1);
        rv32_li(RV_A1, 0);
    } else {
        let site = rv_branch(RV_BGE, RV_T0, RV_ZERO);
        asm_fail(overflow_code(unsigned));
        rv_patch_branch(site, offset);
        rv_emit(RV_ADDI, RV_A1, RV_T1, 0);
    }
}

// RV32 has no FMV.D.X or FMV.X.D. Use one aligned slot per FP operand.
fn rv32_float_arg(ft: i64, r: i64) {
    let disp = ft * 8;
    rv32_mem(false, r, ASM_SP, disp);
    rv_emit(RV_FLD, ft, RV_SP, disp);
}

fn rv32_float_result() {
    // D arithmetic already produces the canonical NaN.
    rv_store(RV_FSD, RV_FT0, RV_SP, 0);
    rv32_pop(0);
}

fn rv32_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        asm_runtime("to_f64");
    } else if id == B_TO_I64 {
        asm_runtime("to_i64");
    } else if id == B_SQRT {
        rv32_stack(-16);
        rv32_float_arg(RV_FT0, 0);
        rv_emit(RV_FSQRT_D, RV_FT0, RV_FT0, 0);
        rv32_float_result();
    }
}

fn rv32_float_binary(op: i64, a: i64, b: i64) {
    rv32_stack(-16);
    rv32_float_arg(RV_FT0, a);
    rv32_float_arg(RV_FT1, b);
    if rv_emit_float_binary(op) == F64 {
        rv32_float_result();
    } else {
        rv32_li(RV_A1, 0);
        rv32_stack(16);
    }
}

fn rv32_shift(op: i64) {
    // RV32 masks register shifts to five bits. Apply bit 5 as a whole
    // word shift first, ignoring all higher bits of the count.
    let leftward = op == T_SHL;
    let src = if leftward { RV_A0 } else { RV_A1 };
    let dst = if leftward { RV_A1 } else { RV_A0 };
    rv_emit(RV_ANDI, RV_T0, RV_A2, 32);
    let site = rv_branch(RV_BEQ, RV_T0, RV_ZERO);
    rv_emit(RV_ADDI, dst, src, 0);
    if op == T_SHR {
        rv_emit(RV_SRAI, src, src, 31);
    } else {
        rv32_li(src, 0);
    }
    rv_patch_branch(site, offset);
    // Split 32 - n into 1 and 31 - n so n == 0 transfers no bits.
    rv_emit(RV_XORI, RV_T0, RV_A2, -1);
    rv_emit(if leftward { RV_SRLI } else { RV_SLLI }, RV_T1, src, 1);
    rv_emit(if leftward { RV_SRL } else { RV_SLL }, RV_T1, RV_T1, RV_T0);
    rv_emit(if leftward { RV_SLL } else { RV_SRL }, dst, dst, RV_A2);
    rv_emit(
        if leftward { RV_SLL } else if op == ASM_LSR { RV_SRL } else { RV_SRA },
        src,
        src,
        RV_A2
    );
    rv_emit(RV_OR, dst, dst, RV_T1);
}

fn rv32_binary(op: i64, t: i64) {
    if t == F64 {
        rv32_float_binary(op, 0, 1);
    } else if op == '+' || op == '-' {
        rv32_add_sub(op, RV_A1);
    } else if op == '*' {
        // Only the low 32 bits of each cross product survive modulo 2^64.
        rv_emit(RV_MULHU, RV_T0, RV_A0, RV_A2);
        rv_emit(RV_MUL, RV_A1, RV_A1, RV_A2);
        rv_emit(RV_MUL, RV_T1, RV_A0, RV_A3);
        rv_emit(RV_MUL, RV_A0, RV_A0, RV_A2);
        rv_emit(RV_ADD, RV_A1, RV_A1, RV_T0);
        rv_emit(RV_ADD, RV_A1, RV_A1, RV_T1);
    } else if op == '/' || op == '%' {
        asm_runtime(if op == '/' { "div" } else { "rem" });
    } else if op == '&' || op == '|' || op == '^' {
        let inst = if op == '&' { RV_AND } else if op == '|' { RV_OR } else { RV_XOR };
        rv_emit(inst, RV_A0, RV_A0, RV_A2);
        rv_emit(inst, RV_A1, RV_A1, RV_A3);
    } else if op == T_SHL || op == T_SHR || op == ASM_LSR {
        rv32_shift(op);
    } else {
        let swapped = swapped_order(op);
        if swapped != 0 {
            rv32_compare(swapped, 1, 0);
        } else {
            rv32_compare(op, 0, 1);
        }
        rv_emit(RV_ADDI, RV_A0, RV_T1, 0);
        rv32_li(RV_A1, 0);
    }
}
