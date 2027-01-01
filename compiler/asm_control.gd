var asm_again: i64 = 0;
var asm_return_label: i64 = 0;

fn asm_check(n: i64, kind: i64, code: i64) {
    var r = extra[n];
    while r != 0 {
        if tag[r] == kind {
            dbg_note(r);
            asm_require(left[r], code);
        }
        r = link[r];
    }
}

fn asm_part(p: i64, field: i64, reg: i64) {
    asm_read(p, reg);
    if p != field {
        asm_load(reg, reg, slot[field] * 8);
    }
}

fn asm_distinct(group: vec32, count: i64, limit: i64) {
    let bytes = asm_aligned(8 * count);
    asm_stack(-bytes);
    var i = 0;
    while i < count {
        asm_part(group[2 * i + 1], group[2 * i + 2], 0);
        asm_store(0, ASM_SP, 8 * i);
        i = i + 1;
    }
    asm_move(2, ASM_SP);
    asm_add_offset(3, 2, 8 * limit);
    asm_add_offset(4, 2, 8 * count);
    let outer = asm_label();
    let inner = asm_label();
    asm_place(outer);
    asm_load(0, 2, 0);
    asm_add_offset(2, 2, 8);
    asm_move(5, 2);
    asm_place(inner);
    asm_load(1, 5, 0);
    asm_guard(T_NE, 0, 1, 6);
    asm_add_offset(5, 5, 8);
    asm_unless(T_EQ, 5, 4, inner);
    asm_unless(T_EQ, 2, 3, outer);
    asm_stack(bytes);
}

fn asm_effect(effect: i64) {
    let p = binding[left[effect]];
    // check_old reserved consecutive slots after the snapshot pointer.
    // Preserve non-array fields verbatim and snapshot each array separately.
    let base = asm_slot(slot[effect]) + 8;
    var field = p;
    if ty[p] >= USER_NAME {
        field = left[items[ty[p]]];
    }
    while field != 0 {
        asm_part(p, field, 0);
        if array_type(ty[field]) {
            asm_imm(1, element_size(ty[field]));
            asm_runtime("snapshot");
        }
        if field == p {
            asm_write(effect, 0);
            return;
        }
        asm_store(0, ASM_FP, base + 8 * slot[field]);
        field = link[field];
    }
    asm_add_offset(0, ASM_FP, base);
    asm_write(effect, 0);
}

fn asm_drop(effect: i64) {
    let p = binding[left[effect]];
    var part = first_part(p);
    while part != 0 {
        asm_read(effect, 0);
        if p != part {
            asm_load(0, 0, 8 * slot[part]);
        }
        asm_runtime("drop");
        part = next_part(p, part);
    }
}

fn asm_mark() {
    asm_stack(-16);
    asm_move(0, ASM_SP);
    asm_runtime("mark");
}

fn asm_reset() {
    asm_move(0, ASM_SP);
    asm_runtime("reset");
}

fn asm_enter(n: i64) {
    asm_mark();
    region_of[n] = arena_top;
    arena_top = n;
}

// Temporaries balance at every statement boundary. Only active marks
// remain below the fixed frame, so one reset can unwind multiple scopes.
fn asm_unwind(stop: i64, reclaim: bool) {
    if arena_top != stop {
        var n = arena_top;
        var skip = 0;
        while region_of[n] != stop {
            n = region_of[n];
            skip = skip + 16;
        }
        if reclaim {
            asm_stack(skip);
            asm_reset();
            asm_stack(16);
        } else {
            // The result keeps the allocations, never the stack marks.
            asm_stack(skip + 16);
        }
    }
}

fn asm_leave(n: i64, reclaim: bool) {
    asm_unwind(region_of[n], reclaim);
    arena_top = region_of[n];
}

