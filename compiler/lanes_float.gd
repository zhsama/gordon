// Preserve binary64 rounding at every operation. There is no fused
// multiply-add and no reassociation. Only arithmetic canonicalizes NaNs:
// negation flips the sign bit even for signaling NaNs and signed zeros.
var float_loops: i64 = 0;
var lane_normalize: buf = buf(LANE_LIMIT);

fn lane_nan_mask() -> bool {
    // When only further arithmetic observes a temporary, the NaN sign
    // and payload cannot affect its consumers. A store or sign change
    // needs the exact bits of its input, including the canonical NaN.
    var i = 1;
    var needed = false;
    while i <= lane_count {
        lane_normalize[i] = 0;
        if lane_op[i] == LANE_WRITE || lane_op[i] == '^' {
            let a = lane_a[i];
            if lane_op[a] > LANE_ADD && lane_op[a] != '^' {
                lane_normalize[a] = 1;
                needed = true;
            }
        }
        i = i + 1;
    }
    return needed;
}

fn lane_float_init(wide: bool) {
    if lane_nan_mask() {
        imm(AX, 0x7ff8000000000000);
        if wide {
            zlane_splat(31);
        } else {
            ylane_splat(15);
        }
    }
}

fn lane_float_op(i: i64, wide: bool) {
    let op = lane_op[i];
    let dst = lane_reg[i];
    var a = lane_reg[lane_a[i]];
    var b = lane_reg[lane_b[i]];
    var opcode = 0x58;
    if op == '-' {
        opcode = 0x5c;
    } else if op == '*' {
        opcode = 0x59;
    } else if op == '/' {
        opcode = 0x5e;
    } else if op == B_SQRT {
        opcode = 0x51;
        b = a;
        a = 0;
    } else {
        assert(op == '+');
    }
    if wide {
        zlane_reg(1, opcode, dst, a, b);
        if lane_normalize[i] != 0 {
            zlane_reg(1, 0xc2, 1, dst, dst);  // vcmpunordpd k1, dst, dst
            byte(3);
            zlane_reg(1, 0x6f, dst, 0, 31);  // vmovdqa64 dst{k1}, zmm31
            image[offset - 3] = image[offset - 3] | 1;
        }
    } else {
        vex(1, opcode, dst, a, b);
        if lane_normalize[i] != 0 {
            vex(1, 0xc2, 14, dst, dst);  // vcmpunordpd ymm14, dst, dst
            byte(3);
            vex(3, 0x4b, dst, dst, 15);  // vblendvpd dst, dst, ymm15, ymm14
            byte(0xe0);
        }
    }
}
