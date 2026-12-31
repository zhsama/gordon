// CGR, CLGR and CDBR set CC 0, 1 and 2 for equal, low and high. Only CDBR
// can also set CC 3 (unordered), which must match only !=.
const Z_MATH_EQ: i64 = 8;
const Z_MATH_LT: i64 = 4;
const Z_MATH_GT: i64 = 2;
const Z_MATH_NO_OVERFLOW: i64 = 14;
const Z_MATH_BRC: i64 = 0xa7040000;
const Z_MATH_LCGR: i64 = 0xb9030022;
const Z_MATH_LGDR: i64 = 0xb3cd0020;
const Z_MATH_LDGR: i64 = 0xb3c10000;

fn zmath_mask(op: i64) -> i64 {
    if op == T_EQ {
        return Z_MATH_EQ;
    }
    if op == T_NE {
        return 7;
    }
    if op == '<' || op == ASM_ULT {
        return Z_MATH_LT;
    }
    if op == '>' || op == ASM_UGT {
        return Z_MATH_GT;
    }
    return Z_MATH_EQ | (if op == T_LE || op == ASM_ULE { Z_MATH_LT } else { Z_MATH_GT });
}

fn zmath_bool(mask: i64) {
    // LGHI preserves the condition code. BRC skips the second LGHI.
    s390x_u32(0xa7290001);
    s390x_u32(Z_MATH_BRC | (mask << 20) | 4);
    s390x_u32(0xa7290000);
}

fn zmath_guard(mask: i64, code: i64) {
    let site = offset;
    s390x_u32(Z_MATH_BRC | (mask << 20));
    asm_fail(code);
    s390x_patch_branch(site, offset);
}

fn s390x_unary(op: i64, t: i64) {
    if t == F64 {
        // XIHF toggles only the sign, preserving even signaling NaN payloads.
        s390x_u16(0xc026);
        s390x_u32(0x80000000);
    } else if op == '-' {
        s390x_u32(Z_MATH_LCGR);
    } else if op == '!' {
        s390x_u16(0xc027);  // xilf r2,1
        s390x_u32(1);
    } else {
        s390x_li(0, -1);
        s390x_u32(0xb9820020);  // xgr r2,r0
    }
}

fn zmath_sign(rd: i64, rs: i64) {
    s390x_u16(0xeb00 | (rd << 4) | rs);
    s390x_u32(0x003f000a);  // srag rd,rs,63
}

fn s390x_checked(id: i64, unsigned: bool) {
    let op = checked_operator(id);
    var mask = Z_MATH_NO_OVERFLOW;
    if op == '*' {
        s390x_u32(0xb9040012);  // lgr r1,r2
        s390x_u32(0xb9860003);  // mlgr r0,r3
        if unsigned {
            s390x_u32(0xb9020000);  // ltgr r0,r0
        } else {
            // MLGR is unsigned. For each negative operand subtract the
            // other operand from the high half before testing sign extension.
            zmath_sign(4, 2);
            s390x_u32(0xb9800043);  // ngr r4,r3
            s390x_u32(0xb9090004);  // sgr r0,r4
            zmath_sign(3, 3);
            s390x_u32(0xb9800032);  // ngr r3,r2
            s390x_u32(0xb9090003);  // sgr r0,r3
            zmath_sign(3, 1);
            s390x_u32(0xb9200003);  // cgr r0,r3
        }
        mask = Z_MATH_EQ;
        if !fit_test(id) {
            s390x_u32(0xb9040021);  // lgr r2,r1
        }
    } else if unsigned {
        // CC 2 and 3 indicate carry for ALGR and no borrow for SLGR.
        s390x_u32(if op == '+' { 0xb90a0023 } else { 0xb90b0023 });  // algr / slgr r2,r3
        mask = if op == '+' { 12 } else { 3 };
    } else {
        s390x_binary(op, I64);
    }
    if fit_test(id) {
        zmath_bool(mask);
    } else {
        zmath_guard(mask, overflow_code(unsigned));
    }
}

