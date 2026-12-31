fn z32_reg(map: i64, opcode: i64, reg: i64, v: i64, rm: i64) {
    zlane_prefix(map, 0x7d, reg, v, rm);
    byte(opcode);
    byte(0xc0 | ((reg & 7) << 3) | (rm & 7));
}

fn z32_memory(reg: i64, width: i64, writing: bool) {
    if width == 1 {
        // VPMOVZXBD and truncating VPMOVDB access exactly 16 bytes.
        zlane_prefix(2, if writing { 0x7e } else { 0x7d }, reg, 0, 0);
        byte(0x31);
    } else {
        zlane_prefix(1, 0x7e, reg, 0, 0);
        byte(if writing { 0x7f } else { 0x6f });  // VMOVDQU32
    }
    // Neither EVEX disp8 scale (16 or 64) can encode the 8-byte header.
    byte(0x84 | ((reg & 7) << 3));
    byte((SI << 3) | (if width == 4 { 0x80 } else { 0 }));
    emit32(8);
}

fn z32_load(dst: i64, width: i64) {
    z32_memory(dst, width, false);
}

fn z32_store(src: i64, width: i64) {
    z32_memory(src, width, true);
}

fn z32_splat(dst: i64) {
    z32_reg(2, 0x7c, dst, 0, AX);
}

fn z32_indices(dst: i64) {
    z32_reg(2, 0x7c, dst, 0, SI);
    imm(AX, 0x0706050403020100);
    imm(CX, 0x0f0e0d0c0b0a0908);
    append("\x62\x61\xfd\x08\x6e\xf0");  // vmovq xmm30, rax
    append("\x62\x63\x8d\x00\x22\xf1\x01");  // vpinsrq xmm30, xmm30, rcx, 1
    z32_reg(2, 0x31, 30, 0, 30);  // vpmovzxbd zmm30, xmm30
    z32_reg(1, 0xfe, dst, dst, 30);
}

fn z32_binary(op: i64, dst: i64, a: i64, b: i64) {
    if op == '+' {
        z32_reg(1, 0xfe, dst, a, b);
    } else if op == '-' {
        z32_reg(1, 0xfa, dst, a, b);
    } else if op == '*' {
        z32_reg(2, 0x40, dst, a, b);
    } else if op == '&' {
        z32_reg(1, 0xdb, dst, a, b);
    } else if op == '|' {
        z32_reg(1, 0xeb, dst, a, b);
    } else {
        assert(op == '^');
        z32_reg(1, 0xef, dst, a, b);
    }
}

fn z32_shift(op: i64, dst: i64, a: i64, bits: i64) {
    // VPSLLD and VPSRLD both zero each dword for counts >= 32.
    z32_reg(1, 0x72, if op == T_SHL { 6 } else { 2 }, dst, a);
    byte(bits);
}

fn z32_accumulate(dst: i64, src: i64) {
    // Zero-extend the even and odd dwords separately so the pair sum
    // retains its carry. Only the last VPADDQ depends on the accumulator.
    zlane_reg(1, 0x73, 6, 30, src);  // VPSLLQ
    byte(32);
    zlane_reg(1, 0x73, 2, 31, src);  // VPSRLQ
    byte(32);
    zlane_reg(1, 0x73, 2, 30, 30);
    byte(32);
    zlane_reg(1, 0xd4, 30, 30, 31);
    zlane_reg(1, 0xd4, dst, dst, 30);
}
