// Mixed integer and binary64 expressions use the lane allocator, with one
// scalar accumulator in XMM0. The only permitted effects are checked reads
// at the induction variable. Helpers must be total, nonrecursive leaves.
fn fp_begin(item: i64, sum: i64) {
    lane_type = F64;
    lane_dwords = false;
    lane_item = item;
    lane_sum = sum;
    lane_count = 0;
    lane_names = 0;
    lane_index = 0;
}

fn fp_bind(d: i64, v: i64) -> bool {
    if v == 0 || lane_names == LANE_LIMIT {
        return false;
    }
    lane_name[lane_names] = d;
    lane_value[lane_names] = v;
    lane_names = lane_names + 1;
    return true;
}

fn fp_helper(call: i64) -> i64 {
    let f = binding[call];
    if tag[f] != D_FN || extra[f] != 0 {
        return 0;
    }
    let mark = lane_names;
    var arg = left[call];
    var param = left[f];
    while arg != 0 {
        if !fp_bind(param, fp_expr(arg, false)) {
            return 0;
        }
        arg = link[arg];
        param = link[param];
    }
    var s = right[f];
    while tag[s] == S_LET {
        if !fp_bind(s, fp_expr(left[s], false)) {
            return 0;
        }
        s = link[s];
    }
    if tag[s] != S_RETURN || link[s] != 0 {
        return 0;
    }
    let v = fp_expr(left[s], false);
    lane_names = mark;
    return v;
}

fn fp_expr(n: i64, outer: bool) -> i64 {
    if ty[n] != F64 && ty[n] != I64 {
        return 0;
    }
    let k = tag[n];
    let op = val[n];
    if k == E_INT || k == E_FLOAT {
        return lane_splat(LANE_LITERAL, op);
    }
    if k == E_NAME {
        return lane_ref(local_binding(n));
    }
    if k == E_INDEX && outer {
        let d = if fp_column == 0 { lane_data(n) } else { reduction_source(n, fp_column) };
        if d != 0 && ty[d] == VECF {
            return lane_node(LANE_READ, 0, 0, d);
        }
        return 0;
    }
    if k == E_CALL {
        if op == B_TO_F64 || op == B_SQRT {
            let x = fp_expr(left[n], outer);
            if x != 0 {
                return lane_node(op, x, 0, 0);
            }
        } else if outer && op >= USER_NAME {
            return fp_helper(n);
        }
        return 0;
    }
    if k != E_BINARY {
        return 0;
    }
    let a = fp_expr(left[n], outer);
    if a == 0 {
        return 0;
    }
    if (op == T_SHR || op == T_SHL) && tag[right[n]] == E_INT {
        return lane_node(op, a, 0, val[right[n]] & 63);
    }
    if op == '+' || op == '-' || op == '*' || (op == '/' && ty[n] == F64) {
        let b = fp_expr(right[n], outer);
        if b != 0 {
            return lane_node(op, a, b, ty[n]);
        }
    }
    return 0;
}

fn fp_dispatch(skip: i64) -> i64 {
    byte(0xe8);
    runtime_ref(RT_AVX2);
    return branch(CC_NE, skip);
}

fn fp_narrow(skip: i64) -> i64 {
    append("\x41\x80\x7f\x35\x00");  // OS state and AVX-512F/BW/DQ
    return branch(CC_EQ, skip);
}

fn fp_op(wide: bool, op: i64, dst: i64, a: i64, b: i64) {
    if wide {
        zlane_reg(1, float_opcode(op), dst, a, b);
    } else {
        vex(1, float_opcode(op), dst, a, b);
    }
}

// AVX2 lacks CVTQQ2PD. Form 2^52 + low and 2^84 + (high + 2^31)*2^32
// as bit patterns. The subtraction is exact, leaving only the final
// binary64 addition to round, including for i64::MIN and i64::MAX.
fn fp_convert_init() {
    imm(AX, 0x4330000000000000);
    ylane_splat(11);
    imm(AX, 0x4530000080000000);
    ylane_splat(12);
    imm(AX, 0x4530000080100000);
    ylane_splat(13);
}

fn fp_convert(wide: bool, dst: i64, a: i64) {
    if wide {
        zlane_reg(1, 0xe6, dst, 0, a);
        image[offset - 4] = 0xfe;  // VCVTQQ2PD
    } else {
        vex(1, 0x73, 2, 14, a);
        byte(32);
        vex(1, 0xef, 14, 14, 12);
        vex(1, 0x5c, 14, 14, 13);
        vex(3, 0x02, dst, a, 11);
        byte(0xaa);
        vex(1, 0x58, dst, dst, 14);
    }
}

