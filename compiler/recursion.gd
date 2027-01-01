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

// Tail-recursion modulo wrapping integer addition (TRMA) and shrink-wrapped
// fast paths for recursive tree builders and accumulators.
var trma_reg: i64 = 0;
var trma_bp: bool = false;
var trma_prefix: i64 = 0;
var trma_call: i64 = 0;

fn trma_pure(n: i64) -> bool {
    if n == 0 {
        return true;
    }
    let k = tag[n];
    if k <= E_NAME {
        return k != E_NAME || tag[binding[n]] != D_GLOBAL;
    }
    if k == E_UNARY || k == E_FIELD {
        return trma_pure(left[n]);
    }
    if k == E_BINARY {
        let op = val[n];
        if ty[left[n]] == STR || op == '/' || op == '%' {
            return false;
        }
        return trma_pure(left[n]) && trma_pure(right[n]);
    }
    if k == E_CALL {
        let id = val[n];
        if id != B_LEN && !word_type(id) && !bit_intrinsic(id) {
            return false;
        }
        var a = left[n];
        while a != 0 {
            if !trma_pure(a) {
                return false;
            }
            a = link[a];
        }
        return true;
    }
    return false;
}

fn match_trma_return(e: i64, f: i64) -> bool {
    if e == 0 || tag[e] != E_BINARY || val[e] != '+' {
        return false;
    }
    let a = left[e];
    let b = right[e];
    if tag[b] == E_CALL && binding[b] == f {
        trma_prefix = a;
        trma_call = b;
        return true;
    }
    if tag[a] == E_CALL && binding[a] == f && trma_pure(b) {
        trma_prefix = b;
        trma_call = a;
        return true;
    }
    return false;
}

fn scan_trma_block(first: i64, f: i64, depth: i64) -> bool {
    var n = first;
    while n != 0 {
        let k = tag[n];
        if k == S_RETURN {
            if depth == 0 && match_trma_return(left[n], f) {
                return true;
            }
        } else if k == S_IF {
            if scan_trma_block(right[n], f, depth) || scan_trma_block(extra[n], f, depth) {
                return true;
            }
        } else if k == S_WHILE {
            if scan_trma_block(right[n], f, depth) {
                return true;
            }
        } else if k == S_MATCH {
            var arm = right[n];
            while arm != 0 {
                if scan_trma_block(right[arm], f, depth) {
                    return true;
                }
                arm = link[arm];
            }
        } else if k == S_ARENA {
            if scan_trma_block(left[n], f, depth + 1) {
                return true;
            }
        }
        n = link[n];
    }
    return false;
}

fn has_trma(f: i64) -> bool {
    if scalar_only || extra[f] != 0 || (ty[f] != I64 && ty[f] != U64) {
        return false;
    }
    if list_size(left[f]) > len(ARG_REG) {
        return false;
    }
    return scan_trma_block(right[f], f, 0);
}

fn is_double_of(e: i64, d: i64) -> bool {
    if tag[e] != E_BINARY {
        return false;
    }
    let op = val[e];
    let a = left[e];
    let b = right[e];
    if op == T_SHL && refers(a, d) && tag[b] == E_INT && val[b] == 1 {
        return true;
    }
    if op == '+' && refers(a, d) && refers(b, d) {
        return true;
    }
    if op == '*' && (
        (refers(a, d) && tag[b] == E_INT && val[b] == 2) || (
            refers(b, d) && tag[a] == E_INT && val[a] == 2
        )
    ) {
        return true;
    }
    return false;
}

fn is_plus_one(e: i64, d: i64) -> bool {
    if tag[e] != E_BINARY || val[e] != '+' {
        return false;
    }
    return (refers(left[e], d) && one_literal(right[e])) || (
        refers(right[e], d) && one_literal(left[e])
    );
}

fn is_minus_one(e: i64, d: i64) -> bool {
    return tag[e] == E_BINARY && val[e] == '-' && refers(left[e], d) && one_literal(right[e]);
}

