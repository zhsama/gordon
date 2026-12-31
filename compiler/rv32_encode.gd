// An ILP32D Gordan argument is a pair of integer registers, even for raw
// float bits. t0..t2 are scratch, t3..t6 hold two independent expressions.
// The five local pairs use s2..s11. s0 points to the caller's stack.
fn rv32_lo(r: i64) -> i64 {
    if r < 4 {
        return RV_A0 + r * 2;
    }
    if r < 6 {
        return RV_T3 + (r - 4) * 2;
    }
    if r >= ASM_LOCAL && r < ASM_LOCAL + 5 {
        return RV_S2 + (r - ASM_LOCAL) * 2;
    }
    if r == ASM_ADDR {
        return RV_T2;
    }
    if r == ASM_SP {
        return RV_SP;
    }
    if r == ASM_FP {
        return RV_FP;
    }
    if r == ASM_ZERO {
        return RV_ZERO;
    }
    panic("internal error: invalid RV32 register");
}

fn rv32_hi(r: i64) -> i64 {
    if r >= ASM_ADDR {
        return RV_ZERO;
    }
    return rv32_lo(r) + 1;
}

fn rv32_li(rd: i64, value: i64) {
    let low = rv_low(value);
    let upper = (value - low) & 0xfffff000;
    if upper == 0 {
        rv_emit(RV_ADDI, rd, RV_ZERO, low);
    } else {
        emit32(rv_upper(RV_LUI, rd, upper));
        if low != 0 {
            rv_emit(RV_ADDI, rd, rd, low);
        }
    }
}

fn rv32_imm(r: i64, value: i64) {
    rv32_li(rv32_lo(r), value);
    rv32_li(rv32_hi(r), value >> 32);
}

fn rv32_move(dest: i64, src: i64) {
    if dest != src {
        rv_emit(RV_ADDI, rv32_lo(dest), rv32_lo(src), 0);
        rv_emit(RV_ADDI, rv32_hi(dest), rv32_hi(src), 0);
    }
}

fn rv32_core_offset(rd: i64, base: i64, disp: i64) {
    if rv_low(disp) == disp {
        rv_emit(RV_ADDI, rd, base, disp);
    } else {
        rv32_li(RV_T0, disp);
        rv_emit(RV_ADD, rd, base, RV_T0);
    }
}

// The expression emitter also uses offsets for i64 arithmetic. The carry
// must compare against the original low word, including when dest == base.
fn rv32_offset(dest: i64, base: i64, disp: i64) {
    if disp == 0 {
        rv32_move(dest, base);
        return;
    }
    let src = rv32_lo(base);
    rv32_core_offset(RV_T0, src, disp);
    rv_emit(RV_SLTU, RV_T1, RV_T0, src);
    let high = disp >> 32;
    if high != 0 {
        if rv_low(high) == high {
            rv_emit(RV_ADDI, RV_T1, RV_T1, high);
        } else {
            rv32_li(RV_T2, high);
            rv_emit(RV_ADD, RV_T1, RV_T1, RV_T2);
        }
    }
    rv_emit(RV_ADD, rv32_hi(dest), rv32_hi(base), RV_T1);
    rv_emit(RV_ADDI, rv32_lo(dest), RV_T0, 0);
}

fn rv32_mem(load: bool, reg: i64, base: i64, disp: i64) {
    var addr = rv32_lo(base);
    var d = disp;
    if disp < -2048 || disp > 2043 {
        rv32_core_offset(RV_T0, addr, disp);
        addr = RV_T0;
        d = 0;
    }
    if load {
        // Load high first because the destination may also hold the base.
        rv_emit(RV_LW, rv32_hi(reg), addr, d + 4);
        rv_emit(RV_LW, rv32_lo(reg), addr, d);
    } else {
        rv_store(RV_SW, rv32_lo(reg), addr, d);
        rv_store(RV_SW, rv32_hi(reg), addr, d + 4);
    }
}

fn rv32_stack(delta: i64) {
    if delta != 0 {
        rv32_core_offset(RV_SP, RV_SP, delta);
    }
}

