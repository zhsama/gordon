var return_jumps: i64 = 0;
var break_jumps: i64 = 0;
var continue_jumps: i64 = 0;
var arena_top: i64 = 0;
var loop_region: i64 = 0;
var tail_entry: i64 = 0;

fn emit_rules(first: i64, kind: i64, handler: i64) {
    var rule = first;
    while rule != 0 {
        if tag[rule] == kind {
            dbg_note(rule);
            guard(left[rule], handler);
        }
        rule = link[rule];
    }
}

fn enter_scope(n: i64) {
    runtime_call(RT_MARK);
    save_value(n, AX);
    region_of[n] = arena_top;
    arena_top = n;
}

fn unwind_to(stop: i64) {
    if stop == arena_top {
        return;
    }
    var n = arena_top;
    while region_of[n] != stop {
        n = region_of[n];
    }
    read_value(n, DI);
    runtime_call(RT_RESET);
}

fn generate_loop(n: i64) {
    if parallel_workers > 1 && slot[current_fn] <= 2048 && histogram_call == 0 && n != period_producer && plan_parallel(
        n
    ) {
        parallel_x86(n);
        return;
    }
    // A bulk prefix cannot skip a checked header or backedge.
    if extra[n] == 0 {
        if !scalar_only && slot[n] == 0 && (
            affine_loop(n) || repeated_sum(n) || modulo_fill(n) || parity_loop(n) || reverse_range(
                n
            ) || reverse_prefixes(n, 0) || shift_elements(n)
        ) {
            return;
        }
        if emit_series(n) || masked_recurrence(n) {
            return;
        }
        let start = offset;
        prepare_histogram(n);
        fill_prefix(n);
        stride_prefix(n);
        if !float_prefix(n) && !row_prefix(n) && !madd_prefix(n) && !mask_prefix(n) {
            vector_prefix(n, false);
        }
        // Searches already guard their vector loads. Keep one scalar tail.
        if offset == start && search_test(n) == 0 && !lane_prefix(n, x86_lanes(n)) && version_range(
            n
        ) {
            return;
        }
    }
    emit_loop(n, false);
}

fn emit_loop(n: i64, entered: bool) {
    if select_range(n, entered) || carry_element(n, entered) {
        return;
    }
    let outer_breaks = break_jumps;
    let outer_continues = continue_jumps;
    let outer_region = loop_region;
    let keep_last = reset_at_entry(n);
    var empty = 0;
    if keep_last && !entered {
        empty = condition(left[n], false, 0);
    }
    if slot[n] != 0 {
        enter_scope(n);
    }
    loop_region = arena_top;
    continue_jumps = 0;
    break_jumps = 0;
    var entry = 0;
    let filter = search_test(n);
    let once = filter != 0 && complete_byte_search(n, filter);
    let body_first = if !scalar_only && val[n] != 0 { link[link[right[n]]] } else { right[n] };
    let promoted = begin_loop_promotion(n, body_first, entered, filter);
    if !entered && !keep_last {
        if once {
            break_jumps = condition(left[n], false, break_jumps);
        } else {
            entry = branch(ALWAYS, 0);
        }
    }
    var body = offset;
    if filter != 0 {
        search_range(n, filter);
        if once {
            body = offset;
        }
    }
    let measure = measure_rule(n);
    if measure != 0 {
        dbg_note(measure);
        generate(left[measure]);
        pair(0x85, AX, AX);
        trap_if(CC_LT, RT_DECREASES);
        save_value(measure, AX);
    }
    var first = right[n];
    // The item and cursor share storage. A continue must advance it
    // exactly once, before evaluating any backedge contract.
    var step = 0;
    if !scalar_only && val[n] != 0 {
        step = link[first];
        first = link[step];
    } else if extra[n] == 0 && reuse_comparison(left[n], first) {
        first = link[first];
    }
    // Both copies of a versioned range share one register assignment.
    if !entered && !promoted {
        loop_registers(first, false, true);
    }
    if keep_last {
        // The first iteration already starts at the saved cursor.
        let start = branch(ALWAYS, 0);
        body = offset;
        unwind_to(region_of[n]);
        resolve(start, offset);
    }
    generate_block(first);
    resolve(continue_jumps, offset);
    if step != 0 {
        assign_value(binding[left[step]], right[step]);
    }
    if slot[n] != 0 && !keep_last {
        // Reuse one mark across iterations, including allocations in the test.
        unwind_to(region_of[n]);
    }
    if measure != 0 {
        dbg_note(measure);
        generate(left[measure]);
        read_value(measure, CX);
        pair(0x39, AX, CX);
        trap_if(CC_GE, RT_DECREASES);
    }
    // The first test skips the backedge checks. Later tests fall through
    // from the body, avoiding an unconditional branch on every iteration.
    resolve(entry, offset);
    emit_rules(extra[n], S_INVARIANT, RT_INVARIANT);
    dbg_note(n);
    let repeat = condition(left[n], true, 0);
    resolve(repeat, body);
    resolve(break_jumps, offset);
    resolve(empty, offset);
    if promoted {
        end_loop_promotion();
    }
    if slot[n] != 0 {
        if !keep_last {
            unwind_to(region_of[n]);
        }
        arena_top = region_of[n];
    }
    if histogram_call != 0 {
        immediate_op(0, SP, HISTOGRAM_BYTES);
        histogram_call = 0;
    }
    break_jumps = outer_breaks;
    continue_jumps = outer_continues;
    loop_region = outer_region;
}

