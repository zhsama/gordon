// Jump chains shared between wide_search and scan_bytes's unified epilogue.
var wide_ptr_hit: i64 = 0;
var wide_vzu_hit: i64 = 0;
var wide_idx_hit: i64 = 0;
var wide_ptr_miss: i64 = 0;
var wide_idx_miss: i64 = 0;
var wide_done: i64 = 0;
var wide_limit: i64 = -1;
var wide_probed: bool = false;
var wide_dispatch: i64 = 0;
var wide_probe: i64 = 0;

fn wide_init(lim: i64, probed: bool) {
    wide_ptr_hit = 0;
    wide_vzu_hit = 0;
    wide_idx_hit = 0;
    wide_ptr_miss = 0;
    wide_idx_miss = 0;
    wide_done = 0;
    wide_limit = lim;
    wide_probed = probed;
    wide_dispatch = 0;
    wide_probe = 0;
}

// Use a short conditional jump when the already emitted loop fits.
fn search_back(cc: i64, body: i64) {
    let delta = body - offset - 2;
    if fits8(delta) {
        byte(0x70 | cc);
        byte(delta);
    } else {
        resolve(branch(cc, 0), body);
    }
}

// Pad hot SIMD loops to a 32-byte boundary with baseline x86-64 multi-byte NOPs.
fn align_loop(n: i64) {
    var rem = (n - (offset & (n - 1))) & (n - 1);
    while rem >= 8 {
        append("\x0f\x1f\x84\x00\x00\x00\x00\x00");
        rem = rem - 8;
    }
    if rem == 7 {
        append("\x0f\x1f\x80\x00\x00\x00\x00");
    } else if rem == 6 {
        append("\x66\x0f\x1f\x44\x00\x00");
    } else if rem == 5 {
        append("\x0f\x1f\x44\x00\x00");
    } else if rem == 4 {
        append("\x0f\x1f\x40\x00");
    } else if rem == 3 {
        append("\x0f\x1f\x00");
    } else if rem == 2 {
        append("\x66\x90");
    } else if rem == 1 {
        byte(0x90);
    }
}

// SIB + disp32 operand used by EVEX 512-bit indexed loads at +8 payload offset.
fn index_address32(reg: i64, base: i64, index: i64, disp: i64) {
    byte(0x84 | ((reg & 7) << 3));
    byte(((index & 7) << 3) | (base & 7));
    emit32(disp);
}

fn broadcast_zmm_key(key: i64, dst: i64) {
    var src = local_register(key);
    if src == 0 {
        atom(key, AX);
        src = AX;
    }
    // VPBROADCASTB zmm{dst}, r32{src}: EVEX.512.66.0F38.W0 7A /r (AVX-512BW).
    byte(0x62);
    byte(0xf2 ^ ((src & 8) << 2));
    append("\x7d\x48\x7a");
    byte(0xc0 | ((dst & 7) << 3) | (src & 7));
}

fn emit_vmovd(dst: i64, key: i64) {
    var src = local_register(key);
    if src == 0 {
        atom(key, AX);
        src = AX;
    }
    // VMOVD xmm{dst}, r32{src}: VEX.128.66.0F.W0 6E /r (AVX).
    byte(0xc4);
    byte(0xe1 ^ ((src & 8) << 2));
    append("\x79\x6e");
    byte(0xc0 | ((dst & 7) << 3) | (src & 7));
}

fn broadcast_ymm_key(key: i64, dst: i64) {
    emit_vmovd(dst, key);
    vex(2, 0x78, dst, 0, dst);
}

fn broadcast_vex128_key(key: i64, dst: i64) {
    emit_vmovd(dst, key);
    // VPBROADCASTB xmm{dst}, xmm{dst}: VEX.128.66.0F38.W0 78 /r (AVX2).
    append("\xc4\xe2\x79\x78");
    byte(0xc0 | (dst << 3) | dst);
}

