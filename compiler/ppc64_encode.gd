// ELFv2 reserves 32 bytes for linkage and eight doublewords for register
// arguments. The logical stack starts at the first stacked argument.
const PPC_LINKAGE: i64 = 96;
const PPC_ENC_SP: i64 = 1;
const PPC_ENC_FP: i64 = 31;
const PPC_ENC_ADDI: i64 = 0x38000000;
const PPC_ENC_LD: i64 = 0xe8000000;
const PPC_ENC_STD: i64 = 0xf8000000;

fn ppc64_reg(r: i64) -> i64 {
    if r < ASM_LOCAL {
        return 3 + r;
    }
    if r < ASM_TMP {
        return 14 + r - ASM_LOCAL;
    }
    if r == ASM_TMP {
        return 11;
    }
    if r == ASM_ADDR {
        return 12;
    }
    if r == ASM_FP {
        return PPC_ENC_FP;
    }
    if r == ASM_SP {
        return PPC_ENC_SP;
    }
    // r0 is a scratch register. Only selected RA fields denote zero.
    panic("internal error: unknown PowerPC64 register");
}

fn ppc64_enc_fits16(value: i64) -> bool {
    return value >= -32768 && value <= 32767;
}

fn ppc64_enc_d(op: i64, rt: i64, ra: i64, imm: i64) {
    emit32(op | (rt << 21) | (ra << 16) | (imm & 0xffff));
}

fn ppc64_enc_sldi(rd: i64, rs: i64, shift: i64) {
    // RLDICR splits the sixth bits of both the rotation and the mask end.
    let end = 63 - shift;
    let sh = ((shift & 31) << 11) | ((shift & 32) >> 4);
    let me = ((end & 31) << 6) | (end & 32);
    emit32(0x78000004 | (rs << 21) | (rd << 16) | sh | me);
}

fn ppc64_li(rd: i64, value: i64) {
    if ppc64_enc_fits16(value) {
        ppc64_enc_d(PPC_ENC_ADDI, rd, 0, value);
        return;
    }
    // LIS sign-extends the 32-bit result. Build a wider value from the
    // high word, then insert the unsigned low halves with ORIS and ORI.
    if fits32(value) {
        ppc64_enc_d(0x3c000000, rd, 0, value >> 16);
    } else {
        ppc64_li(rd, value >> 32);
        if (value >> 32) != 0 {
            ppc64_enc_sldi(rd, rd, 32);
        }
        if (value & 0xffff0000) != 0 {
            ppc64_enc_d(0x64000000, rd, rd, value >> 16);
        }
    }
    if (value & 0xffff) != 0 {
        ppc64_enc_d(0x60000000, rd, rd, value);
    }
}

fn ppc64_imm(r: i64, value: i64) {
    ppc64_li(ppc64_reg(r), value);
}

fn ppc64_enc_disp(base: i64, disp: i64) -> i64 {
    return if base == ASM_SP { disp + PPC_LINKAGE } else { disp };
}

fn ppc64_offset(dest: i64, base: i64, disp: i64) {
    let rd = ppc64_reg(dest);
    if base == ASM_ZERO {
        ppc64_li(rd, disp);
        return;
    }
    let ra = ppc64_reg(base);
    let d = ppc64_enc_disp(base, disp);
    if ppc64_enc_fits16(d) {
        ppc64_enc_d(PPC_ENC_ADDI, rd, ra, d);
    } else {
        ppc64_li(0, d);
        emit32(0x7c000214 | (rd << 21) | (ra << 16));  // add rd,ra,r0
    }
}

fn ppc64_move(dest: i64, src: i64) {
    if dest == src {
        return;
    }
    if src == ASM_SP || src == ASM_ZERO {
        ppc64_offset(dest, src, 0);
    } else {
        let rs = ppc64_reg(src);
        emit32(0x7c000378 | (rs << 21) | (ppc64_reg(dest) << 16) | (rs << 11));
    }
}

fn ppc64_mem(load: bool, reg: i64, base: i64, disp: i64) {
    let ra = if base == ASM_ZERO { 0 } else { ppc64_reg(base) };
    let d = ppc64_enc_disp(base, disp);
    var rt = 0;
    if !load && reg == ASM_ZERO {
        ppc64_li(0, 0);
    } else {
        rt = ppc64_reg(reg);
    }
    // DS-form offsets are signed byte displacements with two opcode bits.
    if ppc64_enc_fits16(d) && (d & 3) == 0 {
        ppc64_enc_d(if load { PPC_ENC_LD } else { PPC_ENC_STD }, rt, ra, d);
    } else {
        // Keep both r11 and r12 available as operands of an indexed store.
        var rb = 0;
        if rt == 0 {
            rb = if ra == 12 { 11 } else { 12 };
        }
        ppc64_li(rb, d);
        let op = if load { 0x7c00002a } else { 0x7c00012a };
        emit32(op | (rt << 21) | (ra << 16) | (rb << 11));
    }
}

