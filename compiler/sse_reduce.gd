// Use only XMM0..5, volatile on both x86-64 ABIs. Only qword lanes
// carry values across blocks, so accumulation wraps exactly as scalar i64.
fn sse_partial(src: i64, size: i64, predicate: i64) {
    if size == 1 {
        if predicate != 0 {
            sse_pair(0x74, src, 4);  // pcmpeqb
            sse_pair(if predicate == T_EQ { 0xdb } else { 0xdf }, src, 5);  // pand / pandn
        }
        sse_pair(0xf6, src, 1);  // psadbw against zero
    } else if size == 4 {
        sse_pair(0x6f, 4, src);
        sse_pair(0x62, src, 1);  // punpckldq
        sse_pair(0x6a, 4, 1);  // punpckhdq
        sse_pair(0xd4, src, 4);
    }
}

fn sse_reduction(size: i64, predicate: i64, cursor: i64, skip: i64) {
    let step = 32 / size;
    let narrow = asm_arch == ASM_X32;
    // AX is the first byte to load. CX counts the elements in full blocks.
    // The full-width bounds guards prove that these indices fit even on i686.
    if narrow {
        sse_pair(0x7e, 1, AX);
        sse_pair(0x7e, 2, DX);
        sse_pair(0x7e, 3, CX);
        append("\x8d\x44");
        byte((element_shift(size) << 6) | (DX << 3) | AX);
        byte(8);
        append("\x29\xd1\x83\xe1");  // sub ecx,edx / and ecx,-step
        byte(-step);
    } else {
        x64_index_address(1, 2, size);
        mov(CX, x64_reg(3));
        pair(0x29, CX, x64_reg(2));
        immediate_op(4, CX, -step);
    }
    asm_long_branch(branch(CC_NE, 0), skip);
    if narrow {
        append("\x01\xca");
        sse_pair(0x6e, 2, DX);
    } else {
        pair(0x01, x64_reg(2), CX);
    }
    asm_write(cursor, 2);

    sse_pair(0xef, 0, 0);
    if size != 8 {
        sse_pair(0xef, 1, 1);
    }
    if predicate != 0 {
        if !narrow {
            float_operand(4, x64_reg(4));
        }
        sse_pair(0x60, 4, 4);  // broadcast the low byte
        sse_pair(0x61, 4, 4);
        sse_pair(0x70, 4, 4);
        byte(0);
        sse_pair(0x76, 5, 5);
        sse_pair(0x71, 2, 5);  // psrlw xmm5,15
        byte(15);
        sse_pair(0x67, 5, 5);  // packuswb produces sixteen ones
    }

    let start = offset;
    append("\xf3\x0f\x6f\x10\xf3\x0f\x6f\x58\x10");  // two unaligned loads
    sse_partial(2, size, predicate);
    sse_partial(3, size, predicate);
    sse_pair(0xd4, 2, 3);
    sse_pair(0xd4, 0, 2);
    if narrow {
        append("\x83\xc0\x20\x83\xe9");
        byte(step);
    } else {
        immediate_op(0, AX, 32);
        immediate_op(5, CX, step);
    }
    resolve(branch(CC_NE, 0), start);
    sse_pair(0x70, 1, 0);
    byte(0x4e);  // swap the two qwords
    sse_pair(0xd4, 0, 1);
    if !narrow {
        append("\x66\x48\x0f\x7e\xc0");  // movq rax,xmm0
    }
}
