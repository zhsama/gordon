fn rv64_unary(op: i64, t: i64) {
    if t == F64 {
        rv64_li(RV_A1, 0x8000000000000000);
        rv_emit(RV_XOR, RV_A0, RV_A0, RV_A1);
    } else if op == '-' {
        rv_emit(RV_SUB, RV_A0, RV_ZERO, RV_A0);
    } else if op == '!' {
        rv_emit(RV_XORI, RV_A0, RV_A0, 1);
    } else {
        rv_emit(RV_XORI, RV_A0, RV_A0, -1);
    }
}

fn rv64_checked(id: i64, unsigned: bool) {
    let code = overflow_code(unsigned);
    // asm_checked handles unsigned addition and subtraction before dispatch.
    if unsigned {
        rv_emit(RV_MULHU, RV_A2, RV_A0, RV_A1);
        if fit_test(id) {
            rv_emit(RV_SLTIU, RV_A0, RV_A2, 1);
        } else {
            asm_guard(T_EQ, 2, ASM_ZERO, code);
            rv_emit(RV_MUL, RV_A0, RV_A0, RV_A1);
        }
        return;
    }
    let op = checked_operator(id);
    if op == '*' {
        // A fitting signed product has only copies of bit 63 in its high half.
        rv_emit(RV_MULH, RV_A3, RV_A0, RV_A1);
        rv_emit(RV_MUL, RV_A2, RV_A0, RV_A1);
        rv_emit(RV_SRAI, RV_A0, RV_A2, 63);
        rv_emit(RV_XOR, RV_A0, RV_A0, RV_A3);
    } else {
        // With no overflow, x+y < x and x-y > x both mean y < 0.
        if op == '+' {
            rv_emit(RV_ADD, RV_A2, RV_A0, RV_A1);
            rv_emit(RV_SLT, RV_A0, RV_A2, RV_A0);
        } else {
            rv_emit(RV_SUB, RV_A2, RV_A0, RV_A1);
            rv_emit(RV_SLT, RV_A0, RV_A0, RV_A2);
        }
        rv_emit(RV_SLTI, RV_A1, RV_A1, 0);
        rv_emit(RV_XOR, RV_A0, RV_A0, RV_A1);
    }
    if fit_test(id) {
        rv_emit(RV_SLTIU, RV_A0, RV_A0, 1);
    } else {
        asm_guard(T_EQ, 0, ASM_ZERO, code);
        rv64_move(0, 2);
    }
}

// Integer-to-double conversion selects RNE independently of frm.
const RV_FMV_D_X: i64 = 0xf2000053;
const RV_FMV_X_D: i64 = 0xe2000053;
const RV_FCVT_D_L: i64 = 0xd2200053;
const RV_FCVT_L_D_RTZ: i64 = 0xc2201053;

fn rv64_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        rv_emit(RV_FCVT_D_L, RV_FT0, RV_A0, 0);
        rv_emit(RV_FMV_X_D, RV_A0, RV_FT0, 0);
    } else if id == B_SQRT {
        rv_emit(RV_FMV_D_X, RV_FT0, RV_A0, 0);
        rv_emit(RV_FSQRT_D, RV_FT0, RV_FT0, 0);
        rv_emit(RV_FMV_X_D, RV_A0, RV_FT0, 0);
    } else if id == B_TO_I64 {
        // FCVT.L.D saturates. Ordered checks exclude NaNs and infinities
        // while accepting exactly -2^63 and rejecting +2^63.
        rv_emit(RV_FMV_D_X, RV_FT0, RV_A0, 0);
        rv64_li(RV_A1, 0x43e0000000000000);
        rv_emit(RV_FMV_D_X, RV_FT1, RV_A1, 0);
        rv_emit(RV_FLT_D, RV_A0, RV_FT0, RV_FT1);
        rv_emit(RV_FSGNJN_D, RV_FT1, RV_FT1, RV_FT1);
        rv_emit(RV_FLE_D, RV_A1, RV_FT1, RV_FT0);
        rv_emit(RV_AND, RV_A0, RV_A0, RV_A1);
        asm_guard(T_NE, 0, ASM_ZERO, 4);
        rv_emit(RV_FCVT_L_D_RTZ, RV_A0, RV_FT0, 0);
    }
}

fn rv64_float_binary(op: i64, a: i64, b: i64) {
    rv_emit(RV_FMV_D_X, RV_FT0, rv64_reg(a), 0);
    rv_emit(RV_FMV_D_X, RV_FT1, rv64_reg(b), 0);
    if rv_emit_float_binary(op) == F64 {
        rv_emit(RV_FMV_X_D, RV_A0, RV_FT0, 0);
    }
}

const RV_DIVU: i64 = 0x02005033;
const RV_REMU: i64 = 0x02007033;

fn rv64_integer(op: i64, dest: i64, a: i64, b: i64) {
    let rd = rv64_reg(dest);
    let x = rv64_reg(a);
    let y = rv64_reg(b);
    if op == '+' {
        rv_emit(RV_ADD, rd, x, y);
    } else if op == '-' {
        rv_emit(RV_SUB, rd, x, y);
    } else if op == '*' {
        rv_emit(RV_MUL, rd, x, y);
    } else if op == '/' || op == '%' || op == ASM_UDIV || op == ASM_UREM {
        asm_guard(T_NE, b, ASM_ZERO, 2);
        if op == '/' || op == ASM_UDIV {
            rv_emit(if op == '/' { RV_DIV } else { RV_DIVU }, rd, x, y);
        } else {
            rv_emit(if op == '%' { RV_REM } else { RV_REMU }, rd, x, y);
        }
    } else if op == '&' {
        rv_emit(RV_AND, rd, x, y);
    } else if op == '|' {
        rv_emit(RV_OR, rd, x, y);
    } else if op == '^' {
        rv_emit(RV_XOR, rd, x, y);
    } else if op == T_SHL {
        rv_emit(RV_SLL, rd, x, y);
    } else if op == T_SHR {
        rv_emit(RV_SRA, rd, x, y);
    } else if op == ASM_LSR {
        rv_emit(RV_SRL, rd, x, y);
    } else if op == T_EQ || op == T_NE {
        rv_emit(RV_XOR, rd, x, y);
        if op == T_EQ {
            rv_emit(RV_SLTIU, rd, rd, 1);
        } else {
            rv_emit(RV_SLTU, rd, RV_ZERO, rd);
        }
    } else {
        let swapped = swapped_order(op);
        let order = if swapped == 0 { op } else { swapped };
        let cmp = if order == ASM_ULT || order == ASM_UGE { RV_SLTU } else { RV_SLT };
        if swapped == 0 {
            rv_emit(cmp, rd, x, y);
        } else {
            rv_emit(cmp, rd, y, x);
        }
        if order == T_GE || order == ASM_UGE {
            rv_emit(RV_XORI, rd, rd, 1);
        }
    }
}
