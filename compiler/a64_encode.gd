// AAPCS64 arguments stay in x0..x7. Register 31 denotes SP in address
// calculations and XZR in logical operations and shifted-register compares.
fn a64_reg(r: i64) -> i64 {
    if r < ASM_LOCAL {
        return r;
    }
    if r < ASM_TMP {
        return 19 + r - ASM_LOCAL;
    }
    if r == ASM_TMP {
        return 16;
    }
    if r == ASM_ADDR {
        return 17;
    }
    if r == ASM_FP {
        return 29;
    }
    return 31;
}

fn a64_move(dest: i64, src: i64) {
    if dest == src {
        return;
    }
    if src == ASM_SP || dest == ASM_SP {
        emit32(0x91000000 | (a64_reg(src) << 5) | a64_reg(dest));
    } else {
        emit32(0xaa0003e0 | (a64_reg(src) << 16) | a64_reg(dest));
    }
}

// MOVZ or MOVN defines every bit. MOVK replaces individual halfwords
// without requiring a literal pool.
fn a64_constant(rd: i64, value: i64) {
    if value >= 0 && value <= 65535 {
        emit32(0xd2800000 | (value << 5) | rd);
        return;
    }
    if (value >> 32) == -1 {
        emit32(0x92800000 | ((~value & 65535) << 5) | rd);
        if value < -65536 {
            emit32(0xf2a00000 | (((value >> 16) & 65535) << 5) | rd);
        }
        return;
    }
    var op = 0xd2800000;
    var shift = 0;
    while shift < 64 {
        let half = (value >> shift) & 65535;
        if half != 0 {
            emit32(op | (shift << 17) | (half << 5) | rd);
            op = 0xf2800000;
        }
        shift = shift + 16;
    }
}

fn a64_imm(r: i64, value: i64) {
    a64_constant(a64_reg(r), value);
}

// Use an unallocated caller-saved register if x16 itself is an operand.
fn a64_displacement(reg: i64, base: i64, disp: i64) -> i64 {
    var scratch = 16;
    if reg == ASM_TMP || base == ASM_TMP {
        scratch = 15;
    }
    a64_constant(scratch, disp);
    return scratch << 16;
}

fn a64_offset(dest: i64, base: i64, disp: i64) {
    let rd = a64_reg(dest);
    var rn = a64_reg(base);
    if disp < -0xffffff || disp > 0xffffff {
        // ADD (extended register) accepts SP in both positions. Keep the
        // displacement signed, including the non-negatable INT64_MIN.
        let rm = a64_displacement(dest, base, disp);
        emit32(0x8b206000 | rm | (rn << 5) | rd);
        return;
    }
    var op = 0x91000000;
    var amount = disp;
    if disp < 0 {
        op = 0xd1000000;
        amount = -disp;
    }
    if amount >= 4096 {
        emit32(op | (1 << 22) | ((amount >> 12) << 10) | (rn << 5) | rd);
        rn = rd;
        amount = amount & 4095;
    }
    if amount != 0 || rd != rn {
        emit32(op | (amount << 10) | (rn << 5) | rd);
    }
}

fn a64_mem(load: bool, reg: i64, base: i64, disp: i64) {
    let fields = (bit(load) << 22) | (a64_reg(base) << 5) | a64_reg(reg);
    if disp >= 0 && disp < 32768 && (disp & 7) == 0 {
        emit32(0xf9000000 | ((disp >> 3) << 10) | fields);
    } else if disp >= -256 && disp < 256 {
        emit32(0xf8000000 | ((disp & 511) << 12) | fields);
    } else {
        let rm = a64_displacement(reg, base, disp);
        emit32(0xf8206800 | rm | fields);
    }
}

fn a64_preserve(load: bool) {
    var i = 0;
    while i + 1 < asm_saved {
        let rt = a64_reg(ASM_LOCAL + i);
        emit32(0xa90003e0 | (bit(load) << 22) | ((2 + i) << 15) | ((rt + 1) << 10) | rt);
        i = i + 2;
    }
    if i < asm_saved {
        a64_mem(load, ASM_LOCAL + i, ASM_SP, 16 + i * 8);
    }
}