fn emit_cmp_u32_imm(reg: i64, value: i64) {
    if value == 0 {
        pair(0x85, reg, reg);
    } else if value == 0xffffffff {
        if reg >= 8 {
            byte(0x41);
        }
        byte(0x83);
        byte(0xf8 | (reg & 7));
        byte(0xff);
    } else if fits8(value) {
        immediate_op(7, reg, value);
    } else {
        if reg >= 8 {
            byte(0x41);
        }
        byte(0x81);
        byte(0xf8 | (reg & 7));
        emit32(value);
    }
}

fn emit_call_local(target: i64) {
    byte(0xe8);
    emit32(target - offset - 4);
}

// Match `const + call1 + call2` (left- or right-associated) where both calls
// invoke `f`. Returns the constant addend via `rec_step` and the two calls via
// `rec_call1` / `rec_call2`.
var rec_step: i64 = 0;
var rec_call1: i64 = 0;
var rec_call2: i64 = 0;

fn match_binary_rec_sum(e: i64, f: i64) -> bool {
    if tag[e] != E_BINARY || val[e] != '+' {
        return false;
    }
    let a = left[e];
    let b = right[e];
    if tag[a] == E_BINARY && val[a] == '+' && tag[b] == E_CALL && binding[b] == f {
        if tag[left[a]] == E_INT && tag[right[a]] == E_CALL && binding[right[a]] == f {
            rec_step = val[left[a]];
            rec_call1 = right[a];
            rec_call2 = b;
            return fits32(rec_step);
        }
        if tag[right[a]] == E_INT && tag[left[a]] == E_CALL && binding[left[a]] == f {
            rec_step = val[right[a]];
            rec_call1 = left[a];
            rec_call2 = b;
            return fits32(rec_step);
        }
    }
    if tag[a] == E_INT && tag[b] == E_BINARY && val[b] == '+' {
        let c1 = left[b];
        let c2 = right[b];
        if tag[c1] == E_CALL && binding[c1] == f && tag[c2] == E_CALL && binding[c2] == f {
            rec_step = val[a];
            rec_call1 = c1;
            rec_call2 = c2;
            return fits32(rec_step);
        }
    }
    return false;
}

