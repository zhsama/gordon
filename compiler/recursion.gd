// Calls within one recursive component compare the callee's new measure
// with the caller's entry value. No indirect call carries a process-wide
// "last measure": siblings and independent components start afresh.
var measured_functions: i64 = 0;
var recursion_group: vec32 = vec32(0);

fn previous_measure(f: i64) -> i64 {
    if current_fn == 0 {
        return 0;
    }
    if f != current_fn && (
        len(recursion_group) == 0 || recursion_group[val[f]] != recursion_group[val[current_fn]]
    ) {
        return 0;
    }
    return measure_rule(current_fn);
}

// Tarjan's algorithm on the existing reverse call graph. Reversing all
// edges preserves SCCs. Explicit parent links avoid using the host stack
// for long chains. A visited name with no group is on the active stack.
fn classify_recursion() {
    if measured_functions < 2 {
        return;
    }
    recursion_group = vec32(next_name);
    arena {
        let index = vec32(next_name);
        let low = vec32(next_name);
        let parent = vec32(next_name);
        let edge = vec32(next_name);
        let stack = vec32(next_name);
        var top = 0;
        var counter = 0;
        var d = first_decl;
        while d != 0 {
            if tag[d] == D_FN && index[val[d]] == 0 {
                var v = val[d];
                while v != 0 {
                    if index[v] == 0 {
                        counter = counter + 1;
                        index[v] = counter;
                        low[v] = counter;
                        edge[v] = incoming[v];
                        stack[top] = v;
                        top = top + 1;
                    }
                    let e = edge[v];
                    if e != 0 {
                        edge[v] = prev_call[e];
                        // Global initializers have no caller.
                        if caller[e] != 0 {
                            let other = val[caller[e]];
                            if index[other] == 0 {
                                parent[other] = v;
                                v = other;
                            } else if recursion_group[other] == 0 && index[other] < low[v] {
                                low[v] = index[other];
                            }
                        }
                    } else {
                        if low[v] == index[v] {
                            var w = 0;
                            while w != v {
                                top = top - 1;
                                w = stack[top];
                                recursion_group[w] = v;
                            }
                        }
                        let p = parent[v];
                        if p != 0 && low[v] < low[p] {
                            low[p] = low[v];
                        }
                        v = p;
                    }
                }
            }
            d = link[d];
        }
    }
}

// A vectorized partition can permute equal-rank elements differently.
// Only substitute it when the entire consumer is a closed in-place sort:
// no contracts, callbacks, observed split points or other writes.
fn binary_refs(n: i64, op: i64, a: i64, b: i64) -> bool {
    return binary_op(n, op) && refers(left[n], a) && refers(right[n], b);
}

fn sort_half(stmt: i64, f: i64, lo: i64, hi: i64) -> bool {
    let action = right[stmt];
    let call = left[action];
    if tag[stmt] != S_IF || extra[stmt] != 0 || !binary_refs(left[stmt], '<', lo, hi) || tag[action] != S_EXPR || link[
        action
    ] != 0 || tag[call] != E_CALL || binding[call] != f {
        return false;
    }
    let array = left[call];
    return refers(array, left[f]) && refers(link[array], lo) && refers(link[link[array]], hi);
}

fn sort_halves(stmt: i64, f: i64, lo: i64, hi: i64, i: i64, j: i64) -> bool {
    if tag[lo] == D_PARAM {
        return sort_half(stmt, f, lo, j) && sort_half(link[stmt], f, i, hi) && link[link[stmt]] == 0;
    }
    let test = left[stmt];
    if tag[stmt] != S_IF || link[stmt] != 0 || !binary_op(test, '<') || !binary_refs(
        left[test],
        '-',
        j,
        lo
    ) || !binary_refs(right[test], '-', hi, i) {
        return false;
    }
    let a = right[stmt];
    let b = extra[stmt];
    let up = link[a];
    let down = link[b];
    return sort_half(a, f, lo, j) && sort_half(b, f, i, hi) && tag[up] == S_SET && refers(
        left[up],
        lo
    ) && refers(right[up], i) && link[up] == 0 && tag[down] == S_SET && refers(left[down], hi) && refers(
        right[down],
        j
    ) && link[down] == 0;
}

fn decrements(stmt: i64, d: i64) -> bool {
    return tag[stmt] == S_SET && refers(left[stmt], d) && minus_one(right[stmt], d);
}