// r31 holds the caller's SP throughout the function. Store it atomically
// with every SP update, even when releasing just part of a staged call.
fn ppc64_stack(delta: i64) {
    if delta == 0 {
        return;
    }
    if ppc64_enc_fits16(delta) {
        ppc64_enc_d(0xf8000001, PPC_ENC_FP, PPC_ENC_SP, delta);  // stdu
    } else {
        ppc64_li(0, delta);
        emit32(0x7fe1016a);  // stdux r31,r1,r0
    }
}

fn ppc64_preserve(load: bool) {
    var i = 0;
    while i < asm_saved {
        ppc64_mem(load, ASM_LOCAL + i, ASM_SP, i * 8);
        i = i + 1;
    }
}

fn ppc64_enter() {
    emit32(0x7c0802a6);  // mflr r0
    ppc64_enc_d(PPC_ENC_STD, 0, PPC_ENC_SP, 16);
    ppc64_enc_d(PPC_ENC_STD, PPC_ENC_FP, PPC_ENC_SP, -8);
    emit32(0x7c3f0b78);  // mr r31,r1
    ppc64_stack(-asm_frame - PPC_LINKAGE);
    ppc64_preserve(false);
}

fn ppc64_leave() {
    ppc64_preserve(true);
    ppc64_enc_d(PPC_ENC_LD, PPC_ENC_SP, PPC_ENC_SP, 0);
    ppc64_enc_d(PPC_ENC_LD, PPC_ENC_FP, PPC_ENC_SP, -8);
    ppc64_enc_d(PPC_ENC_LD, 0, PPC_ENC_SP, 16);
    emit32(0x7c0803a6);  // mtlr r0
    emit32(0x4e800020);  // blr
}

fn ppc64_push(zero: bool) {
    ppc64_stack(-16);
    ppc64_mem(false, if zero { ASM_ZERO } else { 0 }, ASM_SP, 0);
}

fn ppc64_pop(r: i64) {
    ppc64_mem(true, r, ASM_SP, 0);
    ppc64_stack(16);
}

fn ppc64_index_address(base: i64, index: i64, width: i64) {
    var scaled = ppc64_reg(index);
    if width != 1 {
        ppc64_enc_sldi(0, scaled, if width == 4 { 2 } else { 3 });
        scaled = 0;
    }
    emit32(0x7c600214 | (ppc64_reg(base) << 16) | (scaled << 11));  // add r3,base,scaled
}

fn ppc64_element(load: bool, width: i64) {
    // LBZ and LWZ zero-extend narrow array elements.
    let base = if load { 3 } else { 4 };
    var op = if load { PPC_ENC_LD } else { PPC_ENC_STD };
    if width == 1 {
        op = if load { 0x88000000 } else { 0x98000000 };
    } else if width == 4 {
        op = if load { 0x80000000 } else { 0x90000000 };
    }
    ppc64_enc_d(op, 3, base, 8);
}

fn ppc64_branch(op: i64, a: i64, b: i64) -> i64 {
    // CR0.LT is bit 0, CR0.GT bit 1 and CR0.EQ bit 2. Reverse the
    // comparison for a zero left operand so the immediate form can still be used.
    let logical = op == ASM_ULT || op == ASM_UGE;
    var bi = 0;
    if op == T_EQ || op == T_NE {
        bi = 2;
    } else if op != '<' && op != T_GE && !logical {
        panic("internal error: unknown PowerPC64 branch");
    } else if a == ASM_ZERO {
        bi = 1;
    }
    if a == ASM_ZERO && b == ASM_ZERO {
        emit32(0x7c231800);  // cmpd r3,r3
    } else if a == ASM_ZERO || b == ASM_ZERO {
        let reg = ppc64_reg(if a == ASM_ZERO { b } else { a });
        let cmp = if logical { 0x28200000 } else { 0x2c200000 };
        emit32(cmp | (reg << 16));
    } else {
        let cmp = if logical { 0x7c200040 } else { 0x7c200000 };
        emit32(cmp | (ppc64_reg(a) << 16) | (ppc64_reg(b) << 11));
    }
    let site = offset;
    let bo = if op == T_NE || op == T_GE || op == ASM_UGE { 4 } else { 12 };
    emit32(0x40000000 | (bo << 21) | (bi << 16));
    return site;
}

fn ppc64_patch_branch(site: i64, target: i64) {
    let delta = target - site;
    if !ppc64_enc_fits16(delta) || (delta & 3) != 0 {
        panic("internal error: PowerPC64 branch out of range");
    }
    patch32(site, (read32(site) & 0xffff0003) | (delta & 0xfffc));
}