fn search_vex128_block(compare_data: bool, paired: bool) {
    if compare_data {
        append("\xc5\xfa\x6f");
        index_address(0, CX, SI, 1, 8);
    }
    append("\xc5\xf9\x74");
    index_address(1, DI, SI, 1, 8);
    if paired {
        append("\xc5\xe9\x74");
        index_address(3, CX, SI, 1, 8);
        append("\xc5\xf1\xdb\xcb");
    }
    append("\xc5\xf9\xd7\xc1");
}

fn search_ymm_indexed(compare_data: bool, paired: bool) {
    if compare_data {
        append("\xc5\xfe\x6f");
        index_address(0, CX, SI, 1, 8);
    }
    append("\xc5\xfd\x74");
    index_address(1, DI, SI, 1, 8);
    if paired {
        append("\xc5\xed\x74");
        index_address(3, CX, SI, 1, 8);
        append("\xc5\xf5\xdb\xcb");
    }
}

fn search_ymm_lanes(compare_data: bool, paired: bool, dst: i64, delta: i64) {
    if compare_data {
        append("\xc5\xfe\x6f");
        index_address(0, CX, SI, 1, delta);
    }
    append("\xc5\xfd\x74");
    byte(0x46 | (dst << 3));
    byte(delta);
    if paired {
        append("\xc5\xed\x74");
        index_address(3, CX, SI, 1, delta);
        vex(1, 0xdb, dst, dst, 3);
    }
}

fn test_ymm_reg(src: i64, equal: bool) {
    if src < 8 {
        append("\xc5\xfd\xd7");
        byte(0xc0 | src);
    } else {
        append("\xc4\xc1\x7d\xd7");
        byte(0xc0 | (src & 7));
    }
    if equal {
        append("\x85\xc0");  // test eax, eax
    } else {
        append("\x83\xf0\xff");  // invert 32 lanes and set ZF
    }
}

fn emit_ymm_pair_masks(first: i64, second: i64, equal: bool) {
    append("\xc5\xfd\xd7");
    byte(0xc0 | first);
    if !equal {
        append("\x83\xf0\xff");
    }
    append("\xc5\xfd\xd7");
    byte(0xd0 | second);
    if !equal {
        append("\x83\xf2\xff");
    }
}

fn emit_zmm_test(resume: bool, to_vzu: bool) {
    if resume {
        append("\xc4\xe1\xfb\x93\xc1");  // kmovq rax, k1
        pair(0x85, AX, AX);
    } else {
        append("\xc4\xe1\xf8\x98\xc9");  // kortestq k1, k1
    }
    if to_vzu {
        wide_vzu_hit = branch(CC_NE, wide_vzu_hit);
    } else {
        wide_ptr_hit = branch(CC_NE, wide_ptr_hit);
    }
}

fn search_zmm_indexed(compare_data: bool, paired: bool, equal: bool) {
    if compare_data {
        append("\x62\xf1\x7f\x48\x6f");
        index_address32(0, CX, SI, 8);
    }
    if equal {
        append("\x62\xf1\x7d\x48\x74");  // vpcmpeqb
    } else {
        append("\x62\xf3\x7d\x48\x3f");  // vpcmpneqb
    }
    index_address32(1, DI, SI, 8);
    if !equal {
        byte(4);
    }
    if paired {
        append("\x62\xf1\x6d\x49\x74");
        index_address32(1, CX, SI, 8);
    }
}

fn search_zmm_block(compare_data: bool, paired: bool, equal: bool, mask: i64) {
    // EVEX disp8 counts whole 64-byte vectors here. k1 covers [RSI], k2 [RSI+64], ...
    let delta = mask - 1;
    if compare_data {
        append("\x62\xf1\x7f\x48\x6f");
        index_address(0, CX, SI, 1, delta);
    }
    if equal {
        append("\x62\xf1\x7d\x48\x74");  // vpcmpeqb
    } else {
        append("\x62\xf3\x7d\x48\x3f");  // vpcmpneqb
    }
    byte(0x46 | (mask << 3));
    byte(delta);
    if !equal {
        byte(4);
    }
    if paired {
        // Each block uses its own first comparison as a writemask.
        append("\x62\xf1\x6d");
        byte(0x48 | mask);
        byte(0x74);
        index_address(mask, CX, SI, 1, delta);
    }
}