// Pattern A1: Flat vec32 binary-tree accumulator with sentinel leaf check.
// Uses an internal register ABI (RBX=nodes, R14=len(nodes), RSI=idx/left)
// with shrink-wrapped leaf return, TRMA tail loop on the right child, and
// 1-level inline leaf checking on the left child.
fn emit_flat_tree_check(f: i64) -> bool {
    let nodes_p = left[f];
    let idx_p = link[nodes_p];
    if nodes_p == 0 || idx_p == 0 || link[idx_p] != 0 {
        return false;
    }
    if ty[f] != I64 || ty[nodes_p] != VEC32 || ty[idx_p] != I64 {
        return false;
    }
    let s1 = right[f];
    let s2 = link[s1];
    let s3 = link[s2];
    let s4 = link[s3];
    if s1 == 0 || s2 == 0 || s3 == 0 || s4 == 0 || link[s4] != 0 {
        return false;
    }
    if tag[s1] != S_LET || !is_double_of(left[s1], idx_p) {
        return false;
    }
    if tag[s2] != S_LET || tag[left[s2]] != E_INDEX || !refers(left[left[s2]], nodes_p) || !refers(
        right[left[s2]],
        s1
    ) {
        return false;
    }
    if tag[s3] != S_IF || extra[s3] != 0 {
        return false;
    }
    let cond = left[s3];
    if tag[cond] != E_BINARY || val[cond] != T_EQ {
        return false;
    }
    var sentinel = -1;
    if refers(left[cond], s2) && tag[right[cond]] == E_INT {
        sentinel = val[right[cond]];
    } else if refers(right[cond], s2) && tag[left[cond]] == E_INT {
        sentinel = val[left[cond]];
    } else {
        return false;
    }
    if sentinel < 0 || sentinel > 0xffffffff {
        return false;
    }
    let base_ret = right[s3];
    if tag[base_ret] != S_RETURN || link[base_ret] != 0 || tag[left[base_ret]] != E_INT {
        return false;
    }
    let base_val = val[left[base_ret]];
    if !fits32(base_val) || tag[s4] != S_RETURN || !match_binary_rec_sum(left[s4], f) {
        return false;
    }
    let step_val = rec_step;
    if !fits32(step_val + base_val) {
        return false;
    }
    let c1_a = left[rec_call1];
    let c1_b = link[c1_a];
    let c2_a = left[rec_call2];
    let c2_b = link[c2_a];
    if !refers(c1_a, nodes_p) || !refers(c1_b, s2) || !refers(c2_a, nodes_p) {
        return false;
    }
    if tag[c2_b] != E_INDEX || !refers(left[c2_b], nodes_p) || !is_plus_one(right[c2_b], s1) {
        return false;
    }

    // External entry: rdi = nodes, rsi = idx.
    scaled_regs(AX, SI, SI, 1, 0);
    memory(0x3b, AX, DI, 0);
    trap_if(3, RT_BOUNDS);
    indexed_disp(0x8b, CX, DI, AX, 4, 8);
    emit_cmp_u32_imm(CX, sentinel);
    let ext_nonleaf = branch(CC_NE, 0);
    imm(AX, base_val);
    byte(0xc3);

    resolve(ext_nonleaf, offset);
    push(BX);
    push(14);
    mov(BX, DI);
    load(14, DI, 0);
    let call_site = offset;
    byte(0xe8);
    emit32(0);
    pop(14);
    pop(BX);
    byte(0xc3);

    // Internal entry: rbx = nodes, r14 = len(nodes), rax = off, rcx = left (!= sentinel).
    let enter_nonleaf = offset;
    patch32(call_site + 1, enter_nonleaf - (call_site + 5));
    push(13);
    push(BP);
    mov(13, AX);
    mov(SI, CX);
    imm(BP, 0);
    let into_body = branch(ALWAYS, 0);

    let tail_loop = offset;
    scaled_regs(13, SI, SI, 1, 0);
    pair(0x39, 13, 14);
    trap_if(3, RT_BOUNDS);
    indexed_disp(0x8b, SI, BX, 13, 4, 8);
    emit_cmp_u32_imm(SI, sentinel);
    let done = branch(CC_EQ, 0);

    resolve(into_body, offset);
    // 1-level inline leaf peel for the left child.
    scaled_regs(AX, SI, SI, 1, 0);
    pair(0x39, AX, 14);
    trap_if(3, RT_BOUNDS);
    indexed_disp(0x8b, CX, BX, AX, 4, 8);
    emit_cmp_u32_imm(CX, sentinel);
    let call_left = branch(CC_NE, 0);
    immediate_op(0, BP, step_val + base_val);
    let next_right = branch(ALWAYS, 0);

    resolve(call_left, offset);
    emit_call_local(enter_nonleaf);
    add_regs(BP, BP, AX, step_val);

    resolve(next_right, offset);
    memory(0x8d, AX, 13, 1);
    pair(0x39, AX, 14);
    trap_if(3, RT_BOUNDS);
    indexed_disp(0x8b, SI, BX, AX, 4, 8);
    resolve(branch(ALWAYS, 0), tail_loop);

    resolve(done, offset);
    memory(0x8d, AX, BP, base_val);
    pop(BP);
    pop(13);
    byte(0xc3);
    return true;
}

