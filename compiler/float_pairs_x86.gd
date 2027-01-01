// Arithmetic temporaries occupy the low registers. Each promoted array
// occupies one ZMM register immediately above them. Keep as many shuffle
// indices live across steps as fit below ZMM28..31 (scratch).
var pair_constants: vec = vec(28);
var pair_next: i64 = 0;

fn zpair_indices(dst: i64, bits: i64) {
    imm(AX, bits);
    append("\x62\x61\xfd\x08\x6e\xf0");
    z32_reg(2, 0x32, dst, 0, 30);  // VPMOVZXBQ
}

fn zpair_lookup(bits: i64, scratch: i64) -> i64 {
    var i = pair_peak + pair_count;
    while i < pair_next {
        if pair_constants[i] == bits {
            return i;
        }
        i = i + 1;
    }
    if scratch != 0 {
        zpair_indices(scratch, bits);
    } else if i < 28 {
        pair_constants[i] = bits;
        pair_next = i + 1;
        zpair_indices(i, bits);
    }
    return scratch;
}

fn zpair_array(i: i64, store_array: bool) {
    let reg = pair_peak + i - 1;
    read_value(pair_array[i], AX);
    zlane_prefix(1, 0xfe, reg, 0, 0);
    image[offset - 1] = if store_array { 0x4f } else { 0xcf };  // K7, zero unused lanes on load
    byte(if store_array { 0x7f } else { 0x6f });
    byte(0x80 | ((reg & 7) << 3));
    emit32(8);
}

fn zpair_mask(k: i64, mask: i64) {
    imm(AX, mask);
    append("\xc5\xf8\x92");
    byte(0xc0 | (k << 3));
}

fn zpair_term(index: i64) -> i64 {
    let src = lane_reg[pair_terms[index]];
    if pair_sign[index] == 0 {
        return src;
    }
    // a - b and a + (-b) agree on signed zeros. Arithmetic NaNs are
    // canonicalized on writeback before any observer can inspect them.
    let dst = 28 + (index & 1);
    zlane_reg(1, 0x57, dst, src, 31);
    return dst;
}

fn zpair_compute(lhs: i64, rhs: i64, end: i64) {
    var i = 1;
    while i < end {
        if lane_op[i] == LANE_READ {
            let key = lane_arg[i];
            let index = if (key & 1) == 0 { lhs } else { rhs };
            zlane_reg(2, 0x16, lane_reg[i], index, pair_peak + (key >> 1) - 1);
        } else if lane_op[i] > LANE_ADD {
            pair_math(i, true);
        }
        i = i + 1;
    }
}

fn zpair_gather(dst: i64, component: i64, rank: i64, perm: i64) {
    let first = 31 - component;
    if rank == 0 {
        zlane_reg(1, 0xc6, dst, first, first);  // VSHUFPD
        byte(0xa8);
    } else if (pair_order[rank] & 0x0808080808080808) == 0 {
        zlane_reg(2, 0x16, dst, perm, first);
    } else {
        zlane_reg(1, 0x6f, dst, 0, perm);
        zlane_reg(2, 0x77, dst, first, lane_reg[pair_delta[component]]);
    }
}

fn zpair_weighted(count: i64) -> i64 {
    pair_rank_indices();
    let inputs = pair_peak + pair_count;
    let weights = inputs + 4;
    let indices = weights + pair_size - 2;
    let tmp = pair_factors[pair_size - 1];
    var i = 0;
    while i < 4 {
        zpair_indices(inputs + i, pair_shuffle[i]);
        i = i + 1;
    }
    var r = 0;
    while r < pair_size - 1 {
        var other = 0;
        var negate = 0;
        i = 0;
        while i < pair_size {
            let side = bit(i > r);
            other = other | ((r + 1 - side) << (8 * i));
            negate = negate | (pair_sign[2 * pair_dest[0] + side] << i);
            i = i + 1;
        }
        let weight = weights + r;
        zpair_indices(weight, other);
        zlane_reg(2, 0x16, weight, weight, pair_peak + pair_weight - 1);
        // Flipping a factor's sign negates the product even for underflow
        // to signed zero. NaNs are normalized after the counted loop.
        if negate != 0 {
            zpair_mask(1, negate);
            zlane_reg(1, 0x57, weight, weight, 31);
            image[offset - 3] = image[offset - 3] | 1;
        }
        if r != 0 {
            zpair_indices(indices + r, pair_order[r]);
        }
        r = r + 1;
    }
    let start = offset;
    pair_width = 8;
    let scale = lane_reg[pair_scale];
    lane_reg[pair_scale] = 31 - pair_components;
    zpair_compute(inputs, inputs + 1, pair_scale + 1);
    lane_reg[pair_scale] = scale;
    i = 0;
    while i < pair_components {
        zlane_reg(1, 0x6f, 31 - i, 0, lane_reg[pair_delta[i]]);
        i = i + 1;
    }
    pair_width = count - 8;
    zpair_compute(inputs + 2, inputs + 3, pair_scale + 1);
    r = 0;
    while r < pair_size - 1 {
        zpair_gather(pair_factors[r], pair_components, r, indices + r);
        r = r + 1;
    }
    r = 0;
    while r < pair_size - 1 {
        let factor = pair_factors[r];
        fp_op(true, '*', factor, weights + r, factor);
        r = r + 1;
    }
    r = 0;
    while r < pair_size - 1 {
        let factor = pair_factors[r];
        i = 0;
        while i < pair_components {
            let dst = pair_peak + pair_dest[i] - 1;
            zpair_gather(tmp, i, r, indices + r);
            fp_op(true, '*', tmp, tmp, factor);
            fp_op(true, '+', dst, dst, tmp);
            i = i + 1;
        }
        r = r + 1;
    }
    return start;
}