fn rv32_preserve(load: bool) {
    var i = 0;
    while i < asm_saved {
        rv32_mem(load, ASM_LOCAL + i, ASM_SP, i * 8);
        i = i + 1;
    }
}

fn rv32_enter() {
    rv32_stack(-16);
    rv_store(RV_SW, RV_RA, RV_SP, 12);
    rv_store(RV_SW, RV_FP, RV_SP, 8);
    rv_emit(RV_ADDI, RV_FP, RV_SP, 16);
    rv32_stack(16 - asm_frame);
    rv32_preserve(false);
}

fn rv32_leave() {
    rv32_preserve(true);
    rv_emit(RV_ADDI, RV_SP, RV_FP, -16);
    rv_emit(RV_LW, RV_FP, RV_SP, 8);
    rv_emit(RV_LW, RV_RA, RV_SP, 12);
    rv_emit(RV_ADDI, RV_SP, RV_SP, 16);
    rv_emit(RV_JALR, RV_ZERO, RV_RA, 0);
}

fn rv32_push(zero: bool) {
    rv32_stack(-16);
    rv32_mem(false, if zero { ASM_ZERO } else { 0 }, ASM_SP, 0);
}

fn rv32_pop(r: i64) {
    rv32_mem(true, r, ASM_SP, 0);
    rv32_stack(16);
}

fn rv32_index_address(base: i64, index: i64, width: i64) {
    var scaled = rv32_lo(index);
    if width != 1 {
        rv_emit(RV_SLLI, RV_T0, scaled, element_shift(width));
        scaled = RV_T0;
    }
    rv_emit(RV_ADD, RV_A0, rv32_lo(base), scaled);
    rv_emit(RV_ADDI, RV_A1, RV_ZERO, 0);
}

fn rv32_element(load: bool, width: i64) {
    if width == 8 {
        rv32_mem(load, 0, if load { 0 } else { 1 }, 8);
    } else if load {
        rv_emit(if width == 1 { RV_LBU } else { RV_LW }, RV_A0, RV_A0, 8);
        rv_emit(RV_ADDI, RV_A1, RV_ZERO, 0);
    } else {
        rv_store(if width == 1 { RV_SB } else { RV_SW }, RV_A0, RV_A2, 8);
    }
}

// Leave a normalized bit in t1. If the high halves agree the low halves
// are always compared as unsigned, even in a signed comparison.
fn rv32_compare(op: i64, a: i64, b: i64) {
    let ah = rv32_hi(a);
    let bh = rv32_hi(b);
    let al = rv32_lo(a);
    let bl = rv32_lo(b);
    if op == T_EQ || op == T_NE {
        rv_emit(RV_XOR, RV_T0, ah, bh);
        rv_emit(RV_XOR, RV_T1, al, bl);
        rv_emit(RV_OR, RV_T1, RV_T1, RV_T0);
        if op == T_EQ {
            rv_emit(RV_SLTIU, RV_T1, RV_T1, 1);
        } else {
            rv_emit(RV_SLTU, RV_T1, RV_ZERO, RV_T1);
        }
    } else {
        let logical = op == ASM_ULT || op == ASM_UGE;
        rv_emit(if logical { RV_SLTU } else { RV_SLT }, RV_T1, ah, bh);
        let site = rv_branch(RV_BNE, ah, bh);
        rv_emit(RV_SLTU, RV_T1, al, bl);
        rv_patch_branch(site, offset);
        if op == T_GE || op == ASM_UGE {
            rv_emit(RV_XORI, RV_T1, RV_T1, 1);
        } else if op != '<' && op != ASM_ULT {
            panic("internal error: invalid RV32 comparison");
        }
    }
}

fn rv32_branch(op: i64, a: i64, b: i64) -> i64 {
    rv32_compare(op, a, b);
    return rv_branch(RV_BNE, RV_T1, RV_ZERO);
}

fn rv32_address(site: i64, dest: i64, r: i64) {
    let rd = rv32_lo(r);
    rv_patch_pair(site, dest, rd, RV_ADDI, rd);
    if r != ASM_ADDR {
        patch32(site + 8, rv_word(RV_ADDI, rv32_hi(r), RV_ZERO, 0));
    }
}
