fn a32_unary(op: i64, t: i64) {
    if t == F64 {
        // VNEG flips only the sign bit, including for signaling NaNs.
        emit32(0xeeb10b40);
        return;
    }
    a32_get(0, 0, 1);
    if op == '-' {
        emit32(0xe2700000);  // rsbs r0,r0,#0
        emit32(0xe2e11000);  // rsc r1,r1,#0
    } else if op == '!' {
        emit32(0xe2200001);  // eor r0,r0,#1
    } else {
        emit32(0xe1e00000);  // mvn r0,r0
        emit32(0xe1e01001);  // mvn r1,r1
    }
    a32_put(0, 0, 1);
}

// A32 and A64 use the same NZCV conditions, including unordered FP results.
fn a32_math_bool(cond: i64) {
    emit32(0xe3a00000);  // mov r0,#0
    emit32(0xe3a01000);  // mov r1,#0
    emit32((cond << 28) | 0x03a00001);  // mov<cond> r0,#1
    a32_put(0, 0, 1);
}

fn a32_checked(id: i64, unsigned: bool) {
    let op = checked_operator(id);
    // VMOV preserves the high word's flags. C means carry after ADCS
    // and no borrow after SBCS.
    a32_binary(op, I64);
    let cond = if !unsigned { A64_VC } else if op == '+' { A64_LO } else { A64_HS };
    if fit_test(id) {
        a32_math_bool(cond);
    } else {
        let site = offset;
        emit32(0x0a000000 | (cond << 28));
        asm_fail(overflow_code(unsigned));
        a32_patch_branch(site, offset);
    }
}

fn a32_float_flags(d: i64, m: i64) {
    emit32(0xeeb40b40 | (d << 12) | m);  // vcmp.f64
    emit32(0xeef1fa10);  // vmrs APSR_nzcv,FPSCR
}

fn a32_float_result() {
    // Only arithmetic canonicalizes NaNs. VCMP sets V if d0 is unordered.
    a32_float_flags(0, 0);
    let site = offset;
    emit32(0x7a000000);  // bvc
    a32_imm(0, 0x7ff8000000000000);
    a32_patch_branch(site, offset);
}

fn a32_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        asm_runtime("to_f64");
    } else if id == B_TO_I64 {
        asm_runtime("to_i64");
    } else if id == B_SQRT {
        emit32(0xeeb10bc0);  // vsqrt.f64 d0,d0
        a32_float_result();
    }
}

fn a32_float_binary(op: i64, a: i64, b: i64) {
    let n = a32_reg(a);
    let m = a32_reg(b);
    let operands = (n << 16) | m;
    if op == '+' {
        emit32(0xee300b00 | operands);  // vadd.f64
    } else if op == '-' {
        emit32(0xee300b40 | operands);  // vsub.f64
    } else if op == '*' {
        emit32(0xee200b00 | operands);  // vmul.f64
    } else if op == '/' {
        emit32(0xee800b00 | operands);  // vdiv.f64
    } else {
        a32_float_flags(n, m);
        a32_math_bool(a64_condition(op, true));
        return;
    }
    a32_float_result();
}

fn a32_shift(op: i64) {
    // Register shifts by 32 or more yield zero or sign fill. For n >= 32
    // replace the word spanning both inputs with a shift by n - 32.
    emit32(0xe202203f);  // and r2,r2,#63
    emit32(0xe2623020);  // rsb r3,r2,#32
    emit32(0xe252c020);  // subs r12,r2,#32
    if op == T_SHL {
        emit32(0xe1a01211);  // lsl r1,r1,r2
        emit32(0xe1811330);  // orr r1,r1,r0,lsr r3
        emit32(0x51a01c10);  // lslpl r1,r0,r12
        emit32(0xe1a00210);  // lsl r0,r0,r2
    } else {
        emit32(0xe1a00230);  // lsr r0,r0,r2
        emit32(0xe1800311);  // orr r0,r0,r1,lsl r3
        if op == ASM_LSR {
            emit32(0x51a00c31);  // lsrpl r0,r1,r12
            emit32(0xe1a01231);  // lsr r1,r1,r2
        } else {
            emit32(0x51a00c51);  // asrpl r0,r1,r12
            emit32(0xe1a01251);  // asr r1,r1,r2
        }
    }
}

fn a32_binary(op: i64, t: i64) {
    if t == F64 {
        a32_float_binary(op, 0, 1);
        return;
    }
    if op == '/' || op == '%' {
        asm_runtime(if op == '/' { "div" } else { "rem" });
        return;
    }
    let swapped = swapped_order(op);
    if swapped != 0 {
        a32_math_bool(a32_compare(swapped, 1, 0));
        return;
    }
    if op == T_EQ || op == T_NE || op == '<' || op == T_GE || op == ASM_ULT || op == ASM_UGE {
        a32_math_bool(a32_compare(op, 0, 1));
        return;
    }
    a32_get(0, 0, 1);
    a32_get(1, 2, 3);
    if op == '+' {
        emit32(0xe0900002);  // adds r0,r0,r2
        emit32(0xe0b11003);  // adcs r1,r1,r3
    } else if op == '-' {
        emit32(0xe0500002);  // subs r0,r0,r2
        emit32(0xe0d11003);  // sbcs r1,r1,r3
    } else if op == '*' {
        // Only the low halves of the cross products survive modulo 2^64.
        emit32(0xe0854290);  // umull r4,r5,r0,r2
        emit32(0xe0255291);  // mla r5,r1,r2,r5
        emit32(0xe0255390);  // mla r5,r0,r3,r5
        a32_put(0, 4, 5);
        return;
    } else if op == '&' {
        emit32(0xe0000002);  // and r0,r0,r2
        emit32(0xe0011003);  // and r1,r1,r3
    } else if op == '|' {
        emit32(0xe1800002);  // orr r0,r0,r2
        emit32(0xe1811003);  // orr r1,r1,r3
    } else if op == '^' {
        emit32(0xe0200002);  // eor r0,r0,r2
        emit32(0xe0211003);  // eor r1,r1,r3
    } else if op == T_SHL || op == T_SHR || op == ASM_LSR {
        a32_shift(op);
    } else {
        panic("internal error: unknown A32 binary operator");
    }
    a32_put(0, 0, 1);
}
