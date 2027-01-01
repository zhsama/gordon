// Batch independent, bounded floating-point recurrences whose only result
// is the final truth of the loop predicate. A lane that failed the test
// must stay inactive even if subsequent speculative arithmetic re-enters
// the domain. No arithmetic here can trap or expose a NaN payload.
fn recurrence_expr(n: i64) -> i64 {
    if ty[n] != F64 {
        return 0;
    }
    let k = tag[n];
    if k == E_NAME {
        return lane_ref(local_binding(n));
    }
    if k == E_FLOAT {
        return lane_splat(LANE_LITERAL, val[n]);
    }
    if k == E_CALL && val[n] == B_TO_F64 && refers(left[n], lane_item) {
        return 1;
    }
    if k == E_BINARY {
        let twice = float_twice(n);
        if twice != 0 {
            let x = recurrence_expr(twice);
            if x != 0 {
                return lane_node('+', x, x, F64);
            }
            return 0;
        }
        let a = recurrence_expr(left[n]);
        let b = recurrence_expr(right[n]);
        if a != 0 && b != 0 {
            return lane_node(val[n], a, b, F64);
        }
    }
    if k == E_CALL && val[n] == B_SQRT {
        let x = recurrence_expr(left[n]);
        if x != 0 {
            return lane_node(B_SQRT, x, 0, 0);
        }
    }
    return 0;
}

fn recurrence_same(a: i64, b: i64) -> bool {
    if tag[a] != tag[b] || val[a] != val[b] {
        return false;
    }
    if tag[a] == E_NAME {
        return binding[a] == binding[b];
    }
    if tag[a] == E_FLOAT {
        return true;
    }
    return tag[a] == E_BINARY && recurrence_same(left[a], left[b]) && recurrence_same(
        right[a],
        right[b]
    );
}

// Replay the integer suffix in scalar order. It cannot change inputs of
// the next recurrence (only f64 locals and the private cursor), read its
// temporaries, or transfer control past the saved mask on the stack.
fn replay_expr(n: i64, counter: i64) -> bool {
    if ty[n] == F64 {
        return false;
    }
    if tag[n] == E_NAME {
        return binding[n] != counter;
    }
    if tag[n] <= E_NAME {
        return true;
    }
    if tag[n] == E_BINARY || tag[n] == E_INDEX {
        return replay_expr(left[n], counter) && replay_expr(right[n], counter);
    }
    return false;
}

fn replay_block(first: i64, counter: i64) -> bool {
    var s = first;
    while s != 0 {
        if !replay_expr(left[s], counter) {
            return false;
        }
        if tag[s] == S_SET {
            if !replay_expr(right[s], counter) {
                return false;
            }
        } else if tag[s] == S_IF {
            if !replay_block(right[s], counter) || !replay_block(extra[s], counter) {
                return false;
            }
        } else {
            return false;
        }
        s = link[s];
    }
    return true;
}

fn recurrence_emit(first: i64, end: i64, wide: bool) {
    var i = first;
    while i < end {
        let op = lane_op[i];
        if op == LANE_WRITE {
            let dest = lane_reg[lane_arg[i]];
            let src = lane_reg[lane_a[i]];
            if dest != src {
                if wide {
                    zlane_reg(1, 0x6f, dest, 0, src);
                } else {
                    vex(1, 0x6f, dest, 0, src);
                }
            }
        } else if op > LANE_ACC {
            fp_value(i, wide);
        }
        i = i + 1;
    }
}

fn recurrence_body(wide: bool, head: i64, test: i64, limit: i64) {
    let width = if wide { 8 } else { 4 };
    // Guarded signed dword induction, widened exactly by VCVTDQ2PD.
    if wide {
        z32_indices(0);
        zlane_reg(1, 0xe6, 0, 0, 0);
        image[offset - 4] = 0x7e;
    } else {
        y32_indices(0);
        vex(1, 0xe6, 0, 0, 0);
        image[offset - 3] = 0x7e;
    }
    var i = 2;
    while i <= lane_count {
        if lane_op[i] == LANE_LITERAL || lane_op[i] == LANE_LOCAL {
            lane_init(i, width, wide);
        }
        i = i + 1;
    }
    recurrence_emit(2, head, wide);
    imm(DX, limit);
    imm(CX, (1 << width) - 1);
    let check = branch(ALWAYS, 0);
    let start = offset;
    recurrence_emit(head, test, wide);
    immediate_op(5, DX, 1);
    resolve(check, offset);
    recurrence_emit(test, lane_count, wide);
    let a = lane_reg[lane_a[lane_count]];
    let b = lane_reg[lane_b[lane_count]];
    let op = lane_arg[lane_count];
    let pred = if op == T_LE { 2 } else { 1 };
    if wide {
        zlane_reg(1, 0xc2, 1, a, b);
        byte(pred);
        append("\xc5\xf8\x93\xc1");  // KMOVW EAX, K1
    } else {
        vex(1, 0xc2, 14, a, b);
        byte(pred);
        append("\xc4\xc1\x7d\x50\xc6");  // VMOVMSKPD EAX, YMM14
    }
    pair(0x21, CX, AX);
    let empty = branch(CC_EQ, 0);
    pair(0x85, DX, DX);
    resolve(branch(CC_NE, 0), start);
    resolve(empty, offset);
    // A sentinel immediately above the last result bit counts the lanes.
    immediate_op(1, CX, 1 << width);
}

