// A byte store observes only the low eight bits. Recognize affine writes
// c + a*i + b*(i >> s) modulo 256. Aligned 16-byte blocks have a uniform
// shifted term for s >= 4. All other terms must be non-trapping and pure.
var fill_slope: i64 = 0;
var fill_shift: i64 = 0;
var fill_delta: i64 = 0;

fn affine_byte(n: i64, index: i64, factor: i64) -> bool {
    if tag[n] == E_INT {
        return true;
    }
    if tag[n] == E_NAME {
        if refers(n, index) {
            fill_slope = fill_slope + factor;
        }
        return true;
    }
    if tag[n] == E_UNARY && val[n] == '-' {
        return affine_byte(left[n], index, -factor);
    }
    if tag[n] != E_BINARY {
        return false;
    }
    let op = val[n];
    let a = left[n];
    let b = right[n];
    if op == '+' || op == '-' {
        var scale = factor;
        if op == '-' {
            scale = -scale;
        }
        return affine_byte(a, index, factor) && affine_byte(b, index, scale);
    }
    if op == '*' && tag[a] == E_INT {
        return affine_byte(b, index, factor * val[a]);
    }
    if tag[b] != E_INT {
        return false;
    }
    if op == '*' {
        return affine_byte(a, index, factor * val[b]);
    }
    if op == '&' && (val[b] & 255) == 255 {
        return affine_byte(a, index, factor);
    }
    if op == T_SHL {
        return affine_byte(a, index, factor << val[b]);
    }
    let shift = val[b] & 63;
    if op == T_SHR && refers(a, index) && shift >= 4 && (fill_shift == 0 || fill_shift == shift) {
        fill_shift = shift;
        fill_delta = fill_delta + factor;
        return true;
    }
    return false;
}

var mod_slope: i64 = 0;
var mod_bias: i64 = 0;

fn match_scaled_index(e: i64, item: i64) -> i64 {
    if refers(e, item) {
        return 1;
    }
    if tag[e] == E_BINARY && val[e] == '*' {
        if refers(left[e], item) && tag[right[e]] == E_INT && val[right[e]] > 0 && val[right[e]] <= 0x3fffffff {
            return val[right[e]];
        }
        if refers(right[e], item) && tag[left[e]] == E_INT && val[left[e]] > 0 && val[left[e]] <= 0x3fffffff {
            return val[left[e]];
        }
    }
    return 0;
}

fn valid_mod_bias(e: i64, item: i64, init: i64, data: i64) -> bool {
    if tag[e] == E_INT {
        return val[e] >= 0;
    }
    let d = local_binding(e);
    return d != 0 && d != item && d != init && d != data;
}

fn match_mod_linear(e: i64, item: i64, init: i64, data: i64) -> bool {
    mod_slope = match_scaled_index(e, item);
    if mod_slope != 0 {
        mod_bias = 0;
        return true;
    }
    if tag[e] != E_BINARY || val[e] != '+' {
        return false;
    }
    let a = left[e];
    let b = right[e];
    mod_slope = match_scaled_index(a, item);
    if mod_slope != 0 && valid_mod_bias(b, item, init, data) {
        mod_bias = b;
        return true;
    }
    mod_slope = match_scaled_index(b, item);
    if mod_slope != 0 && valid_mod_bias(a, item, init, data) {
        mod_bias = a;
        return true;
    }
    return false;
}

var mod_fallback: bool = false;

fn mod_fill_prefix(n: i64, item: i64, init: i64, data: i64, rhs: i64) -> bool {
    if mod_fallback || tag[rhs] != E_BINARY || val[rhs] != '%' || ty[rhs] != I64 {
        return false;
    }
    let mod_node = right[rhs];
    if tag[mod_node] != E_INT || val[mod_node] <= 1 || val[mod_node] > 0x3fffffff {
        return false;
    }
    if !match_mod_linear(left[rhs], item, init, binding[data]) {
        return false;
    }
    save_volatile();
    read_value(binding[data], DI);
    read_value(binding[right[left[n]]], SI);
    if mod_bias != 0 {
        atom(mod_bias, DX);
    } else {
        imm(DX, 0);
    }
    imm(CX, mod_slope);
    imm(8, val[mod_node]);
    imm(9, storage_width(ty[data]) | (bit(!avx2_limit) << 4));
    byte(0xe8);
    runtime_ref(RT_MOD_FILL);
    restore_volatile();
    save_value(init, AX);
    vector_loops = vector_loops + 1;
    return true;
}

