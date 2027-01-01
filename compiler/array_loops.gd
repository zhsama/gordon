// A swap captures one element before overwriting it. Match both addresses,
// so aliases, mismatched indices and effects cannot be lost.
fn swaps_elements(tmp: i64, a: i64, b: i64) -> bool {
    let first = link[tmp];
    let second = link[first];
    return tag[tmp] == S_LET && tag[first] == S_SET && tag[second] == S_SET && same_local_value(
        left[tmp],
        a
    ) && same_local_value(left[first], a) && same_local_value(right[first], b) && same_local_value(
        left[second],
        b
    ) && refers(right[second], tmp);
}

// Return the declaration of k for a swap of a[i] with a[k-i].
fn reverse_bound(loop: i64) -> i64 {
    let item = val[loop];
    if item == 0 || !zero_literal(left[binding[left[left[loop]]]]) {
        return 0;
    }
    let tmp = link[link[item]];
    let a = left[tmp];
    let data = reduction_source(a, item);
    let b = right[link[tmp]];
    let index = right[b];
    if (ty[data] != VEC && ty[data] != VEC32) || tag[b] != E_INDEX || !refers(left[b], data) || !binary_op(
        index,
        '-'
    ) || !refers(right[index], item) || link[link[link[tmp]]] != 0 || !swaps_elements(tmp, a, b) {
        return 0;
    }
    let bound = local_binding(left[index]);
    return if bound == item || bound == tmp { 0 } else { bound };
}

// When 0 <= i < end <= k+1, both indices are in [0,k]. Even overlapping
// swaps execute in source order. The first out-of-range access must trap.
fn reverse_range(loop: i64) -> bool {
    let k = reverse_bound(loop);
    if k == 0 {
        return false;
    }
    let limit = binding[right[left[loop]]];
    let data = binding[left[left[link[link[val[loop]]]]]];
    let width = storage_width(ty[data]);
    read_value(limit, AX);
    pair(0x85, AX, AX);
    let empty = branch(CC_LE, 0);
    read_value(data, SI);
    read_value(k, CX);
    memory(0x3b, CX, SI, 0);
    trap_if(3, RT_BOUNDS);
    immediate_op(5, AX, 1);
    pair(0x39, AX, CX);
    trap_if(CC_GT, RT_BOUNDS);
    imm(AX, 0);
    let body = offset;
    read_element(DX, SI, AX, width);
    read_element(DI, SI, CX, width);
    indexed(0x89, DI, SI, AX, width);
    indexed(0x89, DX, SI, CX, width);
    immediate_op(5, CX, 1);
    immediate_op(0, AX, 1);
    read_value(limit, DX);
    pair(0x39, AX, DX);
    resolve(branch(CC_LT, 0), body);
    resolve(empty, offset);
    proven_indices = proven_indices + 4;
    return true;
}

// A counted sequence of prefix reversals can stay in a shuffle register
// if the runtime proves closure of all indices before the first swap.
fn prefix_counter(loop: i64) -> i64 {
    let control = left[loop];
    let k = right[loop];
    if !plain_loop(loop) || sse2_only || avx2_limit || tag[control] != E_BOOL || val[control] == 0 || tag[
        k
    ] != S_LET {
        return 0;
    }
    let read = left[k];
    let data = local_binding(left[read]);
    let stop = link[k];
    let test = left[stop];
    if tag[read] != E_INDEX || !zero_literal(right[read]) || data == 0 || tag[stop] != S_IF || !binary_op(
        test,
        T_EQ
    ) || !refers(left[test], k) || !zero_literal(right[test]) || tag[right[stop]] != S_BREAK || link[
        right[stop]
    ] != 0 || extra[stop] != 0 {
        return 0;
    }
    let half = link[stop];
    let shift = left[half];
    let sum = left[shift];
    if tag[half] != S_LET || !binary_op(shift, T_SHR) || !one_literal(right[shift]) || !binary_op(
        sum,
        '+'
    ) || !refers(left[sum], k) || !one_literal(right[sum]) {
        return 0;
    }
    let wrapper = link[half];
    let inner = zero_range(wrapper);
    if inner == 0 || !refers(left[binding[right[left[inner]]]], half) || reverse_bound(inner) != k {
        return 0;
    }
    let tmp = link[link[val[inner]]];
    let step = link[wrapper];
    let count = local_binding(left[step]);
    if !refers(left[left[tmp]], data) || tag[count] != S_VAR || !increments(step, count) || link[
        step
    ] != 0 {
        return 0;
    }
    return count;
}