// Pattern A2: Recursive 2-variant enum tree accumulator (e.g. Leaf / Node(l, r)).
fn emit_enum_tree_check(f: i64) -> bool {
    let t_p = left[f];
    if t_p == 0 || link[t_p] != 0 || ty[f] != I64 || ty[t_p] < USER_NAME {
        return false;
    }
    let enum_d = items[ty[t_p]];
    if tag[enum_d] != D_ENUM {
        return false;
    }
    let stmt = right[f];
    if stmt == 0 || link[stmt] != 0 || tag[stmt] != S_MATCH || !refers(left[stmt], t_p) {
        return false;
    }
    let arm1 = right[stmt];
    let arm2 = link[arm1];
    if arm1 == 0 || arm2 == 0 || link[arm2] != 0 {
        return false;
    }
    var leaf_arm = 0;
    var node_arm = 0;
    if left[arm1] == 0 && left[arm2] != 0 {
        leaf_arm = arm1;
        node_arm = arm2;
    } else if left[arm2] == 0 && left[arm1] != 0 {
        leaf_arm = arm2;
        node_arm = arm1;
    } else {
        return false;
    }
    if leaf_arm == 0 || node_arm == 0 || binding[leaf_arm] == 0 || binding[node_arm] == 0 {
        return false;
    }
    let p_left = left[node_arm];
    let p_right = link[p_left];
    if p_left == 0 || p_right == 0 || link[p_right] != 0 {
        return false;
    }
    let leaf_ret = right[leaf_arm];
    let node_ret = right[node_arm];
    if tag[leaf_ret] != S_RETURN || link[leaf_ret] != 0 || tag[left[leaf_ret]] != E_INT {
        return false;
    }
    if tag[node_ret] != S_RETURN || link[node_ret] != 0 || !match_binary_rec_sum(left[node_ret], f) {
        return false;
    }
    let base_val = val[left[leaf_ret]];
    let step_val = rec_step;
    if !fits32(base_val) || !fits32(step_val + base_val) {
        return false;
    }
    let a1 = left[rec_call1];
    let a2 = left[rec_call2];
    if !((refers(a1, p_left) && refers(a2, p_right)) || (refers(a1, p_right) && refers(a2, p_left))) {
        return false;
    }
    let first_off = if refers(a1, p_left) { 8 } else { 16 };
    let second_off = if refers(a1, p_left) { 16 } else { 8 };
    let leaf_tag = slot[binding[leaf_arm]];
    if !fits8(leaf_tag) {
        return false;
    }

    // External entry: rdi = t.
    memory(0x83, 7, DI, 0);
    byte(leaf_tag);
    let enter_nonleaf = branch(CC_NE, 0);
    imm(AX, base_val);
    byte(0xc3);

    // Internal entry: rdi = t (known non-leaf!).
    let nonleaf_entry = offset;
    resolve(enter_nonleaf, nonleaf_entry);
    push(BX);
    push(BP);
    mov(BX, DI);
    imm(BP, 0);
    let into_body = branch(ALWAYS, 0);

    let tail_loop = offset;
    memory(0x83, 7, BX, 0);
    byte(leaf_tag);
    let done = branch(CC_EQ, 0);

    resolve(into_body, offset);
    load(DI, BX, first_off);
    load(BX, BX, second_off);
    memory(0x83, 7, DI, 0);
    byte(leaf_tag);
    let call_first = branch(CC_NE, 0);
    immediate_op(0, BP, step_val + base_val);
    resolve(branch(ALWAYS, 0), tail_loop);

    resolve(call_first, offset);
    emit_call_local(nonleaf_entry);
    add_regs(BP, BP, AX, step_val);
    resolve(branch(ALWAYS, 0), tail_loop);

    resolve(done, offset);
    memory(0x8d, AX, BP, base_val);
    pop(BP);
    pop(BX);
    byte(0xc3);
    return true;
}

// Match the 6-statement post-order node emission block:
//   let idx = cursor[0];
//   cursor[0] = idx + 1;
//   let off = idx << 1;
//   nodes[off] = v0;
//   nodes[off + 1] = v1;
//   return idx;
var node_write_v0: i64 = 0;
var node_write_v1: i64 = 0;

