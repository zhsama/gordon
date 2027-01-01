fn ll_arg(value: i64) {
    append("i64 ");
    ll_ref(value);
}

fn ll_runtime(name: str, a: i64, b: i64, c: i64) -> i64 {
    let r = ll_out("call i64 @gd_");
    append(name);
    byte('(');
    if a != 0 {
        ll_arg(a);
    }
    if b != 0 {
        append(", ");
        ll_arg(b);
    }
    if c != 0 {
        append(", ");
        ll_arg(c);
    }
    append(")\n");
    return r;
}

fn ll_evaluate_args(first: i64) {
    var a = first;
    while a != 0 {
        ll_values[a] = ll_eval(a);
        a = link[a];
    }
}

fn ll_user(f: i64, first: i64) -> i64 {
    if tag[f] == D_EXTERN {
        return ll_extern_call(f, first);
    }
    schedule_function(f);
    let measure = measure_rule(f);
    var limit = 0;
    if measure != 0 {
        let previous = previous_measure(f);
        if previous != 0 {
            limit = ll_read(previous);
        } else {
            limit = ll_const(-1);
        }
    }
    let r = ll_out("call i64 @p");
    json_integer(f);
    byte('(');
    var a = first;
    while a != 0 {
        if a != first {
            append(", ");
        }
        ll_arg(ll_values[a]);
        a = link[a];
    }
    if limit != 0 {
        if first != 0 {
            append(", ");
        }
        ll_arg(limit);
    }
    append(")\n");
    return r;
}

fn ll_construct(n: i64) -> i64 {
    let d = binding[n];
    let record = ll_runtime("record", ll_const(constructor_width(n)), 0, 0);
    var i = 0;
    if tag[d] == D_VARIANT {
        ll_store(ll_pointer(record), ll_const(slot[d]), 8);
        i = 1;
    }
    var a = left[n];
    while a != 0 {
        ll_store(ll_field(record, i), ll_values[a], 8);
        a = link[a];
        i = i + 1;
    }
    return record;
}

fn ll_print(id: i64, t: i64, value: i64) -> i64 {
    if t == F64 || t == U64 {
        let f = items[number_print_entry(t)];
        schedule_function(f);
        let r = ll_out("call i64 @p");
        json_integer(f);
        byte('(');
        ll_arg(value);
        append(", i64 ");
        json_integer(id - B_PRINT);
        append(")\n");
        return r;
    }
    var name = "print_str";
    if t == BOOL {
        name = "print_bool";
    } else if t == I64 {
        name = "print_int";
    }
    return ll_runtime(name, value, ll_const(1 + bit(id >= B_EPRINT)), ll_const(id & 1));
}

fn ll_call(n: i64) -> i64 {
    let id = val[n];
    let first = left[n];
    if id == B_OLD {
        return ll_read(binding[n]);
    }
    ll_evaluate_args(first);
    if is_constructor(n) {
        return ll_construct(n);
    }
    if id >= USER_NAME {
        return ll_user(binding[n], first);
    }
    let a = ll_values[first];
    let b = ll_values[link[first]];
    if id == B_ASSERT {
        ll_guard(ll_truth(a), 5);
        return a;
    }
    if id >= B_PRINT && id <= B_EPRINTLN {
        return ll_print(id, ty[first], a);
    }
    if array_type(id) {
        return ll_runtime("array", a, ll_const(element_size(id)), 0);
    }
    if number_io(id) {
        return ll_user(items[number_io_entry(id)], first);
    }
    if word_type(id) {
        return a;
    }
    if integer_intrinsic(id) {
        return ll_checked(id, ty[first] == U64, a, b);
    }
    if bit_intrinsic(id) {
        return ll_bit_intrinsic(id, a, b);
    }
    if float_intrinsic(id) {
        return ll_float_intrinsic(id, a, n);
    }
    if id == B_LEN {
        return ll_length(first, ll_pointer(a));
    }
    return ll_runtime(spelling(id), a, b, ll_values[link[link[first]]]);
}

fn ll_incoming(value: i64, block: i64) {
    append("[ ");
    ll_ref(value);
    append(", %b");
    json_integer(block);
    append(" ]");
}

