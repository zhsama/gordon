const LA_SUB: i64 = 0x00118000;
const LA_MUL: i64 = 0x001d8000;
const LA_MULH: i64 = 0x001e0000;
const LA_MULHU: i64 = 0x001e8000;
const LA_DIV: i64 = 0x00220000;
const LA_MOD: i64 = 0x00228000;
const LA_DIVU: i64 = 0x00230000;
const LA_MODU: i64 = 0x00238000;
const LA_SLL: i64 = 0x00188000;
const LA_SRL: i64 = 0x00190000;
const LA_SRA: i64 = 0x00198000;
const LA_SLLI: i64 = 0x00410000;
const LA_SRLI: i64 = 0x00450000;
const LA_SRAI: i64 = 0x00490000;
const LA_SLT: i64 = 0x00120000;
const LA_SLTI: i64 = 0x02000000;
const LA_SLTU: i64 = 0x00128000;
const LA_SLTUI: i64 = 0x02400000;
const LA_XOR: i64 = 0x00158000;
const LA_XORI: i64 = 0x03c00000;
const LA_OR: i64 = 0x00150000;
const LA_NOR: i64 = 0x00140000;
const LA_AND: i64 = 0x00148000;

fn la64_unary(op: i64, t: i64) {
    if t == F64 {
        la64_li(LA_A1, 0x8000000000000000);
        la64_emit(LA_XOR, LA_A0, LA_A0, LA_A1);
    } else if op == '-' {
        la64_emit(LA_SUB, LA_A0, 0, LA_A0);
    } else if op == '!' {
        la64_emit(LA_XORI, LA_A0, LA_A0, 1);
    } else {
        la64_emit(LA_NOR, LA_A0, LA_A0, 0);
    }
}

fn la64_checked(id: i64, unsigned: bool) {
    let code = overflow_code(unsigned);
    // asm_checked handles unsigned addition and subtraction before dispatch.
    if unsigned {
        la64_emit(LA_MULHU, LA_A2, LA_A0, LA_A1);
        if fit_test(id) {
            la64_emit(LA_SLTUI, LA_A0, LA_A2, 1);
        } else {
            asm_guard(T_EQ, 2, ASM_ZERO, code);
            la64_emit(LA_MUL, LA_A0, LA_A0, LA_A1);
        }
        return;
    }
    let op = checked_operator(id);
    if op == '*' {
        // A fitting product has a high half equal to the sign extension of bit 63.
        la64_emit(LA_MULH, LA_A3, LA_A0, LA_A1);
        la64_emit(LA_MUL, LA_A2, LA_A0, LA_A1);
        la64_emit(LA_SRAI, LA_A1, LA_A2, 63);
    } else {
        // Without overflow, x+y < x and x-y > x both mean y < 0.
        if op == '+' {
            la64_emit(LA_ADD, LA_A2, LA_A0, LA_A1);
            la64_emit(LA_SLT, LA_A3, LA_A2, LA_A0);
        } else {
            la64_emit(LA_SUB, LA_A2, LA_A0, LA_A1);
            la64_emit(LA_SLT, LA_A3, LA_A0, LA_A2);
        }
        la64_emit(LA_SLTI, LA_A1, LA_A1, 0);
    }
    if fit_test(id) {
        la64_emit(LA_XOR, LA_A0, LA_A1, LA_A3);
        la64_emit(LA_SLTUI, LA_A0, LA_A0, 1);
    } else {
        asm_guard(T_EQ, 1, 3, code);
        la64_move(0, 2);
    }
}

const LA_MOVGR2FR_D: i64 = 0x0114a800;
const LA_MOVFR2GR_D: i64 = 0x0114b800;
const LA_MOVCF2GR: i64 = 0x0114dc00;
const LA_FFINT_D_L: i64 = 0x011d2800;
const LA_FTINTRZ_L_D: i64 = 0x011aa800;
const LA_FSQRT_D: i64 = 0x01144800;
const LA_FNEG_D: i64 = 0x01141800;
const LA_FADD_D: i64 = 0x01010000;
const LA_FSUB_D: i64 = 0x01030000;
const LA_FMUL_D: i64 = 0x01050000;
const LA_FDIV_D: i64 = 0x01070000;
const LA_FCMP_CEQ_D: i64 = 0x0c220000;
const LA_FCMP_CUNE_D: i64 = 0x0c2c0000;
const LA_FCMP_CLT_D: i64 = 0x0c210000;
const LA_FCMP_CLE_D: i64 = 0x0c230000;
const LA_FCMP_CUN_D: i64 = 0x0c240000;
const LA_FSEL: i64 = 0x0d000000;

fn la64_float_result() {
    // Only arithmetic canonicalizes NaNs. FSEL picks f1 when fcc0 is set.
    la64_emit(LA_FCMP_CUN_D, 0, 0, 0);
    la64_li(LA_A0, 0x7ff8000000000000);
    la64_emit(LA_MOVGR2FR_D, 1, LA_A0, 0);
    la64_emit(LA_FSEL, 0, 0, 1);
    la64_emit(LA_MOVFR2GR_D, LA_A0, 0, 0);
}