fn zmath_float_result() {
    // Canonicalize only arithmetic NaNs. LLIHH clears the low 48 bits.
    s390x_u32(Z_MATH_LGDR);
    s390x_u32(0xb3190000);  // cdbr f0,f0
    s390x_u32(0xa7e40004);  // jno .+8
    s390x_u32(0xa52c7ff8);  // llihh r2,0x7ff8
}

fn s390x_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        s390x_u32(0xb3a50002);  // cdgbr f0,r2
        s390x_u32(Z_MATH_LGDR);
    } else if id == B_SQRT {
        s390x_u32(Z_MATH_LDGR | 2);
        s390x_u32(0xb3150000);  // sqdbr f0,f0
        zmath_float_result();
    } else if id == B_TO_I64 {
        // Round toward zero. CC 3 rejects NaNs, infinities and out-of-range
        // inputs while accepting exactly -2^63 with CC 1.
        s390x_u32(Z_MATH_LDGR | 2);
        s390x_u32(0xb3a95020);  // cgdbr r2,5,f0
        zmath_guard(Z_MATH_NO_OVERFLOW, 4);
    }
}

fn s390x_float_binary(op: i64, a: i64, b: i64) {
    s390x_u32(Z_MATH_LDGR | s390x_reg(a));
    s390x_u32(Z_MATH_LDGR | 0x10 | s390x_reg(b));
    if op == '+' {
        s390x_u32(0xb31a0001);  // adbr f0,f1
    } else if op == '-' {
        s390x_u32(0xb31b0001);  // sdbr f0,f1
    } else if op == '*' {
        s390x_u32(0xb31c0001);  // mdbr f0,f1
    } else if op == '/' {
        s390x_u32(0xb31d0001);  // ddbr f0,f1
    } else {
        s390x_u32(0xb3190001);  // cdbr f0,f1
        zmath_bool(zmath_mask(op));
        return;
    }
    zmath_float_result();
}

fn s390x_binary(op: i64, t: i64) {
    if t == F64 {
        s390x_float_binary(op, 0, 1);
    } else if op == '+' {
        s390x_u32(0xb9080023);  // agr r2,r3
    } else if op == '-' {
        s390x_u32(0xb9090023);  // sgr r2,r3
    } else if op == '*' {
        s390x_u32(0xb90c0023);  // msgr r2,r3
    } else if op == '/' || op == '%' || op == ASM_UDIV || op == ASM_UREM {
        asm_guard(T_NE, 1, ASM_ZERO, 2);
        s390x_u32(0xb9040012);  // lgr r1,r2
        if op == ASM_UDIV || op == ASM_UREM {
            // DLGR takes a 128-bit dividend in r0:r1.
            s390x_li(0, 0);
            s390x_u32(0xb9870003);  // dlgr r0,r3
        } else {
            // DSGR traps on MIN / -1. Precompute the wrapping result for -1.
            s390x_u32(if op == '/' { Z_MATH_LCGR } else { 0xa7290000 });
            s390x_u32(0xa73fffff);  // cghi r3,-1
            s390x_u32(0xa7840006);  // je .+12
            s390x_u32(0xb90d0003);  // dsgr r0,r3
        }
        s390x_u32(if op == '/' || op == ASM_UDIV { 0xb9040021 } else { 0xb9040020 });
    } else if op == '&' {
        s390x_u32(0xb9800023);  // ngr r2,r3
    } else if op == '|' {
        s390x_u32(0xb9810023);  // ogr r2,r3
    } else if op == '^' {
        s390x_u32(0xb9820023);  // xgr r2,r3
    } else if op == T_SHL || op == T_SHR || op == ASM_LSR {
        // SLLG, SRLG and SRAG use the low six bits of the effective address.
        s390x_u32(0xeb223000);
        s390x_u16(if op == T_SHL { 0x000d } else if op == ASM_LSR { 0x000c } else { 0x000a });
    } else {
        s390x_u32(if t == U64 { 0xb9210023 } else { 0xb9200023 });  // clgr / cgr r2,r3
        zmath_bool(zmath_mask(op));
    }
}
