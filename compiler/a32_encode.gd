// Keep each Gordon word in one VFPv3-D16 register, including raw f64 bits.
// Only d8..d15 survive calls. Core registers are scratch between operations.
fn a32_reg(r: i64) -> i64 {
    if r >= 0 && r < 6 {
        return r;
    }
    if r >= ASM_LOCAL && r < ASM_LOCAL + 8 {
        return 8 + r - ASM_LOCAL;
    }
    if r == ASM_TMP {
        return 6;
    }
    if r == ASM_ADDR {
        return 7;
    }
    panic("internal error: unknown A32 D register");
}

fn a32_mov32(rd: i64, value: i64) {
    let reg = rd << 12;
    let word = value & 0xffffffff;
    if word >= 0xffffff00 {
        emit32(0xe3e00000 | reg | (~word & 255));  // mvn
        return;
    }
    // MOVW and MOVT split each halfword across imm4 and imm12.
    emit32(0xe3000000 | reg | ((word & 0xf000) << 4) | (word & 0xfff));
    if word > 0xffff {
        emit32(0xe3400000 | reg | ((word >> 12) & 0xf0000) | ((word >> 16) & 0xfff));
    }
}

fn a32_get(r: i64, lo: i64, hi: i64) {
    if r == ASM_ZERO {
        a32_mov32(lo, 0);
        a32_mov32(hi, 0);
    } else if r == ASM_SP || r == ASM_FP {
        emit32(0xe1a00000 | (lo << 12) | a32_base(r));
        a32_mov32(hi, 0);
    } else {
        emit32(0xec500b10 | (hi << 16) | (lo << 12) | a32_reg(r));  // vmov lo,hi,Dm
    }
}

fn a32_put(r: i64, lo: i64, hi: i64) {
    emit32(0xec400b10 | (hi << 16) | (lo << 12) | a32_reg(r));  // vmov Dm,lo,hi
}

fn a32_move(dest: i64, src: i64) {
    if dest == src {
        return;
    }
    if src == ASM_ZERO || src == ASM_SP || src == ASM_FP {
        a32_get(src, 0, 1);
        a32_put(dest, 0, 1);
    } else {
        emit32(0xeeb00b40 | (a32_reg(dest) << 12) | a32_reg(src));  // vmov.f64
    }
}

fn a32_imm(r: i64, value: i64) {
    a32_mov32(0, value);
    a32_mov32(1, value >> 32);
    a32_put(r, 0, 1);
}

// Only a physical address can drop the upper word. The even-numbered S
// register aliases the low word of its D register on this target.
fn a32_base(base: i64) -> i64 {
    if base == ASM_SP {
        return 13;
    }
    if base == ASM_FP {
        return 11;
    }
    if base == ASM_ZERO {
        a32_mov32(2, 0);
    } else {
        emit32(0xee102a10 | (a32_reg(base) << 16));  // vmov r2,Sn
    }
    return 2;
}

fn a32_core_offset(rd: i64, rn: i64, disp: i64) {
    let regs = (rn << 16) | (rd << 12);
    if disp < -255 || disp > 255 {
        a32_mov32(12, disp);
        emit32(0xe080000c | regs);  // add rd,rn,r12
    } else if disp < 0 {
        emit32(0xe2400000 | regs | -disp);
    } else if disp != 0 || rd != rn {
        emit32(0xe2800000 | regs | disp);
    }
}

fn a32_offset(dest: i64, base: i64, disp: i64) {
    if base == ASM_ZERO {
        a32_imm(dest, disp);
        return;
    }
    if base == ASM_SP || base == ASM_FP {
        a32_core_offset(0, a32_base(base), disp);
        a32_mov32(1, 0);
    } else {
        // The same operation increments 64-bit quantifier cursors.
        a32_get(base, 0, 1);
        if disp >= 0 && disp <= 255 {
            emit32(0xe2900000 | disp);  // adds r0,r0,#disp
            emit32(0xe2a11000);  // adc r1,r1,#0
        } else {
            a32_mov32(2, disp);
            a32_mov32(3, disp >> 32);
            emit32(0xe0900002);  // adds r0,r0,r2
            emit32(0xe0a11003);  // adc r1,r1,r3
        }
    }
    a32_put(dest, 0, 1);
}

