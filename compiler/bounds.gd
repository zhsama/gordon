// The size prefix of a sequence cannot change. For an immutable binding we
// can therefore use its original length, even if its elements are aliased.
var proven_indices: i64 = 0;

fn immutable_local(d: i64) -> bool {
    return tag[d] == S_LET || tag[d] == D_PARAM;
}

// Only block declarations denote the value of their initializer throughout
// the block. Quantifier cursors and fold accumulators also use S_LET.
fn block_let(d: i64) -> bool {
    return tag[d] == S_LET && scope_end[binding[d]] != 0 && extra[d] == 0;
}

// Return a signed upper bound on an index known to be nonnegative, or -1.
// Follow just one path, with a budget even for very long chains of lets.
fn index_max(n: i64, depth: i64) -> i64 {
    if depth == 0 {
        return -1;
    }
    let k = tag[n];
    let a = left[n];
    let op = val[n];
    if k == E_INT {
        return if op >= 0 { op } else { -1 };
    }
    if k == E_INDEX {
        if byte_sequence(ty[a]) {
            return 255;
        }
        if ty[a] == VEC32 {
            return 0xffffffff;
        }
    } else if k == E_NAME {
        let d = binding[n];
        if block_let(d) {
            return index_max(left[d], depth - 1);
        }
        // A range item is an immutable copy of a signed, increasing cursor.
        if range_alias(d) && tag[extra[d]] == S_WHILE && val[extra[d]] == d {
            let test = left[extra[d]];
            let start = left[binding[left[test]]];
            if tag[start] == E_INT && val[start] >= 0 {
                let limit = left[binding[right[test]]];
                if tag[limit] == E_INT && val[limit] > 0 {
                    return val[limit] - 1;
                }
                return 0x7fffffffffffffff;
            }
        }
    } else if k == E_CALL {
        if op == B_LEN {
            return 0x7fffffffffffffff;
        }
        if word_type(op) {
            return index_max(a, depth - 1);
        }
        if bit_counting(op) {
            return 64;
        }
    } else if k == E_BINARY {
        let b = right[n];
        if op == '&' && tag[a] == E_INT && val[a] >= 0 {
            return val[a];
        }
        if tag[b] == E_INT {
            let c = val[b];
            if op == '&' && c >= 0 {
                return c;
            }
            if (op == '+' || op == '*') && c >= 0 {
                let upper = index_max(a, depth - 1);
                if upper < 0 {
                    return -1;
                }
                if op == '+' && upper <= 0x7fffffffffffffff - c {
                    return upper + c;
                }
                if op == '*' && (c == 0 || upper <= 0x7fffffffffffffff / c) {
                    return upper * c;
                }
            }
            if op == '%' && c > 0 && (ty[a] == U64 || index_max(a, depth - 1) >= 0) {
                return c - 1;
            }
            if op == T_SHR {
                let shift = c & 63;
                if ty[a] == U64 && shift != 0 {
                    return 0x7fffffffffffffff >> (shift - 1);
                }
                return index_max(a, depth - 1) >> shift;
            }
        }
    }
    return -1;
}

// A captured length and a later len(x) agree only if x cannot be rebound.
fn extent(n: i64) -> i64 {
    if tag[n] == E_NAME && block_let(binding[n]) {
        let origin = left[binding[n]];
        if tag[origin] == E_INT || (
            tag[origin] == E_CALL && val[origin] == B_LEN && tag[left[origin]] == E_NAME && immutable_local(
                binding[left[origin]]
            )
        ) {
            return origin;
        }
    }
    return n;
}

fn covered_by_size(limit: i64, size: i64) -> bool {
    if tag[limit] == E_INT && tag[size] == E_INT {
        return val[limit] >= 0 && val[limit] <= val[size];
    }
    if tag[limit] == E_CALL && val[limit] == B_LEN && tag[size] == E_CALL && val[size] == B_LEN {
        let d = binding[left[limit]];
        return tag[left[limit]] == E_NAME && immutable_local(d) && refers(left[size], d);
    }
    if tag[limit] != E_NAME || !immutable_local(binding[limit]) {
        return false;
    }
    return refers(size, binding[limit]);
}