fn zpair_tile() {
    let lhs = zpair_lookup(pair_indices[0], 28);
    let rhs = zpair_lookup(pair_indices[1], 29);
    zpair_compute(lhs, rhs, pair_end);
    var i = 1;
    var r = 0;
    while r < pair_ranks {
        if pair_masks[r] != (1 << pair_size) - 1 {
            zpair_mask(r + 1, pair_masks[r]);
        }
        r = r + 1;
    }
    i = 1;
    while i <= pair_count {
        if (pair_outputs & (1 << i)) != 0 {
            let dest = pair_peak + i - 1;
            let a = zpair_term(2 * i);
            let b = zpair_term(2 * i + 1);
            r = 0;
            while r < pair_ranks {
                let perm = zpair_lookup(pair_order[r], 30);
                if perm != 30 {
                    zlane_reg(1, 0x6f, 30, 0, perm);
                }
                zlane_reg(2, 0x77, 30, a, b);  // VPERMI2PD
                fp_op(true, '+', dest, dest, 30);
                if pair_masks[r] != (1 << pair_size) - 1 {
                    image[offset - 3] = image[offset - 3] | (r + 1);
                }
                r = r + 1;
            }
        }
        i = i + 1;
    }
}

fn zpair_sweep(count: i64) -> i64 {
    pair_next = pair_peak + pair_count;
    var base = 0;
    while base < count {
        pair_tile(base, 8);
        zpair_lookup(pair_indices[0], 0);
        zpair_lookup(pair_indices[1], 0);
        var r = 0;
        while r < pair_ranks {
            zpair_lookup(pair_order[r], 0);
            r = r + 1;
        }
        base = base + 8;
    }
    let start = offset;
    base = 0;
    while base < count {
        pair_tile(base, 8);
        zpair_tile();
        base = base + 8;
    }
    return start;
}

fn zpair_loop(repeat: i64) {
    let count = pair_size * (pair_size - 1) / 2;
    var i = 1;
    while i <= lane_count {
        if lane_op[i] <= LANE_ACC {
            lane_init(i, 8, true);
        }
        i = i + 1;
    }
    zpair_mask(7, (1 << pair_size) - 1);
    i = 1;
    while i <= pair_count {
        zpair_array(i, false);
        i = i + 1;
    }
    imm(AX, 0x8000000000000000);
    zlane_splat(31);
    let start = if shared_pair_scale() { zpair_weighted(count) } else { zpair_sweep(count) };
    i = point_start;
    while i <= lane_count {
        let op = lane_op[i];
        if op == LANE_READ {
            lane_reg[i] = pair_peak + (lane_arg[i] >> 1) - 1;
        } else if op > LANE_ADD {
            if i < lane_count && lane_op[i + 1] == LANE_WRITE {
                lane_reg[i] = pair_peak + lane_arg[i + 1] - 1;
            }
            fp_value(i, true);
        }
        i = i + 1;
    }
    immediate_op(0, SI, 1);
    pair(0x39, SI, DI);
    resolve(branch(repeat, 0), start);
    imm(AX, 0x7ff8000000000000);
    zlane_splat(31);
    i = 1;
    while i <= pair_count {
        if (pair_dirty & (1 << i)) != 0 {
            let reg = pair_peak + i - 1;
            zlane_reg(1, 0xc2, 1, reg, reg);
            byte(3);
            zlane_reg(1, 0x6f, reg, 0, 31);
            image[offset - 3] = image[offset - 3] | 1;
            zpair_array(i, true);
        }
        i = i + 1;
    }
}

// AVX2 tiles use two overlapping four-element windows. Each permutation
// stays inside the allocation, including for lengths five and six.
fn ypair_window(dst: i64, start: i64, perm: i64) {
    byte(0xc4);
    byte(0xe3 ^ ((dst & 8) << 4));
    append("\xfd\x00");
    byte(0x40 | ((dst & 7) << 3));
    byte(8 + start * 8);
    byte(perm);
}