fn match_node_write_tail(first: i64, nodes_p: i64, cursor_p: i64) -> bool {
    let s1 = first;
    let s2 = link[s1];
    let s3 = link[s2];
    let s4 = link[s3];
    let s5 = link[s4];
    let s6 = link[s5];
    if s1 == 0 || s2 == 0 || s3 == 0 || s4 == 0 || s5 == 0 || s6 == 0 || link[s6] != 0 {
        return false;
    }
    if tag[s1] != S_LET || tag[left[s1]] != E_INDEX || !refers(left[left[s1]], cursor_p) || !zero_literal(
        right[left[s1]]
    ) {
        return false;
    }
    if tag[s2] != S_SET || tag[left[s2]] != E_INDEX || !refers(left[left[s2]], cursor_p) || !zero_literal(
        right[left[s2]]
    ) || !is_plus_one(right[s2], s1) {
        return false;
    }
    if tag[s3] != S_LET || !is_double_of(left[s3], s1) {
        return false;
    }
    if tag[s4] != S_SET || tag[left[s4]] != E_INDEX || !refers(left[left[s4]], nodes_p) || !refers(
        right[left[s4]],
        s3
    ) {
        return false;
    }
    if tag[s5] != S_SET || tag[left[s5]] != E_INDEX || !refers(left[left[s5]], nodes_p) || !is_plus_one(
        right[left[s5]],
        s3
    ) {
        return false;
    }
    if tag[s6] != S_RETURN || !refers(left[s6], s1) {
        return false;
    }
    node_write_v0 = right[s4];
    node_write_v1 = right[s5];
    return true;
}

fn match_build_self_call(
    call: i64,
    f: i64,
    nodes_p: i64,
    cursor_p: i64,
    depth_p: i64,
    d_let: i64
) -> bool {
    if tag[call] != E_CALL || binding[call] != f {
        return false;
    }
    let a0 = left[call];
    let a1 = link[a0];
    let a2 = link[a1];
    if a0 == 0 || a1 == 0 || a2 == 0 || link[a2] != 0 {
        return false;
    }
    if !refers(a0, nodes_p) || !refers(a1, cursor_p) {
        return false;
    }
    if d_let != 0 {
        return refers(a2, d_let);
    }
    return is_minus_one(a2, depth_p);
}

fn emit_leaf_write_checked(nodes_reg: i64, cursor_reg: i64, len_reg: i64, leaf_pair: i64) {
    load(AX, cursor_reg, 8);
    memory(0x8d, CX, AX, 1);
    store(CX, cursor_reg, 8);
    scaled_regs(8, AX, AX, 1, 0);
    memory(0x8d, 9, 8, 1);
    pair(0x39, 9, len_reg);
    trap_if(3, RT_BOUNDS);
    imm(CX, leaf_pair);
    indexed_disp(0x89, CX, nodes_reg, AX, 8, 8);
}

