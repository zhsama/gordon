// Single-pass liveness and call-cost scan for x86-64 ELF register allocation.
// Scratch tables are allocated lazily so --check, --scalar and non-x86 builds
// pay no startup memory cost.
var live_start: vec32 = vec32(0);
var live_end: vec32 = vec32(0);
var def_calls: vec = vec(0);
var block_calls: vec = vec(0);
var scan_order: vec32 = vec32(0);
var active_decls: vec32 = vec32(0);

var scan_first: i64 = 0;
var scan_end: i64 = 0;
var scan_pos: i64 = 0;
var scan_calls: i64 = 0;
var scan_any_calls: i64 = 0;
var scoped_count: i64 = 0;
var decl_top: i64 = 0;
var scan_arena_depth: i64 = 0;
var scan_contracts: bool = false;

fn range_alias(d: i64) -> bool {
    return tag[d] == S_LET && extra[d] != 0;
}

fn grow_capacity(current: i64, need: i64) -> i64 {
    var cap = if current == 0 { 32 } else { current * 2 };
    while cap < need {
        cap = cap * 2;
    }
    return cap;
}

fn ensure_local_scratch(count: i64) {
    if len(group_calls) == 0 {
        group_calls = vec(8);
        group_cs = buf(8);
        group_phys = buf(8);
    }
    if count > len(live_start) {
        let cap = grow_capacity(len(live_start), count);
        live_start = vec32(cap);
        live_end = vec32(cap);
        def_calls = vec(cap);
        block_calls = vec(cap);
        scan_order = vec32(cap);
        active_decls = vec32(cap);
        local_group = buf(cap);
    }
    var i = 0;
    while i < count {
        live_start[i] = 0;
        live_end[i] = 0;
        block_calls[i] = 0;
        local_group[i] = 0;
        i = i + 1;
    }
}

fn call_clobbers(n: i64) -> bool {
    let id = val[n];
    if id == K_IF || id == B_LEN || id == B_ARGC || id == B_ASSERT || id == B_OLD {
        return false;
    }
    if word_type(id) || bit_intrinsic(id) || integer_intrinsic(id) || float_intrinsic(id) {
        return false;
    }
    return slot[n] == 0 || (!array_type(id) && !is_constructor(n));
}

fn extend_active(loop_start: i64, loop_end: i64) {
    var i = 0;
    while i < decl_top {
        let idx = active_decls[i];
        if live_start[idx] < loop_start && live_end[idx] >= loop_start {
            live_end[idx] = loop_end;
        }
        i = i + 1;
    }
}

// Keep operands read earlier in an expression (or in the preceding scaled
// selection initializer) live across embedded match arms and quantifiers.
fn extend_expr_uses(expr_start: i64, expr_end: i64) {
    if expr_end <= expr_start {
        return;
    }
    var i = 0;
    while i < decl_top {
        let idx = active_decls[i];
        if live_end[idx] >= expr_start {
            live_end[idx] = expr_end;
        }
        i = i + 1;
    }
}

fn scan_match_arms(n: i64, depth: i64, is_stmt: bool) {
    let base_calls = scan_calls;
    var max_arm_calls = 0;
    var arm = right[n];
    while arm != 0 {
        scan_calls = base_calls;
        let any_before = scan_any_calls;
        let mark = decl_top;
        if !scan_contracts {
            scan_pos = scan_pos + 1;
            let arm_start = scan_pos;
            var p = left[arm];
            while p != 0 {
                let idx = binding[p] - scan_first;
                live_start[idx] = arm_start;
                live_end[idx] = arm_start;
                def_calls[idx] = base_calls;
                scan_order[scoped_count] = idx;
                scoped_count = scoped_count + 1;
                active_decls[decl_top] = idx;
                decl_top = decl_top + 1;
                p = link[p];
            }
        }
        if is_stmt {
            scan_block(right[arm], depth);
        } else {
            let expr_start = scan_pos;
            scan_expr(right[arm], depth);
            if !scan_contracts {
                extend_expr_uses(expr_start, scan_pos);
            }
        }
        let arm_calls = scan_calls - base_calls;
        if arm_calls > max_arm_calls {
            max_arm_calls = arm_calls;
        }
        let unsafe_vol = scan_any_calls != any_before;
        while decl_top > mark {
            decl_top = decl_top - 1;
            // Avoid placing pattern fields in volatile registers when a call or
            // loop may run in the arm.
            if unsafe_vol {
                block_calls[active_decls[decl_top]] = -1;
            }
        }
        arm = link[arm];
    }
    scan_calls = base_calls + max_arm_calls;
}

