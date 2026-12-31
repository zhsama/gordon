// Fixed forms use r3 and r4 for the operands and r3 for the result.
// Direct moves between GPRs and FPRs preserve all 64 bits.
const PPC_MFVSRD_R3_F0: i64 = 0x7c030066;
const PPC_FCMPU_F0_F1: i64 = 0xfc000800;
const PPC_BOOL_NOT: i64 = 0x68630001;

fn ppc64_mtvsrd(f: i64, r: i64) {
    emit32(0x7c000166 | (f << 21) | (ppc64_reg(r) << 16));
}

fn ppc64_unary(op: i64, t: i64) {
    if t == F64 {
        ppc64_mtvsrd(0, 0);
        emit32(0xfc000050);  // fneg flips only the sign, even for signaling NaNs.
        emit32(PPC_MFVSRD_R3_F0);
    } else if op == '-' {
        emit32(0x7c6300d0);  // neg
    } else if op == '!' {
        emit32(PPC_BOOL_NOT);
    } else {
        emit32(0x7c6318f8);  // nor r3,r3,r3
    }
}

fn ppc64_checked(id: i64, unsigned: bool) {
    let op = checked_operator(id);
    if unsigned && op == '*' {
        emit32(0x7ca32012);  // mulhdu r5,r3,r4
        if fit_test(id) {
            // Only a zero high half has 64 leading zeros.
            emit32(0x7ca30074);  // cntlzd r3,r5
            emit32(0x7863d182);  // srdi r3,r3,6
        } else {
            asm_guard(T_EQ, 2, ASM_ZERO, overflow_code(unsigned));
            emit32(0x7c6321d2);  // mulld r3,r3,r4
        }
        return;
    }
    if op == '+' {
        emit32(if unsigned { 0x7c632014 } else { 0x7c632614 });  // addc / addo
    } else if op == '-' {
        emit32(if unsigned { 0x7c641810 } else { 0x7c641c50 });  // subfc / subfo r3,r4,r3
    } else {
        emit32(0x7c6325d2);  // mulldo
    }
    // XER.CA means carry for ADDC and no borrow for SUBFC. Signed
    // operations use XER.OV because XER.SO can reflect earlier overflows.
    emit32(0x7c8102a6);  // mfxer r4
    emit32(if unsigned { 0x54841ffe } else { 0x548417fe });  // rlwinm r4,r4,3/2,31,31
    let no_borrow = unsigned && op == '-';
    if fit_test(id) {
        emit32(if no_borrow { 0x7c832378 } else { 0x68830001 });  // mr r3,r4 / xori r3,r4,1
    } else {
        asm_guard(if no_borrow { T_NE } else { T_EQ }, 1, ASM_ZERO, overflow_code(unsigned));
    }
}

fn ppc64_cr_bit(index: i64) {
    // CR0 starts at the most significant bit of the low word.
    emit32(0x7c780026);  // mfocrf r3,0x80
    emit32(0x546307fe | ((index + 1) << 11));  // rlwinm r3,r3,index+1,31,31
}

fn ppc64_comparison(op: i64) {
    if op == '<' || op == ASM_ULT {
        ppc64_cr_bit(0);
    } else if op == '>' || op == ASM_UGT {
        ppc64_cr_bit(1);
    } else {
        // CMPD, CMPLD and FCMPU share LT, GT and EQ. Unordered sets none of them.
        if op == T_LE || op == ASM_ULE {
            emit32(0x4c420382);  // cror EQ,EQ,LT
        } else if op == T_GE || op == ASM_UGE {
            emit32(0x4c420b82);  // cror EQ,EQ,GT
        }
        ppc64_cr_bit(2);
        if op == T_NE {
            emit32(PPC_BOOL_NOT);
        }
    }
}

fn ppc64_float_result() {
    // Only arithmetic canonicalizes NaNs. Select on CR0's unordered bit.
    ppc64_imm(1, 0x7ff8000000000000);
    emit32(0xfc000000);  // fcmpu cr0,f0,f0
    emit32(PPC_MFVSRD_R3_F0);
    emit32(0x7c6418de);  // isel r3,r4,r3,3
}