fn asm_range(n: i64) {
    if parallel_workers > 1 && asm_frame <= 16384 && plan_parallel(n) {
        asm_schedule(n);
        return;
    }
    if scalar_only || extra[n] != 0 {
        asm_loop(n);
        return;
    }
    if asm_series(n) {
        return;
    }
    if asm_can_reduce() {
        let start = offset;
        vector_prefix(n, true);
        if offset == start {
            asm_search(n);
        }
        if offset == start && asm_arch == ASM_A64 && prepare_lanes(n, 20) != 0 {
            neon_prefix(n);
        }
        if offset != start {
            asm_loop(n);
            return;
        }
    }
    let item = val[n];
    let count = if item == 0 { 0 } else { plan_range(item) };
    if count == 0 || count > 8 {
        asm_loop(n);
        return;
    }

    // A signed non-empty range has exactly unsigned(hi - lo) iterations.
    // The private cursor still holds lo if any guard falls through to slow.
    let done = asm_label();
    let slow = asm_label();
    let test = left[n];
    asm_atom(right[test], 0);
    asm_atom(left[test], 1);
    asm_unless('<', 1, 0, done);
    asm_write(item, 1);
    asm_binary('-', I64);
    asm_push(false);
    var i = 0;
    while i < count {
        let access = range_accesses[i];
        asm_eval(right[access]);
        asm_move(1, 0);
        asm_atom(left[access], 0);
        asm_load(0, 0, 0);
        // Reject negative or oversized first indices before subtracting.
        // Since len <= INT64_MAX, len - first + 1 fits an unsigned word.
        asm_unless(ASM_ULT, 1, 0, slow);
        asm_binary('-', I64);
        asm_add_offset(0, 0, 1);
        asm_load(1, ASM_SP, 0);
        asm_unless(ASM_ULT, 1, 0, slow);
        i = i + 1;
    }
    asm_pop(0);
    guarded_count = count;
    asm_loop(n);
    guarded_count = 0;
    asm_jump(done);
    asm_place(slow);
    asm_pop(0);
    asm_loop(n);
    asm_place(done);
    versioned_ranges = versioned_ranges + 1;
}

fn asm_loop(n: i64) {
    let outer = loop_region;
    let test = asm_label();
    let step = asm_label();
    let done = asm_label();
    if slot[n] != 0 {
        asm_enter(n);
    }
    loop_region = arena_top;
    asm_place(test);
    asm_check(n, S_INVARIANT, 8);
    dbg_note(n);
    asm_condition(left[n], false, done);
    let measure = measure_rule(n);
    if measure != 0 {
        dbg_note(measure);
        asm_eval(left[measure]);
        asm_guard(T_GE, 0, ASM_ZERO, 9);
        asm_write(measure, 0);
    }
    let keep_last = reset_at_entry(n);
    if keep_last {
        asm_reset();
    }
    asm_block(right[n], step, done);
    asm_place(step);
    if slot[n] != 0 && !keep_last {
        asm_reset();
    }
    if measure != 0 {
        dbg_note(measure);
        asm_eval(left[measure]);
        asm_read(measure, 1);
        asm_guard('<', 0, 1, 9);
    }
    asm_jump(test);
    asm_place(done);
    if slot[n] != 0 {
        asm_leave(n, !keep_last);
    }
    loop_region = outer;
}

fn asm_match(n: i64, step: i64, stop: i64) {
    let done = asm_label();
    asm_eval(left[n]);
    asm_load(2, 0, 0);
    var branch_node = right[n];
    while branch_node != 0 {
        let next = asm_label();
        if link[branch_node] != 0 {
            asm_unless_constant(T_EQ, 2, slot[binding[branch_node]], next);
        }
        var p = left[branch_node];
        var disp = 8;
        while p != 0 {
            asm_load(1, 0, disp);
            asm_write(p, 1);
            disp = disp + 8;
            p = link[p];
        }
        if tag[n] == E_MATCH {
            asm_eval(right[branch_node]);
        } else {
            asm_block(right[branch_node], step, stop);
        }
        branch_node = link[branch_node];
        if branch_node != 0 {
            asm_jump(done);
            asm_place(next);
        }
    }
    asm_place(done);
}

fn asm_bind(d: i64, value: i64) {
    let dest = registers[d];
    asm_value(value, dest);
    if dest == 0 {
        asm_write(d, 0);
    }
}

// The destination check has already succeeded. The repeated index has no
// effects, and a read-only RHS cannot change the checked element, even
// through an alias. Delay that load so only the address spans the RHS.
fn asm_update(dest: i64, value: i64, width: i64) -> bool {
    if tag[value] != E_BINARY || ty[value] != I64 || !same_local_value(dest, left[value]) {
        return false;
    }
    let term = right[value];
    if !same_local_value(term, term) || !asm_preserves_hold(term) {
        return false;
    }
    asm_move(ASM_HOLD, 0);
    asm_eval(term);
    asm_element(true, width, 1, ASM_HOLD);
    asm_integer_op(val[value], 0, 1, 0);
    asm_element(false, width, 0, ASM_HOLD);
    return true;
}