fn scan_expr(n: i64, depth: i64) {
    if n == 0 {
        return;
    }
    let k = tag[n];
    if k == E_NAME {
        if scan_contracts {
            return;
        }
        var d = binding[n];
        if d != 0 && tag[d] != D_GLOBAL && tag[d] != D_CONST && d != current_fn {
            if coalesced_alias(d) {
                d = binding[left[d]];
            }
            let pos = binding[d];
            if pos >= scan_first && pos <= scan_end {
                let idx = pos - scan_first;
                if live_start[idx] != 0 {
                    live_end[idx] = scan_pos;
                }
            }
        }
    } else if k == E_UNARY || k == E_FIELD {
        scan_expr(left[n], depth);
    } else if k == E_BINARY {
        scan_expr(left[n], depth);
        scan_expr(right[n], depth);
        if ty[left[n]] == STR {
            scan_calls = scan_calls + (1 << (depth * 3));
            scan_any_calls = scan_any_calls + 1;
        }
    } else if k == E_INDEX {
        scan_expr(left[n], depth);
        scan_expr(right[n], depth);
    } else if k == E_CALL {
        let id = val[n];
        if id == B_OLD {
            return;
        }
        if id == K_IF {
            let test = left[n];
            scan_expr(test, depth);
            let before = scan_calls;
            scan_expr(link[test], depth);
            let yes_calls = scan_calls - before;
            scan_calls = before;
            scan_expr(link[link[test]], depth);
            let no_calls = scan_calls - before;
            scan_calls = before + if yes_calls > no_calls { yes_calls } else { no_calls };
            return;
        }
        var a = left[n];
        while a != 0 {
            scan_expr(a, depth);
            a = link[a];
        }
        if call_clobbers(n) {
            scan_calls = scan_calls + (1 << (depth * 3));
            scan_any_calls = scan_any_calls + 1;
        }
    } else if k == E_MATCH {
        scan_expr(left[n], depth);
        scan_match_arms(n, depth, false);
    } else if k == E_QUANTIFIER {
        scan_expr(left[n], depth);
        scan_expr(right[n], depth);
        let item = extra[n];
        let acc = right[item];
        if acc != 0 {
            scan_expr(left[acc], depth);
        }
        scan_any_calls = scan_any_calls + 1;
        var loop_start = 0;
        if !scan_contracts {
            scan_pos = scan_pos + 1;
            loop_start = scan_pos;
        }
        let inner = if depth < 4 { depth + 1 } else { 4 };
        scan_expr(left[item], inner);
        if val[n] == K_COUNT_IF && byte_comparison(item) != 0 {
            scan_calls = scan_calls + (1 << (depth * 3));
        }
        if !scan_contracts {
            extend_active(loop_start, scan_pos);
        }
    }
}

