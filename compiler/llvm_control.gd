var ll_return_block: i64 = 0;
var ll_tail_block: i64 = 0;

fn ll_check(first: i64, kind: i64, code: i64) {
    var rule = first;
    while rule != 0 {
        if tag[rule] == kind {
            ll_guard(ll_truth(ll_eval(left[rule])), code);
        }
        rule = link[rule];
    }
}

fn ll_mark(n: i64) {
    // The checked and unchecked copies of a scope are mutually exclusive.
    if ll_marks[n] == 0 {
        ll_marks[n] = ll_stack(2);
    }
    append("  call void @gd_mark(ptr ");
    ll_ref(ll_marks[n]);
    append(")\n");
}

fn ll_reset(n: i64) {
    append("  call void @gd_reset(ptr ");
    ll_ref(ll_marks[n]);
    append(")\n");
}

fn ll_enter(n: i64) {
    ll_mark(n);
    region_of[n] = arena_top;
    arena_top = n;
}

fn ll_unwind(stop: i64) {
    var n = arena_top;
    if n != stop {
        while region_of[n] != stop {
            n = region_of[n];
        }
        ll_reset(n);
    }
}

fn ll_test(n: i64, yes: i64, no: i64) {
    let op = val[n];
    if tag[n] == E_UNARY && op == '!' {
        ll_test(left[n], no, yes);
    } else if tag[n] == E_BINARY && compare_code(op) != 0 && ty[left[n]] != STR {
        let a = ll_eval(left[n]);
        let b = ll_eval(right[n]);
        ll_branch(ll_binary(op, ty[left[n]], a, b), yes, no);
    } else {
        ll_branch(ll_truth(ll_eval(n)), yes, no);
    }
}

fn ll_loop(n: i64) {
    let outer = loop_region;
    if slot[n] != 0 {
        ll_enter(n);
    }
    loop_region = arena_top;
    let head = ll_fresh();
    let body = ll_fresh();
    let back = ll_fresh();
    let done = ll_fresh();
    ll_jump(head);
    ll_start(head);
    ll_check(extra[n], S_INVARIANT, 8);
    ll_test(left[n], body, done);
    ll_start(body);
    let measure = measure_rule(n);
    var before = 0;
    if measure != 0 {
        before = ll_eval(left[measure]);
        ll_guard(ll_operand("icmp sge i64 ", before, ", 0"), 9);
    }
    let keep_last = reset_at_entry(n);
    if keep_last {
        ll_reset(n);
    }
    ll_to(right[n], done, back, back);
    ll_start(back);
    if slot[n] != 0 && !keep_last {
        ll_reset(n);
    }
    if measure != 0 {
        ll_guard(ll_pair("icmp slt i64 ", ll_eval(left[measure]), before), 9);
    }
    ll_jump(head);
    ll_start(done);
    if slot[n] != 0 {
        if !keep_last {
            ll_reset(n);
        }
        arena_top = region_of[n];
    }
    loop_region = outer;
}

fn ll_series_sample(index: i64) -> i64 {
    ll_values[series_item] = index;
    return ll_eval(series_term);
}

fn ll_series_odd(n: i64) -> i64 {
    return ll_operand("or i64 ", ll_operand("sub i64 ", n, ", 1"), ", 1");
}

