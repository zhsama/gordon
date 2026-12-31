// Four qwords per vector. YMM14 and YMM15 are scratch even when the
// destination aliases a source. All array operands use [RAX+RSI*width+8].
fn ylane_address(reg: i64, width: i64) {
    let scale = element_shift(width);
    byte(0x44 | ((reg & 7) << 3));
    byte((scale << 6) | (SI << 3) | AX);
    byte(8);
}

fn ylane_load(dst: i64, width: i64) {
    if width == 8 {
        byte(0xc5);
        byte(0xfe ^ ((dst & 8) << 4));
        byte(0x6f);
    } else {
        // VPMOVZXBQ and VPMOVZXDQ read just four bytes or four dwords.
        byte(0xc4);
        byte(0xe2 ^ ((dst & 8) << 4));
        byte(0x7d);
        byte(if width == 1 { 0x32 } else { 0x35 });
    }
    ylane_address(dst, width);
}

fn ylane_store(src: i64, width: i64) {
    if width == 8 {
        byte(0xc5);
        byte(0xfe ^ ((src & 8) << 4));
        byte(0x7f);
        ylane_address(src, width);
        return;
    }
    // VPSHUFD gathers the low dwords within each half. VPERMQ joins
    // both pairs in XMM14 without saturating or changing the source.
    vex(1, 0x70, 14, 0, src);
    byte(0xd8);
    append("\xc4\x43\xfd\x00\xf6\xd8");
    if width == 1 {
        imm(CX, 0x0c080400);
        append("\xc5\x79\x6e\xf9");
        vex(2, 0x00, 14, 14, 15);
        append("\xc5\x79\x7e");
    } else {
        append("\xc5\x7a\x7f");
    }
    ylane_address(14, width);
}

fn ylane_splat(dst: i64) {
    append("\xc4\x61\xf9\x6e\xf8");
    vex(2, 0x59, dst, 0, 15);
}

fn ylane_indices(dst: i64) {
    mov(AX, SI);
    ylane_splat(dst);
    // Widen the little-endian bytes 0, 1, 2, 3 into qword offsets.
    imm(AX, 0x03020100);
    append("\xc5\x79\x6e\xf8");
    vex(2, 0x32, 15, 0, 15);
    vex(1, 0xd4, dst, dst, 15);
}

fn ylane_binary(op: i64, dst: i64, a: i64, b: i64) {
    if op == '*' {
        // Only the low 32 bits of each cross product survive the shift.
        // Consume both high halves before VPMULUDQ can overwrite an input.
        vex(1, 0x73, 2, 14, a);
        byte(32);
        vex(1, 0xf4, 14, 14, b);
        if a != b {
            vex(1, 0x73, 2, 15, b);
            byte(32);
            vex(1, 0xf4, 15, 15, a);
            vex(1, 0xd4, 14, 14, 15);
        }
        vex(1, 0x73, 6, 14, 14);
        byte(if a == b { 33 } else { 32 });
        vex(1, 0xf4, dst, a, b);
        vex(1, 0xd4, dst, dst, 14);
    } else if op == '+' {
        vex(1, 0xd4, dst, a, b);
    } else if op == '-' {
        vex(1, 0xfb, dst, a, b);
    } else if op == '&' {
        vex(1, 0xdb, dst, a, b);
    } else if op == '|' {
        vex(1, 0xeb, dst, a, b);
    } else {
        assert(op == '^');
        vex(1, 0xef, dst, a, b);
    }
}

fn ylane_shift(op: i64, dst: i64, a: i64, bits: i64) {
    if op == LANE_LSR {
        vex(1, 0x73, 2, dst, a);
        byte(bits);
        return;
    }
    if op == T_SHL || bits == 0 {
        vex(1, 0x73, 6, dst, a);
        byte(bits);
        return;
    }
    // VPSRAD supplies the signed high dwords, all sign bits for counts
    // >= 32. After a 32-bit shift the low dwords can shift independently.
    vex(1, 0x72, 4, 14, a);
    byte(bits);
    vex(1, 0x73, 2, dst, a);
    byte(if bits > 32 { 32 } else { bits });
    vex(3, 0x02, dst, dst, 14);
    byte(0xaa);
    if bits > 32 {
        vex(1, 0x72, 4, dst, dst);
        byte(bits - 32);
    }
}

fn ylane_sum(src: i64) {
    vex(3, 0x39, src, 0, 15);
    byte(1);
    vex(1, 0xd4, 14, 15, src);
    vex(1, 0x73, 3, 15, 14);
    byte(8);
    vex(1, 0xd4, 14, 14, 15);
    append("\xc4\x61\xf9\x7e\xf0");
}

fn ylane_tern(dst: i64, a: i64, b: i64, c: i64, arg: i64) {
    let op1 = tern_op1(arg);
    let op2 = tern_op2(arg);
    let inv = tern_inv(arg);
    if b == c && inv && op1 == '&' && op2 != '^' {
        vex(1, 0xdf, dst, b, a);  // VPANDN dst, b, a
        return;
    }
    ylane_binary(op2, 14, b, c);
    if inv {
        if op1 == '&' {
            vex(1, 0xdf, dst, 14, a);  // VPANDN dst, ymm14, a
            return;
        }
        vex(1, 0x76, 15, 15, 15);  // VPCMPEQD ymm15, ymm15, ymm15
        vex(1, 0xef, 14, 14, 15);
    }
    ylane_binary(op1, dst, a, 14);
}
