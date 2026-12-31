fn lane_init(i: i64, width: i64, wide: bool) {
    let dst = lane_reg[i];
    let op = lane_op[i];
    if op == LANE_INDEX {
        if wide && lane_dwords {
            z32_indices(dst);
        } else if lane_dwords {
            y32_indices(dst);
        } else if wide {
            zlane_indices(dst);
        } else {
            ylane_indices(dst);
        }
        return;
    }
    if op == LANE_LOCAL {
        read_value(lane_arg[i], AX);
    } else if op == LANE_STEP {
        imm(AX, width);
    } else {
        imm(AX, lane_arg[i]);
    }
    if wide && lane_dwords {
        z32_splat(dst);
    } else if lane_dwords {
        y32_splat(dst);
    } else if wide {
        zlane_splat(dst);
    } else {
        ylane_splat(dst);
    }
}

fn lane_binary(wide: bool, op: i64, dst: i64, a: i64, b: i64) {
    if wide && lane_dwords {
        z32_binary(op, dst, a, b);
    } else if lane_dwords {
        y32_binary(op, dst, a, b);
    } else if wide {
        zlane_binary(op, dst, a, b);
    } else {
        ylane_binary(op, dst, a, b);
    }
}

fn lane_emit(i: i64, wide: bool) {
    let op = lane_op[i];
    let dst = lane_reg[i];
    let a = lane_reg[lane_a[i]];
    let arg = lane_arg[i];
    if op == LANE_READ || op == LANE_WRITE {
        let width = storage_width(ty[arg]);
        read_value(arg, AX);
        if op == LANE_READ {
            if wide && lane_dwords {
                z32_load(dst, width);
            } else if lane_dwords {
                y32_load(dst, width);
            } else if wide {
                zlane_load(dst, width);
            } else {
                ylane_load(dst, width);
            }
        } else if wide && lane_dwords {
            z32_store(a, width);
        } else if lane_dwords {
            y32_store(a, width);
        } else if wide {
            zlane_store(a, width);
        } else {
            ylane_store(a, width);
        }
    } else if lane_type == F64 && op != '^' {
        lane_float_op(i, wide);
    } else if op == LANE_ADD {
        let acc = lane_reg[lane_acc];
        if wide && lane_dwords {
            z32_accumulate(acc, a);
        } else if lane_dwords {
            y32_accumulate(acc, a);
        } else {
            lane_binary(wide, '+', acc, acc, a);
        }
    } else if op == T_SHL || op == T_SHR || op == LANE_LSR {
        if wide && lane_dwords {
            z32_shift(op, dst, a, arg);
        } else if lane_dwords {
            y32_shift(op, dst, a, arg);
        } else if wide {
            zlane_shift(op, dst, a, arg);
        } else {
            ylane_shift(op, dst, a, arg);
        }
    } else if op == LANE_TERN {
        let b = lane_reg[lane_b[i]];
        let c = lane_reg[lane_c[i]];
        if wide {
            zlane_tern(dst, a, b, c, arg);
        } else {
            ylane_tern(dst, a, b, c, arg);
        }
    } else {
        lane_binary(wide, op, dst, a, lane_reg[lane_b[i]]);
    }
}

// SI is the first unprocessed index and DI initially holds the trip count.
// Round the count, not the endpoint, to support unaligned subranges.
fn lane_body(wide: bool) {
    let width = (if wide { 8 } else { 4 }) << bit(lane_dwords);
    immediate_op(4, DI, -width);
    pair(0x01, DI, SI);
    var i = 1;
    while i <= lane_count {
        if lane_op[i] <= LANE_ACC {
            lane_init(i, width, wide);
        }
        i = i + 1;
    }
    if lane_type == F64 {
        lane_float_init(wide);
    }
    let start = offset;
    i = 1;
    while i <= lane_count {
        if lane_op[i] > LANE_ACC {
            lane_emit(i, wide);
        }
        i = i + 1;
    }
    if lane_index != 0 {
        let index = lane_reg[lane_index];
        lane_binary(wide, '+', index, index, lane_reg[lane_step]);
    }
    immediate_op(0, SI, width);
    pair(0x39, SI, DI);
    resolve(branch(CC_LT, 0), start);
    if lane_sum != 0 {
        if wide {
            zlane_sum(lane_reg[lane_acc]);
        } else {
            ylane_sum(lane_reg[lane_acc]);
        }
    }
}

fn x86_lanes(loop: i64) -> i64 {
    if sse2_only || histogram_call != 0 {
        return 0;
    }
    return prepare_lanes(loop, if avx2_limit { 14 } else { 30 });
}

fn lane_prefix(loop: i64, count: i64) -> bool {
    if count == 0 {
        return false;
    }
    let narrow = count <= 14;
    let test = left[loop];
    atom(left[test], SI);
    pair(0x85, SI, SI);
    var skip = branch(CC_LT, 0);
    atom(right[test], DX);
    mov(DI, DX);
    pair(0x29, DI, SI);
    skip = branch(CC_LE, skip);
    immediate_op(7, DI, if lane_dwords { 16 } else { 8 });
    skip = branch(CC_LT, skip);
    // A failing guard returns to iteration zero of the original loop, so
    // bounds traps and any earlier stores still occur in language order.
    var i = 1;
    while i <= lane_count {
        if (lane_op[i] == LANE_READ || lane_op[i] == LANE_WRITE) && first_lane_access(i) == i {
            read_value(lane_arg[i], AX);
            memory(0x3b, DX, AX, 0);
            skip = branch(7, skip);
        }
        i = i + 1;
    }
    byte(0xe8);
    runtime_ref(RT_AVX2);
    skip = branch(CC_NE, skip);
    var done = 0;
    if !avx2_limit {
        append("\x41\x80\x7f\x35\x00");  // ZMM state, AVX-512F/BW/DQ
        var fallback = 0;
        if narrow {
            fallback = branch(CC_EQ, 0);
        } else {
            skip = branch(CC_EQ, skip);
        }
        lane_body(true);
        if narrow {
            done = branch(ALWAYS, 0);
            resolve(fallback, offset);
        }
    }
    if narrow {
        lane_body(false);
    }
    resolve(done, offset);
    append("\xc5\xf8\x77");
    if lane_sum != 0 {
        accumulate(lane_sum, AX);
    }
    save_value(binding[left[test]], SI);
    resolve(skip, offset);
    return true;
}