fn in_bounds(base: i64, index: i64) -> bool {
    if guarded_count != 0 && guarded_index(base, index, guarded_count) {
        return true;
    }
    let d = binding[base];
    if tag[base] != E_NAME || !immutable_local(d) {
        return false;
    }
    let allocation = left[d];
    var size = 0;
    if tag[d] == S_LET && tag[allocation] == E_CALL && array_type(val[allocation]) {
        size = extent(left[allocation]);
    }
    if tag[size] == E_INT {
        let upper = index_max(index, 8);
        if upper >= 0 && upper < val[size] {
            return true;
        }
    }
    // A constant displacement can be checked against the margins of the
    // entire range. Normalize one addition or subtraction in word arithmetic.
    var item = index;
    var delta = 0;
    if tag[index] == E_BINARY {
        let op = val[index];
        if op == '+' && tag[left[index]] == E_INT {
            item = right[index];
            delta = val[left[index]];
        } else if (op == '+' || op == '-') && tag[right[index]] == E_INT {
            item = left[index];
            delta = if op == '+' { val[right[index]] } else { -val[right[index]] };
        }
    }
    if tag[item] != E_NAME || tag[binding[item]] != S_LET {
        return false;
    }
    // Only a generated range item carries its enclosing loop in extra.
    let loop = extra[binding[item]];
    if tag[loop] != S_WHILE || val[loop] != binding[item] {
        return false;
    }
    let test = left[loop];
    let lo = extent(left[binding[left[test]]]);
    if tag[lo] == E_INT && val[lo] >= 0 {
        if delta < -val[lo] {
            return false;
        }
    } else if tag[lo] != E_CALL || val[lo] != B_LEN || delta < 0 {
        return false;
    }
    // Subtracting a nonnegative margin from a length cannot underflow.
    // An empty range does not access any element.
    var hi = extent(left[binding[right[test]]]);
    var margin = 0;
    if tag[hi] == E_BINARY && val[hi] == '-' && tag[right[hi]] == E_INT && val[right[hi]] >= 0 {
        margin = val[right[hi]];
        hi = extent(left[hi]);
    }
    if tag[hi] == E_CALL && val[hi] == B_LEN && refers(left[hi], d) {
        return delta <= margin;
    }
    if size == 0 || !covered_by_size(hi, size) {
        return false;
    }
    return delta <= margin || (tag[hi] == E_INT && delta <= val[size] - val[hi]);
}

// Only duplicate small innermost loops. Trap-pure single-copy loops emit no
// slow duplicate and may safely use a wider node budget without code bloat.
const RANGE_BUDGET: i64 = 128;
const SINGLE_COPY_BUDGET: i64 = 512;
const MAX_GUARD_SLOTS: i64 = 32;
var range_accesses: vec32 = vec32(SINGLE_COPY_BUDGET);
var range_writes: vec32 = vec32(SINGLE_COPY_BUDGET);
var range_uncond: buf = buf(SINGLE_COPY_BUDGET);

// Innermost-loop-only stride scratch (scan_range rejects nested S_WHILE).
// Coalesced guard groups compress up to MAX_GUARD_SLOTS affine accesses into
// at most 8 emitted entry checks sharing (array, base_expr, stride).
var range_stride_const: vec32 = vec32(MAX_GUARD_SLOTS);
var range_stride_node: vec32 = vec32(MAX_GUARD_SLOTS);
var group_min_acc: vec32 = vec32(8);
var group_base_expr: vec32 = vec32(8);
var group_arr: vec32 = vec32(8);
var group_min_d: vec = vec(8);
var group_max_d: vec = vec(8);
var group_sc: vec32 = vec32(8);
var group_sn: vec32 = vec32(8);
var group_uncond: buf = buf(8);
var group_count: i64 = 0;

var found_stride_const: i64 = 0;
var found_stride_node: i64 = 0;
var split_const_delta: i64 = 0;
var guarded_reg_mask: i64 = 0;
var access_count: i64 = 0;
var assignment_count: i64 = 0;
var guarded_count: i64 = 0;
var versioned_ranges: i64 = 0;
var last_scan_nodes: i64 = 0;
var scan_trap_pure: bool = true;

fn split_const_index(n: i64) -> i64 {
    if tag[n] == E_BINARY {
        let op = val[n];
        let a = left[n];
        let b = right[n];
        if op == '+' && tag[b] == E_INT && fits32(val[b]) {
            split_const_delta = val[b];
            return a;
        }
        if op == '+' && tag[a] == E_INT && fits32(val[a]) {
            split_const_delta = val[a];
            return b;
        }
        if op == '-' && tag[b] == E_INT && val[b] > -2147483647 && val[b] <= 2147483647 {
            split_const_delta = -val[b];
            return a;
        }
    }
    split_const_delta = 0;
    return 0;
}

