// Both keys already occupy their matching XMM registers on i686.
fn sse_search_key(reg: i64) {
    if asm_arch == ASM_X64 {
        sse_pair(0x6e, reg, x64_reg(reg));
    }
    sse_pair(0x60, reg, reg);  // punpcklbw
    sse_pair(0x61, reg, reg);  // punpcklwd
    sse_pair(0x70, reg, reg);  // pshufd
    byte(0);
}

fn sse_search_load(dst: i64, base: i64) {
    byte(0xf3);
    if base >= 8 {
        byte(0x41);
    }
    append("\x0f\x6f");  // movdqu
    byte((dst << 3) | (base & 7));
}

// XMM1 and XMM0 hold the operands in equality or greater-than order.
// Produce one bit per element so BSF gives the exact cursor increment.
fn sse_search_mask(size: i64, op: i64, mode: i64) {
    if size == 1 {
        sse_pair(0x74, 1, 0);
        if mode == SEARCH_PAIR {
            sse_pair(0x74, 2, 5);
            sse_pair(0xdb, 1, 2);
        }
        sse_pair(0xd7, AX, 1);  // pmovmskb
    } else if op == T_EQ || op == T_NE {
        sse_pair(0x76, 1, 0);  // pcmpeqd
        if size == 8 {
            sse_pair(0x70, 2, 1);
            byte(0xa0);  // duplicate the low dword of each qword
            sse_pair(0xdb, 1, 2);
        }
    } else if size == 4 {
        sse_pair(0xef, 1, 3);
        sse_pair(0xef, 0, 3);
        sse_pair(0x66, 1, 0);  // pcmpgtd
    } else {
        // MOVMSKPD sees only the high dwords. When they compare equal,
        // the sign of b-a is exactly the borrow from the unsigned low half.
        sse_pair(0x6f, 2, 1);
        sse_pair(0x6f, 3, 0);
        sse_pair(0xfb, 3, 1);  // psubq
        sse_pair(0x76, 2, 0);
        sse_pair(0x66, 1, 0);
        sse_pair(0xdb, 2, 3);
        sse_pair(0xeb, 1, 2);
    }
    if size == 4 {
        append("\x0f\x50\xc1");  // movmskps
    } else if size == 8 {
        sse_pair(0x50, AX, 1);  // movmskpd
    }
    if op == T_NE || op == T_GE || op == T_LE {
        byte(0x35);  // xor eax, valid lane mask
        emit32((1 << (16 / size)) - 1);
    } else {
        append("\x85\xc0");
    }
}

fn sse_search(size: i64, op: i64, mode: i64) {
    let narrow = asm_arch == ASM_X32;
    let a = if narrow { SI } else { x64_reg(1) };
    let b = if narrow { DI } else { x64_reg(4) };
    let step = 16 / size;
    // Round the remaining count down, never the absolute endpoint.
    if narrow {
        sse_pair(0x7e, 1, a);
        if mode != SEARCH_KEY {
            sse_pair(0x7e, 4, b);
        }
        sse_pair(0x7e, 2, DX);
        sse_pair(0x7e, 3, CX);
        append("\x29\xd1\x83\xe1");  // sub ecx,edx / and ecx,-step
        byte(-step);
    } else {
        pair(0x29, x64_reg(3), x64_reg(2));
        immediate_op(4, x64_reg(3), -step);
    }
    var done = branch(CC_EQ, 0);
    if mode != SEARCH_DATA {
        sse_search_key(0);
        if mode == SEARCH_PAIR {
            sse_search_key(5);
        }
    }
    if size == 4 && op != T_EQ && op != T_NE {
        // Flipping the sign bit maps unsigned dword order to signed order.
        sse_pair(0x76, 3, 3);
        sse_pair(0x72, 6, 3);  // pslld xmm3,31
        byte(31);
    }
    let body = offset;
    let reverse = op == '<' || op == T_GE;
    sse_search_load(1, if reverse { b } else { a });
    if mode == SEARCH_DATA {
        sse_search_load(0, if reverse { a } else { b });
    } else if mode == SEARCH_PAIR {
        sse_search_load(2, b);
    }
    sse_search_mask(size, op, mode);
    let hit = branch(CC_NE, 0);
    if narrow {
        append("\x83\xc6\x10");
        if mode != SEARCH_KEY {
            append("\x83\xc7\x10");
        }
        append("\x83\xc2");
        byte(step);
        append("\x83\xe9");
        byte(step);
    } else {
        immediate_op(0, a, 16);
        if mode != SEARCH_KEY {
            immediate_op(0, b, 16);
        }
        immediate_op(0, x64_reg(2), step);
        immediate_op(5, x64_reg(3), step);
    }
    resolve(branch(CC_NE, 0), body);
    done = branch(ALWAYS, done);
    resolve(hit, offset);
    append("\x0f\xbc\xc0");  // bsf eax,eax
    if narrow {
        append("\x01\xc2");
    } else {
        pair(0x01, x64_reg(2), AX);
    }
    resolve(done, offset);
    if narrow {
        sse_pair(0x6e, 2, DX);
    }
}
