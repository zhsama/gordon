// The loop rewrites below consume the complete body. Reject extra statements,
// checked headers and scoped allocations before emitting any instructions.
fn binary_op(n: i64, op: i64) -> bool {
    return tag[n] == E_BINARY && val[n] == op;
}

fn plain_loop(n: i64) -> bool {
    return tag[n] == S_WHILE && extra[n] == 0 && slot[n] == 0;
}

fn minus_one(n: i64, d: i64) -> bool {
    return binary_op(n, '-') && refers(left[n], d) && one_literal(right[n]);
}

fn invariant_word(e: i64, state: i64, cursor: i64) -> bool {
    let d = local_binding(e);
    return tag[e] == E_INT || (d != 0 && d != state && d != cursor);
}

// A low-bit mask is a ring projection. It can be deferred until the last
// composition, but must not be applied to the seed on the zero-trip path.
fn affine_power(expr: i64, state: i64, cursor: i64, count: i64, tail: bool) -> bool {
    var sum = expr;
    var mask = -1;
    if binary_op(expr, '&') && tag[right[expr]] == E_INT {
        mask = val[right[expr]];
        if (mask & (mask + 1)) != 0 {
            return false;
        }
        sum = left[expr];
    }
    if !binary_op(sum, '+') || !word_type(ty[sum]) {
        return false;
    }
    let product = left[sum];
    if !binary_op(product, '*') || !refers(left[product], state) {
        return false;
    }
    let mul = right[product];
    let add = right[sum];
    if !invariant_word(mul, state, cursor) || !invariant_word(add, state, cursor) {
        return false;
    }

    read_value(state, AX);
    read_value(count, SI);
    var skip = 0;
    if cursor == count {
        pair(0x85, SI, SI);
        skip = branch(CC_LE, 0);
    } else {
        read_value(binding[left[cursor]], CX);
        pair(0x29, SI, CX);
        skip = branch(CC_LE, 0);
    }
    atom(mul, CX);
    atom(add, DX);
    let body = offset;
    test_odd(SI);
    let even = branch(CC_EQ, 0);
    multiply(CX);
    pair(0x01, AX, DX);
    resolve(even, offset);
    memory(0x8d, DI, CX, 1);
    multiply_into(DX, DI);
    multiply_into(CX, CX);
    shift_into(SI, ASM_LSR, 1, true);
    resolve(branch(CC_NE, 0), body);
    if mask != -1 {
        if fits32(mask) {
            immediate_op(4, AX, mask);
        } else {
            imm(CX, mask);
            pair(0x21, AX, CX);
        }
    }
    if !tail {
        save_value(state, AX);
        if cursor == count {
            save_value(cursor, SI);
        }
    }
    resolve(skip, offset);
    return true;
}

fn affine_loop(loop: i64) -> bool {
    let test = left[loop];
    var cursor = val[loop];
    var update = right[loop];
    var count = 0;
    if cursor == 0 {
        cursor = local_binding(left[test]);
        let step = link[update];
        if tag[cursor] != S_VAR || !binary_op(test, '>') || !zero_literal(right[test]) || ty[cursor] != I64 || tag[
            step
        ] != S_SET || !refers(left[step], cursor) || !minus_one(right[step], cursor) || link[step] != 0 {
            return false;
        }
        count = cursor;
    } else {
        update = link[link[cursor]];
        if link[update] != 0 {
            return false;
        }
        count = binding[right[test]];
    }
    let state = local_binding(left[update]);
    if tag[update] != S_SET || tag[state] != S_VAR || state == cursor {
        return false;
    }
    return affine_power(right[update], state, cursor, count, false);
}

fn affine_tail(f: i64) -> bool {
    let base = right[f];
    let count = left[f];
    let state = link[count];
    if scalar_only || tag[base] != S_IF || extra[base] != 0 || extra[f] != 0 || ty[count] != I64 || !word_type(
        ty[state]
    ) {
        return false;
    }
    let test = left[base];
    let done = right[base];
    if !binary_op(test, T_LE) || !refers(left[test], count) || !zero_literal(right[test]) || tag[
        done
    ] != S_RETURN || link[done] != 0 || !refers(left[done], state) {
        return false;
    }
    var ret = link[base];
    var temp = 0;
    if tag[ret] == S_LET {
        temp = ret;
        ret = link[ret];
    }
    let call = left[ret];
    if tag[ret] != S_RETURN || link[ret] != 0 || tag[call] != E_CALL || binding[call] != f || !minus_one(
        left[call],
        count
    ) {
        return false;
    }
    var expr = link[left[call]];
    var arg = link[expr];
    var param = link[state];
    while param != 0 {
        if !refers(arg, param) {
            return false;
        }
        arg = link[arg];
        param = link[param];
    }
    if temp != 0 {
        if !refers(expr, temp) {
            return false;
        }
        expr = left[temp];
    }
    return affine_power(expr, state, count, count, true);
}

