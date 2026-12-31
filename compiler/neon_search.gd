// x1 and optionally x4 point at the payloads at cursor x2. The caller
// checked both spans through end x3. Only consume whole 16-byte blocks.
fn neon_search(size: i64, op: i64, mode: i64) {
    let lanes = 16 / size;
    let step = 0xf1000063 | (lanes << 10);  // subs x3, x3, #lanes
    emit32(0xcb020063);  // sub x3, x3, x2
    emit32(step);
    let short = a64_bcond(A64_LO);
    if mode != SEARCH_DATA {
        emit32(0x4e010c01);  // dup v1.16b, w0
    }
    if mode == SEARCH_PAIR {
        emit32(0x4e010ca3);  // dup v3.16b, w5
    }

    let start = offset;
    emit32(0x3cc10420);  // ldr q0, [x1], #16
    if mode == SEARCH_DATA {
        emit32(0x3cc10481);  // ldr q1, [x4], #16
    } else if mode == SEARCH_PAIR {
        emit32(0x3cc10482);  // ldr q2, [x4], #16
    }
    emit32(step);
    a64_offset(2, 2, lanes);
    let shift = element_shift(size);
    if op == T_EQ || op == T_NE {
        emit32(0x6e218c00 | (shift << 22));  // cmeq v0, v0, v1
    } else {
        // CMHI/CMHS for zero-extended words, CMGT/CMGE for signed i64.
        let cmp = if size == 4 { 0x6ea03400 } else { 0x4ee03400 };
        let regs = if op == '<' || op == T_LE { 1 << 5 } else { 1 << 16 };
        emit32(cmp | regs | (bit(op == T_GE || op == T_LE) << 11));
    }
    if mode == SEARCH_PAIR {
        emit32(0x6e238c42);  // cmeq v2.16b, v2.16b, v3.16b
        emit32(0x4e221c00);  // and v0.16b, v0.16b, v2.16b
    }

    // SHRN retains four bits per byte in address order. Repeat only if
    // another block fits (HS) and the mask is zero (all ones for !=).
    emit32(0x0f0c8400);  // shrn v0.8b, v0.8h, #4
    emit32(0x9e660006);  // fmov x6, d0
    if op == T_NE {
        emit32(0xba4128c0);  // ccmn x6, #1, #0, hs
    } else {
        emit32(0xfa4028c0);  // ccmp x6, #0, #0, hs
    }
    a64_patch_branch(a64_bcond(A64_EQ), start);

    // Count from the start of the last block. CLZ(0) = 64 advances
    // exactly one whole block when no lane matched.
    a64_offset(2, 2, -lanes);
    if op == T_NE {
        emit32(0xaa2603e6);  // mvn x6, x6
    }
    emit32(0xdac000c6);  // rbit x6, x6
    emit32(0xdac010c6);  // clz x6, x6
    emit32(0x8b460042 | ((2 + shift) << 10));  // add x2, x2, x6, lsr #(2 + shift)
    a64_patch_branch(short, offset);
}
