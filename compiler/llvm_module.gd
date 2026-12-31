fn ll_part(owner: i64, p: i64, part: i64) -> i64 {
    if p == part {
        return ll_address(owner);
    }
    return ll_field(ll_read(owner), slot[part]);
}

fn ll_distinct(group: vec32, count: i64, limit: i64) {
    let base = ll_word(ll_stack(count));
    var i = 0;
    while i < count {
        let p = group[2 * i + 1];
        let part = ll_part(p, p, group[2 * i + 2]);
        ll_store(ll_field(base, i), ll_load(part, 8), 8);
        i = i + 1;
    }
    // Like ordinary mutable locals, these two cursors are promoted to
    // SSA values by the target optimizer.
    let start = ll_stack(1);
    let cursor = ll_stack(1);
    let stop = ll_word(ll_field(base, limit));
    let end = ll_word(ll_field(base, count));
    let outer = ll_fresh();
    let inner = ll_fresh();
    let step = ll_fresh();
    let done = ll_fresh();
    ll_store(start, base, 8);
    ll_jump(outer);
    ll_start(outer);
    let a = ll_load(start, 8);
    let word = ll_load(ll_pointer(a), 8);
    let next = ll_word(ll_field(a, 1));
    ll_store(start, next, 8);
    ll_store(cursor, next, 8);
    ll_jump(inner);
    ll_start(inner);
    let b = ll_load(cursor, 8);
    ll_guard(ll_pair("icmp ne i64 ", word, ll_load(ll_pointer(b), 8)), 6);
    let after = ll_word(ll_field(b, 1));
    ll_store(cursor, after, 8);
    ll_branch(ll_pair("icmp eq i64 ", after, end), step, inner);
    ll_start(step);
    ll_branch(ll_pair("icmp eq i64 ", next, stop), done, outer);
    ll_start(done);
}

fn ll_effect(effect: i64) {
    let p = binding[left[effect]];
    var part = p;
    if ty[p] >= USER_NAME {
        part = left[items[ty[p]]];
        ll_assign(effect, ll_word(ll_stack(list_size(part))));
    }
    while part != 0 {
        var saved = ll_load(ll_part(p, p, part), 8);
        if array_type(ty[part]) {
            saved = ll_runtime("snapshot", saved, ll_const(element_size(ty[part])), 0);
        }
        ll_store(ll_part(effect, p, part), saved, 8);
        if part == p {
            return;
        }
        part = link[part];
    }
}

fn ll_drop(effect: i64) {
    let p = binding[left[effect]];
    var part = first_part(p);
    while part != 0 {
        ll_runtime("drop", ll_load(ll_part(effect, p, part), 8), 0, 0);
        part = next_part(p, part);
    }
}

fn ll_recursive(f: i64) -> bool {
    var edge = incoming[val[f]];
    while edge != 0 {
        if caller[edge] == f {
            return true;
        }
        edge = prev_call[edge];
    }
    return false;
}

fn ll_signature(f: i64, slots: bool) {
    append("define internal i64 @p");
    json_integer(f);
    byte('(');
    var p = left[f];
    while p != 0 {
        if p != left[f] {
            append(", ");
        }
        ll_arg(-p);
        p = link[p];
    }
    if measure_rule(f) != 0 {
        if left[f] != 0 {
            append(", ");
        }
        append("i64 %limit");
    }
    byte(')');
    ll_open();
    p = left[f];
    while p != 0 {
        // Tail calls rebind parameters. Snapshot and alias checks take addresses.
        if slots {
            ll_assign(p, -p);
        } else {
            ll_values[p] = -p;
        }
        p = link[p];
    }
    let measure = measure_rule(f);
    if measure != 0 {
        let dest = ll_address(measure);
        append("  store i64 %limit, ptr ");
        ll_ref(dest);
        byte('\n');
    }
}

