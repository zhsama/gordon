// The logical stack starts after the outgoing ABI save area. r13 holds
// the incoming SP, so temporary allocations never move the fixed slots.
const Z_LINKAGE: i64 = 160;
const Z_ENC_FP: i64 = 13;
const Z_ENC_LINK: i64 = 14;
const Z_ENC_SP: i64 = 15;

fn s390x_reg(r: i64) -> i64 {
    if r >= 0 && r < 6 {
        return 2 + r;
    }
    if r >= ASM_LOCAL && r < ASM_LOCAL + 5 {
        return 8 + r - ASM_LOCAL;
    }
    if r == ASM_TMP {
        return 0;
    }
    if r == ASM_ADDR {
        return 1;
    }
    if r == ASM_FP {
        return Z_ENC_FP;
    }
    if r == ASM_SP {
        return Z_ENC_SP;
    }
    panic("internal error: unknown s390x register");
}

fn s390x_u16(value: i64) {
    byte(value >> 8);
    byte(value);
}

fn s390x_u32(value: i64) {
    s390x_u16(value >> 16);
    s390x_u16(value);
}

fn s390x_li(rd: i64, value: i64) {
    let reg = rd << 4;
    if value >= -32768 && value <= 32767 {
        s390x_u16(0xa709 | reg);  // lghi
        s390x_u16(value);
    } else if fits32(value) {
        s390x_u16(0xc001 | reg);  // lgfi
        s390x_u32(value);
    } else if (value >> 32) == 0 {
        s390x_u16(0xc00f | reg);  // llilf
        s390x_u32(value);
    } else {
        s390x_u16(0xc00e | reg);  // llihf
        s390x_u32(value >> 32);
        if (value & 0xffffffff) != 0 {
            s390x_u16(0xc009 | reg);  // iilf
            s390x_u32(value);
        }
    }
}

fn s390x_imm(r: i64, value: i64) {
    s390x_li(s390x_reg(r), value);
}

fn s390x_enc_disp(base: i64, disp: i64) -> i64 {
    return if base == ASM_SP { disp + Z_LINKAGE } else { disp };
}

fn s390x_enc_base(base: i64) -> i64 {
    // A zero base field omits the register, even when r0 holds a value.
    if base == ASM_TMP {
        panic("internal error: s390x r0 cannot address memory");
    }
    return if base == ASM_ZERO { 0 } else { s390x_reg(base) };
}

fn s390x_enc_rxy(op: i64, reg: i64, base: i64, disp: i64) {
    // RXY splits the signed displacement into low 12 and high 8 bits.
    // After the prologue r14 is free for a full-width index.
    var index = 0;
    var d = disp;
    if d < -524288 || d > 524287 {
        index = Z_ENC_LINK;
        s390x_li(index, d);
        d = 0;
    }
    s390x_u16(0xe300 | (reg << 4) | index);
    s390x_u16((base << 12) | (d & 4095));
    byte(d >> 12);
    byte(op);
}

fn s390x_offset(dest: i64, base: i64, disp: i64) {
    let rd = s390x_reg(dest);
    let d = s390x_enc_disp(base, disp);
    if base == ASM_ZERO {
        s390x_li(rd, d);
    } else if d >= 0 && d < 4096 {
        s390x_u32(0x41000000 | (rd << 20) | (s390x_enc_base(base) << 12) | d);  // la
    } else {
        s390x_enc_rxy(0x71, rd, s390x_enc_base(base), d);  // lay
    }
}

fn s390x_move(dest: i64, src: i64) {
    if dest == src {
        return;
    }
    if src == ASM_SP || src == ASM_ZERO {
        s390x_offset(dest, src, 0);
    } else {
        s390x_u32(0xb9040000 | (s390x_reg(dest) << 4) | s390x_reg(src));  // lgr
    }
}

fn s390x_mem(load: bool, reg: i64, base: i64, disp: i64) {
    let rb = s390x_enc_base(base);
    let d = s390x_enc_disp(base, disp);
    if !load && reg == ASM_ZERO {
        if d >= 0 && d < 4096 {
            s390x_u32(0xe5480000 | (rb << 12) | d);  // mvghi
            s390x_u16(0);
            return;
        }
        s390x_li(0, 0);
        s390x_enc_rxy(0x24, 0, rb, d);
    } else {
        s390x_enc_rxy(if load { 0x04 } else { 0x24 }, s390x_reg(reg), rb, d);
    }
}

