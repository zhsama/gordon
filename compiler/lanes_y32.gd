// Eight dwords per vector. YMM14 and YMM15 are reserved for scratch.
fn y32_load(dst: i64, width: i64) {
    if width == 1 {
        // VPMOVZXBD reads exactly eight bytes, even at the end of a page.
        byte(0xc4);
        byte(0xe2 ^ ((dst & 8) << 4));
        append("\x7d\x31");
    } else {
        byte(0xc5);
        byte(0xfe ^ ((dst & 8) << 4));
        byte(0x6f);
    }
    ylane_address(dst, width);
}

fn y32_store(src: i64, width: i64) {
    if width == 4 {
        byte(0xc5);
        byte(0xfe ^ ((src & 8) << 4));
        byte(0x7f);
        ylane_address(src, width);
        return;
    }
    // VPSHUFB gathers the low byte of each dword within each 128-bit
    // half. Interleave the two groups of four bytes for a single VMOVQ.
    imm(CX, 0x0c080400);
    append("\xc5\x79\x6e\xf9");  // vmovd xmm15, ecx
    vex(2, 0x58, 15, 0, 15);
    vex(2, 0x00, 14, src, 15);
    vex(3, 0x39, 14, 0, 15);
    byte(1);
    vex(1, 0x62, 14, 14, 15);
    append("\xc5\x79\xd6");
    ylane_address(14, width);
}

fn y32_splat(dst: i64) {
    append("\xc5\x79\x6e\xf8");  // vmovd xmm15, eax
    vex(2, 0x58, dst, 0, 15);
}

fn y32_indices(dst: i64) {
    mov(AX, SI);
    y32_splat(dst);
    imm(AX, 0x0706050403020100);
    append("\xc4\x61\xf9\x6e\xf8");  // vmovq xmm15, rax
    vex(2, 0x31, 15, 0, 15);
    vex(1, 0xfe, dst, dst, 15);
}

fn y32_binary(op: i64, dst: i64, a: i64, b: i64) {
    if op == '+' {
        vex(1, 0xfe, dst, a, b);
    } else if op == '-' {
        vex(1, 0xfa, dst, a, b);
    } else if op == '*' {
        vex(2, 0x40, dst, a, b);
    } else {
        // Bitwise operations are independent of the lane width.
        ylane_binary(op, dst, a, b);
    }
}

fn y32_shift(op: i64, dst: i64, a: i64, bits: i64) {
    // VPSLLD and VPSRLD zero the result for counts of 32 or more.
    vex(1, 0x72, if op == T_SHL { 6 } else { 2 }, dst, a);
    byte(bits);
}

fn y32_accumulate(dst: i64, src: i64) {
    // Zero-extend even and odd dwords separately so each pair retains
    // its carry. Only the final addition depends on the accumulator.
    vex(1, 0xef, 14, 14, 14);
    vex(3, 0x02, 14, src, 14);
    byte(0xaa);
    vex(1, 0x73, 2, 15, src);
    byte(32);
    vex(1, 0xd4, 14, 14, 15);
    vex(1, 0xd4, dst, dst, 14);
}