fn generate_if(n: i64) -> i64 {
    let next = link[n];
    let yes = right[n];
    let no = extra[n];
    let action = tag[yes];
    if no == 0 && link[yes] == 0 && loop_region == arena_top && (
        action == S_BREAK || action == S_CONTINUE
    ) {
        if action == S_BREAK {
            break_jumps = condition(left[n], true, break_jumps);
        } else {
            continue_jumps = condition(left[n], true, continue_jumps);
        }
        if reuse_comparison(left[n], next) {
            return link[next];
        }
        return next;
    }
    if (no == 0 && select_updates(n)) || (no != 0 && select_assignment(n)) {
        return next;
    }
    let skip = condition(left[n], false, 0);
    generate_block(yes);
    if no == 0 {
        resolve(skip, offset);
    } else {
        let end = branch(ALWAYS, 0);
        resolve(skip, offset);
        generate_block(no);
        resolve(end, offset);
    }
    return next;
}

// A local can hold the left operand across evaluation of the right one,
// provided no use of the original register remains. Rerolled assignments
// can temporarily map more than one declaration to the same register.
fn avoids_register(n: i64, reg: i64) -> bool {
    if n == 0 {
        return true;
    }
    if tag[n] <= E_NAME {
        return local_register(n) != reg;
    }
    if tag[n] == E_CALL || tag[n] == E_QUANTIFIER || tag[n] == E_MATCH {
        return false;
    }
    if tag[n] == E_BINARY && ty[left[n]] == STR {
        return false;
    }
    if tag[n] == E_INDEX && registers[n] == reg {
        return false;
    }
    return avoids_register(left[n], reg) && avoids_register(right[n], reg);
}

fn assign_value(d: i64, e: i64) {
    if bound_alias(d) {
        return;
    }
    let dest = registers[d];
    if dest != 0 && !scalar_only {
        generate_into(e, dest);
        return;
    }
    if dest != 0 && tag[e] <= E_NAME {
        atom(e, dest);
        return;
    }
    if dest != 0 && ty[e] == I64 && tag[e] == E_BINARY {
        let group = arithmetic_group(val[e]);
        let a = left[e];
        let b = right[e];
        if group >= 0 && local_register(a) == dest {
            if tag[b] == E_INT && fits32(val[b]) {
                immediate_op(group, dest, val[b]);
                return;
            }
            if tag[b] == E_NAME {
                combine_name(group, dest, b);
                return;
            }
        }
    }
    generate(e);
    save_value(d, AX);
}

// same_local_value already excludes calls and globals. A nested index
// can still change if it reads the destination through a same-type alias.
fn stable_after_store(n: i64, t: i64) -> bool {
    if tag[n] <= E_NAME {
        return true;
    }
    if tag[n] == E_INDEX && ty[left[n]] == t {
        return false;
    }
    return stable_after_store(left[n], t) && stable_after_store(right[n], t);
}

