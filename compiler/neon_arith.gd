fn neon_binary(op: i64, dst: i64, a: i64, b: i64) {
    let regs = (b << 16) | (a << 5) | dst;
    let size = if lane_dwords { 0 } else { 1 << 22 };
    if op == '+' {
        emit32(0x4ea08400 | size | regs);
    } else if op == '-' {
        emit32(0x6ea08400 | size | regs);
    } else if op == '*' && lane_dwords {
        emit32(0x4ea09c00 | regs);
    } else if op == '*' {
        // Swap the halves of each qword to form both cross products.
        // Only their low dwords survive the shift. Save both low halves
        // before writing dst, which may alias either input.
        emit32(0x4ea0081c | (a << 5));  // REV64 v28.4s, a.4s
        emit32(0x0ea1281d | (a << 5));  // XTN v29.2s, a.2d
        emit32(0x0ea1281e | (b << 5));  // XTN v30.2s, b.2d
        emit32(0x4ea09f9c | (b << 16));  // MUL v28.4s, v28.4s, b.4s
        emit32(0x4ebcbf9c);  // ADDP v28.4s, v28.4s, v28.4s
        emit32(0x2ea13b80 | dst);  // SHLL dst.2d, v28.2s, #32
        emit32(0x2ebe83a0 | dst);  // UMLAL dst.2d, v29.2s, v30.2s
    } else if op == '&' {
        emit32(0x4e201c00 | regs);
    } else if op == '|' {
        emit32(0x4ea01c00 | regs);
    } else {
        assert(op == '^');
        emit32(0x6e201c00 | regs);
    }
}

fn neon_shift(op: i64, dst: i64, a: i64, count: i64) {
    let regs = (a << 5) | dst;
    let width = if lane_dwords { 32 } else { 64 };
    if count == 0 {
        if dst != a {
            neon_binary('|', dst, a, a);
        }
    } else if count >= width {
        emit32(0x4f000400 | dst);  // MOVI dst.4s, #0
    } else if op == T_SHL {
        emit32(0x4f005400 | ((width + count) << 16) | regs);
    } else {
        // USHR handles logical shifts and dword inputs proven to fit in u32.
        let opcode = if lane_dwords || op == LANE_LSR { 0x6f000400 } else { 0x4f000400 };
        emit32(opcode | ((2 * width - count) << 16) | regs);
    }
}

fn neon_tern(dst: i64, a: i64, b: i64, c: i64, arg: i64) {
    let op1 = tern_op1(arg);
    let op2 = tern_op2(arg);
    let inv = tern_inv(arg);
    var rhs = 28;
    if b == c && inv && op2 != '^' && (op1 == '&' || op1 == '|') {
        rhs = b;
    } else {
        neon_binary(op2, 28, b, c);
    }
    if inv {
        if op1 == '&' {
            emit32(0x4e601c00 | (rhs << 16) | (a << 5) | dst);  // BIC .16b
            return;
        }
        if op1 == '|' {
            emit32(0x4ee01c00 | (rhs << 16) | (a << 5) | dst);  // ORN .16b
            return;
        }
        emit32(0x6e205800 | (28 << 5) | 28);  // NOT v28.16b, v28.16b
    }
    neon_binary(op1, dst, a, 28);
}