// Inline CPU dispatch using cached state flags at [r15+48] (AVX2) and [r15+49] (AVX-512BW).
// Checking [r15+48] against 1 lets SSE2-only CPUs skip straight to the fallback with one load
// and reuse ZF to bypass the cold probe. Only 512-bit EVEX and 128/256-bit VEX are emitted.
// When lim >= 0 bounds the remaining span, wider loops that cannot execute are omitted.
fn wide_search(compare_data: bool, paired: bool, equal: bool, key: i64, key2: i64, resume: bool) {
    let lim = wide_limit;
    let have_zmm = !avx2_limit && (lim < 0 || lim >= 64);
    let have_ymm = lim < 0 || lim >= 32;
    let have_vex16 = !wide_probed;

    wide_dispatch = offset;
    var not_avx512 = 0;
    var small_lt64 = 0;
    if have_zmm {
        append("\x41\x80\x7f\x31\x00");  // cmp byte ptr [r15+49], 0
        not_avx512 = branch(CC_EQ, 0);
        memory(0x8d, AX, SI, 64);
        pair(0x39, AX, DX);
        small_lt64 = branch(7, 0);

        if !compare_data {
            broadcast_zmm_key(key, 0);
        }
        if paired {
            broadcast_zmm_key(key2, 2);
        }
        // Lead 64-byte block addresses [rdi+rsi+8] directly, deferring pointer setup.
        search_zmm_indexed(compare_data, paired, equal);
        emit_zmm_test(resume, true);
        if lim == 64 {
            mov(SI, DX);
            wide_idx_miss = branch(ALWAYS, wide_idx_miss);
        } else {
            immediate_op(0, SI, 64);
            pair(0x39, SI, DX);
            wide_idx_miss = branch(CC_EQ, wide_idx_miss);
            if lim > 64 && lim <= 128 {
                memory(0x8d, SI, DX, -64);
                search_zmm_indexed(compare_data, paired, equal);
                emit_zmm_test(resume, true);
                mov(SI, DX);
                wide_idx_miss = branch(ALWAYS, wide_idx_miss);
            } else {
                if compare_data || paired {
                    pair(0x29, CX, DI);
                }
                immediate_op(0, DI, 8);
                pair(0x01, SI, DI);
                pair(0x01, DX, DI);

                var zmm_low = 0;
                var zmm_high = 0;
                if lim < 0 || lim >= 320 {
                    // Align forward into the 256-byte ZMM loop; start < ((start+64) & -64) <= start+64.
                    memory(0x8d, AX, SI, 256);
                    pair(0x39, AX, DX);
                    let zmm_short = branch(7, 0);
                    immediate_op(4, SI, -64);
                    immediate_op(5, DX, 256);
                    align_loop(32);
                    let zmm_body = offset;
                    search_zmm_block(compare_data, paired, equal, 1);
                    search_zmm_block(compare_data, paired, equal, 2);
                    search_zmm_block(compare_data, paired, equal, 3);
                    search_zmm_block(compare_data, paired, equal, 4);
                    append("\xc4\xe1\xf8\x98\xca");  // kortestq k1, k2
                    if resume {
                        zmm_low = branch(CC_NE, 0);
                    } else {
                        wide_vzu_hit = branch(CC_NE, wide_vzu_hit);
                    }
                    append("\xc4\xe1\xf8\x98\xdc");  // kortestq k3, k4
                    if resume {
                        zmm_high = branch(CC_NE, 0);
                    } else {
                        wide_vzu_hit = branch(CC_NE, wide_vzu_hit);
                    }
                    immediate_op(0, SI, 256);
                    pair(0x39, SI, DX);
                    search_back(6, zmm_body);
                    immediate_op(0, DX, 256);
                    pair(0x39, SI, DX);
                    wide_ptr_miss = branch(CC_EQ, wide_ptr_miss);
                    resolve(zmm_short, offset);
                }

                // 64-byte tail for 65..319-byte spans and <256-byte remainders.
                immediate_op(5, DX, 64);
                let zmm_tail = offset;
                pair(0x39, SI, DX);
                cmov(SI, DX, 7);
                let zmm_tail_body = offset;
                search_zmm_block(compare_data, paired, equal, 1);
                emit_zmm_test(resume, !resume);
                immediate_op(0, SI, 64);
                pair(0x39, SI, DX);
                search_back(6, zmm_tail_body);
                memory(0x8d, AX, DX, 64);
                pair(0x39, SI, AX);
                search_back(2, zmm_tail);
                immediate_op(0, DX, 64);
                wide_ptr_miss = branch(ALWAYS, wide_ptr_miss);

                if zmm_low != 0 {
                    resolve(zmm_high, offset);
                    immediate_op(0, SI, 128);
                    append("\xc4\xe1\xfb\x93\xc3");  // kmovq rax, k3
                    append("\xc4\xe1\xfb\x93\xd4");  // kmovq rdx, k4
                    let zmm_pick = branch(ALWAYS, 0);
                    resolve(zmm_low, offset);
                    append("\xc4\xe1\xfb\x93\xc1");  // kmovq rax, k1
                    append("\xc4\xe1\xfb\x93\xd2");  // kmovq rdx, k2
                    resolve(zmm_pick, offset);
                    memory(0x8d, CX, SI, 64);
                    pair(0x85, AX, AX);
                    cmov(AX, DX, CC_EQ);
                    cmov(SI, CX, CC_EQ);
                    wide_ptr_hit = branch(ALWAYS, wide_ptr_hit);
                }
            }
        }
    }

    // AVX2 dispatch (--avx2, AVX2-only CPUs, or <64-byte spans on AVX-512).
    // Comparing [r15+48] against 1 leaves ZF=1 iff SSE2-only so not_avx2 falls
    // straight into SSE2 without reloading [r15+48] or taking a third branch.
    resolve(not_avx512, offset);
    append("\x41\x80\x7f\x30\x01");  // cmp byte ptr [r15+48], 1
    let not_avx2 = branch(6, 0);  // jbe not_avx2 (0=unprobed, 1=SSE2; 2=AVX2+)

    resolve(small_lt64, offset);
    var small_lt32 = 0;
    if have_ymm {
        memory(0x8d, AX, SI, 32);
        pair(0x39, AX, DX);
        small_lt32 = branch(7, 0);
        if !compare_data {
            broadcast_ymm_key(key, 0);
        }
        if paired {
            broadcast_ymm_key(key2, 2);
        }
        // Lead 32-byte block addresses [rdi+rsi+8] directly, deferring pointer setup.
        search_ymm_indexed(compare_data, paired);
        test_ymm_reg(1, equal);
        wide_vzu_hit = branch(CC_NE, wide_vzu_hit);
        if lim == 32 {
            mov(SI, DX);
            wide_idx_miss = branch(ALWAYS, wide_idx_miss);
        } else {
            immediate_op(0, SI, 32);
            pair(0x39, SI, DX);
            wide_idx_miss = branch(CC_EQ, wide_idx_miss);
            if lim > 32 && lim <= 64 {
                memory(0x8d, SI, DX, -32);
                search_ymm_indexed(compare_data, paired);
                test_ymm_reg(1, equal);
                wide_vzu_hit = branch(CC_NE, wide_vzu_hit);
                mov(SI, DX);
                wide_idx_miss = branch(ALWAYS, wide_idx_miss);
            } else {
                if compare_data || paired {
                    pair(0x29, CX, DI);
                }
                immediate_op(0, DI, 8);
                pair(0x01, SI, DI);
                pair(0x01, DX, DI);

                var ymm_low = 0;
                var ymm_high = 0;
                if lim < 0 || lim >= 160 {
                    // Align forward into the 128-byte AVX2 loop (two 64-byte combined checks).
                    memory(0x8d, AX, SI, 128);
                    pair(0x39, AX, DX);
                    let ymm_short = branch(7, 0);
                    immediate_op(4, SI, -32);
                    immediate_op(5, DX, 128);
                    align_loop(32);
                    let ymm_body = offset;
                    let combine = if equal { 0xeb } else { 0xdb };
                    search_ymm_lanes(compare_data, paired, 1, 0);
                    search_ymm_lanes(compare_data, paired, 4, 32);
                    vex(1, combine, 7, 1, 4);
                    test_ymm_reg(7, equal);
                    if resume {
                        ymm_low = branch(CC_NE, 0);
                    } else {
                        wide_vzu_hit = branch(CC_NE, wide_vzu_hit);
                    }
                    search_ymm_lanes(compare_data, paired, 5, 64);
                    search_ymm_lanes(compare_data, paired, 6, 96);
                    vex(1, combine, 8, 5, 6);
                    test_ymm_reg(8, equal);
                    if resume {
                        ymm_high = branch(CC_NE, 0);
                    } else {
                        wide_vzu_hit = branch(CC_NE, wide_vzu_hit);
                    }
                    immediate_op(0, SI, 128);
                    pair(0x39, SI, DX);
                    search_back(6, ymm_body);
                    immediate_op(0, DX, 128);
                    pair(0x39, SI, DX);
                    wide_ptr_miss = branch(CC_EQ, wide_ptr_miss);
                    resolve(ymm_short, offset);
                }

                // 32-byte tail for 33..159-byte spans and <128-byte remainders.
                immediate_op(5, DX, 32);
                let ymm_tail = offset;
                pair(0x39, SI, DX);
                cmov(SI, DX, 7);
                let ymm_tail_body = offset;
                search_ymm_lanes(compare_data, paired, 1, 0);
                test_ymm_reg(1, equal);
                if resume {
                    wide_ptr_hit = branch(CC_NE, wide_ptr_hit);
                } else {
                    wide_vzu_hit = branch(CC_NE, wide_vzu_hit);
                }
                immediate_op(0, SI, 32);
                pair(0x39, SI, DX);
                search_back(6, ymm_tail_body);
                memory(0x8d, AX, DX, 32);
                pair(0x39, SI, AX);
                search_back(2, ymm_tail);
                immediate_op(0, DX, 32);
                wide_ptr_miss = branch(ALWAYS, wide_ptr_miss);

                if ymm_low != 0 {
                    resolve(ymm_high, offset);
                    immediate_op(0, SI, 64);
                    emit_ymm_pair_masks(5, 6, equal);
                    let ymm_pick = branch(ALWAYS, 0);
                    resolve(ymm_low, offset);
                    emit_ymm_pair_masks(1, 4, equal);
                    resolve(ymm_pick, offset);
                    memory(0x8d, CX, SI, 32);
                    append("\x85\xc0");
                    cmov(AX, DX, CC_EQ);
                    cmov(SI, CX, CC_EQ);
                    wide_ptr_hit = branch(ALWAYS, wide_ptr_hit);
                }
            }
        }
    }

    // Straight-line 128-bit VEX for 16..31-byte spans (never dirties upper YMM state).
    if have_vex16 {
        resolve(small_lt32, offset);
        if !compare_data {
            broadcast_vex128_key(key, 0);
        }
        if paired {
            broadcast_vex128_key(key2, 2);
        }
        search_vex128_block(compare_data, paired);
        test_xmm_mask(equal);
        wide_idx_hit = branch(CC_NE, wide_idx_hit);
        if lim == 16 {
            mov(SI, DX);
            wide_done = branch(ALWAYS, wide_done);
        } else {
            immediate_op(0, SI, 16);
            pair(0x39, SI, DX);
            wide_done = branch(CC_EQ, wide_done);
            memory(0x8d, SI, DX, -16);
            search_vex128_block(compare_data, paired);
            test_xmm_mask(equal);
            wide_idx_hit = branch(CC_NE, wide_idx_hit);
            mov(SI, DX);
            wide_done = branch(ALWAYS, wide_done);
        }
    }

    // Cold runtime CPU probe on first entry when [r15+48] == 0.
    // ZF survives `jbe not_avx2`: ZF=1 iff [r15+48] == 1 (SSE2-only), which
    // falls straight through into the SSE2 path with no second taken branch.
    resolve(not_avx2, offset);
    wide_probe = branch(CC_NE, 0);
    if !have_vex16 {
        resolve(small_lt32, offset);
    }
}