// The signed pair offset counts eight-byte words. Both the pre-indexed
// save and post-indexed restore must fit, so +512 is already too large.
fn a64_enter() {
    if asm_frame < 512 {
        emit32(0xa9807bfd | (((-asm_frame >> 3) & 127) << 15));
    } else {
        a64_offset(ASM_SP, ASM_SP, -asm_frame);
        emit32(0xa9007bfd);
    }
    a64_move(ASM_FP, ASM_SP);
    a64_preserve(false);
}

fn a64_leave() {
    a64_preserve(true);
    if asm_frame < 512 {
        emit32(0xa8c07bfd | ((asm_frame >> 3) << 15));
    } else {
        emit32(0xa9407bfd);
        a64_offset(ASM_SP, ASM_SP, asm_frame);
    }
    emit32(0xd65f03c0);
}

fn a64_push(zero: bool) {
    emit32(0xf81f0fe0 | (31 * bit(zero)));
}

fn a64_pop(r: i64) {
    emit32(0xf84107e0 | a64_reg(r));
}

fn a64_index_address(base: i64, index: i64, width: i64) {
    emit32(
        0x8b000000 | (a64_reg(index) << 16) | (element_shift(width) << 10) | (a64_reg(base) << 5)
    );
}

fn a64_element(load: bool, width: i64, reg: i64, base: i64) {
    // The eight-byte length is a scaled displacement.
    let scale = element_shift(width);
    let op = 0x39000000 | (scale << 30) | (bit(load) << 22);
    emit32(op | ((8 >> scale) << 10) | (a64_reg(base) << 5) | a64_reg(reg));
}

fn a64_bcond(cond: i64) -> i64 {
    let site = offset;
    emit32(0x54000000 | cond);
    return site;
}

fn a64_branch_imm(op: i64, a: i64, value: i64) -> i64 {
    emit32(0xf100001f | (value << 10) | (a64_reg(a) << 5));
    return a64_bcond(a64_condition(op, false));
}

fn a64_float_branch(op: i64, a: i64, b: i64, invert: bool) -> i64 {
    emit32(0x9e670000 | (a64_reg(a) << 5));
    emit32(0x9e670001 | (a64_reg(b) << 5));
    emit32(0x1e612000);
    return a64_bcond(a64_condition(op, true) ^ bit(invert));
}

fn a64_branch(op: i64, a: i64, b: i64) -> i64 {
    if b == ASM_ZERO && a != ASM_SP && (op == T_EQ || op == T_NE) {
        // CBZ and CBNZ share the imm19 field with B.cond.
        let site = offset;
        emit32(0xb4000000 | (bit(op == T_NE) << 24) | a64_reg(a));
        return site;
    }
    // Only the extended form accepts SP on the left. Both forms read
    // register 31 on the right as XZR, so stage an actual SP in x15.
    var cmp = 0xeb00001f;
    if a == ASM_SP {
        cmp = 0xeb20601f;
    }
    var rm = a64_reg(b);
    if b == ASM_SP {
        emit32(0x910003ef);
        rm = 15;
    }
    emit32(cmp | (rm << 16) | (a64_reg(a) << 5));
    return a64_bcond(a64_condition(op, false));
}

fn a64_patch_branch(site: i64, target: i64) {
    let imm = ((target - site) >> 2) & 0x7ffff;
    patch32(site, (read32(site) & 0xff00001f) | (imm << 5));
}

fn a64_patch_address(site: i64, target: i64, r: i64) {
    // ADRP uses its own 4 KiB page, even when ADD is on the next page.
    // PE section file offsets and virtual addresses can differ modulo 4096.
    let address = target + machine_bias;
    let pages = (address >> 12) - ((site + machine_bias) >> 12);
    let rd = a64_reg(r);
    patch32(site, 0x90000000 | ((pages & 3) << 29) | (((pages >> 2) & 0x7ffff) << 5) | rd);
    patch32(site + 4, 0x91000000 | ((address & 4095) << 10) | (rd << 5) | rd);
}

fn a64_patch_jump(site: i64, target: i64, call: bool) {
    let delta = target - site;
    if delta >= -0x8000000 && delta < 0x8000000 {
        patch32(site, 0x14000000 | (bit(call) << 31) | ((delta >> 2) & 0x3ffffff));
        patch32(site + 4, 0xd503201f);
        patch32(site + 8, 0xd503201f);
    } else {
        a64_patch_address(site, target, ASM_ADDR);
        patch32(site + 8, 0xd61f0220 | (bit(call) << 21));
    }
}
