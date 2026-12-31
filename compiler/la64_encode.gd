// LP64D reserves r2 and r21. Keep t2 outside the logical register set
// so a wide store can use both t0 and t1 as operands.
const LA_RA: i64 = 1;
const LA_SP: i64 = 3;
const LA_A0: i64 = 4;
const LA_A1: i64 = 5;
const LA_A2: i64 = 6;
const LA_A3: i64 = 7;
const LA_ENC_T1: i64 = 13;
const LA_ENC_T2: i64 = 14;
const LA_FP: i64 = 22;

fn la64_reg(r: i64) -> i64 {
    if r < ASM_LOCAL {
        return LA_A0 + r;
    }
    if r < ASM_LOCAL + 9 {
        return 23 + r - ASM_LOCAL;
    }
    if r == ASM_TMP {
        return 12;
    }
    if r == ASM_ADDR {
        return LA_ENC_T1;
    }
    if r == ASM_FP {
        return LA_FP;
    }
    if r == ASM_SP {
        return LA_SP;
    }
    if r == ASM_ZERO {
        return 0;
    }
    panic("internal error: unknown LoongArch64 register");
}

const LA_ADD: i64 = 0x00108000;
const LA_ENC_ADDI: i64 = 0x02c00000;
const LA_ENC_ORI: i64 = 0x03800000;
const LA_ENC_LU52I: i64 = 0x03000000;
const LA_ENC_JIRL: i64 = 0x4c000000;

// The final operand is rk for 3R instructions or a 12-bit immediate.
fn la64_word(op: i64, rd: i64, rj: i64, last: i64) -> i64 {
    return op | rd | (rj << 5) | ((last & 4095) << 10);
}

fn la64_emit(op: i64, rd: i64, rj: i64, last: i64) {
    emit32(la64_word(op, rd, rj, last));
}

fn la64_move(dest: i64, src: i64) {
    if dest != src {
        la64_emit(LA_ENC_ADDI, la64_reg(dest), la64_reg(src), 0);
    }
}

fn la64_low(value: i64) -> i64 {
    return (value << 52) >> 52;
}

fn la64_li(rd: i64, value: i64) {
    // LU12I.W and LU32I.D sign-extend the low 32 and 52 bits respectively.
    // Only replace the next field if it differs from that extension.
    let lo32 = (value << 32) >> 32;
    let lo52 = (value << 12) >> 12;
    if lo52 == 0 && value != 0 {
        la64_emit(LA_ENC_LU52I, rd, 0, value >> 52);
        return;
    }
    if lo32 == la64_low(value) {
        la64_emit(LA_ENC_ADDI, rd, 0, lo32);
    } else if lo32 >= 0 && lo32 < 4096 {
        la64_emit(LA_ENC_ORI, rd, 0, lo32);
    } else {
        emit32(0x14000000 | (((value >> 12) & 0xfffff) << 5) | rd);
        if (value & 4095) != 0 {
            la64_emit(LA_ENC_ORI, rd, rd, value);
        }
    }
    if lo52 != lo32 {
        emit32(0x16000000 | (((value >> 32) & 0xfffff) << 5) | rd);
    }
    if value != lo52 {
        la64_emit(LA_ENC_LU52I, rd, rd, value >> 52);
    }
}

fn la64_imm(r: i64, value: i64) {
    la64_li(la64_reg(r), value);
}

fn la64_offset(dest: i64, base: i64, disp: i64) {
    if disp == la64_low(disp) {
        la64_emit(LA_ENC_ADDI, la64_reg(dest), la64_reg(base), disp);
    } else {
        la64_li(LA_ENC_T2, disp);
        la64_emit(LA_ADD, la64_reg(dest), la64_reg(base), LA_ENC_T2);
    }
}

fn la64_transfer(load: bool, size: i64, reg: i64, base: i64, disp: i64) {
    // Narrow loads use LD.BU and LD.WU to zero-extend array elements.
    var op = 0x29000000;
    if load {
        op = if size == 3 { 0x28000000 } else { 0x2a000000 };
    }
    la64_emit(op | (size << 22), reg, base, disp);
}

fn la64_mem(load: bool, reg: i64, base: i64, disp: i64) {
    if disp == la64_low(disp) {
        la64_transfer(load, 3, la64_reg(reg), la64_reg(base), disp);
    } else {
        la64_li(LA_ENC_T2, disp);
        let op = if load { 0x380c0000 } else { 0x381c0000 };
        la64_emit(op, la64_reg(reg), la64_reg(base), LA_ENC_T2);
    }
}