fn clean_range_wrapper(w: i64) -> i64 {
    if tag[w] != S_IF || extra[w] != 0 || tag[left[w]] != E_BOOL || val[left[w]] == 0 {
        return 0;
    }
    let init = right[w];
    let limit = link[init];
    let loop = link[limit];
    if tag[init] != S_VAR || tag[limit] != S_LET || tag[loop] != S_WHILE || link[loop] != 0 {
        return 0;
    }
    if val[loop] == 0 || extra[loop] != 0 || slot[loop] != 0 || !zero_literal(left[init]) {
        return 0;
    }
    return loop;
}

fn same_range_hi(hi1: i64, hi2: i64, arr_decl: i64) -> bool {
    let e1 = extent(hi1);
    let e2 = extent(hi2);
    if covered_by_size(e1, e2) && covered_by_size(e2, e1) {
        return true;
    }
    if tag[hi2] == E_CALL && val[hi2] == B_LEN && refers(left[hi2], arr_decl) {
        if tag[hi1] == E_CALL && val[hi1] == B_LEN && refers(left[hi1], arr_decl) {
            return true;
        }
        if tag[arr_decl] == S_LET && tag[left[arr_decl]] == E_CALL && array_type(
            val[left[arr_decl]]
        ) {
            let sz = extent(left[left[arr_decl]]);
            return covered_by_size(e1, sz) && covered_by_size(sz, e1);
        }
    }
    return false;
}

// Fuse `for i in 0..n { v[i] = (a*i + b) % m; }` followed immediately by
// `var s = ...; for i in 0..len(v) { s = s + v[i]; }` into a single aligned
// pass that writes every element of v and accumulates s simultaneously.
fn fuse_mod_fill_sum(wrapper: i64) -> i64 {
    if scalar_only || parallel_workers > 1 || mod_fallback {
        return wrapper;
    }
    let loop = clean_range_wrapper(wrapper);
    if loop == 0 {
        return wrapper;
    }
    let init = right[wrapper];
    let limit = link[init];
    let item = val[loop];
    let action = link[link[item]];
    if action == 0 || link[action] != 0 || tag[action] != S_SET {
        return wrapper;
    }
    let dst = left[action];
    let data = left[dst];
    if tag[dst] != E_INDEX || tag[data] != E_NAME || !refers(right[dst], item) {
        return wrapper;
    }
    if ty[data] != VEC && ty[data] != VEC32 {
        return wrapper;
    }
    let arr_decl = binding[data];
    let rhs = right[action];
    if tag[rhs] != E_BINARY || val[rhs] != '%' || ty[rhs] != I64 {
        return wrapper;
    }
    let mod_node = right[rhs];
    if tag[mod_node] != E_INT || val[mod_node] <= 1 || val[mod_node] > 0x3fffffff {
        return wrapper;
    }
    if !match_mod_linear(left[rhs], item, init, arr_decl) {
        return wrapper;
    }
    let slope = mod_slope;
    let bias = mod_bias;
    let modulus = val[mod_node];

    var cur = link[wrapper];
    while cur != 0 && (tag[cur] == S_LET || tag[cur] == S_VAR) && ty[cur] <= BOOL && uninit_rhs_safe(
        left[cur],
        arr_decl
    ) {
        cur = link[cur];
    }
    let consumer = cur;
    let loop2 = clean_range_wrapper(consumer);
    if loop2 == 0 {
        return wrapper;
    }
    let limit2 = link[right[consumer]];
    if !same_range_hi(left[limit], left[limit2], arr_decl) {
        return wrapper;
    }
    let item2 = val[loop2];
    let action2 = link[link[item2]];
    if action2 == 0 || link[action2] != 0 || tag[action2] != S_SET {
        return wrapper;
    }
    let sum_decl = local_binding(left[action2]);
    if sum_decl == 0 || tag[sum_decl] != S_VAR || ty[sum_decl] != I64 {
        return wrapper;
    }
    if sum_decl == arr_decl || (bias != 0 && refers(bias, sum_decl)) {
        return wrapper;
    }
    let term = addend(action2);
    if tag[term] != E_INDEX || !refers(left[term], arr_decl) || !refers(right[term], item2) {
        return wrapper;
    }

    // Evaluate the fused fill before intervening declarations so those
    // declarations cannot clobber `hi` or `bias` (dead after `wrapper`),
    // and so the fallback path never runs `wrapper` after `s` is initialized.
    let hi = left[limit];
    save_volatile();
    read_value(arr_decl, DI);
    if tag[hi] == E_CALL && val[hi] == B_LEN {
        read_value(binding[left[hi]], SI);
        load(SI, SI, 0);
    } else {
        atom(hi, SI);
    }
    if bias != 0 {
        atom(bias, DX);
    } else {
        imm(DX, 0);
    }
    imm(CX, slope);
    imm(8, modulus);
    imm(9, storage_width(ty[data]) | (bit(!avx2_limit) << 4));
    push(SI);
    byte(0xe8);
    runtime_ref(RT_MOD_FILL);
    pop(CX);
    restore_volatile();
    pair(0x39, AX, CX);
    let fallback = branch(CC_NE, 0);
    let mask_before = live_registers;
    if link[wrapper] != consumer {
        push(DX);
        cur = link[wrapper];
        while cur != consumer {
            dbg_note(cur);
            assign_value(cur, left[cur]);
            keep_register(cur);
            cur = link[cur];
        }
        pop(DX);
    }
    accumulate(sum_decl, DX);
    let done = branch(ALWAYS, 0);
    resolve(fallback, offset);
    live_registers = mask_before;
    mod_fallback = true;
    generate_if(wrapper);
    cur = link[wrapper];
    while cur != consumer {
        dbg_note(cur);
        assign_value(cur, left[cur]);
        keep_register(cur);
        cur = link[cur];
    }
    generate_if(consumer);
    mod_fallback = false;
    resolve(done, offset);
    vector_loops = vector_loops + 2;
    return link[consumer];
}