fn ypair_read(dst: i64, key: i64) {
    let packed_indices = pair_indices[key & 1];
    var lo = 0;
    var hi = 0;
    var mask = 0;
    var i = 0;
    while i < pair_width {
        let index = (packed_indices >> (8 * i)) & 7;
        if index < 4 {
            lo = lo | (index << (2 * i));
        } else {
            hi = hi | ((index - (pair_size - 4)) << (2 * i));
            mask = mask | (1 << i);
        }
        i = i + 1;
    }
    read_value(pair_array[key >> 1], AX);
    ypair_window(dst, 0, lo);
    if mask != 0 {
        ypair_window(14, pair_size - 4, hi);
        vex(3, 0x0d, dst, dst, 14);
        byte(mask);
    }
}

fn ypair_spill(src: i64, disp: i64) {
    byte(0xc5);
    byte(0xfd ^ ((src & 8) << 4));
    byte(0x11);
    byte(0x44 | ((src & 7) << 3));
    byte(0x24);
    byte(disp);
}

// Replay a vertex's ordered contributions from the two stack vectors.
// The enclosing loop has no possible observer until final writeback.
fn ypair_tile() {
    var i = 1;
    while i < pair_end {
        if lane_op[i] == LANE_READ {
            ypair_read(lane_reg[i], lane_arg[i]);
        } else if lane_op[i] > LANE_ADD {
            pair_math(i, false);
        }
        i = i + 1;
    }
    i = 1;
    while i <= pair_count {
        if (pair_outputs & (1 << i)) != 0 {
            read_value(pair_array[i], AX);
            ypair_spill(lane_reg[pair_terms[2 * i]], 0);
            ypair_spill(lane_reg[pair_terms[2 * i + 1]], 32);
            var v = 0;
            while v < pair_size {
                if pair_degree[v] > 0 {
                    append("\xc5\x7b\x10\x70");
                    byte(8 + v * 8);
                    var r = 0;
                    while r < pair_degree[v] {
                        let sel = (pair_order[r] >> (8 * v)) & 15;
                        let side = sel >> 3;
                        append("\xc5\x0b");
                        byte(if pair_sign[2 * i + side] == 0 { 0x58 } else { 0x5c });
                        append("\x74\x24");
                        byte(32 * side + 8 * (sel & 7));
                        r = r + 1;
                    }
                    append("\xc5\x7b\x11\x70");
                    byte(8 + v * 8);
                }
                v = v + 1;
            }
        }
        i = i + 1;
    }
}

fn ypair_mask(base: i64) {
    imm(AX, (1 << ((pair_size - base) * 8)) - 1);
    append("\xc4\x61\xf9\x6e\xf0");
    vex(2, 0x22, 14, 0, 14);  // VPMOVSXBQ
}

fn ypair_array(i: i64, base: i64, reg: i64, writing: bool) {
    read_value(pair_array[i], AX);
    byte(0xc4);
    byte(0xe2 ^ ((reg & 8) << 4));
    byte(0x0d);
    byte(if writing { 0x2f } else { 0x2d });  // VMASKMOVPD
    byte(0x40 | ((reg & 7) << 3));
    byte(8 + base * 8);
}

fn ypair_loop(repeat: i64) {
    immediate_op(5, SP, 64);
    var i = 1;
    while i <= lane_count {
        if lane_op[i] <= LANE_ACC {
            lane_init(i, 4, false);
        }
        i = i + 1;
    }
    let start = offset;
    var base = 0;
    while base < pair_size * (pair_size - 1) / 2 {
        pair_tile(base, 4);
        ypair_tile();
        base = base + 4;
    }
    base = 0;
    while base < pair_size {
        ypair_mask(base);
        i = point_start;
        while i <= lane_count {
            let op = lane_op[i];
            if op == LANE_READ {
                ypair_array(lane_arg[i] >> 1, base, lane_reg[i], false);
            } else if op == LANE_WRITE {
                ypair_array(lane_arg[i], base, lane_reg[lane_a[i]], true);
            } else if op > LANE_ADD {
                fp_value(i, false);
            }
            i = i + 1;
        }
        base = base + 4;
    }
    immediate_op(0, SI, 1);
    pair(0x39, SI, DI);
    resolve(branch(repeat, 0), start);
    immediate_op(0, SP, 64);
    imm(AX, 0x7ff8000000000000);
    ylane_splat(15);
    base = 0;
    while base < pair_size {
        ypair_mask(base);
        i = 1;
        while i <= pair_count {
            if (pair_dirty & (1 << i)) != 0 {
                ypair_array(i, base, 0, false);
                vex(1, 0xc2, 13, 0, 0);
                byte(3);
                vex(3, 0x4b, 0, 0, 15);
                byte(0xd0);
                ypair_array(i, base, 0, true);
            }
            i = i + 1;
        }
        base = base + 4;
    }
}