fn la64_preserve(load: bool) {
    var i = 0;
    while i < asm_saved {
        la64_mem(load, ASM_LOCAL + i, ASM_SP, i * 8);
        i = i + 1;
    }
}

fn la64_enter() {
    // FP points to the caller's first stacked argument, even for large frames.
    la64_emit(LA_ENC_ADDI, LA_SP, LA_SP, -16);
    la64_transfer(false, 3, LA_FP, LA_SP, 0);
    la64_transfer(false, 3, LA_RA, LA_SP, 8);
    la64_emit(LA_ENC_ADDI, LA_FP, LA_SP, 16);
    if asm_frame != 16 {
        la64_offset(ASM_SP, ASM_SP, 16 - asm_frame);
    }
    la64_preserve(false);
}

fn la64_leave() {
    la64_preserve(true);
    la64_emit(LA_ENC_ADDI, LA_SP, LA_FP, -16);
    la64_transfer(true, 3, LA_FP, LA_SP, 0);
    la64_transfer(true, 3, LA_RA, LA_SP, 8);
    la64_emit(LA_ENC_ADDI, LA_SP, LA_SP, 16);
    la64_emit(LA_ENC_JIRL, 0, LA_RA, 0);
}

fn la64_push(zero: bool) {
    la64_emit(LA_ENC_ADDI, LA_SP, LA_SP, -16);
    la64_mem(false, if zero { ASM_ZERO } else { 0 }, ASM_SP, 0);
}

fn la64_pop(r: i64) {
    la64_mem(true, r, ASM_SP, 0);
    la64_emit(LA_ENC_ADDI, LA_SP, LA_SP, 16);
}

fn la64_index_address(base: i64, index: i64, width: i64) {
    if width == 1 {
        la64_emit(LA_ADD, LA_A0, la64_reg(base), la64_reg(index));
    } else {
        // ALSL.D encodes the shift count minus one.
        let op = 0x002c0000 | ((element_shift(width) - 1) << 15);
        la64_emit(op, LA_A0, la64_reg(index), la64_reg(base));
    }
}

fn la64_branch(op: i64, a: i64, b: i64) -> i64 {
    var cond = 0;
    if op == T_NE {
        cond = 1;
    } else if op == '<' {
        cond = 2;
    } else if op == T_GE {
        cond = 3;
    } else if op == ASM_ULT {
        cond = 4;
    } else if op == ASM_UGE {
        cond = 5;
    } else if op != T_EQ {
        panic("internal error: unknown LoongArch64 branch");
    }
    let site = offset;
    // Branches compare rj (left) with rd (right).
    la64_emit(0x58000000 + (cond << 26), la64_reg(b), la64_reg(a), 0);
    return site;
}

fn la64_patch_branch(site: i64, target: i64) {
    let delta = target - site;
    if delta < -131072 || delta >= 131072 || (delta & 3) != 0 {
        panic("internal error: LoongArch64 branch out of range");
    }
    patch32(site, read32(site) | (((delta >> 2) & 0xffff) << 10));
}

// PCADDU12I adds to its own PC without rounding the PC down to a page.
// ADDI.D takes the signed byte remainder, JIRL a signed word offset.
fn la64_patch_pair(site: i64, target: i64, base: i64, op: i64, rd: i64) {
    let delta = target - site;
    let low = la64_low(delta);
    let high = delta - low;
    if !fits32(high) {
        panic("internal error: LoongArch64 PC-relative offset out of range");
    }
    patch32(site, 0x1c000000 | (((high >> 12) & 0xfffff) << 5) | base);
    if op == LA_ENC_JIRL {
        if (low & 3) != 0 {
            panic("internal error: unaligned LoongArch64 jump");
        }
        patch32(site + 4, op | rd | (base << 5) | (((low >> 2) & 0xffff) << 10));
    } else {
        patch32(site + 4, la64_word(op, rd, base, low));
    }
}

fn la64_patch_jump(site: i64, target: i64, call: bool) {
    la64_patch_pair(site, target, LA_ENC_T1, LA_ENC_JIRL, bit(call));
}

fn la64_patch_address(site: i64, target: i64, r: i64) {
    let rd = la64_reg(r);
    la64_patch_pair(site, target, rd, LA_ENC_ADDI, rd);
}
