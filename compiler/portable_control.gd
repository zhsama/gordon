fn c_check(rules: i64, kind: i64, message: str) {
    var r = rules;
    while r != 0 {
        if tag[r] == kind {
            c_eval(left[r]);
            append("if (!");
            c_temp(left[r]);
            append(") g_fail(\"");
            append(message);
            append("\");\n");
        }
        r = link[r];
    }
}

fn c_mark(n: i64) {
    append("GMark ");
    c_id('m', n);
    append("=g_mark();\n");
}

fn c_reset(n: i64) {
    append("g_reset(");
    c_id('m', n);
    append(");\n");
}

fn c_enter(n: i64) {
    c_mark(n);
    region_of[n] = arena_top;
    arena_top = n;
}

fn c_unwind(stop: i64) {
    var n = arena_top;
    if n != stop {
        while region_of[n] != stop {
            n = region_of[n];
        }
        c_reset(n);
    }
}

// A for loop uses frozen bindings, a fold uses expression temporaries.
// Both have evaluated the bounds and initialized the destination already.
fn c_series(prefix: i64, start: i64, limit: i64, dest: i64) {
    append("{\nG lo=");
    c_id(prefix, start);
    append(",hi=");
    c_id(prefix, limit);
    append(";\nif (gi(lo)<gi(hi)) {\nG count=hi-lo;\n");
    // Each sample reuses the same expression temporary names in its own scope.
    var i = 0;
    while i <= series_order {
        append("G ");
        c_id('f', i);
        append(";\n{\n");
        if series_order != 0 {
            append("G ");
            c_id('v', series_item);
            append("=lo+");
            json_integer(i);
            append(";\n");
        }
        c_eval(series_term);
        c_id('f', i);
        byte('=');
        c_temp(series_term);
        append(";\n}\n");
        i = i + 1;
    }
    append("G sum=count*f0;\n");
    if series_order >= 1 {
        append("G half=count>>1,odd=(count-1)|1;\nG pairs=half*odd;\n");
        append("G d1=f1-f0;\nsum+=pairs*d1;\n");
    }
    if series_order >= 2 {
        append("G inv3=");
        c_bits(SERIES_INV3);
        append(";\nG triples=pairs*(count-2)*inv3;\n");
        append("G d2=(f2-f1)-d1;\nsum+=triples*d2;\n");
    }
    if series_order == 3 {
        append("G quads=(half>>1)*((half-1)|1)*odd*(odd-2)*inv3;\n");
        append("G d3=((f3-f2)-(f2-f1))-d2;\nsum+=quads*d3;\n");
    }
    c_id(prefix, dest);
    byte(if series_subtract { '-' } else { '+' });
    append("=sum;\n}\n}\n");
}

fn c_loop(n: i64) {
    if plan_series(n) {
        c_series('v', series_start, series_limit, series_dest);
        return;
    }
    let outer = loop_region;
    append("{\n");
    if slot[n] != 0 {
        c_enter(n);
    }
    loop_region = arena_top;
    append("for (;;) {\n");
    c_check(extra[n], S_INVARIANT, "loop invariant failed");
    c_eval(left[n]);
    append("if (!");
    c_temp(left[n]);
    append(") break;\n");
    let measure = measure_rule(n);
    if measure != 0 {
        c_eval(left[measure]);
        append("G ");
        c_id('l', n);
        byte('=');
        c_temp(left[measure]);
        append(";\nif (gi(");
        c_id('l', n);
        append(")<0) g_fail(\"loop decreases check failed\");\n");
    }
    append("{\n");
    let keep_last = reset_at_entry(n);
    if keep_last {
        c_reset(n);
    }
    c_block(right[n], n);
    append("}\n");
    c_id('n', n);
    append(": ;\n");
    if slot[n] != 0 && !keep_last {
        c_reset(n);
    }
    if measure != 0 {
        // A continue still checks the backedge. A break skips that check.
        append("{\n");
        c_eval(left[measure]);
        append("if (gi(");
        c_temp(left[measure]);
        append(")>=gi(");
        c_id('l', n);
        append(")) g_fail(\"loop decreases check failed\");\n}\n");
    }
    append("}\n");
    c_id('d', n);
    append(": ;\n");
    if slot[n] != 0 {
        if !keep_last {
            c_reset(n);
        }
        arena_top = region_of[n];
    }
    loop_region = outer;
    append("}\n");
}