// An expression node is trap-pure if it performs no I/O, calls, allocation,
// string ops, division/remainder, checked overflow, or f64-to-i64 conversion.
// Ordinary E_INDEX reads/writes remain allowed because they only trap RT_BOUNDS.
fn expr_node_trap_pure(n: i64) -> bool {
    let k = tag[n];
    if k <= E_NAME || k == E_UNARY || k == E_FIELD {
        return true;
    }
    if k == E_BINARY {
        let op = val[n];
        return op != '/' && op != '%' && ty[left[n]] != STR;
    }
    if k == E_INDEX {
        return !(tag[left[n]] == E_NAME && packed_flags(binding[left[n]]));
    }
    if k == E_CALL {
        let id = val[n];
        return id == K_IF || id == B_LEN || word_type(id) || bit_intrinsic(id) || (
            float_intrinsic(id) && id != B_TO_I64
        );
    }
    return false;
}

fn scan_range_expr(n: i64, budget: i64, uncond: bool) -> i64 {
    if n == 0 {
        return budget;
    }
    let k = tag[n];
    if budget <= 0 || k == S_WHILE || k == S_MATCH || k == E_MATCH || k == E_QUANTIFIER {
        return -1;
    }
    if !expr_node_trap_pure(n) {
        scan_trap_pure = false;
    }
    if k == E_INDEX {
        range_accesses[access_count] = n;
        range_uncond[access_count] = if uncond { 1 } else { 0 };
        access_count = access_count + 1;
    }
    var remaining = budget - 1;
    if k <= E_NAME {
        return remaining;
    }
    if k == E_UNARY || k == E_FIELD {
        return scan_range_expr(left[n], remaining, uncond);
    }
    if k == E_CALL {
        if val[n] == K_IF {
            let c = left[n];
            let y = link[c];
            remaining = scan_range_expr(c, remaining, uncond);
            remaining = scan_range_expr(y, remaining, false);
            return scan_range_expr(link[y], remaining, false);
        }
        var a = left[n];
        while a != 0 {
            remaining = scan_range_expr(a, remaining, uncond);
            a = link[a];
        }
        return remaining;
    }
    if k == E_BINARY && (val[n] == T_AND || val[n] == T_OR) {
        remaining = scan_range_expr(left[n], remaining, uncond);
        return scan_range_expr(right[n], remaining, false);
    }
    remaining = scan_range_expr(left[n], remaining, uncond);
    return scan_range_expr(right[n], remaining, uncond);
}

fn scan_range_block(first: i64, budget: i64, uncond: bool) -> i64 {
    var n = first;
    var remaining = budget;
    while n != 0 {
        let k = tag[n];
        if remaining <= 0 || k == S_WHILE || k == S_MATCH || k == E_MATCH || k == E_QUANTIFIER {
            return -1;
        }
        if k == S_LET || k == S_VAR {
            if packed_flags(n) || ty[n] == STR {
                scan_trap_pure = false;
            }
            remaining = scan_range_expr(left[n], remaining - 1, uncond);
        } else if k == S_SET {
            if tag[left[n]] == E_NAME {
                range_writes[assignment_count] = binding[left[n]];
                assignment_count = assignment_count + 1;
            }
            remaining = scan_range_expr(left[n], remaining - 1, uncond);
            remaining = scan_range_expr(right[n], remaining, uncond);
        } else if k == S_IF {
            remaining = scan_range_expr(left[n], remaining - 1, uncond);
            remaining = scan_range_block(right[n], remaining, false);
            remaining = scan_range_block(extra[n], remaining, false);
        } else {
            scan_trap_pure = false;
            if k == S_ARENA {
                remaining = scan_range_block(left[n], remaining - 1, false);
            } else {
                remaining = scan_range_expr(left[n], remaining - 1, false);
            }
        }
        n = link[n];
    }
    return remaining;
}

