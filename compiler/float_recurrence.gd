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

// Allocate a separate copy of the carried state for each independent
// group. Constants and short-lived arithmetic registers remain shared.
var recurrence_regs: buf = buf(LANE_LIMIT);

fn recurrence_group(group: i64, peak: i64, stride: i64) {
    var next = peak + (group - 1) * stride;
    var i = 1;
    while i <= lane_count {
        if lane_op[i] == LANE_ACC {
            lane_reg[i] = if group == 0 { recurrence_regs[i] } else { next };
            next = next + 1;
        } else if lane_op[i] == LANE_WRITE && lane_op[lane_a[i]] > LANE_ADD {
            // The arithmetic root is private to its assignment.
            lane_reg[lane_a[i]] = lane_reg[lane_arg[i]];
        }
        i = i + 1;
    }
}

fn recurrence_quad(head: i64, test: i64, limit: i64, peak: i64, stride: i64, packed: bool) {
    var i = 2;
    while i <= lane_count {
        if lane_op[i] == LANE_LITERAL || lane_op[i] == LANE_LOCAL {
            lane_init(i, 8, true);
        }
        i = i + 1;
    }
    // Reverse each byte's lanes for a most-significant-bit-first sink.
    imm(AX, if packed { 0x0001020304050607 } else { 0x0706050403020100 });
    append("\x62\x61\xfd\x08\x6e\xf0");
    z32_reg(2, 0x31, 30, 0, 30);
    var group = 0;
    while group < 4 {
        recurrence_group(group, peak, stride);
        let index = lane_reg[1];
        z32_reg(2, 0x7c, index, 0, SI);
        z32_reg(1, 0xfe, index, index, 30);
        zlane_reg(1, 0xe6, index, 0, index);
        image[offset - 4] = 0x7e;
        recurrence_emit(2, head, true);
        immediate_op(0, SI, 8);
        group = group + 1;
    }
    // Sticky predicate masks K1..K4 suppress lanes that already failed.
    append("\xc5\xf4\x46\xc9\xc5\xec\x46\xd2\xc5\xe4\x46\xdb\xc5\xdc\x46\xe4");
    imm(DX, limit);
    let check = branch(ALWAYS, 0);
    let start = offset;
    group = 0;
    while group < 4 {
        recurrence_group(group, peak, stride);
        recurrence_emit(head, test, true);
        group = group + 1;
    }
    immediate_op(5, DX, 1);
    resolve(check, offset);
    group = 0;
    while group < 4 {
        recurrence_group(group, peak, stride);
        recurrence_emit(test, lane_count, true);
        let a = lane_reg[lane_a[lane_count]];
        let b = lane_reg[lane_b[lane_count]];
        zlane_reg(1, 0xc2, group + 1, a, b);
        image[offset - 3] = image[offset - 3] | (group + 1);
        byte(if lane_arg[lane_count] == T_LE { 2 } else { 1 });
        group = group + 1;
    }
    // KUNPCKBW pairs adjacent result bytes. KORTESTW checks all 32 lanes.
    append("\xc5\xed\x4b\xe9\xc5\xdd\x4b\xf3\xc5\xf8\x98\xee");
    let empty = branch(CC_EQ, 0);
    pair(0x85, DX, DX);
    resolve(branch(CC_NE, 0), start);
    resolve(empty, offset);
    append("\xc5\xcc\x4b\xed\xc5\xfb\x93\xcd");  // KUNPCKWD and KMOVD ECX, K5
    if !packed {
        append("\x48\x0f\xba\xe9\x20");  // BTS RCX, 32 (replay sentinel)
    }
    recurrence_group(0, peak, stride);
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

// A byte packer shifts the pending byte, sets its low bit on success,
// then flushes and resets both locals every eight bits. An optional
// last-item handler cannot run inside a complete, byte-aligned batch.
fn pack_step(s: i64, d: i64, op: i64) -> bool {
    let e = right[s];
    return tag[s] == S_SET && refers(left[s], d) && tag[e] == E_BINARY && val[e] == op && refers(
        left[e],
        d
    ) && one_literal(right[e]);
}

fn pack_reset(s: i64, d: i64) -> bool {
    return tag[s] == S_SET && refers(left[s], d) && zero_literal(right[s]);
}

fn packed_recurrence(loop: i64, tail: i64, gate: i64) -> bool {
    let acc = local_binding(left[tail]);
    let step = link[gate];
    let count = local_binding(left[step]);
    let flush = link[step];
    let test = left[flush];
    let store_node = right[flush];
    let pos = local_binding(right[left[store_node]]);
    let out = local_binding(left[left[store_node]]);
    if link[tail] != gate || tag[acc] != S_VAR || tag[count] != S_VAR || tag[pos] != S_VAR || count == pos || acc == pos || acc == count || ty[
        out
    ] != BUF || packed_flags(out) {
        return false;
    }
    if !pack_step(tail, acc, T_SHL) || extra[gate] != 0 || !pack_step(right[gate], acc, '|') || link[
        right[gate]
    ] != 0 || !increments(step, count) {
        return false;
    }
    if tag[flush] != S_IF || link[flush] != 0 || tag[test] != E_BINARY || val[test] != T_EQ || !refers(
        left[test],
        count
    ) || tag[right[test]] != E_INT || val[right[test]] != 8 {
        return false;
    }
    let reset = link[link[store_node]];
    if tag[store_node] != S_SET || tag[left[store_node]] != E_INDEX || !refers(
        right[store_node],
        acc
    ) || !increments(link[store_node], pos) || !pack_reset(reset, acc) || !pack_reset(
        link[reset],
        count
    ) || link[link[reset]] != 0 {
        return false;
    }
    let last = extra[flush];
    if last == 0 {
        return true;
    }
    let cond = left[last];
    let sub = right[cond];
    let end = local_binding(left[sub]);
    return tag[last] == S_IF && link[last] == 0 && extra[last] == 0 && tag[cond] == E_BINARY && val[
        cond
    ] == T_EQ && refers(left[cond], val[loop]) && tag[sub] == E_BINARY && val[sub] == '-' && one_literal(
        right[sub]
    ) && end != 0 && end != val[loop] && end != acc && end != count && end != pos;
}

fn packed_guard(gate: i64, narrow: i64) -> i64 {
    let step = link[gate];
    let flush = link[step];
    let dest = left[right[flush]];
    read_value(binding[left[step]], AX);
    pair(0x85, AX, AX);
    var fail = branch(CC_NE, narrow);
    if extra[flush] != 0 {
        let last_test = left[extra[flush]];
        read_value(binding[left[right[last_test]]], AX);
        mov(DX, SI);
        immediate_op(0, DX, 32);
        pair(0x39, AX, DX);
        fail = branch(CC_LT, fail);
    }
    read_value(binding[left[dest]], DI);
    read_value(binding[right[dest]], DX);
    pair(0x85, DX, DX);
    fail = branch(CC_LT, fail);
    memory(0x8b, AX, DI, 0);
    pair(0x29, AX, DX);
    immediate_op(7, AX, 4);
    return branch(CC_LT, fail);
}

fn recurrence_store(tail: i64, gate: i64, cursor: i64) {
    let flush = link[link[gate]];
    let pos = binding[right[left[right[flush]]]];
    read_value(pos, DX);
    append("\x89\x4c\x17\x08");  // MOV [rdi+rdx+8], ecx
    immediate_op(0, DX, 4);
    save_value(pos, DX);
    imm(AX, 0);
    save_value(binding[left[tail]], AX);
    save_value(cursor, SI);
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
    if a == 0 || b == 0 || lane_node(LANE_ADD, a, b, val[pred]) == 0 {
        return false;
    }
    let peak = lane_registers();
    if peak > 14 {
        return false;
    }
    let tail = link[inner];
    s = tail;
    while tag[s] == S_SET && tag[local_binding(left[s])] == S_VAR && replay_expr(left[s], counter) && replay_expr(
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
    var stride = 0;
    var i = 1;
    while i <= lane_count {
        if lane_op[i] == LANE_ACC {
            recurrence_regs[i] = lane_reg[i];
            stride = stride + 1;
        }
        i = i + 1;
    }
    recurrence_group(0, peak, stride);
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
        var narrow = fp_narrow(0);
        if peak + 3 * stride <= 30 {
            immediate_op(7, DI, 32);
            narrow = branch(CC_LT, narrow);
            let packed = packed_recurrence(loop, tail, gate);
            if packed {
                narrow = packed_guard(gate, narrow);
            }
            recurrence_quad(head, test, val[bound], peak, stride, packed);
            if packed {
                recurrence_store(tail, gate, cursor);
                append("\xc5\xf8\x77");
                resolve(branch(ALWAYS, 0), batch);
            } else {
                done = branch(ALWAYS, 0);
            }
        } else {
            recurrence_body(true, head, test, val[bound]);
            done = branch(ALWAYS, 0);
        }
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
