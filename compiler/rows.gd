// Keep a block of a weighted row sum in registers across the outer
// induction variable. The original loops remain the fallback for aliased
// storage, out-of-range accesses and unsupported shapes or CPUs.
var row_loops: i64 = 0;

fn fixed_row_arg(n: i64, item: i64, a: i64, b: i64) -> bool {
    return n == 0 || (stride_atom(n, item) && !refers(n, a) && !refers(n, b));
}

fn row_arg(n: i64, reg: i64) {
    if n == 0 {
        imm(reg, 0);
    } else {
        atom(n, reg);
    }
}

fn row_prefix(loop: i64) -> bool {
    let item = val[loop];
    if scalar_only || sse2_only || item == 0 {
        return false;
    }
    let row = link[link[item]];
    if tag[row] == S_VAR {
        return dot_prefix(loop, row);
    }
    // One shared base or two separate row bases can precede the reduction.
    if tag[row] == S_LET && tag[left[row]] == E_BINARY {
        var wrapper = link[row];
        if tag[wrapper] == S_LET && tag[left[wrapper]] == E_BINARY {
            wrapper = link[wrapper];
        }
        let inner = plain_range(wrapper);
        if inner != 0 && link[wrapper] == 0 {
            return weighted_prefix(inner, loop);
        }
    }
    return weighted_prefix(loop, 0);
}

fn plain_range(wrapper: i64) -> i64 {
    let inner = range_body(wrapper);
    if inner == 0 || tag[left[wrapper]] != E_BOOL || val[left[wrapper]] == 0 || extra[wrapper] != 0 {
        return 0;
    }
    return inner;
}

fn weighted_prefix(loop: i64, outer: i64) -> bool {
    let item = val[loop];
    var row = link[link[item]];
    var factor = link[row];
    let wrapper = link[factor];
    if tag[row] != S_LET || tag[factor] != S_LET || link[wrapper] != 0 {
        return false;
    }
    let inner = plain_range(wrapper);
    if inner == 0 {
        return false;
    }
    if tag[left[row]] == E_INDEX {
        let swap = row;
        row = factor;
        factor = swap;
    }
    let mul = left[row];
    let factors = left[factor];
    let stride = row_stride(mul, item);
    if stride == 0 {
        return false;
    }
    let start = lane_offset(factors, item, VEC32);
    if start < 0 || !fixed_row_arg(start, item, row, factor) || !fixed_row_arg(
        stride,
        item,
        row,
        factor
    ) {
        return false;
    }
    let width = left[link[right[wrapper]]];
    if !zero_literal(left[right[wrapper]]) || !fixed_row_arg(width, item, row, factor) {
        return false;
    }

    let j = val[inner];
    let update = link[link[j]];
    let term = update_term(update);
    if link[update] != 0 || val[right[update]] != '+' || tag[term] != E_BINARY || val[term] != '*' {
        return false;
    }
    var src = right[term];
    if !refers(left[term], factor) {
        if !refers(src, factor) {
            return false;
        }
        src = left[term];
    }
    let dst = left[update];
    let base = lane_offset(dst, j, VEC32);
    if base < 0 || !fixed_row_arg(base, item, row, factor) {
        return false;
    }
    let src_offset = lane_offset(src, j, VEC32);
    if src_offset <= 0 || !refers(src_offset, row) {
        return false;
    }

    if outer == 0 {
        row_shape(0, left[left[loop]], right[left[loop]], width);
        row_pointers(dst, src, factors, base, start, stride);
        emit_rows(loop, RT_ROWS32, false);
        return true;
    }

    let i = val[outer];
    let first = link[link[i]];
    var second = link[first];
    if tag[second] != S_LET {
        second = first;
    }
    if !(refers(base, first) && refers(start, second)) && !(
        refers(base, second) && refers(start, first)
    ) {
        return false;
    }
    let out_pitch = row_stride(left[binding[base]], i);
    let in_pitch = row_stride(left[binding[start]], i);
    if out_pitch == 0 || in_pitch == 0 || !fixed_row_arg(out_pitch, i, first, second) || !fixed_row_arg(
        in_pitch,
        i,
        first,
        second
    ) {
        return false;
    }

    // The reduction's private counter and bound do not exist at this entry.
    // Hoist only atoms that already have their final values here.
    let lo = left[binding[left[left[loop]]]];
    let hi = left[binding[right[left[loop]]]];
    if !fixed_row_arg(lo, i, first, second) || !fixed_row_arg(hi, i, first, second) {
        return false;
    }
    if !fixed_row_arg(width, i, first, second) || !fixed_row_arg(stride, i, first, second) {
        return false;
    }
    row_shape(outer, lo, hi, width);
    row_pointers(dst, src, factors, out_pitch, in_pitch, stride);
    emit_rows(outer, RT_BATCH32, false);
    return true;
}