fn c_match(n: i64, loop: i64) {
    let a = left[n];
    c_eval(a);
    if tag[n] == E_MATCH {
        append("G ");
        c_temp(n);
        append(";\n");
    }
    var arm = right[n];
    while arm != 0 {
        if link[arm] != 0 {
            append("if (g_fields(");
            c_temp(a);
            append(")[0]==");
            json_integer(slot[binding[arm]]);
            append(") ");
        }
        append("{\n");
        var p = left[arm];
        var index = 1;
        while p != 0 {
            append("G ");
            c_id('v', p);
            append("=g_fields(");
            c_temp(a);
            append(")[");
            json_integer(index);
            append("];\n");
            index = index + 1;
            p = link[p];
        }
        if tag[n] == E_MATCH {
            c_branch_result(n, right[arm]);
        } else {
            c_block(right[arm], loop);
        }
        append("}\n");
        arm = link[arm];
        if arm != 0 {
            append("else ");
        }
    }
}

fn c_assignment(n: i64) {
    let dest = left[n];
    let value = right[n];
    if tag[dest] == E_NAME {
        c_eval(value);
        c_id('v', binding[dest]);
        byte('=');
        c_temp(value);
        append(";\n");
        return;
    }
    let base = left[dest];
    let index = right[dest];
    let width = element_size(ty[base]);
    // Capture and check the address before the RHS can change a global or trap.
    c_eval(base);
    c_eval(index);
    append("void *");
    c_id('a', n);
    byte('=');
    c_address(dest);
    append(";\n");
    c_eval(value);
    append("g_store(");
    c_id('a', n);
    byte(',');
    c_temp(value);
    byte(',');
    json_integer(width);
    append(");\n");
}

fn c_return(a: i64) {
    if allow_tail_calls && direct_tail_call(current_fn, a) {
        var arg_node = left[a];
        while arg_node != 0 {
            c_eval(arg_node);
            arg_node = link[arg_node];
        }
        if tail_mark != 0 {
            c_reset(current_fn);
        }
        var param = left[current_fn];
        arg_node = left[a];
        while param != 0 {
            c_id('v', param);
            byte('=');
            c_temp(arg_node);
            append(";\n");
            param = link[param];
            arg_node = link[arg_node];
        }
        if measure_rule(current_fn) != 0 {
            append("g_limit=g_measure;\n");
        }
        append("goto g_again;\n");
        return;
    }
    if a != 0 {
        c_eval(a);
        if ty[a] != VOID {
            c_id('v', current_fn);
            byte('=');
            c_temp(a);
            append(";\n");
        }
    }
    if should_reset_on_return(a) {
        c_unwind(0);
    }
    append("goto g_return;\n");
}

fn c_block(first: i64, loop: i64) {
    var n = first;
    while n != 0 {
        let k = tag[n];
        let a = left[n];
        if k == S_LET || k == S_VAR {
            c_eval(a);
            append("G ");
            c_id('v', n);
            byte('=');
            c_temp(a);
            append(";\n");
        } else if k == S_SET {
            c_assignment(n);
        } else if k == S_EXPR {
            c_eval(a);
        } else if k == S_RETURN {
            c_return(a);
        } else if k == S_IF {
            c_eval(a);
            append("if (");
            c_temp(a);
            append(") {\n");
            c_block(right[n], loop);
            if extra[n] != 0 {
                append("} else {\n");
                c_block(extra[n], loop);
            }
            append("}\n");
        } else if k == S_MATCH {
            c_match(n, loop);
        } else if k == S_WHILE {
            if export_count == 0 && plan_parallel(n) {
                c_parallel(n);
            } else {
                c_loop(n);
            }
        } else if k == S_ARENA {
            append("{\n");
            c_enter(n);
            c_block(a, loop);
            c_reset(n);
            arena_top = region_of[n];
            append("}\n");
        } else if k == S_BREAK || k == S_CONTINUE {
            c_unwind(loop_region);
            append("goto ");
            if k == S_BREAK {
                c_id('d', loop);
            } else {
                c_id('n', loop);
            }
            append(";\n");
        } else {
            panic("internal error: unknown portable statement");
        }
        n = link[n];
    }
}