fn partition_scan(loop: i64, data: i64, index: i64, pivot: i64, up: bool) -> bool {
    let test = left[loop];
    let step = right[loop];
    return plain_loop(loop) && binary_op(test, if up { '<' } else { '>' }) && reduction_source(
        left[test],
        index
    ) == data && refers(right[test], pivot) && link[step] == 0 && (
        if up { increments(step, index) } else { decrements(step, index) }
    );
}

fn partition_body(loop: i64, data: i64, pivot: i64, i: i64, j: i64) -> bool {
    if !plain_loop(loop) || !binary_refs(left[loop], T_LE, i, j) {
        return false;
    }
    let a = right[loop];
    let b = link[a];
    let swap = link[b];
    if !partition_scan(a, data, i, pivot, true) || !partition_scan(b, data, j, pivot, false) || tag[
        swap
    ] != S_IF || extra[swap] != 0 || link[swap] != 0 || !binary_refs(left[swap], T_LE, i, j) {
        return false;
    }
    let tmp = right[swap];
    let step = link[link[link[tmp]]];
    return swaps_elements(tmp, left[left[a]], left[left[b]]) && increments(step, i) && decrements(
        link[step],
        j
    ) && link[link[step]] == 0;
}

fn sort_body(f: i64, data: i64, lo: i64, hi: i64, first: i64) -> bool {
    if tag[first] != S_LET {
        return false;
    }
    var pivot = first;
    var mid = right[left[first]];
    if tag[left[first]] != E_INDEX {
        mid = left[first];
        pivot = link[first];
        if !refers(right[left[pivot]], first) {
            return false;
        }
    }
    let half = right[mid];
    if tag[pivot] != S_LET || tag[left[pivot]] != E_INDEX || !refers(left[left[pivot]], data) || !binary_op(
        mid,
        '+'
    ) || !refers(left[mid], lo) || !binary_op(half, T_SHR) || !one_literal(right[half]) || !binary_refs(
        left[half],
        '-',
        hi,
        lo
    ) {
        return false;
    }
    let i = link[pivot];
    let j = link[i];
    let loop = link[j];
    return tag[i] == S_VAR && refers(left[i], lo) && tag[j] == S_VAR && refers(left[j], hi) && partition_body(
        loop,
        data,
        pivot,
        i,
        j
    ) && sort_halves(link[loop], f, lo, hi, i, j);
}

fn recursive_sort(f: i64) -> bool {
    let data = left[f];
    if ty[f] != VOID || extra[f] != 0 || (ty[data] != VEC && ty[data] != VEC32) {
        return false;
    }
    let lo = link[data];
    let hi = link[lo];
    if ty[lo] != I64 || ty[hi] != I64 || link[hi] != 0 {
        return false;
    }
    let first = right[f];
    if tag[first] == S_IF {
        let ret = right[first];
        return binary_refs(left[first], T_GE, lo, hi) && extra[first] == 0 && tag[ret] == S_RETURN && link[
            ret
        ] == 0 && left[ret] == 0 && sort_body(f, data, lo, hi, link[first]);
    }
    let second = link[first];
    let loop = link[second];
    return tag[first] == S_VAR && refers(left[first], lo) && tag[second] == S_VAR && refers(
        left[second],
        hi
    ) && plain_loop(loop) && link[loop] == 0 && binary_refs(left[loop], '<', first, second) && sort_body(
        f,
        data,
        first,
        second,
        right[loop]
    );
}

// At function entry the arguments are still in DI, SI and DX. Dispatch
// before the prologue so a valid vector sort needs no Gordon stack frame.
fn sort_dispatch(f: i64) {
    if scalar_only || sse2_only || avx2_limit || !recursive_sort(f) {
        return;
    }
    memory(0x3b, SI, DI, 0);
    var slow = branch(3, 0);
    memory(0x3b, DX, DI, 0);
    slow = branch(3, slow);
    memory(0x8d, AX, SI, 64);
    pair(0x39, DX, AX);
    slow = branch(CC_LT, slow);
    byte(0xe8);
    runtime_ref(RT_AVX2);
    append("\x41\x80\x7f\x31\x01");
    jump_opcode(CC_EQ);
    runtime_ref(if storage_width(ty[left[f]]) == 4 { RT_SORT32 } else { RT_SORT64 });
    resolve(slow, offset);
}