fn fp_value(i: i64, wide: bool) {
    let op = lane_op[i];
    let dst = lane_reg[i];
    let a = lane_reg[lane_a[i]];
    let b = lane_reg[lane_b[i]];
    if op == B_TO_F64 {
        fp_convert(wide, dst, a);
    } else if op == B_SQRT {
        fp_op(wide, op, dst, 0, a);
    } else if op == T_SHL || op == T_SHR {
        if wide {
            zlane_shift(op, dst, a, lane_arg[i]);
        } else {
            ylane_shift(op, dst, a, lane_arg[i]);
        }
    } else if op == LANE_READ {
        lane_emit(i, wide);
    } else if lane_arg[i] == I64 {
        lane_binary(wide, op, dst, a, b);
    } else {
        fp_op(wide, op, dst, a, b);
    }
}

fn ordered_add(src: i64) {
    vex(1, 0x58, 0, 0, src);
    image[offset - 3] = 0x7b;  // VADDSD
}

// Do not sum a packed accumulator horizontally. Feed pairs into the
// original scalar dependency chain in increasing index order.
fn ordered_body(wide: bool, term: i64) {
    let width = if wide { 8 } else { 4 };
    immediate_op(4, DI, -width);
    pair(0x01, DI, SI);
    read_value(lane_sum, AX);
    float_operand(0, AX);
    var i = 2;
    var convert = false;
    while i <= lane_count {
        if lane_op[i] <= LANE_ACC {
            lane_init(i, width, wide);
        }
        convert = convert || lane_op[i] == B_TO_F64;
        i = i + 1;
    }
    if convert && !wide {
        fp_convert_init();
    }
    let start = offset;
    i = 2;
    while i <= lane_count {
        if lane_op[i] > LANE_ACC {
            fp_value(i, wide);
        }
        i = i + 1;
    }
    let src = lane_reg[term];
    var half = 0;
    while half < width / 2 {
        var pair_reg = src;
        if half != 0 {
            if wide {
                zlane_reg(3, 0x19, src, 0, 14);  // VEXTRACTF64X2
            } else {
                vex(3, 0x19, src, 0, 14);
            }
            byte(half);
            pair_reg = 14;
        }
        ordered_add(pair_reg);
        vex(1, 0x12, 15, pair_reg, pair_reg);
        image[offset - 3] = 0x78 ^ (pair_reg << 3);  // VMOVHLPS
        ordered_add(15);
        half = half + 1;
    }
    if lane_index != 0 {
        let index = lane_reg[lane_index];
        lane_binary(wide, '+', index, index, lane_reg[lane_step]);
    }
    immediate_op(0, SI, width);
    pair(0x39, SI, DI);
    resolve(branch(CC_LT, 0), start);
}

fn ordered_prefix(loop: i64) -> bool {
    let first = link[link[val[loop]]];
    var s = first;
    while tag[s] == S_LET {
        s = link[s];
    }
    let e = right[s];
    let sum = local_binding(left[s]);
    if tag[s] != S_SET || link[s] != 0 || tag[sum] != S_VAR || ty[sum] != F64 || tag[e] != E_BINARY || val[
        e
    ] != '+' || !refers(left[e], sum) {
        return false;
    }
    fp_begin(val[loop], sum);
    lane_acc = lane_node(LANE_ACC, 0, 0, 0);
    s = first;
    while tag[s] == S_LET {
        if !fp_bind(s, fp_expr(left[s], true)) {
            return false;
        }
        s = link[s];
    }
    let term = fp_expr(right[e], true);
    lane_last[term] = lane_count + 1;
    if term == 0 || lane_registers() > 11 {
        return false;
    }
    let test = left[loop];
    atom(left[test], SI);
    pair(0x85, SI, SI);
    var skip = branch(CC_LT, 0);
    atom(right[test], DX);
    pair(0x39, DX, SI);
    skip = branch(CC_LE, skip);
    mov(DI, DX);
    pair(0x29, DI, SI);
    immediate_op(7, DI, 8);
    skip = branch(CC_LT, skip);
    var i = 1;
    while i <= lane_count {
        if lane_op[i] == LANE_READ && first_lane_access(i) == i {
            read_value(lane_arg[i], AX);
            memory(0x3b, DX, AX, 0);
            skip = branch(7, skip);
        }
        i = i + 1;
    }
    skip = fp_dispatch(skip);
    var done = 0;
    if !avx2_limit {
        let narrow = fp_narrow(0);
        ordered_body(true, term);
        done = branch(ALWAYS, 0);
        resolve(narrow, offset);
    }
    ordered_body(false, term);
    resolve(done, offset);
    append("\xc5\xf8\x77");
    float_result();
    save_value(sum, AX);
    save_value(binding[left[test]], SI);
    resolve(skip, offset);
    return true;
}

// A separate accumulator per output row removes the horizontal shuffles.
// Keep the inner induction variable scalar for broadcasts. Prove the
// entire rectangular read/write region disjoint before exchanging loops.
var fp_column: i64 = 0;