fn row_stride(mul: i64, item: i64) -> i64 {
    if tag[mul] != E_BINARY || val[mul] != '*' {
        return 0;
    }
    var stride = right[mul];
    if !refers(left[mul], item) {
        if !refers(stride, item) {
            return 0;
        }
        stride = left[mul];
    }
    return stride;
}

fn row_shape(outer: i64, lo: i64, hi: i64, width: i64) {
    save_volatile();
    if outer != 0 {
        atom(left[left[outer]], AX);
        push(AX);
        atom(right[left[outer]], AX);
        push(AX);
    }
    atom(lo, AX);
    push(AX);
    atom(hi, AX);
    push(AX);
    atom(width, AX);
    push(AX);
}

fn row_pointers(dst: i64, src: i64, factors: i64, base: i64, start: i64, stride: i64) {
    atom(stride, AX);
    push(AX);
    row_arg(start, AX);
    push(AX);
    atom(left[dst], DI);
    atom(left[src], SI);
    atom(left[factors], DX);
    row_arg(base, CX);
    pop(8);
    pop(9);
}

fn emit_rows(loop: i64, handler: i64, replace: bool) {
    imm(AX, bit(!avx2_limit) | (bit(replace) << 1));
    byte(0xe8);
    runtime_ref(handler);
    immediate_op(0, SP, 24 + 16 * bit(handler == RT_BATCH32));
    restore_volatile();
    accumulate(binding[left[left[loop]]], AX);
    row_loops = row_loops + 1;
}

// A private dot product can use the same row kernel when the only
// observation of the accumulator is a final low-dword store.
fn dot_prefix(loop: i64, sum: i64) -> bool {
    let j = val[loop];
    let wrapper = link[sum];
    let store_node = link[wrapper];
    let inner = plain_range(wrapper);
    if inner == 0 {
        return false;
    }
    if !zero_literal(left[sum]) || !zero_literal(left[binding[left[left[loop]]]]) {
        return false;
    }
    if tag[store_node] != S_SET || link[store_node] != 0 || !refers(right[store_node], sum) {
        return false;
    }
    let dst = left[store_node];
    let base = lane_offset(dst, j, VEC32);
    let k = val[inner];
    if base < 0 || !fixed_row_arg(base, j, k, sum) {
        return false;
    }
    let lo = left[right[wrapper]];
    let hi = left[link[right[wrapper]]];
    if !fixed_row_arg(lo, j, k, sum) || !fixed_row_arg(hi, j, k, sum) {
        return false;
    }
    let update = link[link[k]];
    let mul = addend(update);
    if link[update] != 0 || !refers(left[update], sum) || tag[mul] != E_BINARY || val[mul] != '*' {
        return false;
    }
    var factors = left[mul];
    var src = right[mul];
    var start = lane_offset(factors, k, VEC32);
    if start < 0 {
        factors = right[mul];
        src = left[mul];
        start = lane_offset(factors, k, VEC32);
    }
    if start < 0 || !fixed_row_arg(start, j, k, sum) {
        return false;
    }
    if tag[src] != E_INDEX || ty[left[src]] != VEC32 || local_binding(left[src]) == 0 {
        return false;
    }
    let index = right[src];
    if tag[index] != E_BINARY || val[index] != '+' {
        return false;
    }
    var product = left[index];
    if !refers(right[index], j) {
        if !refers(product, j) {
            return false;
        }
        product = right[index];
    }
    let stride = row_stride(product, k);
    if stride == 0 || !fixed_row_arg(stride, j, k, sum) {
        return false;
    }
    row_shape(0, lo, hi, right[left[loop]]);
    row_pointers(dst, src, factors, base, start, stride);
    emit_rows(loop, RT_ROWS32, true);
    return true;
}