fn s390x_stack(delta: i64) {
    if delta == 0 {
        return;
    }
    if delta >= -32768 && delta <= 32767 {
        s390x_u16(0xa7fb);  // aghi r15,delta
        s390x_u16(delta);
    } else if fits32(delta) {
        s390x_u16(0xc2f8);  // agfi r15,delta
        s390x_u32(delta);
    } else {
        s390x_li(Z_ENC_LINK, delta);
        s390x_u32(0xb90800fe);  // agr r15,r14
    }
}

fn s390x_enter() {
    // r6 is both the fifth argument and nonvolatile. Save it through r15
    // in the caller's register save area before reusing any of them.
    s390x_u16(0xeb6f);
    s390x_u32(0xf0300024);  // stmg r6,r15,48(r15)
    s390x_u32(0xb90400df);  // lgr r13,r15
    s390x_stack(-asm_frame - Z_LINKAGE);
}

fn s390x_leave() {
    s390x_u16(0xeb6f);
    s390x_u32(0xd0300004);  // lmg r6,r15,48(r13)
    s390x_u16(0x07fe);  // br r14
}

fn s390x_push(zero: bool) {
    s390x_stack(-8);
    s390x_mem(false, if zero { ASM_ZERO } else { 0 }, ASM_SP, 0);
}

fn s390x_pop(r: i64) {
    s390x_mem(true, r, ASM_SP, 0);
    s390x_stack(8);
}

fn s390x_index_address(base: i64, index: i64, width: i64) {
    var scaled = s390x_reg(index);
    if width != 1 {
        s390x_u16(0xebe0 | scaled);  // sllg r14,index,shift
        s390x_u16(if width == 4 { 2 } else { 3 });
        s390x_u16(0x000d);
        scaled = Z_ENC_LINK;
    }
    s390x_u32(0x41200000 | (scaled << 16) | (s390x_reg(base) << 12));  // la r2,0(scaled,base)
}

fn s390x_element(load: bool, width: i64) {
    if width == 8 {
        s390x_mem(load, 0, if load { 0 } else { 1 }, 8);
    } else if load {
        // LLGC and LLGF zero-extend narrow elements.
        s390x_enc_rxy(if width == 1 { 0x90 } else { 0x16 }, 2, 2, 8);
    } else {
        s390x_u32(if width == 1 { 0x42203008 } else { 0x50203008 });  // stc / st
    }
}

fn s390x_branch(op: i64, a: i64, b: i64) -> i64 {
    // RIE comparisons use mask bits 8, 4 and 2 for equal, low and high.
    // Reverse low/high when comparing a zero left operand as an immediate.
    var mask = 8;
    if op == T_NE {
        mask = 6;
    } else if op == '<' || op == ASM_ULT {
        mask = if a == ASM_ZERO { 2 } else { 4 };
    } else if op == T_GE || op == ASM_UGE {
        mask = if a == ASM_ZERO { 12 } else { 10 };
    } else if op != T_EQ {
        panic("internal error: unknown s390x branch");
    }
    let site = offset;
    let logical = bit(op == ASM_ULT || op == ASM_UGE);
    if (a == ASM_ZERO) != (b == ASM_ZERO) {
        let r = s390x_reg(if a == ASM_ZERO { b } else { a });
        s390x_u16(0xec00 | (r << 4) | mask);
        s390x_u32(0x7c | logical);  // cgij / clgij
    } else {
        let ra = if a == ASM_ZERO { 2 } else { s390x_reg(a) };
        let rb = if b == ASM_ZERO { 2 } else { s390x_reg(b) };
        s390x_u16(0xec00 | (ra << 4) | rb);
        s390x_u32((mask << 12) | 0x64 | logical);  // cgrj / clgrj
    }
    return site;
}

fn s390x_patch_branch(site: i64, target: i64) {
    let delta = target - site;
    if delta < -65536 || delta > 65534 || (delta & 1) != 0 {
        panic("internal error: s390x branch out of range");
    }
    image[site + 2] = delta >> 9;
    image[site + 3] = delta >> 1;
}