fn asm_assignment(n: i64) {
    let dest = left[n];
    if tag[dest] == E_NAME {
        asm_bind(binding[dest], right[n]);
        return;
    }
    let width = asm_index(dest, false, 0);
    let value = right[n];
    let flexible = !scalar_only && asm_three_address();
    if asm_simple(value) {
        if flexible {
            var reg = local_register(value);
            if reg == 0 {
                asm_simple_value(value, 1);
                reg = 1;
            }
            asm_element(false, width, reg, 0);
            return;
        }
        asm_move(1, 0);
        asm_simple_value(value, 0);
    } else if flexible && asm_update(dest, value, width) {
        return;
    } else if flexible && asm_preserves_hold(value) {
        asm_move(ASM_HOLD, 0);
        asm_eval(value);
        asm_element(false, width, 0, ASM_HOLD);
        return;
    } else {
        asm_saved_pair(value, 1);
    }
    asm_store_element(width);
}

fn asm_return(a: i64) {
    if asm_again != 0 && direct_tail_call(current_fn, a) {
        let size = asm_aligned(8 * list_size(left[a]));
        asm_stage(left[a], size, 0);
        var p = left[current_fn];
        var disp = 0;
        while p != 0 {
            asm_load(0, ASM_SP, disp);
            asm_write(p, 0);
            disp = disp + 8;
            p = link[p];
        }
        asm_stack(size);
        asm_unwind(0, false);
        if tail_mark != 0 {
            asm_reset();
        }
        // The measure slot still holds this invocation's limit for the next one.
        asm_jump(asm_again);
        return;
    }
    if a != 0 {
        asm_eval(a);
        if asm_slots[0] != 0 {
            asm_write(current_fn, 0);
        }
    }
    asm_unwind(0, should_reset_on_return(a));
    asm_jump(asm_return_label);
}

fn asm_block(first: i64, step: i64, stop: i64) {
    var n = first;
    while n != 0 {
        dbg_note(n);
        let k = tag[n];
        let a = left[n];
        if k == S_LET || k == S_VAR {
            asm_bind(n, a);
        } else if k == S_SET {
            if asm_packing() && tag[a] == E_INDEX && ty[left[a]] == BUF {
                let after = packed_store(n);
                if after != n {
                    asm_packed_access();
                    n = after;
                    continue;
                }
            }
            asm_assignment(n);
        } else if k == S_EXPR {
            asm_eval(a);
        } else if k == S_RETURN {
            asm_return(a);
            return;
        } else if k == S_IF {
            let no = asm_label();
            asm_condition(a, false, no);
            asm_block(right[n], step, stop);
            if extra[n] == 0 {
                asm_place(no);
            } else {
                let done = asm_label();
                asm_jump(done);
                asm_place(no);
                asm_block(extra[n], step, stop);
                asm_place(done);
            }
        } else if k == S_MATCH {
            asm_match(n, step, stop);
        } else if k == S_WHILE {
            asm_range(n);
        } else if k == S_ARENA {
            asm_enter(n);
            asm_block(a, step, stop);
            asm_leave(n, true);
        } else if k == S_BREAK || k == S_CONTINUE {
            asm_unwind(loop_region, true);
            if k == S_BREAK {
                asm_jump(stop);
            } else {
                asm_jump(step);
            }
            return;
        } else {
            panic("internal error: unknown assembly statement");
        }
        n = link[n];
    }
}

fn asm_function(f: i64) {
    current_fn = f;
    var worker = parallel_loops;
    asm_begin(f);
    let effect = find_rule(f, S_MODIFIES);
    let mark = plan_scopes(f, effect);
    asm_prologue(f);
    let measure = measure_rule(f);
    asm_return_label = asm_label();
    asm_again = 0;
    if mark != 0 {
        asm_mark();
    }
    if allow_tail_calls {
        asm_again = asm_label();
        asm_place(asm_again);
    }
    asm_check(f, S_REQUIRES, 6);
    if effect != 0 {
        enter_effects(f, effect, DISTINCT_ASM);
    }
    if measure != 0 {
        dbg_note(measure);
        asm_eval(left[measure]);
        asm_guard(T_GE, 0, ASM_ZERO, 10);
        asm_read(measure, 1);
        asm_guard(ASM_ULT, 0, 1, 10);
        asm_write(measure, 0);
    }
    asm_block(right[f], 0, 0);
    asm_place(asm_return_label);
    asm_check(f, S_ENSURES, 7);
    if effect != 0 {
        leave_effects(effect, DISTINCT_ASM);
    }
    if rewind_on_return {
        asm_reset();
    }
    if mark != 0 {
        asm_stack(16);
    }
    if ty[f] == VOID {
        asm_imm(0, 0);
    } else if asm_slots[0] != 0 {
        asm_read(f, 0);
    }
    asm_epilogue();
    // Outlined loops reuse this function's register assignments and spill layout.
    while worker < parallel_loops {
        asm_worker(parallel_queue[worker]);
        worker = worker + 1;
    }
    current_fn = 0;
}