fn scan_block(first_stmt: i64, depth: i64) {
    let mark = decl_top;
    var n = first_stmt;
    while n != 0 {
        let k = tag[n];
        if k == S_LET || k == S_VAR {
            if !coalesced_alias(n) {
                // Sharing scan_pos with left[n] keeps initializer reads overlapping
                // the new binding, preserving assign_value and scaled_selection.
                scan_pos = scan_pos + 1;
                let before = scan_pos;
                scan_expr(left[n], depth);
                if scan_pos != before {
                    scan_pos = scan_pos + 1;
                    extend_expr_uses(before, scan_pos);
                }
                if packed_flags(n) {
                    scan_calls = scan_calls + (1 << (depth * 3));
                    scan_any_calls = scan_any_calls + 1;
                }
                let idx = binding[n] - scan_first;
                live_start[idx] = scan_pos;
                live_end[idx] = scan_pos;
                def_calls[idx] = scan_calls;
                if k == S_LET && ty[n] == STR && input_call(left[n]) {
                    scan_calls = scan_calls + 8;
                    scan_any_calls = scan_any_calls + 1;
                }
                scan_order[scoped_count] = idx;
                scoped_count = scoped_count + 1;
                active_decls[decl_top] = idx;
                decl_top = decl_top + 1;
            }
        } else if k == S_SET {
            let before_pos = scan_pos;
            scan_expr(left[n], depth);
            scan_expr(right[n], depth);
            extend_expr_uses(before_pos, scan_pos);
        } else if k == S_EXPR {
            let before_pos = scan_pos;
            scan_expr(left[n], depth);
            extend_expr_uses(before_pos, scan_pos);
        } else if k == S_RETURN {
            let before_pos = scan_pos;
            scan_expr(left[n], depth);
            extend_expr_uses(before_pos, scan_pos);
            if scan_arena_depth != 0 {
                scan_calls = scan_calls + (1 << (depth * 3));
                scan_any_calls = scan_any_calls + 1;
            }
        } else if k == S_IF {
            let before_pos = scan_pos;
            scan_expr(left[n], depth);
            extend_expr_uses(before_pos, scan_pos);
            let before = scan_calls;
            scan_block(right[n], depth);
            let yes_calls = scan_calls - before;
            if extra[n] != 0 {
                scan_calls = before;
                scan_block(extra[n], depth);
                let no_calls = scan_calls - before;
                scan_calls = before + if yes_calls > no_calls { yes_calls } else { no_calls };
            } else {
                // One-armed ifs are often cold guards; weight them at half.
                scan_calls = before + (yes_calls >> 1);
            }
        } else if k == S_MATCH {
            let before_pos = scan_pos;
            scan_expr(left[n], depth);
            extend_expr_uses(before_pos, scan_pos);
            scan_match_arms(n, depth, true);
        } else if k == S_WHILE {
            scan_any_calls = scan_any_calls + 1;
            scan_pos = scan_pos + 1;
            let loop_start = scan_pos;
            let inner = if depth < 4 { depth + 1 } else { 4 };
            if slot[n] != 0 {
                scan_calls = scan_calls + (1 << (depth * 3)) + (1 << (inner * 3));
            }
            scan_expr(left[n], inner);
            var rule = extra[n];
            while rule != 0 {
                scan_expr(left[rule], inner);
                rule = link[rule];
            }
            scan_block(right[n], inner);
            extend_active(loop_start, scan_pos);
        } else if k == S_ARENA {
            scan_calls = scan_calls + (2 << (depth * 3));
            scan_any_calls = scan_any_calls + 1;
            scan_arena_depth = scan_arena_depth + 1;
            scan_block(left[n], depth);
            scan_arena_depth = scan_arena_depth - 1;
        }
        n = link[n];
    }
    while decl_top > mark {
        decl_top = decl_top - 1;
        let idx = active_decls[decl_top];
        block_calls[idx] = scan_calls - def_calls[idx];
    }
}

fn scan_function(f: i64, first: i64, end: i64) {
    scan_first = first;
    scan_end = end;
    scan_pos = 0;
    scan_calls = 0;
    scan_any_calls = 0;
    scoped_count = 0;
    decl_top = 0;
    scan_arena_depth = 0;
    scan_contracts = false;
    scan_block(right[f], 0);
    // Function-level contracts keep their bindings whole-function so
    // reserve_result never collides with them; count only their call cost.
    scan_contracts = true;
    var rule = extra[f];
    while rule != 0 {
        if tag[rule] == S_MODIFIES && slot[rule] != 0 {
            scan_calls = scan_calls + 2;
        } else {
            scan_expr(left[rule], 0);
        }
        rule = link[rule];
    }
    scan_contracts = false;
}
