// Baseline x86-64 has BSF/BSR and BSWAP. POPCNT and LZCNT are optional.
// RAX is the input and result. RCX and RDX are scratch in all three ABIs.
fn x86_bitop(id: i64) {
    if rotation(id) {
        shift_by(id, 0, false);
        return;
    }
    if id == B_LEADING_ZEROS || id == B_TRAILING_ZEROS {
        let leading = id == B_LEADING_ZEROS;
        append(if leading { "\x48\x0f\xbd\xc0" } else { "\x48\x0f\xbc\xc0" });
        // The destination is undefined on zero. MOV keeps ZF intact.
        imm(CX, if leading { 127 } else { 64 });
        cmov(AX, CX, CC_EQ);
        if leading {
            immediate_op(6, AX, 63);
        }
        return;
    }
    if id == B_SWAP_BYTES {
        append("\x48\x0f\xc8");
        return;
    }
    var width = 1;
    while width <= 4 {
        imm(DX, bit_mask(width));
        mov(CX, AX);
        shift_into(CX, ASM_LSR, width, true);
        if id == B_REVERSE_BITS {
            pair(0x21, CX, DX);
            pair(0x21, AX, DX);
            shift_by(T_SHL, width, true);
            pair(0x09, AX, CX);
        } else if width == 1 {
            pair(0x21, CX, DX);
            pair(0x29, AX, CX);
        } else if width == 2 {
            pair(0x21, CX, DX);
            pair(0x21, AX, DX);
            pair(0x01, AX, CX);
        } else {
            pair(0x01, AX, CX);
            pair(0x21, AX, DX);
        }
        width = width * 2;
    }
    if id == B_REVERSE_BITS {
        append("\x48\x0f\xc8");
    } else {
        imm(CX, 0x0101010101010101);
        multiply(CX);
        shift_by(ASM_LSR, 56, true);
    }
}

fn amd64_bitop(id: i64) -> bool {
    if asm_direct {
        if rotation(id) {
            mov(CX, x64_reg(1));
        }
        x86_bitop(id);
    } else if rotation(id) {
        append("movq ");
        amd64_reg(1);
        append(", %rcx\n");
        append(if id == B_ROTL { "rolq %cl, %rax\n" } else { "rorq %cl, %rax\n" });
    } else if id == B_SWAP_BYTES {
        append("bswapq %rax\n");
    } else if id == B_LEADING_ZEROS {
        append("bsrq %rax, %rax\nmovl $127, %ecx\ncmovzq %rcx, %rax\nxorq $63, %rax\n");
    } else if id == B_TRAILING_ZEROS {
        append("bsfq %rax, %rax\nmovl $64, %ecx\ncmovzq %rcx, %rax\n");
    } else {
        return false;
    }
    return true;
}

fn bit_step(op: i64, value: i64) {
    if (op == T_SHL || op == ASM_LSR) && asm_three_address() {
        asm_shift(op, 0, 0, value);
    } else {
        asm_imm(1, value);
        asm_binary(op, U64);
    }
}

fn bit_combine(op: i64, source: i64) {
    if asm_three_address() {
        asm_integer_op(op, 0, 0, source);
    } else {
        asm_move(1, source);
        asm_binary(op, U64);
    }
}

fn asm_bit_count(id: i64) {
    if id == B_LEADING_ZEROS {
        // Set all bits below the top one. The complement is the leading run.
        var width = 1;
        while width < 64 {
            asm_move(4, 0);
            bit_step(ASM_LSR, width);
            bit_combine('|', 4);
            width = width * 2;
        }
        asm_unary('~', U64);
    } else if id == B_TRAILING_ZEROS {
        // (x & -x) - 1 is all ones for zero as well.
        asm_move(4, 0);
        asm_unary('-', I64);
        bit_combine('&', 4);
        bit_step('-', 1);
    }
    // Accumulate pairs, nibbles and bytes without carrying between lanes.
    asm_move(4, 0);
    bit_step(ASM_LSR, 1);
    bit_step('&', bit_mask(1));
    asm_move(1, 0);
    asm_move(0, 4);
    asm_binary('-', U64);
    asm_move(4, 0);
    bit_step(ASM_LSR, 2);
    bit_step('&', bit_mask(2));
    asm_move(2, 0);
    asm_move(0, 4);
    bit_step('&', bit_mask(2));
    bit_combine('+', 2);
    asm_move(4, 0);
    bit_step(ASM_LSR, 4);
    bit_combine('+', 4);
    bit_step('&', bit_mask(4));
    bit_step('*', 0x0101010101010101);
    bit_step(ASM_LSR, 56);
}

fn asm_bitop(id: i64) {
    if asm_arch == ASM_X64 && amd64_bitop(id) {
        return;
    }
    if asm_bit_instruction(id) {
        return;
    }
    if bit_counting(id) {
        asm_bit_count(id);
    } else if rotation(id) {
        // Gordan shifts truncate the count to six bits, including -0.
        asm_move(4, 0);
        asm_move(5, 1);
        asm_binary(if id == B_ROTL { T_SHL } else { ASM_LSR }, U64);
        asm_move(2, 0);
        asm_move(0, 5);
        asm_unary('-', I64);
        asm_move(1, 0);
        asm_move(0, 4);
        asm_binary(if id == B_ROTL { ASM_LSR } else { T_SHL }, U64);
        bit_combine('|', 2);
    } else {
        var width = if id == B_SWAP_BYTES { 8 } else { 1 };
        while width < 64 {
            asm_move(4, 0);
            bit_step(ASM_LSR, width);
            bit_step('&', bit_mask(width));
            asm_move(2, 0);
            asm_move(0, 4);
            bit_step('&', bit_mask(width));
            bit_step(T_SHL, width);
            bit_combine('|', 2);
            width = width * 2;
        }
    }
}