fn ppc64_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        ppc64_mtvsrd(0, 0);
        emit32(0xfc00069c);  // fcfid
        emit32(PPC_MFVSRD_R3_F0);
    } else if id == B_SQRT {
        ppc64_mtvsrd(0, 0);
        emit32(0xfc00002c);  // fsqrt
        ppc64_float_result();
    } else if id == B_TO_I64 {
        // x < 2^63 rules out NaNs. Reject x < -2^63 before truncation.
        ppc64_mtvsrd(0, 0);
        ppc64_imm(1, 0x43e0000000000000);
        ppc64_mtvsrd(1, 1);
        emit32(PPC_FCMPU_F0_F1);
        emit32(0xfc200850);  // fneg f1,f1
        emit32(0xfc800800);  // fcmpu cr1,f0,f1
        emit32(0x4c002102);  // crandc cr0.LT,cr0.LT,cr1.LT
        ppc64_cr_bit(0);
        asm_guard(T_NE, 0, ASM_ZERO, 4);
        emit32(0xfc00065e);  // fctidz
        emit32(PPC_MFVSRD_R3_F0);
    }
}

fn ppc64_float_binary(op: i64, a: i64, b: i64) {
    ppc64_mtvsrd(0, a);
    ppc64_mtvsrd(1, b);
    if op == '+' {
        emit32(0xfc00082a);  // fadd
    } else if op == '-' {
        emit32(0xfc000828);  // fsub
    } else if op == '*' {
        emit32(0xfc000072);  // fmul takes its multiplier in FRC.
    } else if op == '/' {
        emit32(0xfc000824);  // fdiv
    } else {
        emit32(PPC_FCMPU_F0_F1);
        ppc64_comparison(op);
        return;
    }
    ppc64_float_result();
}

fn ppc64_binary(op: i64, t: i64) {
    if t == F64 {
        ppc64_float_binary(op, 0, 1);
    } else if op == '+' {
        emit32(0x7c632214);  // add
    } else if op == '-' {
        emit32(0x7c641850);  // subf r3,r4,r3
    } else if op == '*' {
        emit32(0x7c6321d2);  // mulld
    } else if op == '/' || op == '%' || op == ASM_UDIV || op == ASM_UREM {
        asm_guard(T_NE, 1, ASM_ZERO, 2);
        if op == ASM_UDIV {
            emit32(0x7c632392);  // divdu r3,r3,r4
        } else if op == ASM_UREM {
            emit32(0x7c032392);  // divdu r0,r3,r4
        } else {
            // DIVD is undefined for INT64_MIN / -1. NEG wraps for every x / -1.
            emit32(0x2c24ffff);  // cmpdi r4,-1
            emit32(0x7c0300d0);  // neg r0,r3
            emit32(0x41820008);  // beq .+8
            emit32(0x7c0323d2);  // divd r0,r3,r4
            if op == '/' {
                emit32(0x7c030378);  // mr r3,r0
            }
        }
        if op == '%' || op == ASM_UREM {
            emit32(0x7c0021d2);  // mulld r0,r0,r4
            emit32(0x7c601850);  // subf r3,r0,r3
        }
    } else if op == '&' {
        emit32(0x7c632038);  // and
    } else if op == '|' {
        emit32(0x7c632378);  // or
    } else if op == '^' {
        emit32(0x7c632278);  // xor
    } else if op == T_SHL || op == T_SHR || op == ASM_LSR {
        // SLD, SRD and SRAD read seven bits of the count. Gordon uses six.
        emit32(0x7084003f);  // andi. r4,r4,63
        emit32(
            if op == T_SHL { 0x7c632036 } else if op == ASM_LSR { 0x7c632436 } else { 0x7c632634 }
        );
    } else {
        emit32(if t == U64 { 0x7c232040 } else { 0x7c232000 });  // cmpld / cmpd r3,r4
        ppc64_comparison(op);
    }
}