// Binding order follows lexical introduction, even for specialized functions.
// Calls can change globals and array elements but cannot rebind caller locals.
fn stable_name(n: i64, item: i64) -> bool {
    let d = local_binding(n);
    if d == 0 || binding[d] >= binding[item] {
        return false;
    }
    if immutable_local(d) {
        return true;
    }
    if tag[d] != S_VAR {
        return false;
    }
    var i = 0;
    while i < assignment_count {
        if range_writes[i] == d {
            return false;
        }
        i = i + 1;
    }
    return true;
}

fn invariant_index_term(n: i64, item: i64) -> bool {
    if tag[n] == E_INT || stable_name(n, item) {
        return true;
    }
    if tag[n] != E_BINARY {
        return false;
    }
    let op = val[n];
    if op != '+' && op != '-' && op != '*' {
        return false;
    }
    return invariant_index_term(left[n], item) && invariant_index_term(right[n], item);
}

fn index_offset_ok(n: i64, item: i64, allow_stride: bool) -> bool {
    if allow_stride {
        return invariant_index_term(n, item);
    }
    return tag[n] == E_INT || stable_name(n, item);
}

// Exactly one positive occurrence of the range item. Other operands must be
// total and invariant: no calls, field projections or element reads. When
// allow_stride is set, also recognize positive constant or invariant strides.
fn index_stride(n: i64, item: i64, allow_stride: bool) -> bool {
    if refers(n, item) {
        found_stride_const = 1;
        found_stride_node = 0;
        return true;
    }
    if tag[n] != E_BINARY {
        return false;
    }
    let op = val[n];
    let a = left[n];
    let b = right[n];
    if op == '+' || op == '-' {
        if index_offset_ok(b, item, allow_stride) {
            return index_stride(a, item, allow_stride);
        }
        return op == '+' && index_offset_ok(a, item, allow_stride) && index_stride(
            b,
            item,
            allow_stride
        );
    }
    if !allow_stride {
        return false;
    }
    if op == '*' {
        var term = a;
        var factor = b;
        if tag[a] == E_INT || refers(b, item) {
            term = b;
            factor = a;
        }
        if tag[factor] == E_INT && val[factor] > 0 && fits32(val[factor]) {
            if index_stride(term, item, true) && found_stride_node == 0 && found_stride_const <= 0x7fffffff / val[
                factor
            ] {
                found_stride_const = found_stride_const * val[factor];
                return true;
            }
            return false;
        }
        if refers(term, item) && stable_name(factor, item) {
            found_stride_const = 0;
            found_stride_node = factor;
            return true;
        }
        return false;
    }
    if op == T_SHL && tag[b] == E_INT && val[b] >= 0 && val[b] <= 30 {
        let factor = 1 << val[b];
        if index_stride(a, item, true) && found_stride_node == 0 && found_stride_const <= 0x7fffffff / factor {
            found_stride_const = found_stride_const * factor;
            return true;
        }
    }
    return false;
}

fn guarded_index(base: i64, index: i64, count: i64) -> bool {
    var i = 0;
    while i < count {
        let access = range_accesses[i];
        if refers(base, binding[left[access]]) && same_local_value(index, right[access]) {
            return true;
        }
        i = i + 1;
    }
    return false;
}

fn plan_range_mode(item: i64, allow_stride: bool, budget: i64) -> i64 {
    access_count = 0;
    assignment_count = 0;
    scan_trap_pure = true;
    let rem = scan_range_block(link[link[item]], budget, true);
    if rem < 0 {
        return 0;
    }
    last_scan_nodes = budget - rem;
    let cap = if allow_stride { MAX_GUARD_SLOTS } else { 8 };
    var count = 0;
    var i = 0;
    while i < access_count {
        let access = range_accesses[i];
        let u = range_uncond[i];
        let a = left[access];
        let b = right[access];
        i = i + 1;
        if !stable_name(a, item) || !index_stride(b, item, allow_stride) || in_bounds(a, b) {
            continue;
        }
        var dup = -1;
        var j = 0;
        while j < count {
            let prev = range_accesses[j];
            if refers(a, binding[left[prev]]) && same_local_value(b, right[prev]) {
                dup = j;
                break;
            }
            j = j + 1;
        }
        if dup >= 0 {
            if u != 0 {
                range_uncond[dup] = 1;
            }
            continue;
        }
        if allow_stride && count >= cap {
            return cap + 1;
        }
        range_accesses[count] = access;
        range_uncond[count] = u;
        if allow_stride {
            range_stride_const[count] = found_stride_const;
            range_stride_node[count] = found_stride_node;
        }
        count = count + 1;
    }
    return count;
}