// A memory-destination ADD or SUB hides the new value. Keep it in RDX
// when the next statement captures, accumulates or tests that element.
fn forward_update(stmt: i64, previous: i64) -> bool {
    let next = link[stmt];
    let kind = tag[next];
    var use = left[next];
    if kind == S_SET {
        use = addend(next);
    } else if kind == S_IF {
        let action = right[next];
        if extra[next] != 0 || link[action] != 0 || loop_region != arena_top || (
            tag[action] != S_BREAK && tag[action] != S_CONTINUE
        ) || tag[use] != E_BINARY || compare_code(val[use]) == 0 || !zero_literal(right[use]) {
            return false;
        }
        use = left[use];
    } else if kind != S_LET && kind != S_VAR {
        return false;
    }
    let target = left[stmt];
    let array = left[target];
    let key = right[target];
    let base = local_register(array);
    if tag[use] != E_INDEX || base == 0 || ty[target] != I64 || packed_flags(binding[array]) {
        return false;
    }
    let term = update_term(stmt);
    if term == 0 || tag[term] > E_NAME {
        return false;
    }
    if !same_local_value(target, use) || !stable_after_store(key, ty[array]) {
        return false;
    }
    let index = local_register(key);
    if index == 0 {
        generate(key);
    }
    if prior_store_covers(previous, array, key) {
        proven_indices = proven_indices + 1;
    } else {
        check_index(target, base, index);
    }
    let width = storage_width(ty[array]);
    read_element(DX, base, index, width);
    let group = arithmetic_group(val[right[stmt]]);
    if tag[term] == E_NAME {
        combine_name(group, DX, term);
    } else if fits32(val[term]) {
        immediate_op(group, DX, val[term]);
    } else {
        atom(term, CX);
        pair(group * 8 + 1, DX, CX);
    }
    indexed(if width == 1 { 0x88 } else { 0x89 }, DX, base, index, width);
    dbg_note(next);
    // A fresh load would zero-extend the truncated store.
    if width == 1 {
        append("\x0f\xb6\xd2");  // movzx edx, dl
    } else if width == 4 {
        append("\x89\xd2");  // mov edx, edx
    }
    if kind == S_SET {
        accumulate(binding[left[next]], DX);
    } else if kind == S_IF {
        // SUB's overflow flag describes the arithmetic, not the wrapped result.
        pair(0x85, DX, DX);
        let cc = compare_code(val[left[next]]);
        if tag[right[next]] == S_BREAK {
            break_jumps = branch(cc, break_jumps);
        } else {
            continue_jumps = branch(cc, continue_jumps);
        }
    } else {
        save_value(next, DX);
        keep_register(next);
    }
    return true;
}

fn generate_block(first: i64) {
    let outer = live_registers;
    var n = first;
    var last_store = 0;
    while n != 0 {
        let previous = last_store;
        last_store = 0;
        dbg_note(n);
        let k = tag[n];
        let a = left[n];
        if k == S_LET || k == S_VAR {
            if packed_flags(n) {
                allocate_flags(n);
                keep_register(n);
                n = link[n];
                continue;
            }
            if k == S_LET && ty[n] == STR {
                let next = stream_reduction(n);
                if next != n {
                    n = next;
                    continue;
                }
            }
            if k == S_LET && ty[n] == BUF {
                find_period_pair(n);
            }
            if k == S_LET && uninit_array_alloc(n) && (ty[n] != BUF || period_producer == 0) {
                emit_uninit_array(n);
                keep_register(n);
                n = link[n];
                continue;
            }
            assign_value(n, a);
            keep_register(n);
        } else if k == S_SET {
            if tag[a] == E_INDEX {
                if !scalar_only && ty[left[a]] == BUF {
                    let next = packed_store(n);
                    if next != n {
                        packed_access();
                        n = next;
                        continue;
                    }
                }
                if !scalar_only && forward_update(n, previous) {
                    n = link[link[n]];
                    continue;
                }
                access_element(a, right[n], false);
                last_store = a;
            } else {
                if tag[link[n]] == S_SET && binding[left[link[n]]] == binding[a] {
                    let next = reroll(n);
                    if next != n {
                        n = next;
                        continue;
                    }
                }
                assign_value(binding[a], right[n]);
            }
        } else if k == S_EXPR {
            generate(a);
        } else if k == S_IF {
            let fused = fuse_mod_fill_sum(n);
            if fused != n {
                n = fused;
                continue;
            }
            let next = link[n];
            if !scalar_only && tag[next] == S_VAR && tag[link[next]] == S_WHILE && reverse_prefixes(
                link[next],
                n
            ) {
                n = link[link[next]];
                continue;
            }
            n = generate_if(n);
            continue;
        } else if k == S_MATCH {
            generate_match(n);
        } else if k == S_WHILE {
            generate_loop(n);
        } else if k == S_ARENA {
            enter_scope(n);
            generate_block(a);
            unwind_to(region_of[n]);
            arena_top = region_of[n];
        } else if k == S_BREAK {
            unwind_to(loop_region);
            break_jumps = branch(ALWAYS, break_jumps);
            break;
        } else if k == S_CONTINUE {
            unwind_to(loop_region);
            continue_jumps = branch(ALWAYS, continue_jumps);
            break;
        } else if k == S_RETURN {
            if tail_entry != 0 {
                if direct_tail_call(current_fn, a) {
                    tail_call(a);
                    break;
                }
                if arena_top == 0 && trma_reg != 0 && match_trma_return(a, current_fn) {
                    let tail_node = trma_call;
                    generate(trma_prefix);
                    pair(0x01, trma_reg, AX);
                    tail_call(tail_node);
                    break;
                }
            }
            if is_constructor(a) && result_destination(current_fn) != 0 {
                construct(a, binding[a], result_destination(current_fn));
            } else if a != 0 {
                generate(a);
            }
            if should_reset_on_return(a) {
                push(AX);
                unwind_to(0);
                pop(AX);
            }
            if first != right[current_fn] || link[n] != 0 {
                return_jumps = branch(ALWAYS, return_jumps);
            }
            break;
        }
        n = link[n];
    }
    live_registers = outer;
}