// A range is lowered to an unconditional block with two captured bounds.
// Check the whole wrapper before bypassing it, including both initializers.
fn zero_range(wrapper: i64) -> i64 {
    let loop = range_body(wrapper);
    if loop == 0 || !plain_loop(loop) || tag[left[wrapper]] != E_BOOL || val[left[wrapper]] == 0 || extra[
        wrapper
    ] != 0 || link[loop] != 0 {
        return 0;
    }
    let start = right[wrapper];
    let test = left[loop];
    if !refers(left[test], start) || !refers(right[test], link[start]) || !zero_literal(left[start]) {
        return 0;
    }
    return loop;
}

fn repeated_sum(loop: i64) -> bool {
    let test = left[loop];
    let cursor = local_binding(left[test]);
    let limit = right[test];
    let range = val[loop] != 0;
    let wrapper = if range { link[link[val[loop]]] } else { right[loop] };
    if tag[wrapper] != S_IF || !binary_op(test, '<') || ty[cursor] != I64 || tag[cursor] != S_VAR {
        return false;
    }
    if range {
        if link[wrapper] != 0 {
            return false;
        }
    } else if !increments(link[wrapper], cursor) || link[link[wrapper]] != 0 {
        return false;
    }
    let inner = zero_range(wrapper);
    if inner == 0 {
        return false;
    }
    let update = link[link[val[inner]]];
    let acc = local_binding(left[update]);
    if tag[update] != S_SET || link[update] != 0 || tag[acc] != S_VAR || acc == cursor || !invariant_word(
        limit,
        acc,
        cursor
    ) {
        return false;
    }
    let expr = right[update];
    var term = sum_term(expr, acc);
    if tag[term] == E_CALL && val[term] == U64 {
        term = left[term];
    }
    let data = reduction_source(term, val[inner]);
    let length = left[binding[right[left[inner]]]];
    if (ty[data] != VEC && ty[data] != VEC32) || tag[length] != E_CALL || val[length] != B_LEN || !refers(
        left[length],
        data
    ) {
        return false;
    }

    atom(limit, AX);
    read_value(cursor, CX);
    pair(0x29, AX, CX);
    let skip = branch(CC_LE, 0);
    push(AX);
    read_value(data, DI);
    imm(SI, 0);
    load(DX, DI, 0);
    let width = storage_width(ty[data]);
    runtime_call(if width == 8 { RT_WORD_SUM } else { RT_DWORD_SUM });
    // The SIMD prefix returns the first unconsumed index in RSI.
    let check = branch(ALWAYS, 0);
    let body = offset;
    read_element(CX, DI, SI, width);
    pair(0x01, AX, CX);
    immediate_op(0, SI, 1);
    resolve(check, offset);
    memory(0x3b, SI, DI, 0);
    resolve(branch(2, 0), body);
    pop(CX);
    multiply(CX);
    read_value(acc, DX);
    pair(if val[expr] == '-' { 0x29 } else { 0x01 }, DX, AX);
    save_value(acc, DX);
    if !range {
        atom(limit, AX);
        save_value(cursor, AX);
    }
    resolve(skip, offset);
    vector_loops = vector_loops + 1;
    return true;
}

// For a nonnegative, non-overflowing a*i+b, advancing i by the divisor
// preserves the remainder. Materialize one period and use forward REP MOVS
// to propagate it, including a possible final partial period.
fn modulo_fill(loop: i64) -> bool {
    let item = val[loop];
    if item == 0 || registers[item] == 0 {
        return false;
    }
    let store_node = link[link[item]];
    let target = left[store_node];
    let data = reduction_source(target, item);
    let rhs = right[store_node];
    if tag[store_node] != S_SET || link[store_node] != 0 || (ty[data] != VEC && ty[data] != VEC32) || !binary_op(
        rhs,
        '%'
    ) || tag[right[rhs]] != E_INT {
        return false;
    }
    let test = left[loop];
    let limit = left[binding[right[test]]];
    let period = val[right[rhs]];
    if !zero_literal(left[binding[left[test]]]) || tag[limit] != E_INT || period < 16 || period > val[
        limit
    ] / 2 || !fits32(period) || !in_bounds(left[target], right[target]) {
        return false;
    }
    var term = left[rhs];
    if index_max(term, 8) < 0 {
        return false;
    }
    if binary_op(term, '+') && tag[right[term]] == E_INT {
        term = left[term];
    }
    if binary_op(term, '*') && tag[right[term]] == E_INT {
        term = left[term];
    }
    if !refers(term, item) {
        return false;
    }
    let cursor = registers[item];
    let width = storage_width(ty[data]);
    read_value(data, DI);
    let body = offset;
    generate(rhs);
    indexed(0x89, AX, DI, cursor, width);
    immediate_op(0, cursor, 1);
    immediate_op(7, cursor, period);
    resolve(branch(CC_LT, 0), body);
    memory(0x8d, SI, DI, 8);
    indexed(0x8d, DI, DI, cursor, width);
    imm(CX, (val[limit] - period) * width);
    append("\xf3\xa4");
    proven_indices = proven_indices + 1;
    return true;
}

