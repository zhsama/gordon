fn neon_reduction(size: i64, predicate: i64, cursor: i64, skip: i64) {
    let shift = 5 - element_shift(size);
    emit32(0xcb020063);  // sub x3, x3, x2
    emit32(0xd340fc63 | (shift << 16));  // lsr x3, x3, #shift
    asm_unless(T_NE, 3, ASM_ZERO, skip);
    emit32(0x8b030045 | (shift << 10));  // add x5, x2, x3, lsl #shift
    a64_index_address(1, 2, size);
    a64_offset(2, 0, 8);
    neon_reduce_blocks(size, predicate);
    asm_write(cursor, 5);
}

// x2 points to the first of x3 full 32-byte blocks (at least one).
// Return the reduction in x0 and leave the scalar tail index in x5 intact.
fn neon_reduce_blocks(size: i64, predicate: i64) {
    emit32(0x6f00e400);  // movi v0.2d, #0
    if size != 1 {
        emit32(0x6f00e401);  // movi v1.2d, #0
    } else if predicate != 0 {
        emit32(0x4e010c84);  // dup v4.16b, w4
        if predicate == T_NE {
            a64_move(1, 3);
        }
    }

    let start = offset;
    emit32(0xacc10c42);  // ldp q2, q3, [x2], #32
    emit32(0xf1000463);  // subs x3, x3, #1
    if size == 1 {
        if predicate != 0 {
            emit32(0x6e248c42);  // cmeq v2.16b, v2.16b, v4.16b
            emit32(0x6e248c63);  // cmeq v3.16b, v3.16b, v4.16b
        }
        // Widen bytes as unsigned values, but CMEQ masks as 0 or -1.
        // Only the 64-bit lanes carry totals across blocks.
        let u = if predicate == 0 { 1 << 29 } else { 0 };
        emit32(0x4e202842 | u);  // saddlp/uaddlp v2.8h, v2.16b
        emit32(0x4e206862 | u);  // sadalp/uadalp v2.8h, v3.16b
        emit32(0x4e602842 | u);  // saddlp/uaddlp v2.4s, v2.8h
        emit32(0x4ea06840 | u);  // sadalp/uadalp v0.2d, v2.4s
    } else if size == 4 {
        emit32(0x6ea06840);  // uadalp v0.2d, v2.4s
        emit32(0x6ea06861);  // uadalp v1.2d, v3.4s
    } else {
        emit32(0x4ee28400);  // add v0.2d, v0.2d, v2.2d
        emit32(0x4ee38421);  // add v1.2d, v1.2d, v3.2d
    }
    a64_patch_branch(a64_bcond(A64_NE), start);

    if size != 1 {
        emit32(0x4ee18400);  // add v0.2d, v0.2d, v1.2d
    }
    neon_sum(0);
    if predicate == T_EQ {
        emit32(0xcb0003e0);  // neg x0, x0
    } else if predicate == T_NE {
        emit32(0x8b011400);  // add x0, x0, x1, lsl #5
    }
}
