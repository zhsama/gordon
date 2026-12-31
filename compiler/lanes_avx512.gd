// EVEX.512 inverts the register extensions and vvvv. In register mode
// X supplies bit 4 of r/m. The memory forms use only RAX and RSI.
fn zlane_prefix(map: i64, form: i64, reg: i64, v: i64, rm: i64) {
    byte(0x62);
    byte((0xf0 | map) ^ ((reg & 8) << 4) ^ (reg & 16) ^ ((rm & 24) << 2));
    byte(form ^ ((v & 15) << 3));
    byte(0x48 ^ ((v & 16) >> 1));
}

fn zlane_reg(map: i64, opcode: i64, reg: i64, v: i64, rm: i64) {
    zlane_prefix(map, 0xfd, reg, v, rm);
    byte(opcode);
    byte(0xc0 | ((reg & 7) << 3) | (rm & 7));
}

fn zlane_memory(reg: i64, width: i64, writing: bool) {
    if width == 8 {
        zlane_prefix(1, 0xfe, reg, 0, 0);
        byte(if writing { 0x7f } else { 0x6f });  // VMOVDQU64
    } else {
        // VPMOVZXBQ/DQ and truncating VPMOVQB/QD share their opcodes.
        zlane_prefix(2, if writing { 0x7e } else { 0x7d }, reg, 0, 0);
        byte(if width == 1 { 0x32 } else { 0x35 });
    }
    // disp8 is scaled by the size of the entire memory operand. Only
    // the eight-byte access can encode the length prefix this way.
    let field = (reg & 7) << 3;
    if width == 1 {
        byte(0x44 | field);
        byte(SI << 3);
        byte(1);
    } else {
        byte(0x84 | field);
        byte((SI << 3) | (if width == 4 { 0x80 } else { 0xc0 }));
        emit32(8);
    }
}

fn zlane_load(dst: i64, width: i64) {
    zlane_memory(dst, width, false);
}

fn zlane_store(src: i64, width: i64) {
    zlane_memory(src, width, true);
}

fn zlane_splat(dst: i64) {
    zlane_reg(2, 0x7c, dst, 0, AX);
}

fn zlane_indices(dst: i64) {
    zlane_reg(2, 0x7c, dst, 0, SI);
    imm(AX, 0x0706050403020100);
    append("\x62\x61\xfd\x08\x6e\xf0");  // vmovq xmm30, rax
    append("\x62\x02\x7d\x48\x32\xf6");  // vpmovzxbq zmm30, xmm30
    zlane_reg(1, 0xd4, dst, dst, 30);
}

fn zlane_binary(op: i64, dst: i64, a: i64, b: i64) {
    if op == '+' {
        zlane_reg(1, 0xd4, dst, a, b);
    } else if op == '-' {
        zlane_reg(1, 0xfb, dst, a, b);
    } else if op == '*' {
        zlane_reg(2, 0x40, dst, a, b);
    } else if op == '&' {
        zlane_reg(1, 0xdb, dst, a, b);
    } else if op == '|' {
        zlane_reg(1, 0xeb, dst, a, b);
    } else {
        assert(op == '^');
        zlane_reg(1, 0xef, dst, a, b);
    }
}

fn zlane_shift(op: i64, dst: i64, a: i64, bits: i64) {
    // Immediate shifts use ModRM.reg for the opcode and vvvv for dst.
    if op == T_SHL {
        zlane_reg(1, 0x73, 6, dst, a);
    } else if op == LANE_LSR {
        zlane_reg(1, 0x73, 2, dst, a);
    } else {
        zlane_reg(1, 0x72, 4, dst, a);
    }
    byte(bits);
}

fn zlane_tern(dst: i64, a: i64, b: i64, c: i64, arg: i64) {
    if b == c && tern_inv(arg) && tern_op1(arg) == '&' && tern_op2(arg) != '^' {
        zlane_reg(1, 0xdf, dst, b, a);  // VPANDNQ dst, b, a
        return;
    }
    let imm8 = tern_imm(arg);
    // Permute the truth table when dst aliases any source to avoid a move.
    if dst == a {
        zlane_reg(3, 0x25, dst, b, c);
        byte(imm8);
    } else if dst == b {
        let swapped = (imm8 & 0xc3) | ((imm8 & 0x0c) << 2) | ((imm8 & 0x30) >> 2);
        zlane_reg(3, 0x25, dst, a, c);
        byte(swapped);
    } else if dst == c {
        let swapped = (imm8 & 0xa5) | ((imm8 & 0x0a) << 3) | ((imm8 & 0x50) >> 3);
        zlane_reg(3, 0x25, dst, b, a);
        byte(swapped);
    } else {
        zlane_reg(1, 0x6f, dst, 0, a);  // VMOVDQA64 dst, a
        zlane_reg(3, 0x25, dst, b, c);
        byte(imm8);
    }
}

fn zlane_sum(src: i64) {
    // Exchange 256-bit halves, then swap pairs and individual qwords
    // within each half. Keep src intact even when it is a high register.
    zlane_reg(3, 0x43, 30, src, src);  // VSHUFI64X2
    byte(0x4e);
    zlane_reg(1, 0xd4, 30, 30, src);
    zlane_reg(3, 0x00, 31, 0, 30);  // VPERMQ
    byte(0x4e);
    zlane_reg(1, 0xd4, 30, 30, 31);
    zlane_reg(3, 0x00, 31, 0, 30);
    byte(0xb1);
    zlane_reg(1, 0xd4, 30, 30, 31);
    append("\x62\x61\xfd\x08\x7e\xf0");  // vmovq rax, xmm30
}