fn recurrence_prefix(loop: i64) -> bool {
    let item = val[loop];
    let first = link[link[item]];
    if ty[first] != F64 {
        return false;
    }
    fp_begin(item, 0);
    lane_node(LANE_ACC, 0, 0, item);
    var s = first;
    while (tag[s] == S_LET || tag[s] == S_VAR) && ty[s] == F64 {
        let value = recurrence_expr(left[s]);
        let dest = lane_node(LANE_ACC, 0, 0, s);
        if value == 0 || !fp_bind(s, dest) || lane_node(LANE_WRITE, value, 0, dest) == 0 {
            return false;
        }
        s = link[s];
    }
    let counter = s;
    let inner = link[s];
    let cond = left[inner];
    let count = left[cond];
    let bound = right[count];
    let pred = right[cond];
    if tag[counter] != S_VAR || !zero_literal(left[counter]) || tag[inner] != S_WHILE || val[inner] != 0 || slot[
        inner
    ] != 0 || extra[inner] != 0 || tag[cond] != E_BINARY || val[cond] != T_AND || tag[count] != E_BINARY || val[
        count
    ] != '<' || !refers(left[count], counter) || tag[bound] != E_INT || val[bound] <= 0 || tag[pred] != E_BINARY || (
        val[pred] != T_LE && val[pred] != '<'
    ) {
        return false;
    }
    let head = lane_count + 1;
    s = right[inner];
    while tag[s] == S_SET && ty[left[s]] == F64 {
        let dest = lane_ref(local_binding(left[s]));
        let value = recurrence_expr(right[s]);
        if lane_op[dest] != LANE_ACC || dest == 1 || value == 0 || lane_node(
            LANE_WRITE,
            value,
            0,
            dest
        ) == 0 {
            return false;
        }
        s = link[s];
    }
    if !increments(s, counter) || link[s] != 0 {
        return false;
    }
    let test = lane_count + 1;
    let a = recurrence_expr(left[pred]);
    let b = recurrence_expr(right[pred]);
    if a == 0 || b == 0 || lane_node(LANE_ADD, a, b, val[pred]) == 0 || lane_registers() > 14 {
        return false;
    }
    let tail = link[inner];
    s = tail;
    while tag[s] == S_SET && tag[left[s]] == E_NAME && replay_expr(left[s], counter) && replay_expr(
        right[s],
        counter
    ) {
        s = link[s];
    }
    let gate = s;
    if tag[gate] != S_IF || !recurrence_same(pred, left[gate]) || !replay_block(
        right[gate],
        counter
    ) || !replay_block(extra[gate], counter) || !replay_block(link[gate], counter) {
        return false;
    }
    // An arithmetic root is private to its assignment. Write directly
    // to the loop variable, after the final use of its previous value.
    var i = 2;
    while i <= lane_count {
        if lane_op[i] == LANE_WRITE && lane_op[lane_a[i]] > LANE_ADD {
            lane_reg[lane_a[i]] = lane_reg[lane_arg[i]];
        }
        i = i + 1;
    }
    let range_test = left[loop];
    let cursor = binding[left[range_test]];
    atom(left[range_test], SI);
    pair(0x85, SI, SI);
    var skip = branch(CC_LT, 0);
    atom(right[range_test], DI);
    immediate_op(7, DI, 0x7fffffff);
    skip = branch(7, skip);
    skip = fp_dispatch(skip);
    let batch = offset;
    atom(left[range_test], SI);
    atom(right[range_test], DI);
    pair(0x29, DI, SI);
    immediate_op(7, DI, 8);
    skip = branch(CC_LT, skip);
    var done = 0;
    if !avx2_limit {
        let narrow = fp_narrow(0);
        recurrence_body(true, head, test, val[bound]);
        done = branch(ALWAYS, 0);
        resolve(narrow, offset);
    }
    recurrence_body(false, head, test, val[bound]);
    resolve(done, offset);
    append("\xc5\xf8\x77");
    push(CX);
    let replay = offset;
    s = tail;
    while s != gate {
        assign_value(binding[left[s]], right[s]);
        s = link[s];
    }
    append("\xf6\x04\x24\x01");  // TEST byte [rsp], 1
    let no = branch(CC_EQ, 0);
    generate_block(right[gate]);
    if extra[gate] == 0 {
        resolve(no, offset);
    } else {
        let next = branch(ALWAYS, 0);
        resolve(no, offset);
        generate_block(extra[gate]);
        resolve(next, offset);
    }
    generate_block(link[gate]);
    assign_value(cursor, right[link[item]]);
    append("\x48\xd1\x2c\x24\x48\x83\x3c\x24\x01");  // SHR [rsp], 1 / CMP [rsp], 1
    resolve(branch(CC_NE, 0), replay);
    pop(CX);
    resolve(branch(ALWAYS, 0), batch);
    resolve(skip, offset);
    return true;
}
