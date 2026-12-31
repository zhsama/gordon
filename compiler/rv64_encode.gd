// RV64GC uses a split bank of saved registers: s1 is x9, s2..s11 are x18..x27.
// Keep t2 outside the logical register set so a wide store can use both t0 and t1.
fn rv64_reg(r: i64) -> i64 {
    if r < ASM_LOCAL {
        return RV_A0 + r;
    }
    if r == ASM_LOCAL {
        return RV_S1;
    }
    if r < ASM_TMP {
        return RV_S2 + (r - ASM_LOCAL - 1);
    }
    if r == ASM_TMP {
        return RV_T0;
    }
    if r == ASM_ADDR {
        return RV_T1;
    }
    if r == ASM_FP {
        return RV_FP;
    }
    if r == ASM_SP {
        return RV_SP;
    }
    return RV_ZERO;
}

const RV_ADDIW: i64 = 0x1b;
const RV_BGEU: i64 = 0x7063;
const RV_LD: i64 = 0x3003;
const RV_LWU: i64 = 0x6003;
const RV_SD: i64 = 0x3023;

fn rv64_move(dest: i64, src: i64) {
    if dest != src {
        rv_emit(RV_ADDI, rv64_reg(dest), rv64_reg(src), 0);
    }
}

fn rv64_li(rd: i64, value: i64) {
    let low = rv_low(value);
    if value == low {
        rv_emit(RV_ADDI, rd, RV_ZERO, low);
    } else if fits32(value) {
        // LUI sign-extends. ADDIW restores the correct sign even when
        // rounding a positive value up to 0x80000000 for a negative low part.
        emit32(rv_upper(RV_LUI, rd, value - low));
        if low != 0 {
            rv_emit(RV_ADDIW, rd, rd, low);
        }
    } else {
        // Round after shifting to avoid wrapping near INT64_MAX. Combine
        // trailing zero bits into one shift, including for sparse f64 bits.
        var high = (value >> 12) + bit(low < 0);
        var shift = 12;
        while (high & 1) == 0 {
            high = high >> 1;
            shift = shift + 1;
        }
        rv64_li(rd, high);
        rv_emit(RV_SLLI, rd, rd, shift);
        if low != 0 {
            rv_emit(RV_ADDI, rd, rd, low);
        }
    }
}

fn rv64_imm(r: i64, value: i64) {
    rv64_li(rv64_reg(r), value);
}

fn rv64_offset(dest: i64, base: i64, disp: i64) {
    if disp == rv_low(disp) {
        rv_emit(RV_ADDI, rv64_reg(dest), rv64_reg(base), disp);
    } else {
        rv64_li(RV_T2, disp);
        rv_emit(RV_ADD, rv64_reg(dest), rv64_reg(base), RV_T2);
    }
}

fn rv64_mem(load: bool, reg: i64, base: i64, disp: i64) {
    let low = rv_low(disp);
    var addr = rv64_reg(base);
    if disp != low {
        rv64_li(RV_T2, disp - low);
        rv_emit(RV_ADD, RV_T2, addr, RV_T2);
        addr = RV_T2;
    }
    if load {
        rv_emit(RV_LD, rv64_reg(reg), addr, low);
    } else {
        rv_store(RV_SD, rv64_reg(reg), addr, low);
    }
}

fn rv64_preserve(load: bool) {
    var i = 0;
    while i < asm_saved {
        rv64_mem(load, ASM_LOCAL + i, ASM_SP, i * 8);
        i = i + 1;
    }
}

fn rv64_enter() {
    rv_emit(RV_ADDI, RV_SP, RV_SP, -16);
    rv_store(RV_SD, RV_FP, RV_SP, 0);
    rv_store(RV_SD, RV_RA, RV_SP, 8);
    rv_emit(RV_ADDI, RV_FP, RV_SP, 16);
    if asm_frame != 16 {
        rv64_offset(ASM_SP, ASM_SP, 16 - asm_frame);
    }
    rv64_preserve(false);
}

fn rv64_leave() {
    rv64_preserve(true);
    rv_emit(RV_ADDI, RV_SP, RV_FP, -16);
    rv_emit(RV_LD, RV_FP, RV_SP, 0);
    rv_emit(RV_LD, RV_RA, RV_SP, 8);
    rv_emit(RV_ADDI, RV_SP, RV_SP, 16);
    rv_emit(RV_JALR, RV_ZERO, RV_RA, 0);
}

fn rv64_push(zero: bool) {
    rv_emit(RV_ADDI, RV_SP, RV_SP, -16);
    if zero {
        rv64_mem(false, ASM_ZERO, ASM_SP, 0);
    } else {
        rv64_mem(false, 0, ASM_SP, 0);
    }
}

fn rv64_pop(r: i64) {
    rv64_mem(true, r, ASM_SP, 0);
    rv_emit(RV_ADDI, RV_SP, RV_SP, 16);
}

fn rv64_index_address(base: i64, index: i64, width: i64) {
    var scaled = rv64_reg(index);
    if width != 1 {
        rv_emit(RV_SLLI, RV_A1, scaled, element_shift(width));
        scaled = RV_A1;
    }
    rv_emit(RV_ADD, RV_A0, rv64_reg(base), scaled);
}

fn rv64_element(load: bool, width: i64, reg: i64, base: i64) {
    if width == 8 {
        rv64_mem(load, reg, base, 8);
    } else if load {
        rv_emit(if width == 1 { RV_LBU } else { RV_LWU }, rv64_reg(reg), rv64_reg(base), 8);
    } else {
        rv_store(if width == 1 { RV_SB } else { RV_SW }, rv64_reg(reg), rv64_reg(base), 8);
    }
}

fn rv64_branch(op: i64, a: i64, b: i64) -> i64 {
    var inst = RV_BEQ;
    if op == T_NE {
        inst = RV_BNE;
    } else if op == '<' {
        inst = RV_BLT;
    } else if op == T_GE {
        inst = RV_BGE;
    } else if op == ASM_ULT {
        inst = RV_BLTU;
    } else if op == ASM_UGE {
        inst = RV_BGEU;
    } else if op != T_EQ {
        panic("internal error: unknown RV64 branch");
    }
    return rv_branch(inst, rv64_reg(a), rv64_reg(b));
}

fn rv64_patch_address(site: i64, target: i64, r: i64) {
    let rd = rv64_reg(r);
    rv_patch_pair(site, target, rd, RV_ADDI, rd);
}