fn plan_range(item: i64) -> i64 {
    return plan_range_mode(item, false, RANGE_BUDGET);
}

fn guard_fail(cc: i64, slow: i64, direct_trap: bool) -> i64 {
    if direct_trap {
        trap_if(cc, RT_BOUNDS);
        return slow;
    }
    return branch(cc, slow);
}

fn guard_compare(array: i64, cc: i64, slow: i64, direct_trap: bool) -> i64 {
    var base = local_register(array);
    if base == 0 {
        atom(array, CX);
        base = CX;
    }
    memory(0x3b, AX, base, 0);
    return guard_fail(cc, slow, direct_trap);
}

fn same_stride(sc1: i64, sn1: i64, sc2: i64, sn2: i64) -> bool {
    if sn1 != 0 || sn2 != 0 {
        return sn1 != 0 && sn2 != 0 && binding[sn1] == binding[sn2];
    }
    return sc1 == sc2;
}

fn load_trips_minus_one(reg: i64, on_stack: bool) {
    if on_stack {
        load(reg, SP, 0);
        immediate_op(5, reg, 1);
    } else {
        memory(0x8d, reg, DX, -1);
    }
}

// Merge constant-stride accesses sharing (array, base_expr, stride) into one
// [min_d, max_d] interval guard. Leave tiny 2-access unit-stride recurrences
// unmerged so shifted-base carry_element keeps separate base/carry slots.
fn build_guard_groups(count: i64) -> bool {
    group_count = 0;
    var i = 0;
    while i < count {
        let access = range_accesses[i];
        let arr = left[access];
        let idx = right[access];
        let sc = range_stride_const[i];
        let sn = range_stride_node[i];
        let u = range_uncond[i];
        let can_coal = sn == 0 && (sc > 1 || count > 2);
        var base_e = idx;
        var delta = 0;
        if can_coal {
            let inner = split_const_index(idx);
            if inner != 0 {
                base_e = inner;
                delta = split_const_delta;
            }
        }
        var found = -1;
        if can_coal {
            var g = 0;
            while g < group_count {
                if group_sn[g] == 0 && group_sc[g] == sc && refers(arr, binding[group_arr[g]]) && same_local_value(
                    base_e,
                    group_base_expr[g]
                ) {
                    let nlo = if delta < group_min_d[g] { delta } else { group_min_d[g] };
                    let nhi = if delta > group_max_d[g] { delta } else { group_max_d[g] };
                    if nhi - nlo <= 0x3fffffff {
                        found = g;
                        break;
                    }
                }
                g = g + 1;
            }
        }
        if found >= 0 {
            if delta < group_min_d[found] {
                group_min_d[found] = delta;
                group_min_acc[found] = access;
            }
            if delta > group_max_d[found] {
                group_max_d[found] = delta;
            }
            if u == 0 {
                group_uncond[found] = 0;
            }
        } else {
            if group_count >= 8 {
                return false;
            }
            group_min_acc[group_count] = access;
            group_base_expr[group_count] = base_e;
            group_arr[group_count] = arr;
            group_min_d[group_count] = delta;
            group_max_d[group_count] = delta;
            group_sc[group_count] = sc;
            group_sn[group_count] = sn;
            group_uncond[group_count] = u;
            group_count = group_count + 1;
        }
        i = i + 1;
    }
    return true;
}