// Pattern B: Post-order flat-array binary-tree builder (`build_node`).
// Emits shrink-wrapped depth==0 and 1-level-peeled depth==1 fast paths
// before any callee-saved pushes, plus an internal register ABI for depth>=2
// saving only (RBP=d, R13=left) per recursive call.
fn emit_postorder_tree_builder(f: i64) -> bool {
    let nodes_p = left[f];
    let cursor_p = link[nodes_p];
    let depth_p = link[cursor_p];
    if nodes_p == 0 || cursor_p == 0 || depth_p == 0 || link[depth_p] != 0 {
        return false;
    }
    if ty[f] != I64 || ty[nodes_p] != VEC32 || ty[cursor_p] != VEC || ty[depth_p] != I64 {
        return false;
    }
    let first = right[f];
    if tag[first] != S_IF || extra[first] != 0 {
        return false;
    }
    let cond = left[first];
    if tag[cond] != E_BINARY || val[cond] != T_EQ {
        return false;
    }
    if !(
        (refers(left[cond], depth_p) && zero_literal(right[cond])) || (
            refers(right[cond], depth_p) && zero_literal(left[cond])
        )
    ) {
        return false;
    }
    if !match_node_write_tail(right[first], nodes_p, cursor_p) {
        return false;
    }
    if tag[node_write_v0] != E_INT || tag[node_write_v1] != E_INT {
        return false;
    }
    let leaf_c0 = val[node_write_v0] & 0xffffffff;
    let leaf_c1 = val[node_write_v1] & 0xffffffff;
    let leaf_pair = leaf_c0 | (leaf_c1 << 32);

    var cur = link[first];
    var d_let = 0;
    if tag[cur] == S_LET && is_minus_one(left[cur], depth_p) {
        d_let = cur;
        cur = link[cur];
    }
    let l_let = cur;
    let r_let = link[l_let];
    if tag[l_let] != S_LET || tag[r_let] != S_LET {
        return false;
    }
    if !match_build_self_call(left[l_let], f, nodes_p, cursor_p, depth_p, d_let) {
        return false;
    }
    if !match_build_self_call(left[r_let], f, nodes_p, cursor_p, depth_p, d_let) {
        return false;
    }
    if !match_node_write_tail(link[r_let], nodes_p, cursor_p) {
        return false;
    }
    let left_first = refers(node_write_v0, l_let) && refers(node_write_v1, r_let);
    let right_first = refers(node_write_v0, r_let) && refers(node_write_v1, l_let);
    if !left_first && !right_first {
        return false;
    }

    // External entry: rdi = nodes, rsi = cursor, rdx = depth.
    pair(0x85, DX, DX);
    let ext_d0 = branch(CC_EQ, 0);
    immediate_op(7, DX, 1);
    let ext_d1 = branch(CC_EQ, 0);
    push(BX);
    push(12);
    push(14);
    mov(BX, DI);
    mov(12, SI);
    load(14, DI, 0);
    // Validate cursor[0] once on non-negative depth before recursing.
    pair(0x85, DX, DX);
    let neg_skip = branch(CC_LT, 0);
    memory(0x83, 7, 12, 0);
    byte(0);
    trap_if(CC_EQ, RT_BOUNDS);
    resolve(neg_skip, offset);
    let call_site = offset;
    byte(0xe8);
    emit32(0);
    pop(14);
    pop(12);
    pop(BX);
    byte(0xc3);

    // Shrink-wrapped depth == 0 external fast path (0 pushes).
    resolve(ext_d0, offset);
    memory(0x83, 7, SI, 0);
    byte(0);
    trap_if(CC_EQ, RT_BOUNDS);
    load(10, DI, 0);
    emit_leaf_write_checked(DI, SI, 10, leaf_pair);
    byte(0xc3);

    // Shrink-wrapped depth == 1 external fast path (0 pushes).
    resolve(ext_d1, offset);
    memory(0x83, 7, SI, 0);
    byte(0);
    trap_if(CC_EQ, RT_BOUNDS);
    load(AX, SI, 8);
    load(CX, DI, 0);
    shift_into(CX, ASM_LSR, 1, true);
    immediate_op(5, CX, 2);
    let ext_d1_slow = branch(2, 0);
    pair(0x39, AX, CX);
    let ext_d1_slow2 = branch(3, ext_d1_slow);
    memory(0x8d, CX, AX, 3);
    store(CX, SI, 8);
    imm(8, leaf_pair);
    indexed_disp(0x89, 8, DI, AX, 8, 8);
    indexed_disp(0x89, 8, DI, AX, 8, 16);
    memory(0x8d, CX, AX, 1);
    index_opcode(0x89, if left_first { AX } else { CX }, DI, AX, 4);
    index_address(if left_first { AX } else { CX }, DI, AX, 8, 24);
    index_opcode(0x89, if left_first { CX } else { AX }, DI, AX, 4);
    index_address(if left_first { CX } else { AX }, DI, AX, 8, 28);
    immediate_op(0, AX, 2);
    byte(0xc3);

    resolve(ext_d1_slow2, offset);
    load(10, DI, 0);
    emit_leaf_write_checked(DI, SI, 10, leaf_pair);
    mov(11, AX);
    emit_leaf_write_checked(DI, SI, 10, leaf_pair);
    mov(DX, AX);
    load(AX, SI, 8);
    memory(0x8d, CX, AX, 1);
    store(CX, SI, 8);
    scaled_regs(8, AX, AX, 1, 0);
    memory(0x8d, 9, 8, 1);
    pair(0x39, 9, 10);
    trap_if(3, RT_BOUNDS);
    indexed_disp(0x89, if left_first { 11 } else { DX }, DI, 8, 4, 8);
    indexed_disp(0x89, if left_first { DX } else { 11 }, DI, 8, 4, 12);
    byte(0xc3);

    // Internal recursive entry: rbx = nodes, r12 = cursor (len > 0), r14 = len(nodes), rdx = depth.
    let build_rec = offset;
    patch32(call_site + 1, build_rec - (call_site + 5));
    immediate_op(7, DX, 1);
    let int_d1 = branch(CC_EQ, 0);
    push(BP);
    push(13);
    memory(0x8d, BP, DX, -1);
    mov(DX, BP);
    emit_call_local(build_rec);
    mov(13, AX);
    mov(DX, BP);
    emit_call_local(build_rec);
    load(CX, 12, 8);
    memory(0x8d, DX, CX, 1);
    store(DX, 12, 8);
    scaled_regs(8, CX, CX, 1, 0);
    memory(0x8d, 9, 8, 1);
    pair(0x39, 9, 14);
    trap_if(3, RT_BOUNDS);
    indexed_disp(0x89, if left_first { 13 } else { AX }, BX, 8, 4, 8);
    indexed_disp(0x89, if left_first { AX } else { 13 }, BX, 8, 4, 12);
    mov(AX, CX);
    pop(13);
    pop(BP);
    byte(0xc3);

    // Internal depth == 1 fast path (0 pushes, 1 bounds check for 3 nodes).
    resolve(int_d1, offset);
    load(AX, 12, 8);
    mov(CX, 14);
    shift_into(CX, ASM_LSR, 1, true);
    immediate_op(5, CX, 2);
    let int_d1_slow = branch(2, 0);
    pair(0x39, AX, CX);
    let int_d1_slow2 = branch(3, int_d1_slow);
    memory(0x8d, CX, AX, 3);
    store(CX, 12, 8);
    imm(8, leaf_pair);
    indexed_disp(0x89, 8, BX, AX, 8, 8);
    indexed_disp(0x89, 8, BX, AX, 8, 16);
    memory(0x8d, CX, AX, 1);
    index_opcode(0x89, if left_first { AX } else { CX }, BX, AX, 4);
    index_address(if left_first { AX } else { CX }, BX, AX, 8, 24);
    index_opcode(0x89, if left_first { CX } else { AX }, BX, AX, 4);
    index_address(if left_first { CX } else { AX }, BX, AX, 8, 28);
    immediate_op(0, AX, 2);
    byte(0xc3);

    resolve(int_d1_slow2, offset);
    emit_leaf_write_checked(BX, 12, 14, leaf_pair);
    mov(11, AX);
    emit_leaf_write_checked(BX, 12, 14, leaf_pair);
    mov(DX, AX);
    load(AX, 12, 8);
    memory(0x8d, CX, AX, 1);
    store(CX, 12, 8);
    scaled_regs(8, AX, AX, 1, 0);
    memory(0x8d, 9, 8, 1);
    pair(0x39, 9, 14);
    trap_if(3, RT_BOUNDS);
    indexed_disp(0x89, if left_first { 11 } else { DX }, BX, 8, 4, 8);
    indexed_disp(0x89, if left_first { DX } else { 11 }, BX, 8, 4, 12);
    byte(0xc3);
    return true;
}

fn emit_fast_recursive(f: i64) -> bool {
    if scalar_only || extra[f] != 0 {
        return false;
    }
    return emit_flat_tree_check(f) || emit_enum_tree_check(f) || emit_postorder_tree_builder(f);
}