fn ll_series_sum(lo: i64, count: i64) -> i64 {
    let f0 = ll_series_sample(lo);
    var sum = ll_pair("mul i64 ", count, f0);
    if series_order == 0 {
        return sum;
    }
    let f1 = ll_series_sample(ll_operand("add i64 ", lo, ", 1"));
    let d1 = ll_pair("sub i64 ", f1, f0);
    let half = ll_operand("lshr i64 ", count, ", 1");
    let odd = ll_series_odd(count);
    let pairs = ll_pair("mul i64 ", half, odd);
    sum = ll_pair("add i64 ", sum, ll_pair("mul i64 ", pairs, d1));
    if series_order == 1 {
        return sum;
    }
    let f2 = ll_series_sample(ll_operand("add i64 ", lo, ", 2"));
    let next_d1 = ll_pair("sub i64 ", f2, f1);
    let d2 = ll_pair("sub i64 ", next_d1, d1);
    let inv3 = ll_const(SERIES_INV3);
    let third = ll_pair("mul i64 ", ll_operand("sub i64 ", count, ", 2"), inv3);
    let triples = ll_pair("mul i64 ", pairs, third);
    sum = ll_pair("add i64 ", sum, ll_pair("mul i64 ", triples, d2));
    if series_order == 2 {
        return sum;
    }
    let f3 = ll_series_sample(ll_operand("add i64 ", lo, ", 3"));
    let next_d2 = ll_pair("sub i64 ", ll_pair("sub i64 ", f3, f2), next_d1);
    let d3 = ll_pair("sub i64 ", next_d2, d2);
    // Remove all factors of two before the products can wrap. The two
    // odd factors of four consecutive integers differ by exactly two.
    let half_pairs = ll_pair("mul i64 ", ll_operand("lshr i64 ", half, ", 1"), ll_series_odd(half));
    let odds = ll_pair("mul i64 ", odd, ll_operand("sub i64 ", odd, ", 2"));
    let quads = ll_pair("mul i64 ", half_pairs, ll_pair("mul i64 ", odds, inv3));
    return ll_pair("add i64 ", sum, ll_pair("mul i64 ", quads, d3));
}

fn ll_series(lo: i64, hi: i64, seed: i64) -> i64 {
    // All samples are total, so an empty range only needs a zero count.
    let empty = ll_pair("icmp sge i64 ", lo, hi);
    let count = ll_select_const(empty, 0, ll_pair("sub i64 ", hi, lo));
    let sum = ll_series_sum(lo, count);
    ll_values[series_item] = 0;
    if series_subtract {
        return ll_pair("sub i64 ", seed, sum);
    }
    return ll_pair("add i64 ", seed, sum);
}

fn ll_range(n: i64) {
    if plan_parallel(n) {
        ll_parallel(n);
        return;
    }
    if plan_series(n) {
        let lo = ll_read(series_start);
        let hi = ll_read(series_limit);
        ll_assign(series_dest, ll_series(lo, hi, ll_read(series_dest)));
        return;
    }
    let item = val[n];
    var count = 0;
    if !scalar_only && item != 0 && extra[n] == 0 {
        count = plan_range(item);
    }
    // Keep scalar updates in one loop. Unrolling a cloned recurrence
    // can replace conditional moves with unpredictable branches.
    if count == 0 || count > 8 || assignment_count != 0 {
        ll_loop(n);
        return;
    }

    let test = left[n];
    let lo = ll_eval(left[test]);
    let hi = ll_eval(right[test]);
    let check = ll_fresh();
    let slow = ll_fresh();
    let done = ll_fresh();
    ll_branch(ll_pair("icmp slt i64 ", lo, hi), check, done);
    ll_start(check);
    ll_values[item] = lo;
    // plan_range admits only stable bases and unit strides. Even when
    // the initial index wraps, trips is exact as an unsigned word. Both
    // comparisons must hold so a wrapped size - first cannot pass.
    let trips = ll_pair("sub i64 ", hi, lo);
    var i = 0;
    while i < count {
        let access = range_accesses[i];
        let first = ll_eval(right[access]);
        let size = ll_length(left[access], ll_pointer(ll_eval(left[access])));
        let start_ok = ll_pair("icmp ule i64 ", first, size);
        let fits = ll_pair("icmp ule i64 ", trips, ll_pair("sub i64 ", size, first));
        let next = ll_fresh();
        ll_branch(ll_pair("and i1 ", start_ok, fits), next, slow);
        ll_start(next);
        i = i + 1;
    }

    guarded_count = count;
    ll_loop(n);
    guarded_count = 0;
    ll_jump(done);
    // A failed guard cannot trap here: earlier effects or a break may
    // precede the first invalid access.
    ll_start(slow);
    ll_loop(n);
    ll_jump(done);
    ll_start(done);
    versioned_ranges = versioned_ranges + 1;
}

