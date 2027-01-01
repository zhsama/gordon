// Compact signatures avoid imposing the VM's parameter limit on Gordon.
// In a wide call the callee unpacks all words before releasing the buffer.
const WM_MAX_PARAMS: i64 = 64;
var wm_return_label: i64 = 0;
var wm_tail_label: i64 = 0;

fn wm_arity(f: i64) -> i64 {
    return list_size(left[f]) + bit(measure_rule(f) != 0);
}

fn wm_signature(f: i64) -> i64 {
    let arity = wm_arity(f);
    return if arity > WM_MAX_PARAMS { 1 } else { arity };
}

fn wm_open(params: i64) {
    wm_params = params;
    wm_next = params + 4;
    wm_depth = 0;
}

fn wm_parameters(f: i64) {
    wm_open(wm_signature(f));
    let arity = wm_arity(f);
    let packed_args = arity > WM_MAX_PARAMS;
    var p = left[f];
    var i = 0;
    while i < arity {
        if p == 0 {
            p = measure_rule(f);
        }
        if packed_args {
            wm_get(0);
            byte(0xa7);
            wm_load(8, i * 8);
            wm_assign(p);
        } else {
            wm_cells[p] = i + 1;
        }
        p = link[p];
        i = i + 1;
    }
    if packed_args {
        wm_free(0);
    }
}

fn wm_series_odd(count: i64, delta: i64) {
    wm_get(count);
    wm_const(delta);
    byte(0x7d);
    wm_const(1);
    byte(0x84);
}

fn wm_triangle(count: i64) {
    wm_get(count);
    wm_const(1);
    byte(0x88);  // i64.shr_u
    wm_series_odd(count, 1);
    byte(0x7e);
}

// Emit C(n, k + 1). Remove powers of two before the products can wrap.
fn wm_series_weight(k: i64) {
    let count = wm_scratch(0);
    // The third sample reuses this slot only after C(n, 3) consumes it.
    let pairs = wm_scratch(3);
    if k == 1 {
        wm_triangle(count);
        if series_order > 1 {
            wm_tee(pairs);
        }
        return;
    }
    if k == 2 {
        wm_get(pairs);
        wm_get(count);
        wm_const(2);
        append("\x7d\x7e");
    } else {
        // With h = n >>> 1, the even factors of n(n-1)(n-2)(n-3) are 2h and 2(h-1).
        wm_series_odd(count, 1);
        wm_series_odd(count, 3);
        byte(0x7e);
        wm_get(count);
        wm_const(1);
        byte(0x88);
        wm_set(count);
        wm_triangle(count);
        byte(0x7e);
    }
    wm_const(SERIES_INV3);
    byte(0x7e);
}

fn wm_series(n: i64) -> bool {
    if !plan_series(n) {
        return false;
    }
    // Compare signed bounds before taking the full unsigned distance.
    wm_read(series_start);
    wm_read(series_limit);
    byte(0x53);  // i64.lt_s
    wm_control(0x04);
    wm_read(series_dest);
    wm_read(series_limit);
    wm_read(series_start);
    if series_order > 0 && series_item != series_start {
        wm_tee(wm_local(series_item));
    }
    byte(0x7d);
    if series_order > 0 {
        wm_tee(wm_scratch(0));
    }

    // The permitted integer operations never use scratch locals. Before
    // sample k, slot j holds the (k-j)th difference at lo+j-1 for 1 <= j <= k.
    var k = 0;
    while k <= series_order {
        if k > 0 {
            wm_series_weight(k);
            wm_read(series_item);
            wm_const(1);
            byte(0x7c);
            wm_assign(series_item);
        }
        wm_eval(series_term);
        var j = k + 1;
        while j > 0 {
            if j <= k {
                wm_get(wm_scratch(j));
                byte(0x7d);
            }
            if k < series_order {
                wm_tee(wm_scratch(j));
            }
            j = j - 1;
        }
        byte(0x7e);
        byte(if series_subtract { 0x7d } else { 0x7c });
        k = k + 1;
    }
    wm_assign(series_dest);
    wm_end();
    return true;
}

fn wm_loop(n: i64) {
    if wm_series(n) {
        return;
    }
    let outer = loop_region;
    if slot[n] != 0 {
        wm_enter(n);
    }
    loop_region = arena_top;
    let done = wm_control(0x02);
    let head = wm_control(0x03);
    wm_check(extra[n], S_INVARIANT, 8);
    wm_eval(left[n]);
    byte(0x50);
    wm_branch(0x0d, done);
    let measure = measure_rule(n);
    if measure != 0 {
        wm_eval(left[measure]);
        wm_tee(wm_local(measure));
        wm_const(0);
        byte(0x59);
        wm_guard(9);
    }
    // Continue transfers to the backedge checks, not the next test.
    let back = wm_control(0x02);
    let keep_last = reset_at_entry(n);
    if keep_last {
        wm_reset(n);
    }
    wm_block(right[n], done, back);
    wm_end();
    if slot[n] != 0 && !keep_last {
        wm_reset(n);
    }
    if measure != 0 {
        wm_eval(left[measure]);
        wm_read(measure);
        byte(0x53);
        wm_guard(9);
    }
    wm_branch(0x0c, head);
    wm_end();
    wm_end();
    if slot[n] != 0 {
        if !keep_last {
            wm_reset(n);
        }
        arena_top = region_of[n];
    }
    loop_region = outer;
}