fn fp_rows(loop: i64) -> bool {
    if avx2_limit {
        return false;
    }
    let row = val[loop];
    let sum = link[link[row]];
    let wrapper = link[sum];
    let inner = plain_range(wrapper);
    let store_node = link[wrapper];
    if tag[sum] != S_VAR || ty[sum] != F64 || tag[left[sum]] != E_FLOAT || inner == 0 || slot[inner] != 0 || tag[
        store_node
    ] != S_SET || link[store_node] != 0 || !refers(right[store_node], sum) {
        return false;
    }
    let target = reduction_source(left[store_node], row);
    let col = val[inner];
    let update = link[link[col]];
    let expr = right[update];
    let hi = left[link[right[wrapper]]];
    if target == 0 || !zero_literal(left[right[wrapper]]) || (
        tag[hi] != E_INT && local_binding(hi) == 0
    ) || refers(hi, row) || tag[update] != S_SET || !refers(left[update], sum) || link[update] != 0 || tag[
        expr
    ] != E_BINARY || val[expr] != '+' || !refers(left[expr], sum) {
        return false;
    }
    fp_begin(row, sum);
    fp_column = col;
    lane_acc = lane_node(LANE_ACC, 0, 0, 0);
    let counter = lane_node(LANE_ACC, 0, 0, 0);
    let one = lane_splat(LANE_LITERAL, 1);
    fp_bind(col, counter);
    let term = fp_expr(right[expr], true);
    fp_column = 0;
    lane_last[term] = lane_count + 1;
    if term == 0 || lane_index == 0 || lane_registers() > 30 {
        return false;
    }
    let test = left[loop];
    atom(left[test], SI);
    pair(0x85, SI, SI);
    var skip = branch(CC_LT, 0);
    atom(right[test], DI);
    read_value(target, AX);
    memory(0x3b, DI, AX, 0);
    skip = branch(7, skip);
    pair(0x29, DI, SI);
    immediate_op(7, DI, 8);
    skip = branch(CC_LT, skip);
    atom(hi, DX);
    pair(0x85, DX, DX);
    skip = branch(CC_LE, skip);
    var i = 1;
    while i <= lane_count {
        if lane_op[i] == LANE_READ && first_lane_access(i) == i {
            read_value(lane_arg[i], CX);
            pair(0x39, AX, CX);
            skip = branch(CC_EQ, skip);
            memory(0x3b, DX, CX, 0);
            skip = branch(7, skip);
        }
        i = i + 1;
    }
    skip = fp_narrow(fp_dispatch(skip));
    immediate_op(4, DI, -8);
    pair(0x01, DI, SI);
    i = 3;
    while i <= lane_count {
        if lane_op[i] < LANE_ACC {
            lane_init(i, 8, true);
        }
        i = i + 1;
    }
    imm(AX, 0x7ff8000000000000);
    zlane_splat(31);
    let outer_head = offset;
    imm(AX, val[left[sum]]);
    zlane_splat(0);
    imm(CX, 0);
    zlane_reg(1, 0xef, 1, 1, 1);
    let inner_head = offset;
    i = 3;
    while i <= lane_count {
        if lane_op[i] == LANE_READ {
            read_value(lane_arg[i], AX);
            let dst = lane_reg[i];
            zlane_prefix(2, 0xfd, dst, 0, 0);
            byte(0x19);  // VBROADCASTSD [rax + rcx*8 + 8]
            byte(0x44 | ((dst & 7) << 3));
            append("\xc8\x01");
        } else if lane_op[i] > LANE_ACC {
            fp_value(i, true);
        }
        i = i + 1;
    }
    fp_op(true, '+', 0, 0, lane_reg[term]);
    zlane_binary('+', 1, 1, lane_reg[one]);
    immediate_op(0, CX, 1);
    pair(0x39, CX, DX);
    resolve(branch(CC_LT, 0), inner_head);
    zlane_reg(1, 0xc2, 1, 0, 0);
    byte(3);
    zlane_reg(1, 0x6f, 0, 0, 31);
    image[offset - 3] = image[offset - 3] | 1;
    read_value(target, AX);
    zlane_store(0, 8);
    let index = lane_reg[lane_index];
    zlane_binary('+', index, index, lane_reg[lane_step]);
    immediate_op(0, SI, 8);
    pair(0x39, SI, DI);
    resolve(branch(CC_LT, 0), outer_head);
    append("\xc5\xf8\x77");
    save_value(binding[left[test]], SI);
    resolve(skip, offset);
    return true;
}

fn float_prefix(loop: i64) -> bool {
    if scalar_only || sse2_only || !uses_float || slot[loop] != 0 || histogram_call != 0 {
        return false;
    }
    if val[loop] == 0 {
        return pair_prefix(loop);
    }
    return fp_rows(loop) || ordered_prefix(loop) || recurrence_prefix(loop);
}