fn version_range(loop: i64) -> bool {
    let item = val[loop];
    if scalar_only || item == 0 {
        return false;
    }
    let count = plan_range_mode(item, true, SINGLE_COPY_BUDGET);
    if count == 0 || count > MAX_GUARD_SLOTS || !build_guard_groups(count) {
        return false;
    }

    let sc0 = group_sc[0];
    let sn0 = group_sn[0];
    var has_stride = false;
    var uniform_stride = sn0 != 0 || sc0 > 1;
    var need_mul = false;
    var has_dyn_stride = false;
    var all_uncond = true;
    var k = 0;
    while k < group_count {
        let sc = group_sc[k];
        let sn = group_sn[k];
        if sn != 0 {
            has_dyn_stride = true;
        }
        if group_uncond[k] == 0 {
            all_uncond = false;
        }
        if sn != 0 || sc > 1 {
            has_stride = true;
            if sn != 0 || pow2_shift(sc) < 0 {
                need_mul = true;
            }
        }
        if !same_stride(sc, sn, sc0, sn0) {
            uniform_stride = false;
        }
        k = k + 1;
    }

    // A non-empty trap-pure loop whose constant-stride guards are all
    // unconditional traps RT_BOUNDS iff any guard fails, so no slow copy is needed.
    let can_single_copy = scan_trap_pure && all_uncond && !has_dyn_stride && !parallel_worker && slot[
        loop
    ] == 0 && extra[loop] == 0;
    let single_copy = can_single_copy && (
        !has_stride || (last_scan_nodes > RANGE_BUDGET && !need_mul)
    );
    if !single_copy && last_scan_nodes > RANGE_BUDGET {
        return false;
    }

    let save_trips = need_mul && !uniform_stride;
    let span_in_dx = uniform_stride || save_trips;
    let direct_trap = single_copy;

    let defer_lp = last_scan_nodes > RANGE_BUDGET;
    var spare = loop_registers(link[link[item]], true, !defer_lp);
    let body_mask = if defer_lp { 0 } else { loop_reg_mask };
    let cursor = registers[item];
    if cursor == 0 || slot[loop] != 0 {
        spare = 0;
    }

    // Use the captured endpoints. Only enter a loop body when lo < hi
    // (signed), so hi - lo is the exact trip count as an unsigned word.
    let test = left[loop];
    atom(left[test], AX);
    atom(right[test], DX);
    pair(0x29, DX, AX);
    let empty = branch(CC_LE, 0);
    save_value(item, AX);
    // Short strided loops cost less to run checked than to pay guard setup.
    let min_trips = if single_copy || !has_stride { 0 } else if need_mul { 16 } else { 4 };
    var slow_direct = 0;
    if min_trips > 1 {
        immediate_op(7, DX, min_trips);
        slow_direct = branch(2, 0);
    }
    // Affine index expressions only use +, -, *, << on i64, so generate(index)
    // never touches RDX. Keep trips on the stack only when mixed strides also
    // need unsigned MUL; otherwise RDX holds either the shared span or trips.
    if save_trips {
        push(DX);
    }
    var shifted_mask = 0;
    var slow = 0;
    var prev_unit_index = 0;
    var prev_strided_index = 0;
    var cached_sc = 0;
    var cached_sn = 0;
    var checked_sh = 0;
    var i = 0;
    while i < group_count {
        let access = group_min_acc[i];
        let index = right[access];
        let array = group_arr[i];
        let sc = group_sc[i];
        let sn = group_sn[i];
        let extra_span = group_max_d[i] - group_min_d[i];
        let sh = if sn == 0 && sc > 1 { pow2_shift(sc) } else { -1 };
        if sn != 0 || sc > 1 {
            prev_unit_index = 0;
            if extra_span == 0 && prev_strided_index != 0 && same_local_value(
                index,
                prev_strided_index
            ) {
                slow = guard_compare(array, 3, slow, direct_trap);
            } else if span_in_dx {
                if !same_stride(sc, sn, cached_sc, cached_sn) {
                    if sn != 0 || sh < 0 {
                        // Compute span = (trips - 1) * stride without unsigned overflow.
                        if sn != 0 {
                            atom(sn, CX);
                            pair(0x85, CX, CX);
                            slow = guard_fail(CC_LT, slow, direct_trap);
                        } else {
                            imm(CX, sc);
                        }
                        load_trips_minus_one(AX, save_trips);
                        unsigned_multiply(CX);
                        slow = guard_fail(2, slow, direct_trap);
                        mov(DX, AX);
                    } else {
                        // Power-of-two constant stride: verify (trips - 1) * 2^sh fits in u64.
                        load_trips_minus_one(AX, save_trips);
                        mov(DX, AX);
                        shift_into(AX, ASM_LSR, 64 - sh, true);
                        slow = guard_fail(CC_NE, slow, direct_trap);
                        shift_into(DX, T_SHL, sh, true);
                    }
                    cached_sc = sc;
                    cached_sn = sn;
                }
                generate(index);
                pair(0x01, AX, DX);
                slow = guard_fail(2, slow, direct_trap);
                if extra_span != 0 {
                    immediate_op(0, AX, extra_span);
                    slow = guard_fail(2, slow, direct_trap);
                }
                slow = guard_compare(array, 3, slow, direct_trap);
                prev_strided_index = if extra_span == 0 { index } else { 0 };
            } else {
                // Mixed unit and power-of-two strides: RDX holds trips.
                if sh > checked_sh {
                    load_trips_minus_one(AX, false);
                    shift_into(AX, ASM_LSR, 64 - sh, true);
                    slow = guard_fail(CC_NE, slow, direct_trap);
                    checked_sh = sh;
                }
                generate(index);
                load_trips_minus_one(CX, false);
                shift_into(CX, T_SHL, sh, true);
                pair(0x01, AX, CX);
                slow = guard_fail(2, slow, direct_trap);
                if extra_span != 0 {
                    immediate_op(0, AX, extra_span);
                    slow = guard_fail(2, slow, direct_trap);
                }
                slow = guard_compare(array, 3, slow, direct_trap);
                prev_strided_index = if extra_span == 0 { index } else { 0 };
            }
        } else {
            prev_strided_index = 0;
            // Only unit-stride single-offset accesses cache a shifted base pointer
            // in SI/DI, preserving carry_element's unit-stride invariant.
            let can_shift = extra_span == 0 && spare != 0 && tag[index] == E_BINARY && !packed_flags(
                binding[array]
            );
            if !can_shift && extra_span == 0 && prev_unit_index != 0 && same_local_value(
                index,
                prev_unit_index
            ) {
                slow = guard_compare(array, 7, slow, direct_trap);
            } else {
                // Computing the first index may wrap. All consecutive indices fit
                // iff first + trips + extra_span has no carry and is at most length.
                generate(index);
                if can_shift {
                    registers[access] = spare;
                    registers[index] = cursor;
                    shifted_mask = shifted_mask | (if spare == SI { 1 } else { 2 });
                    mov(spare, AX);
                    pair(0x29, spare, cursor);
                    let shift = element_shift(storage_width(ty[array]));
                    if shift != 0 {
                        shift_into(spare, T_SHL, shift, true);
                    }
                    combine_name(0, spare, array);
                    spare = if spare == SI { DI } else { 0 };
                }
                if save_trips {
                    memory(0x03, AX, SP, 0);
                } else {
                    pair(0x01, AX, DX);
                }
                slow = guard_fail(2, slow, direct_trap);
                if extra_span != 0 {
                    immediate_op(0, AX, extra_span);
                    slow = guard_fail(2, slow, direct_trap);
                }
                slow = guard_compare(array, 7, slow, direct_trap);
                prev_unit_index = if extra_span == 0 { index } else { 0 };
            }
        }
        i = i + 1;
    }

    // No user code has run on a failed guard. Trap-pure single-copy loops trap
    // RT_BOUNDS directly; all others preserve the checked slow copy.
    if save_trips {
        pop(CX);
    }
    guarded_count = count;
    guarded_reg_mask = body_mask | shifted_mask;
    emit_loop(loop, true);
    guarded_count = 0;
    guarded_reg_mask = 0;
    i = 0;
    while i < count {
        let access = range_accesses[i];
        if registers[access] != 0 {
            registers[access] = 0;
            registers[right[access]] = 0;
        }
        i = i + 1;
    }
    if single_copy {
        resolve(empty, offset);
    } else {
        let done = branch(ALWAYS, empty);
        resolve(slow, offset);
        if save_trips {
            pop(CX);
        }
        resolve(slow_direct, offset);
        guarded_reg_mask = body_mask;
        emit_loop(loop, true);
        guarded_reg_mask = 0;
        resolve(done, offset);
    }
    versioned_ranges = versioned_ranges + 1;
    return true;
}

// A completed store proves its local index valid for any immutable array
// with at least the same captured length. A call on the RHS cannot rebind
// either local. Do not reuse an index read through an alias or a global.
fn prior_store_covers(previous: i64, array: i64, key: i64) -> bool {
    let index = local_binding(key);
    if previous == 0 || index == 0 || !refers(right[previous], index) {
        return false;
    }
    let a = local_binding(left[previous]);
    let b = local_binding(array);
    if a == b && a != 0 {
        return true;
    }
    if tag[a] != S_LET || tag[b] != S_LET {
        return false;
    }
    let first = left[a];
    let second = left[b];
    return tag[first] == E_CALL && array_type(val[first]) && tag[second] == E_CALL && array_type(
        val[second]
    ) && covered_by_size(left[first], left[second]);
}
