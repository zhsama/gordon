// The AArch64 direct emitters use the same dependency and width analysis as
// x86-64. Keep v8..v15 untouched across all three ABIs, reserve v28..v30
// for temporaries and retain the canonical NaN in v31 when needed.
var neon_base: buf = buf(LANE_LIMIT);

fn neon_float(i: i64, dst: i64, a: i64, b: i64) {
    let op = lane_op[i];
    var code = 0x4e60d400;
    if op == '-' {
        code = 0x4ee0d400;
    } else if op == '*' {
        code = 0x6e60dc00;
    } else if op == '/' {
        code = 0x6e60fc00;
    } else if op == B_SQRT {
        code = 0x6ee1f800;
    } else {
        assert(op == '+');
    }
    emit32(code | (b << 16) | (a << 5) | dst);
    if lane_normalize[i] != 0 {
        emit32(0x4e60e41e | (dst << 16) | (dst << 5));  // fcmeq v30.2d, dst, dst
        emit32(0x6efe1fe0 | dst);  // bif dst.16b, v31.16b, v30.16b
    }
}

fn neon_init(i: i64, width: i64) {
    let reg = lane_reg[i];
    if lane_op[i] == LANE_INDEX {
        a64_move(0, 2);
        neon_indices(reg);
        return;
    }
    if lane_op[i] == LANE_LOCAL {
        asm_read(lane_arg[i], 0);
    } else if lane_op[i] == LANE_STEP {
        a64_imm(0, width);
    } else {
        a64_imm(0, lane_arg[i]);
    }
    neon_splat(reg);
}

fn neon_emit(i: i64) {
    let op = lane_op[i];
    let dst = lane_reg[i];
    let a = lane_reg[lane_a[i]];
    let b = lane_reg[lane_b[i]];
    let arg = lane_arg[i];
    if op == LANE_READ || op == LANE_WRITE {
        let size = element_size(ty[arg]);
        if neon_base[i] == 0 {
            asm_read(arg, 0);
            a64_offset(0, 0, 8);
        }
        a64_index_address(neon_base[i], 2, size);
        if op == LANE_READ {
            neon_load(dst, size);
        } else {
            neon_store(a, size);
        }
    } else if lane_type == F64 && op != '^' {
        neon_float(i, dst, a, b);
    } else if op == LANE_ADD {
        neon_accumulate(lane_reg[lane_acc], a);
    } else if op == T_SHL || op == T_SHR || op == LANE_LSR {
        neon_shift(op, dst, a, arg);
    } else if op == LANE_TERN {
        neon_tern(dst, a, b, lane_reg[lane_c[i]], arg);
    } else {
        neon_binary(op, dst, a, b);
    }
}

// x2 is the first unprocessed index. Check every extent before any store
// and fall back at the original cursor if even one check fails. Use x5..x7
// to keep the first three payload bases out of the loop.
fn neon_guard(skip: i64) {
    var base = 5;
    var i = 1;
    while i <= lane_count {
        let op = lane_op[i];
        if op != LANE_WRITE && op != LANE_ADD && lane_reg[i] >= 8 {
            lane_reg[i] = lane_reg[i] + 8;
        }
        if op == LANE_READ || op == LANE_WRITE {
            let first = first_lane_access(i);
            if first == i {
                asm_read(lane_arg[i], 0);
                a64_mem(true, 1, 0, 0);
                asm_unless(T_GE, 1, 3, skip);
                neon_base[i] = 0;
                if base < 8 {
                    a64_offset(base, 0, 8);
                    neon_base[i] = base;
                    base = base + 1;
                }
            } else {
                neon_base[i] = neon_base[first];
            }
        }
        i = i + 1;
    }
}

fn neon_prefix(loop: i64) {
    let skip = asm_label();
    let test = left[loop];
    asm_atom(left[test], 2);
    asm_unless(T_GE, 2, ASM_ZERO, skip);
    asm_atom(right[test], 3);
    asm_unless('>', 3, 2, skip);
    emit32(0xcb020064);  // sub x4, x3, x2
    asm_unless_constant(T_GE, 4, 16, skip);
    neon_guard(skip);

    // Round the trip count down, preserving the starting alignment.
    let width = if lane_dwords { 4 } else { 2 };
    emit32(if lane_dwords { 0x927ef484 } else { 0x927ff884 });
    emit32(0x8b040044);  // add x4, x2, x4
    var i = 1;
    while i <= lane_count {
        if lane_op[i] <= LANE_ACC {
            neon_init(i, width);
        }
        i = i + 1;
    }
    if lane_type == F64 && lane_nan_mask() {
        a64_imm(0, 0x7ff8000000000000);
        neon_splat(31);
    }

    let start = offset;
    i = 1;
    while i <= lane_count {
        if lane_op[i] > LANE_ACC {
            neon_emit(i);
        }
        i = i + 1;
    }
    if lane_index != 0 {
        let index = lane_reg[lane_index];
        neon_binary('+', index, index, lane_reg[lane_step]);
    }
    a64_offset(2, 2, width);
    // The fixed lane plan caps this backedge well inside B.cond's range.
    a64_patch_branch(a64_branch('<', 2, 4), start);
    if lane_sum != 0 {
        neon_sum(lane_reg[lane_acc]);
        asm_read(lane_sum, 1);
        emit32(0x8b010000);
        asm_write(lane_sum, 0);
    }
    asm_write(binding[left[test]], 2);
    asm_place(skip);
}