fn frame_mark(mark: i64) {
    if mark != 0 {
        runtime_call(RT_MARK);
        store(AX, BP, slot_offset(mark));
    }
}

fn generate_fn(f: i64) {
    current_fn = f;
    if emit_leaf(f) || emit_fast_recursive(f) {
        current_fn = 0;
        return;
    }
    sort_dispatch(f);
    return_jumps = 0;
    slot[f] = frame_sizes[val[f]];
    let effect = find_rule(f, S_MODIFIES);
    let mark = plan_scopes(f, effect);
    prologue(f);
    let param = left[f];
    if extra[param] == 0 {
        frame_mark(mark);
    }
    trma_reg = 0;
    trma_bp = false;
    if mark == 0 && extra[param] == 0 && has_trma(f) {
        if saved_count < 4 {
            trma_reg = BANK[saved_count];
            push(trma_reg);
            saved_count = saved_count + 1;
        } else if !frame_pointer {
            trma_reg = BP;
            trma_bp = true;
            push(BP);
        }
        if trma_reg != 0 {
            imm(trma_reg, 0);
        }
    }
    tail_entry = if allow_tail_calls { offset } else { 0 };
    emit_rules(extra[f], S_REQUIRES, RT_REQUIRE);
    if effect != 0 {
        enter_effects(f, effect, BACKEND_ELF);
    }
    let measure = measure_rule(f);
    if measure != 0 {
        dbg_note(measure);
        generate(left[measure]);
        pair(0x85, AX, AX);
        trap_if(CC_LT, RT_RECURSION);
        read_value(measure, CX);
        pair(0x39, AX, CX);
        trap_if(3, RT_RECURSION);
        save_value(measure, AX);
    }
    var first = right[f];
    if extra[param] != 0 {
        first = stream_body(param, first, extra[param]);
        frame_mark(mark);
    }
    if !affine_tail(f) {
        generate_block(first);
    }
    resolve(return_jumps, offset);
    if trma_reg != 0 {
        pair(0x01, AX, trma_reg);
        if trma_bp {
            pop(BP);
        }
        trma_reg = 0;
        trma_bp = false;
    }
    if extra[f] != 0 {
        if ty[f] != VOID {
            save_value(f, AX);
            keep_register(f);
        }
        emit_rules(extra[f], S_ENSURES, RT_ENSURE);
        if effect != 0 {
            leave_effects(effect, BACKEND_ELF);
        }
        if ty[f] != VOID {
            read_value(f, AX);
        }
    }
    if rewind_on_return {
        push(AX);
        load(DI, BP, slot_offset(mark));
        runtime_call(RT_RESET);
        pop(AX);
    }
    epilogue();
    current_fn = 0;
}