fn reverse_prefixes(loop: i64, copy: i64) -> bool {
    let count = prefix_counter(loop);
    if count == 0 || (copy != 0 && link[copy] != count) {
        return false;
    }
    let data = binding[left[left[right[loop]]]];
    var source = data;
    if copy != 0 {
        // Fold a preceding complete copy into the initial register load.
        // Only bypass the range when both bounds are pure and fully known.
        let producer = zero_range(copy);
        if producer == 0 || !zero_literal(left[count]) || link[count] != loop {
            return false;
        }
        let item = val[producer];
        let move = link[link[item]];
        source = reduction_source(right[move], item);
        let limit = left[binding[right[left[producer]]]];
        let allocation = left[data];
        if tag[move] != S_SET || link[move] != 0 || reduction_source(left[move], item) != data || ty[
            source
        ] != ty[data] || tag[data] != S_LET || tag[allocation] != E_CALL || !array_type(
            val[allocation]
        ) || !covered_by_size(limit, left[allocation]) || !covered_by_size(left[allocation], limit) {
            return false;
        }
    }
    read_value(source, DX);
    read_value(data, DI);
    imm(SI, storage_width(ty[data]));
    byte(0xe8);
    runtime_ref(RT_PREFIX_REVERSE);
    pair(0x85, AX, AX);
    let slow = branch(CC_LT, 0);
    if copy != 0 {
        save_value(count, AX);
    } else {
        accumulate(count, AX);
    }
    let done = branch(ALWAYS, 0);
    resolve(slow, offset);
    if copy != 0 {
        generate_block(right[copy]);
        assign_value(count, left[count]);
        keep_register(count);
    }
    emit_loop(loop, false);
    resolve(done, offset);
    return true;
}

// Left-shift a contiguous run by one, retaining the final cursor. There
// are no other effects in the body, so checking the endpoints suffices.
fn shift_elements(loop: i64) -> bool {
    let test = left[loop];
    let next = right[loop];
    let cursor = local_binding(left[test]);
    if !binary_op(test, '<') || tag[next] != S_LET || tag[cursor] != S_VAR || ty[cursor] != I64 || !invariant_word(
        right[test],
        cursor,
        0
    ) || !binary_op(left[next], '+') || !refers(left[left[next]], cursor) || !one_literal(
        right[left[next]]
    ) {
        return false;
    }
    let move = link[next];
    let data = reduction_source(left[move], cursor);
    let step = link[move];
    if (ty[data] != VEC && ty[data] != VEC32) || tag[move] != S_SET || reduction_source(
        right[move],
        next
    ) != data || tag[step] != S_SET || !refers(left[step], cursor) || !refers(right[step], next) || link[
        step
    ] != 0 {
        return false;
    }
    let width = storage_width(ty[data]);
    read_value(cursor, AX);
    atom(right[test], CX);
    pair(0x39, AX, CX);
    let empty = branch(CC_GE, 0);
    read_value(data, SI);
    pair(0x85, AX, AX);
    trap_if(CC_LT, RT_BOUNDS);
    memory(0x3b, CX, SI, 0);
    trap_if(3, RT_BOUNDS);
    let body = offset;
    read_element_disp(DX, SI, AX, width, 8 + width);
    indexed(0x89, DX, SI, AX, width);
    immediate_op(0, AX, 1);
    pair(0x39, AX, CX);
    resolve(branch(CC_LT, 0), body);
    save_value(cursor, AX);
    resolve(empty, offset);
    proven_indices = proven_indices + 2;
    return true;
}
