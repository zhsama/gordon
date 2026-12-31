var win_arm64_begin: i64 = 0;

// Touch even the final partial page before a nested argument block can
// move SP again. Only x16 is scratch, so incoming arguments stay live.
fn a64_chain_reserve(size: i64) {
    if size >= 4096 {
        a64_imm(ASM_TMP, size >> 12);
        let probe = offset;
        a64_offset(ASM_SP, ASM_SP, -4096);
        a64_mem(false, ASM_ZERO, ASM_SP, 0);
        emit32(0xf1000610);  // SUBS x16, x16, #1
        a64_patch_branch(a64_bcond(A64_NE), probe);
    }
    if (size & 4095) != 0 {
        a64_offset(ASM_SP, ASM_SP, -(size & 4095));
        a64_mem(false, ASM_ZERO, ASM_SP, 0);
    }
}

fn a64_chain_pair(rt: i64, load: bool) {
    // STP [sp, #-16]! and its inverse LDP [sp], #16.
    let op = if load { 0xa8c103e0 } else { 0xa9bf03e0 };
    emit32(op | ((rt + 1) << 10) | rt);
}

fn a64_chain_enter() {
    win_arm64_begin = offset;
    a64_chain_pair(29, false);
    var i = 0;
    while i < asm_saved {
        a64_chain_pair(19 + i, false);
        i = i + 2;
    }
    // End the unwind prologue here. FP points at the saved FP/LR pair
    // throughout the probe loop and all subsequent changes to SP.
    a64_offset(ASM_FP, ASM_SP, 8 * asm_saved);
    a64_chain_reserve(asm_frame - 16 - 8 * asm_saved);
}

fn win_arm64_xdata(size: i64, first: bool, last: bool) -> str {
    // One header word, end_c, add_fp, up to five pairs, save_fplr_x, end.
    let record = buf(20);
    var n = 4;
    var header = size >> 2;
    if !first {
        record[n] = 0xe5;  // end_c marks a zero-length prologue.
        n = n + 1;
    }
    // A trailing epilogue shares the reversed prologue, skipping end_c.
    // A body-only fragment points at end_c itself. A prologue-only
    // fragment has E = 0 and no epilogue scopes.
    if last || !first {
        header = header | (1 << 21) | (bit(last && !first) << 22);
    }
    if asm_saved == 0 {
        record[n] = 0xe1;  // set_fp
        n = n + 1;
    } else {
        record[n] = 0xe2;  // add_fp, in eight-byte units
        record[n + 1] = asm_saved;
        n = n + 2;
        var i = asm_saved - 2;
        while i > 0 {
            // save_regp_x encodes the register index relative to x19
            // and the pre-index decrement in big-endian order.
            record[n] = 0xcc | (i >> 2);
            record[n + 1] = (i << 6) | 1;
            n = n + 2;
            i = i - 2;
        }
        record[n] = 0x22;  // save_r19r20_x 16
        n = n + 1;
    }
    record[n] = 0x81;  // save_fplr_x 16
    record[n + 1] = 0xe4;  // end also accounts for RET.
    n = n + 2;
    while (n & 3) != 0 {
        record[n] = 0xe3;
        n = n + 1;
    }
    header = header | (((n - 4) >> 2) << 27);
    record[0] = header;
    record[1] = header >> 8;
    record[2] = header >> 16;
    record[3] = header >> 24;
    return text(record, n);
}

fn a64_chain_leave() {
    let epilogue = offset;
    a64_offset(ASM_SP, ASM_FP, -8 * asm_saved);
    var i = asm_saved;
    while i > 0 {
        i = i - 2;
        a64_chain_pair(19 + i, true);
    }
    a64_chain_pair(29, true);
    emit32(0xd65f03c0);

    if asm_format != ASM_COFF {
        return;
    }
    // FunctionLength counts 18 bits of instructions. Never split the
    // epilogue, even if only RET would spill into the next fragment.
    var begin = win_arm64_begin;
    while begin < offset {
        var end = offset;
        if end - begin > 0xffffc {
            end = begin + 0xffffc;
            if end > epilogue {
                end = epilogue;
            }
        }
        pe_unwind(begin, end, win_arm64_xdata(end - begin, begin == win_arm64_begin, end == offset));
        begin = end;
    }
}