fn ll_match(n: i64, stop: i64, back: i64) -> i64 {
    let has_value = tag[n] == E_MATCH;
    let record = ll_eval(left[n]);
    let variant = ll_load(ll_pointer(record), 8);
    let done = ll_fresh();
    var arm = right[n];
    while arm != 0 {
        var other = 0;
        if link[arm] != 0 {
            let body = ll_fresh();
            other = ll_fresh();
            let test = ll_pair("icmp eq i64 ", variant, ll_const(slot[binding[arm]]));
            ll_branch(test, body, other);
            ll_start(body);
        }
        var p = left[arm];
        var i = 1;
        while p != 0 {
            ll_values[p] = ll_load(ll_field(record, i), 8);
            i = i + 1;
            p = link[p];
        }
        if has_value {
            ll_values[right[arm]] = ll_eval(right[arm]);
            // Nested control flow can change the predecessor of the phi.
            ll_values[arm] = ll_here;
            ll_jump(done);
        } else {
            ll_to(right[arm], stop, back, done);
        }
        if other != 0 {
            ll_start(other);
        }
        arm = link[arm];
    }
    ll_start(done);
    if !has_value {
        return 0;
    }
    let r = ll_out("phi i64 ");
    arm = right[n];
    while arm != 0 {
        if arm != right[n] {
            append(", ");
        }
        ll_incoming(ll_values[right[arm]], ll_values[arm]);
        arm = link[arm];
    }
    byte('\n');
    return r;
}

fn ll_return(a: i64) {
    if ll_tail_block != 0 && direct_tail_call(current_fn, a) {
        ll_evaluate_args(left[a]);
        if tail_mark != 0 {
            ll_reset(current_fn);
        }
        var p = left[current_fn];
        var arg_node = left[a];
        while p != 0 {
            ll_assign(p, ll_values[arg_node]);
            arg_node = link[arg_node];
            p = link[p];
        }
        ll_jump(ll_tail_block);
        return;
    }
    if a != 0 {
        let value = ll_eval(a);
        if ty[a] != VOID {
            ll_assign(current_fn, value);
        }
    }
    if should_reset_on_return(a) {
        ll_unwind(0);
    }
    ll_jump(ll_return_block);
}

fn ll_to(first: i64, stop: i64, back: i64, done: i64) {
    if !ll_block(first, stop, back) {
        ll_jump(done);
    }
}

// A terminated block already performed all required scope exits.
fn ll_block(first: i64, stop: i64, back: i64) -> bool {
    var n = first;
    while n != 0 {
        let k = tag[n];
        let a = left[n];
        if k == S_LET {
            ll_values[n] = ll_eval(a);
        } else if k == S_VAR {
            ll_assign(n, ll_eval(a));
        } else if k == S_SET {
            if tag[a] == E_NAME {
                ll_assign(binding[a], ll_eval(right[n]));
            } else {
                // Check and freeze the destination before evaluating the RHS.
                let address = ll_index(a);
                let value = ll_eval(right[n]);
                ll_store(address, value, element_size(ty[left[a]]));
            }
        } else if k == S_EXPR {
            ll_eval(a);
        } else if k == S_RETURN {
            ll_return(a);
            return true;
        } else if k == S_IF {
            let yes = ll_fresh();
            let done = ll_fresh();
            let no = if extra[n] == 0 { done } else { ll_fresh() };
            ll_test(a, yes, no);
            ll_start(yes);
            ll_to(right[n], stop, back, done);
            if no != done {
                ll_start(no);
                ll_to(extra[n], stop, back, done);
            }
            ll_start(done);
        } else if k == S_MATCH {
            ll_match(n, stop, back);
        } else if k == S_WHILE {
            ll_range(n);
        } else if k == S_ARENA {
            ll_enter(n);
            let halted = ll_block(a, stop, back);
            arena_top = region_of[n];
            if halted {
                return true;
            }
            ll_reset(n);
        } else if k == S_BREAK || k == S_CONTINUE {
            ll_unwind(loop_region);
            if k == S_BREAK {
                ll_jump(stop);
            } else {
                ll_jump(back);
            }
            return true;
        } else {
            panic("internal error: unknown LLVM statement");
        }
        n = link[n];
    }
    return false;
}