// A parity loop halves even words and applies an odd affine map otherwise.
// Only the final state and the number of updates are observable.
fn parity_counter(loop: i64) -> i64 {
    let test = left[loop];
    let state = local_binding(left[test]);
    if !plain_loop(loop) || tag[state] != S_VAR || ty[state] != I64 || !one_literal(right[test]) || (
        !binary_op(test, T_NE) && !binary_op(test, '>')
    ) {
        return 0;
    }
    let pick = right[loop];
    let parity = left[pick];
    let even = right[pick];
    let odd = extra[pick];
    if tag[pick] != S_IF || !binary_op(parity, T_EQ) || !low_bit_test(parity) || !refers(
        left[left[parity]],
        state
    ) || tag[even] != S_SET || !refers(left[even], state) || tag[odd] != S_SET || !refers(
        left[odd],
        state
    ) {
        return 0;
    }
    let half = right[even];
    let sum = right[odd];
    let product = left[sum];
    if !binary_op(half, '/') || !refers(left[half], state) || tag[right[half]] != E_INT || val[
        right[half]
    ] != 2 || !binary_op(sum, '+') || !binary_op(product, '*') || !refers(left[product], state) || tag[
        right[product]
    ] != E_INT || tag[right[sum]] != E_INT || !fits32(val[right[sum]]) {
        return 0;
    }
    let mul = val[right[product]];
    if (mul != 3 && mul != 5 && mul != 9) || (val[right[sum]] & 1) == 0 {
        return 0;
    }
    var step = link[pick];
    if step == 0 {
        step = link[even];
        if !increments(link[odd], local_binding(left[step])) || link[link[odd]] != 0 {
            return 0;
        }
    } else if link[even] != 0 || link[odd] != 0 {
        return 0;
    }
    let count = local_binding(left[step]);
    if tag[count] != S_VAR || count == state || link[step] != 0 || !increments(step, count) {
        return 0;
    }
    return count;
}

// Precompute only proven finite tails. Bound the work even for maps with
// cycles and discard the entire table if a trajectory leaves the fast domain.
fn parity_tails(mul: i64, bias: i64) -> i64 {
    let size = 128;
    let table = buf(size);
    var i = 0;
    while i < size {
        var x = 2 * i + 1;
        var steps = 0;
        while x > 1 && steps < 255 {
            x = if (x & 1) == 0 { x >> 1 } else { x * mul + bias };
            steps = steps + 1;
        }
        if x != 1 {
            return 0;
        }
        table[i] = steps;
        i = i + 1;
    }
    let skip = branch(ALWAYS, 0);
    let at = offset;
    i = 0;
    while i < size {
        byte(table[i]);
        i = i + 1;
    }
    resolve(skip, offset);
    return at;
}

// RAX holds the state, RDX the wrapping counter. The argument is known
// nonzero at BSF/TZCNT. A wrapped nonpositive odd update resumes scalar
// execution *after* the update, with its step already accounted for.
fn emit_parity(loop: i64) {
    let sum = right[extra[right[loop]]];
    let mul = val[right[left[sum]]];
    let bias = val[right[sum]];
    let table = parity_tails(mul, bias);
    pair(0x85, AX, AX);
    let slow = branch(CC_LE, 0);
    let strip = offset;
    append("\xf3\x48\x0f\xbc\xc8");
    shift_by(ASM_LSR, 0, false);
    pair(0x01, DX, CX);
    immediate_op(7, AX, if table == 0 { 1 } else { 255 });
    let finish = branch(CC_LE, 0);
    scaled_regs(AX, AX, AX, mul - 1, bias);
    immediate_op(0, DX, 1);
    pair(0x85, AX, AX);
    resolve(branch(CC_GT, 0), strip);
    resolve(slow, offset);
    var done = 0;
    if val[left[loop]] == T_NE {
        let scalar = offset;
        test_odd(AX);
        let odd = branch(CC_NE, 0);
        shift_by(T_SHR, 1, true);
        let step = branch(ALWAYS, 0);
        resolve(odd, offset);
        scaled_regs(AX, AX, AX, mul - 1, bias);
        resolve(step, offset);
        immediate_op(0, DX, 1);
        immediate_op(7, AX, 1);
        resolve(branch(CC_NE, 0), scalar);
    }
    if table != 0 {
        done = branch(ALWAYS, 0);
        resolve(finish, offset);
        unsigned_shift_ax(1);
        append("\x48\x8d\x0d");
        emit32(table - offset - 4);
        read_element_disp(CX, CX, AX, 1, 0);
        pair(0x01, DX, CX);
        imm(AX, 1);
        resolve(done, offset);
    } else {
        resolve(finish, offset);
    }
}

fn parity_loop(loop: i64) -> bool {
    let count = parity_counter(loop);
    if count == 0 {
        return false;
    }
    let state = binding[left[left[loop]]];
    read_value(state, AX);
    read_value(count, DX);
    emit_parity(loop);
    save_value(state, AX);
    save_value(count, DX);
    return true;
}