fn wm_match(n: i64, stop: i64, back: i64) {
    let record = wm_fresh();
    wm_eval(left[n]);
    wm_set(record);
    // Each taken branch delivers its word to the same result block.
    let has_value = tag[n] == E_MATCH;
    byte(0x02);
    byte(if has_value { 0x7e } else { 0x40 });
    wm_depth = wm_depth + 1;
    let done = wm_depth;
    var arm = right[n];
    while arm != 0 {
        if link[arm] != 0 {
            wm_get(record);
            byte(0xa7);
            wm_load(8, 0);
            wm_const(slot[binding[arm]]);
            byte(0x51);
            wm_control(0x04);
        }
        var p = left[arm];
        var i = 1;
        while p != 0 {
            wm_get(record);
            byte(0xa7);
            wm_load(8, i * 8);
            wm_assign(p);
            i = i + 1;
            p = link[p];
        }
        if has_value {
            wm_eval(right[arm]);
        } else {
            wm_block(right[arm], stop, back);
        }
        if link[arm] != 0 {
            wm_branch(0x0c, done);
            wm_end();
        }
        arm = link[arm];
    }
    wm_end();
}

fn wm_return(a: i64) {
    if wm_tail_label != 0 && direct_tail_call(current_fn, a) {
        wm_arguments(left[a]);
        if tail_mark != 0 {
            wm_reset(current_fn);
        }
        // Locals for source parameters are consecutive even with an
        // indirect signature. The hidden previous measure stays in place.
        var i = list_size(left[current_fn]);
        while i > 0 {
            i = i - 1;
            wm_set(wm_local(left[current_fn]) + i);
        }
        wm_branch(0x0c, wm_tail_label);
        return;
    }
    if a != 0 {
        wm_eval(a);
        if ty[a] != VOID {
            wm_assign(current_fn);
        } else {
            byte(0x1a);
        }
    }
    if should_reset_on_return(a) {
        wm_unwind(0);
    }
    wm_branch(0x0c, wm_return_label);
}

fn wm_block(first: i64, stop: i64, back: i64) {
    var n = first;
    while n != 0 {
        let k = tag[n];
        let a = left[n];
        if k == S_LET || k == S_VAR {
            wm_eval(a);
            wm_assign(n);
        } else if k == S_SET {
            if tag[a] == E_NAME {
                wm_eval(right[n]);
                wm_assign(binding[a]);
            } else {
                wm_index(a);
                wm_eval(right[n]);
                wm_store(element_size(ty[left[a]]), 8);
            }
        } else if k == S_EXPR {
            wm_eval(a);
            byte(0x1a);
        } else if k == S_RETURN {
            wm_return(a);
            return;
        } else if k == S_IF {
            wm_eval(a);
            byte(0xa7);
            wm_control(0x04);
            wm_block(right[n], stop, back);
            if extra[n] != 0 {
                byte(0x05);
                wm_block(extra[n], stop, back);
            }
            wm_end();
        } else if k == S_MATCH {
            wm_match(n, stop, back);
        } else if k == S_WHILE {
            wm_loop(n);
        } else if k == S_ARENA {
            wm_enter(n);
            wm_block(a, stop, back);
            wm_reset(n);
            arena_top = region_of[n];
        } else if k == S_BREAK || k == S_CONTINUE {
            wm_unwind(loop_region);
            wm_branch(0x0c, if k == S_BREAK { stop } else { back });
            return;
        } else {
            panic("internal error: unknown Wasm statement");
        }
        n = link[n];
    }
}

fn wm_function(f: i64) {
    current_fn = f;
    wm_parameters(f);
    let effect = find_rule(f, S_MODIFIES);
    let mark = plan_scopes(f, effect);
    let measure = measure_rule(f);
    if mark != 0 {
        wm_mark(f);
    }
    wm_return_label = wm_control(0x02);
    wm_tail_label = 0;
    if allow_tail_calls {
        wm_tail_label = wm_control(0x03);
    }
    wm_check(extra[f], S_REQUIRES, 6);
    if effect != 0 {
        enter_effects(f, effect, BACKEND_WASM);
    }
    if measure != 0 {
        wm_eval(left[measure]);
        wm_tee(wm_scratch(0));
        wm_const(0);
        byte(0x59);
        wm_get(wm_scratch(0));
        wm_read(measure);
        append("\x54\x71");
        wm_guard(10);
        wm_get(wm_scratch(0));
        wm_assign(measure);
    }
    wm_block(right[f], 0, 0);
    if wm_tail_label != 0 {
        wm_end();
    }
    wm_end();
    wm_check(extra[f], S_ENSURES, 7);
    if effect != 0 {
        leave_effects(effect, BACKEND_WASM);
    }
    if rewind_on_return {
        wm_reset(f);
    }
    if ty[f] != VOID {
        wm_read(f);
    } else {
        wm_const(0);
    }
    byte(0x0b);
    current_fn = 0;
}

fn wm_entry(f: i64) {
    wm_open(0);
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_GLOBAL {
            wm_eval(left[d]);
            wm_assign(d);
        }
        d = link[d];
    }
    wm_user(f);
    byte(0x0b);
}