fn fill_prefix(n: i64) {
    let item = val[n];
    if scalar_only || item == 0 {
        return;
    }
    let init = binding[left[left[n]]];
    if !zero_literal(left[init]) {
        return;
    }
    let action = link[link[item]];
    if link[action] != 0 || tag[action] != S_SET {
        return;
    }
    let dst = left[action];
    let data = left[dst];
    if tag[dst] != E_INDEX || tag[data] != E_NAME || !refers(right[dst], item) {
        return;
    }
    if ty[data] == VEC || ty[data] == VEC32 {
        mod_fill_prefix(n, item, init, data, right[action]);
        return;
    }
    if ty[data] != BUF || packed_flags(binding[data]) {
        return;
    }
    fill_slope = 0;
    fill_delta = 0;
    fill_shift = 0;
    if !affine_byte(right[action], item, 1) {
        return;
    }
    let period = fill_period(n);
    // Evaluate the intercept once by substituting i=0. The prefix routine
    // validates the captured end before writing, leaving invalid ranges scalar.
    imm(AX, 0);
    save_value(item, AX);
    generate(right[action]);
    save_volatile();
    mov(DX, AX);
    read_value(binding[data], DI);
    read_value(binding[right[left[n]]], SI);
    if period != 0 && uniform_period {
        // A full period needs no stores. Round up the residual prefix
        // only when a complete period fits in the allocation.
        mov(AX, SI);
        immediate_op(4, AX, period - 1);
        immediate_op(0, AX, 15);
        immediate_op(4, AX, -16);
        immediate_op(7, SI, period);
        cmov_ax(SI, CC_GE);
    } else if period != 0 {
        imm(AX, period);
        pair(0x39, SI, AX);
        cmov_ax(SI, CC_GT);
    }
    imm(CX, fill_slope & 255);
    imm(8, fill_shift);
    imm(9, fill_delta & 255);
    byte(0xe8);
    runtime_ref(RT_BYTE_FILL);
    restore_volatile();
    if period != 0 {
        // Below one period the scalar loop still handles the last 0..15 bytes.
        read_value(binding[right[left[n]]], CX);
        immediate_op(7, CX, period);
        let partial = branch(CC_LT, 0);
        mov(AX, CX);
        resolve(partial, offset);
    }
    save_value(init, AX);
    vector_loops = vector_loops + 1;
}