fn a32_mem(load: bool, reg: i64, base: i64, disp: i64) {
    var rn = a32_base(base);
    if !load && reg == ASM_ZERO {
        a32_core_offset(12, rn, disp);
        a32_get(ASM_ZERO, 0, 1);
        emit32(0xe1cc00f0);  // strd r0,r1,[r12]
        return;
    }
    // VLDR and VSTR encode a sign and an eight-bit count of four-byte words.
    var d = disp;
    if d < -1020 || d > 1020 || (d & 3) != 0 {
        a32_core_offset(12, rn, d);
        rn = 12;
        d = 0;
    }
    let op = 0xed000b00 | (bit(load) << 20) | (bit(d >= 0) << 23);
    let amount = if d < 0 { -d } else { d };
    emit32(op | (rn << 16) | (a32_reg(reg) << 12) | (amount >> 2));
}

fn a32_stack(delta: i64) {
    a32_core_offset(13, 13, delta);
}

fn a32_enter() {
    // r11 points at the first stacked argument. Fixed slots grow up from
    // the frame bottom, below both save areas and any alignment padding.
    emit32(0xe92d4830);  // push {r4,r5,r11,lr}
    emit32(0xe28db010);  // add r11,sp,#16
    if asm_saved != 0 {
        emit32(0xed2d8b00 | (2 * asm_saved));  // vpush {d8,...}
    }
    a32_stack(16 + 8 * asm_saved - asm_frame);
    a32_put(0, 0, 1);
    a32_put(1, 2, 3);
}

fn a32_leave() {
    a32_get(0, 0, 1);
    a32_core_offset(13, 11, -16 - 8 * asm_saved);
    if asm_saved != 0 {
        emit32(0xecbd8b00 | (2 * asm_saved));  // vpop {d8,...}
    }
    emit32(0xe8bd8830);  // pop {r4,r5,r11,pc}
}

fn a32_push(zero: bool) {
    if zero {
        a32_get(ASM_ZERO, 0, 1);
        emit32(0xe92d0003);  // push {r0,r1}
    } else {
        emit32(0xed2d0b02);  // vpush {d0}
    }
}

fn a32_pop(r: i64) {
    emit32(0xecbd0b02 | (a32_reg(r) << 12));  // vpop {Dd}
}

fn a32_index_address(base: i64, index: i64, width: i64) {
    // The unsigned bounds guard has already checked the entire index.
    let shift = element_shift(width);
    a32_get(base, 0, 1);
    a32_get(index, 2, 3);
    emit32(0xe0800002 | (shift << 7));  // add r0,r0,r2,lsl #shift
    a32_put(0, 0, 1);
}

fn a32_element(load: bool, width: i64) {
    let base = if load { 0 } else { 1 };
    if width == 8 {
        a32_mem(load, 0, base, 8);
    } else {
        a32_get(base, 2, 3);
        let op = 0xe5820008 | (bit(width == 1) << 22);
        if load {
            emit32(op | 0x100000);  // ldrb / ldr r0,[r2,#8]
            a32_mov32(1, 0);
            a32_put(0, 0, 1);
        } else {
            a32_get(0, 0, 1);
            emit32(op);  // strb / str r0,[r2,#8]
        }
    }
}

fn a32_compare(op: i64, a: i64, b: i64) -> i64 {
    let equality = op == T_EQ || op == T_NE;
    if !equality && op != '<' && op != T_GE && op != ASM_ULT && op != ASM_UGE {
        panic("internal error: unknown A32 comparison");
    }
    a32_get(a, 0, 1);
    if b == ASM_ZERO {
        if equality {
            emit32(0xe1900001);  // orrs r0,r0,r1
        } else {
            // Subtracting a zero low word can never borrow.
            emit32(0xe3510000);  // cmp r1,#0
        }
    } else {
        a32_get(b, 2, 3);
        emit32(0xe1500002);  // cmp r0,r2
        // SBCS propagates the low borrow for signed and unsigned ordering.
        // Its Z flag covers only the high result, so equality needs CMPEQ.
        if equality {
            emit32(0x01510003);  // cmpeq r1,r3
        } else {
            emit32(0xe0d1c003);  // sbcs r12,r1,r3
        }
    }
    return a64_condition(op, false);
}

fn a32_branch(op: i64, a: i64, b: i64) -> i64 {
    let cond = a32_compare(op, a, b);
    let site = offset;
    emit32(0x0a000000 | (cond << 28));
    return site;
}

fn a32_patch_branch(site: i64, target: i64) {
    // In ARM state the PC reads as the instruction address plus eight.
    let delta = target - site - 8;
    if delta < -0x2000000 || delta >= 0x2000000 || (delta & 3) != 0 {
        panic("internal error: A32 branch out of range");
    }
    patch32(site, (read32(site) & 0xff000000) | ((delta >> 2) & 0xffffff));
}