fn ll_choice(n: i64) -> i64 {
    let test = left[n];
    let cond = ll_eval(test);
    let yes = ll_fresh();
    let no = ll_fresh();
    let done = ll_fresh();
    ll_branch(ll_truth(cond), yes, no);
    ll_start(yes);
    var a = cond;
    if tag[n] == E_CALL {
        a = ll_eval(link[test]);
    } else if val[n] == T_AND {
        a = ll_eval(right[n]);
    }
    // A checked operation or nested choice can add its own predecessors.
    let end_yes = ll_here;
    ll_jump(done);
    ll_start(no);
    var b = cond;
    if tag[n] == E_CALL {
        b = ll_eval(link[link[test]]);
    } else if val[n] == T_OR {
        b = ll_eval(right[n]);
    }
    let end_no = ll_here;
    ll_jump(done);
    ll_start(done);
    let r = ll_out("phi i64 ");
    ll_incoming(a, end_yes);
    append(", ");
    ll_incoming(b, end_no);
    byte('\n');
    return r;
}

fn ll_quantifier(n: i64) -> i64 {
    let k = val[n];
    let item = extra[n];
    var acc = right[item];
    let lo = ll_eval(left[n]);
    let hi = ll_eval(right[n]);
    if identity_quantifier(n) {
        return ll_const(bit(k == K_FORALL));
    }
    if counts_entire_range(n) {
        return ll_select_const(ll_pair("icmp sge i64 ", lo, hi), 0, ll_pair("sub i64 ", hi, lo));
    }
    if acc != 0 {
        let seed = ll_eval(left[acc]);
        if plan_series(n) {
            return ll_series(lo, hi, seed);
        }
        ll_assign(acc, seed);
    } else {
        acc = n;
        ll_assign(acc, ll_const(bit(k == K_FORALL)));
    }
    ll_assign(item, lo);
    let head = ll_fresh();
    let body = ll_fresh();
    let done = ll_fresh();
    ll_jump(head);
    ll_start(head);
    let i = ll_read(item);
    ll_branch(ll_pair("icmp slt i64 ", i, hi), body, done);
    ll_start(body);
    let step = ll_eval(left[item]);
    if k == K_COUNT_IF {
        ll_assign(acc, ll_pair("add i64 ", ll_read(acc), step));
    } else {
        ll_assign(acc, step);
    }
    if k == K_FORALL || k == K_EXISTS {
        let more = ll_fresh();
        if k == K_FORALL {
            ll_branch(ll_truth(step), more, done);
        } else {
            ll_branch(ll_truth(step), done, more);
        }
        ll_start(more);
    }
    ll_assign(item, ll_operand("add i64 ", i, ", 1"));
    ll_jump(head);
    ll_start(done);
    return ll_read(acc);
}

fn ll_eval(n: i64) -> i64 {
    let k = tag[n];
    let op = val[n];
    if k == E_STR {
        ll_strings[op] = 1;
        let r = ll_out("ptrtoint ptr @s");
        json_integer(op);
        append(" to i64\n");
        return r;
    }
    if k < E_NAME {
        return -n;
    }
    if k == E_NAME {
        return ll_read(binding[n]);
    }
    if (k == E_CALL && op == K_IF) || (k == E_BINARY && (op == T_AND || op == T_OR)) {
        return ll_choice(n);
    }
    if k == E_MATCH {
        return ll_match(n, 0, 0);
    }
    if k == E_QUANTIFIER {
        return ll_quantifier(n);
    }
    if k == E_CALL {
        return ll_call(n);
    }
    let t = ty[left[n]];
    if k == E_INDEX {
        return ll_load(ll_index(n), element_size(t));
    }
    let a = ll_eval(left[n]);
    if k == E_FIELD {
        return ll_load(ll_field(a, slot[binding[n]]), 8);
    }
    if k == E_UNARY {
        return ll_unary(op, t, a);
    }
    if k == E_BINARY {
        let b = ll_eval(right[n]);
        if t == STR {
            let eq = ll_runtime("equal", a, b, 0);
            if op == T_NE {
                return ll_operand("xor i64 ", eq, ", 1");
            }
            return eq;
        }
        if ty[n] == F64 {
            return ll_float_binary(op, a, b, n);
        }
        let value = ll_binary(op, t, a, b);
        if ty[n] == BOOL {
            return ll_widen(value);
        }
        return value;
    }
    panic("internal error: unknown LLVM expression");
}