fn la64_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        la64_emit(LA_MOVGR2FR_D, 0, LA_A0, 0);
        la64_emit(LA_FFINT_D_L, 0, 0, 0);
        la64_emit(LA_MOVFR2GR_D, LA_A0, 0, 0);
    } else if id == B_SQRT {
        la64_emit(LA_MOVGR2FR_D, 0, LA_A0, 0);
        la64_emit(LA_FSQRT_D, 0, 0, 0);
        la64_float_result();
    } else if id == B_TO_I64 {
        // Require an ordered value in [-2^63, 2^63) before truncating.
        la64_emit(LA_MOVGR2FR_D, 0, LA_A0, 0);
        la64_li(LA_A1, 0x43e0000000000000);
        la64_emit(LA_MOVGR2FR_D, 1, LA_A1, 0);
        la64_emit(LA_FCMP_CLT_D, 0, 0, 1);
        la64_emit(LA_MOVCF2GR, LA_A0, 0, 0);
        la64_emit(LA_FNEG_D, 1, 1, 0);
        la64_emit(LA_FCMP_CLE_D, 0, 1, 0);
        la64_emit(LA_MOVCF2GR, LA_A1, 0, 0);
        la64_emit(LA_AND, LA_A0, LA_A0, LA_A1);
        asm_guard(T_NE, 0, ASM_ZERO, 4);
        la64_emit(LA_FTINTRZ_L_D, 0, 0, 0);
        la64_emit(LA_MOVFR2GR_D, LA_A0, 0, 0);
    }
}

fn la64_float_binary(op: i64, a: i64, b: i64) {
    la64_emit(LA_MOVGR2FR_D, 0, la64_reg(a), 0);
    la64_emit(LA_MOVGR2FR_D, 1, la64_reg(b), 0);
    if op == '+' {
        la64_emit(LA_FADD_D, 0, 0, 1);
    } else if op == '-' {
        la64_emit(LA_FSUB_D, 0, 0, 1);
    } else if op == '*' {
        la64_emit(LA_FMUL_D, 0, 0, 1);
    } else if op == '/' {
        la64_emit(LA_FDIV_D, 0, 0, 1);
    } else {
        if op == T_EQ {
            la64_emit(LA_FCMP_CEQ_D, 0, 0, 1);
        } else if op == T_NE {
            la64_emit(LA_FCMP_CUNE_D, 0, 0, 1);
        } else if op == '<' {
            la64_emit(LA_FCMP_CLT_D, 0, 0, 1);
        } else if op == T_LE {
            la64_emit(LA_FCMP_CLE_D, 0, 0, 1);
        } else if op == '>' {
            la64_emit(LA_FCMP_CLT_D, 0, 1, 0);
        } else {
            la64_emit(LA_FCMP_CLE_D, 0, 1, 0);
        }
        la64_emit(LA_MOVCF2GR, LA_A0, 0, 0);
        return;
    }
    la64_float_result();
}

fn la64_integer(op: i64, dest: i64, a: i64, b: i64) {
    let rd = la64_reg(dest);
    let x = la64_reg(a);
    let y = la64_reg(b);
    if op == '+' {
        la64_emit(LA_ADD, rd, x, y);
    } else if op == '-' {
        la64_emit(LA_SUB, rd, x, y);
    } else if op == '*' {
        la64_emit(LA_MUL, rd, x, y);
    } else if op == '/' || op == '%' || op == ASM_UDIV || op == ASM_UREM {
        asm_guard(T_NE, b, ASM_ZERO, 2);
        if op == '/' || op == ASM_UDIV {
            la64_emit(if op == '/' { LA_DIV } else { LA_DIVU }, rd, x, y);
        } else {
            la64_emit(if op == '%' { LA_MOD } else { LA_MODU }, rd, x, y);
        }
    } else if op == '&' {
        la64_emit(LA_AND, rd, x, y);
    } else if op == '|' {
        la64_emit(LA_OR, rd, x, y);
    } else if op == '^' {
        la64_emit(LA_XOR, rd, x, y);
    } else if op == T_SHL {
        la64_emit(LA_SLL, rd, x, y);
    } else if op == T_SHR {
        la64_emit(LA_SRA, rd, x, y);
    } else if op == ASM_LSR {
        la64_emit(LA_SRL, rd, x, y);
    } else if op == T_EQ || op == T_NE {
        la64_emit(LA_XOR, rd, x, y);
        if op == T_EQ {
            la64_emit(LA_SLTUI, rd, rd, 1);
        } else {
            la64_emit(LA_SLTU, rd, 0, rd);
        }
    } else {
        let swapped = swapped_order(op);
        let order = if swapped == 0 { op } else { swapped };
        let cmp = if order == ASM_ULT || order == ASM_UGE { LA_SLTU } else { LA_SLT };
        if swapped == 0 {
            la64_emit(cmp, rd, x, y);
        } else {
            la64_emit(cmp, rd, y, x);
        }
        if order == T_GE || order == ASM_UGE {
            la64_emit(LA_XORI, rd, rd, 1);
        }
    }
}
