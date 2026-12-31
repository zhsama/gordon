// Packed integer instructions operate independently on each qword. Only
// the low qword of a logical register is defined.
fn x32_unary(op: i64, t: i64) {
    if t != F64 && op == '-' {
        x32_imm(ASM_TMP, 0);
        sse_pair(0xfb, 6, 0);  // psubq
        x32_move(0, ASM_TMP);
        return;
    }
    x32_imm(ASM_TMP, -1);
    if t == F64 {
        // Flip only the sign, preserving signaling NaNs and their payloads.
        append("\x66\x0f\x73\xf6\x3f");  // psllq xmm6,63
    } else if op == '!' {
        append("\x66\x0f\x73\xd6\x3f");  // psrlq xmm6,63
    }
    sse_pair(0xef, 0, 6);  // pxor
}

fn x32_bool(cc: i64) {
    setcc(cc);
    sse_pair(0x6e, 0, AX);  // movd
}

fn x32_checked(id: i64, unsigned: bool) {
    let op = checked_operator(id);
    // The high ADC or SBB sets CF and OF for the full 64-bit result.
    x32_get(0, AX, DX);
    x32_get(1, CX, SI);
    if op == '+' {
        append("\x01\xc8\x11\xf2");  // add eax,ecx; adc edx,esi
    } else {
        append("\x29\xc8\x19\xf2");  // sub eax,ecx; sbb edx,esi
    }
    let cc = if unsigned { CC_NO_CARRY } else { CC_FITS };
    if fit_test(id) {
        x32_bool(cc);
    } else {
        let ok = branch(cc, 0);
        asm_fail(overflow_code(unsigned));
        resolve(ok, offset);
        x32_put(0, AX, DX);
    }
}

fn x32_float_result() {
    // Arithmetic alone canonicalizes NaNs. UCOMISD sets PF on unordered.
    sse_pair(0x2e, 0, 0);
    let ordered = branch(11, 0);
    x32_imm(0, 0x7ff8000000000000);
    resolve(ordered, offset);
}

fn x32_float_intrinsic(id: i64) {
    if id == B_TO_F64 {
        asm_runtime("to_f64");
    } else if id == B_TO_I64 {
        asm_runtime("to_i64");
    } else if id == B_SQRT {
        append("\xf2\x0f\x51\xc0");  // sqrtsd xmm0,xmm0
        x32_float_result();
    }
}

fn x32_float_binary(op: i64, a: i64, b: i64) {
    // Reverse > and >= to use ordered CMPLTSD and CMPLESD. Either input
    // can already be in xmm0, including after an operand swap.
    let swap = op == '>' || op == T_GE;
    let lhs = if swap { b } else { a };
    var rhs = if swap { a } else { b };
    if rhs == ASM_ZERO || (rhs == 0 && lhs != 0) {
        let tmp = if lhs == ASM_TMP { ASM_ADDR } else { ASM_TMP };
        x32_move(tmp, rhs);
        rhs = tmp;
    }
    x32_move(0, lhs);
    let src = x32_reg(rhs);
    append("\xf2\x0f");
    if op == '+' {
        byte(0x58);
    } else if op == '-' {
        byte(0x5c);
    } else if op == '*' {
        byte(0x59);
    } else if op == '/' {
        byte(0x5e);
    } else {
        byte(0xc2);  // cmpsd
        byte(0xc0 | src);
        if op == T_EQ || op == T_NE {
            byte(if op == T_EQ { 0 } else { 4 });  // Only != accepts unordered.
        } else {
            byte(if op == T_LE || op == T_GE { 2 } else { 1 });
        }
        append("\x66\x0f\x73\xd0\x3f");  // psrlq xmm0,63
        return;
    }
    byte(0xc0 | src);
    x32_float_result();
}

fn x32_multiply() {
    // Modulo 2^64, only low*low and the low 32 bits of the two cross
    // products contribute. PSHUFD broadcasts dword 1, never the upper qword.
    append("\x66\x0f\x70\xf0\x55");  // pshufd xmm6,xmm0,0x55
    append("\x66\x0f\x70\xf9\x55");  // pshufd xmm7,xmm1,0x55
    sse_pair(0xf4, 6, 1);  // pmuludq
    sse_pair(0xf4, 7, 0);  // pmuludq
    sse_pair(0xd4, 6, 7);  // paddq
    append("\x66\x0f\x73\xf6\x20");  // psllq xmm6,32
    sse_pair(0xf4, 0, 1);  // pmuludq
    sse_pair(0xd4, 0, 6);  // paddq
}

fn x32_shift(op: i64) {
    // SSE2 saturates counts above 63 instead of masking them.
    sse_pair(0x7e, 1, AX);  // movd
    append("\x83\xe0\x3f");  // and eax,63
    sse_pair(0x6e, 6, AX);  // movd
    if op == T_SHL {
        sse_pair(0xf3, 0, 6);  // psllq
    } else if op == ASM_LSR {
        sse_pair(0xd3, 0, 6);  // psrlq
    } else {
        // Complement negative values before and after the logical shift.
        append("\x66\x0f\x70\xf8\x55");  // pshufd xmm7,xmm0,0x55
        append("\x66\x0f\x72\xe7\x1f");  // psrad xmm7,31
        sse_pair(0xef, 0, 7);  // pxor
        sse_pair(0xd3, 0, 6);  // psrlq
        sse_pair(0xef, 0, 7);  // pxor
    }
}

fn x32_binary(op: i64, t: i64) {
    if t == F64 {
        x32_float_binary(op, 0, 1);
    } else if op == '+' {
        sse_pair(0xd4, 0, 1);  // paddq
    } else if op == '-' {
        sse_pair(0xfb, 0, 1);  // psubq
    } else if op == '*' {
        x32_multiply();
    } else if op == '/' || op == '%' {
        asm_runtime(if op == '/' { "div" } else { "rem" });
    } else if op == '&' {
        sse_pair(0xdb, 0, 1);  // pand
    } else if op == '|' {
        sse_pair(0xeb, 0, 1);  // por
    } else if op == '^' {
        sse_pair(0xef, 0, 1);  // pxor
    } else if op == T_SHL || op == T_SHR || op == ASM_LSR {
        x32_shift(op);
    } else {
        let swapped = swapped_order(op);
        if swapped != 0 {
            x32_bool(x32_compare(swapped, 1, 0));
        } else {
            x32_bool(x32_compare(op, 0, 1));
        }
    }
}