fn ll_function(f: i64) {
    current_fn = f;
    let effect = find_rule(f, S_MODIFIES);
    let tail = effect == 0 && find_rule(f, S_ENSURES) == 0 && ll_recursive(f);
    ll_signature(f, tail || effect != 0);
    let measure = measure_rule(f);
    let mark = plan_scopes(f);
    ll_return_block = ll_fresh();
    ll_tail_block = 0;
    ll_rewind_tail = tail && mark != 0 && borrows_tail_inputs(f);
    if mark != 0 {
        ll_mark(f);
    }
    if tail {
        ll_tail_block = ll_fresh();
        ll_jump(ll_tail_block);
        ll_start(ll_tail_block);
    }
    ll_check(extra[f], S_REQUIRES, 6);
    if effect != 0 {
        enter_effects(f, effect, BACKEND_LLVM);
    }
    if measure != 0 {
        let value = ll_eval(left[measure]);
        let valid = ll_operand("icmp sge i64 ", value, ", 0");
        let smaller = ll_pair("icmp ult i64 ", value, ll_read(measure));
        ll_guard(ll_pair("and i1 ", valid, smaller), 10);
        ll_assign(measure, value);
    }
    ll_to(right[f], 0, 0, ll_return_block);
    ll_start(ll_return_block);
    ll_check(extra[f], S_ENSURES, 7);
    if effect != 0 {
        leave_effects(effect, BACKEND_LLVM);
    }
    if mark != 0 {
        ll_reset(f);
    }
    ll_close(if ty[f] == VOID { 0 } else { ll_read(f) });
    current_fn = 0;
}

fn ll_string(id: i64) {
    let size = sizes[id];
    append("@s");
    json_integer(id);
    append(" = private unnamed_addr constant { i64, [");
    json_integer(size);
    append(" x i8] } { i64 ");
    json_integer(size);
    append(", [");
    json_integer(size);
    append(" x i8] c\"");
    let digits = "0123456789ABCDEF";
    let start = start_at[id];
    var i = 0;
    while i < size {
        let x = bytes[start + i];
        if x < 32 || x > 126 || x == '"' || x == '\\' {
            byte('\\');
            byte(digits[x >> 4]);
            byte(digits[x & 15]);
        } else {
            byte(x);
        }
        i = i + 1;
    }
    append("\" }, align 8\n");
}

fn ll_entry(f: i64) {
    append("define i64 @gd_entry()");
    ll_open();
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_GLOBAL {
            ll_assign(d, ll_eval(left[d]));
        }
        d = link[d];
    }
    ll_close(ll_user(f, 0));
}

fn emit_llvm(f: i64, output: str) {
    addresses = vec(next_name);
    worklist = vec32(next_name);
    ll_cells = vec32(nodes + 1);
    ll_marks = vec32(nodes + 1);
    ll_values = vec(nodes + 1);
    ll_strings = buf(next_name);
    offset = 0;
    // Leave the triple and data layout to the target driver. No host pointer
    // width, absolute path or target-specific register enters the module.
    append("source_filename = \"gordan\"\n");
    append(RT_LLVM);
    ll_math_decls();
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_GLOBAL {
            append("@v");
            json_integer(d);
            append(" = internal global i64 0, align 8\n");
        }
        d = link[d];
    }
    ll_entry(f);
    var i = 0;
    while i < work_end {
        ll_function(worklist[i]);
        i = i + 1;
    }
    if parallel_loops != 0 {
        append("declare i64 @gd_reduce(i64, i64, ptr, ptr, i64, i64, i64)\n\n");
        parallel_worker = true;
        i = 0;
        while i < parallel_loops {
            ll_worker(parallel_queue[i]);
            i = i + 1;
        }
        parallel_worker = false;
    }
    i = USER_NAME;
    while i < next_name {
        if addresses[i] != 0 && tag[items[i]] == D_EXTERN {
            append("declare ");
            ll_extern_signature(items[i], vec(0));
            // A matching libc symbol name does not imply libc semantics.
            append(" nobuiltin\n");
        }
        if ll_strings[i] != 0 {
            ll_string(i);
        }
        i = i + 1;
    }
    var code = text(image, offset);
    if parallel_loops != 0 {
        code = concat("; gordan-parallel-v1\n", code);
        offset = len(code);
    }
    write_file(output, code);
}
