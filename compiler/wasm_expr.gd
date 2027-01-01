fn wm_arguments(first: i64) {
    var a = first;
    while a != 0 {
        wm_eval(a);
        a = link[a];
    }
}

fn wm_materialize(count: i64, d: i64, temporary: bool) {
    // All operands are already on the stack in source order. Store from
    // the last field backwards, after the allocation succeeds.
    let variant = tag[d] == D_VARIANT;
    let record = wm_scratch(0);
    wm_const(count);
    wm_runtime(if temporary { "temp" } else { "record" });
    wm_set(record);
    var i = count;
    while i > bit(variant) {
        i = i - 1;
        wm_set(wm_scratch(1));
        wm_get(record);
        byte(0xa7);
        wm_get(wm_scratch(1));
        wm_store(8, 8 * i);
    }
    if variant {
        wm_get(record);
        byte(0xa7);
        wm_const(slot[d]);
        wm_store(8, 0);
    }
    wm_get(record);
}

fn wm_print(id: i64, t: i64) {
    if t == F64 || t == U64 {
        wm_const(id - B_PRINT);
        wm_user(items[number_print_entry(t)]);
        return;
    }
    wm_const(1 + bit(id >= B_EPRINT));
    wm_const(id & 1);
    if t == BOOL {
        wm_runtime("print_bool");
    } else if t == I64 {
        wm_runtime("print_int");
    } else {
        wm_runtime("print_str");
    }
}

fn wm_call(n: i64) {
    let id = val[n];
    if export_count != 0 && host_operation(id) {
        named_error(n, "Wasm library cannot call host operation: ", id);
    }
    if id == B_OLD {
        wm_read(binding[n]);
        return;
    }
    wm_arguments(left[n]);
    if is_constructor(n) {
        wm_materialize(constructor_width(n), binding[n], false);
    } else if id >= USER_NAME {
        wm_user(binding[n]);
    } else if id == B_ASSERT {
        byte(0xa7);
        wm_guard(5);
        wm_const(0);
    } else if id >= B_PRINT && id <= B_EPRINTLN {
        wm_print(id, ty[left[n]]);
    } else if array_type(id) {
        wm_const(element_size(id));
        wm_runtime("array");
    } else if number_io(id) {
        wm_user(items[number_io_entry(id)]);
    } else if word_type(id) {
        return;
    } else if integer_intrinsic(id) {
        wm_checked(id, ty[left[n]] == U64);
    } else if bit_intrinsic(id) {
        wm_bit_intrinsic(id);
    } else if float_intrinsic(id) {
        wm_float_intrinsic(id);
    } else if id == B_LEN {
        byte(0xa7);
        wm_load(8, 0);
    } else {
        wm_runtime(spelling(id));
    }
}

fn wm_choice(n: i64) {
    let test = left[n];
    wm_eval(test);
    // if (result i64) keeps the unselected operand completely unevaluated.
    append("\xa7\x04\x7e");
    if tag[n] == E_CALL {
        wm_eval(link[test]);
    } else if val[n] == T_AND {
        wm_eval(right[n]);
    } else {
        wm_const(1);
    }
    byte(0x05);
    if tag[n] == E_CALL {
        wm_eval(link[link[test]]);
    } else if val[n] == T_OR {
        wm_eval(right[n]);
    } else {
        wm_const(0);
    }
    byte(0x0b);
}

fn wm_quantifier(n: i64) {
    let k = val[n];
    let item = extra[n];
    // A fold has a separate accumulator, leaving n for its private upper bound.
    let top = if k == K_FOLD_LEFT { wm_local(n) } else { wm_fresh() };
    var acc = right[item];
    wm_eval(left[n]);
    wm_eval(right[n]);
    wm_set(top);
    wm_assign(item);
    if identity_quantifier(n) {
        wm_const(bit(k == K_FORALL));
        return;
    }
    if counts_entire_range(n) {
        wm_get(top);
        wm_read(item);
        byte(0x7d);  // i64.sub
        wm_const(0);
        wm_read(item);
        wm_get(top);
        append("\x53\x1b");  // i64.lt_s, select
        return;
    }
    if acc != 0 {
        wm_eval(left[acc]);
    } else {
        acc = n;
        wm_const(bit(k == K_FORALL));
    }
    wm_assign(acc);
    if wm_series(n) {
        wm_read(acc);
        return;
    }

    let done = wm_control(0x02);
    let head = wm_control(0x03);
    wm_read(item);
    wm_get(top);
    byte(0x59);
    wm_branch(0x0d, done);
    if k == K_COUNT_IF {
        wm_read(acc);
    }
    wm_eval(left[item]);
    if k == K_COUNT_IF {
        byte(0x7c);
    }
    wm_assign(acc);
    if k == K_FORALL || k == K_EXISTS {
        wm_read(acc);
        byte(if k == K_FORALL { 0x50 } else { 0xa7 });
        wm_branch(0x0d, done);
    }
    wm_read(item);
    wm_const(1);
    byte(0x7c);
    wm_assign(item);
    wm_branch(0x0c, head);
    wm_end();
    wm_end();
    wm_read(acc);
}

// Even a void call leaves a word. Only statement boundaries discard it.
fn wm_eval(n: i64) {
    let k = tag[n];
    let op = val[n];
    let a = left[n];
    let t = ty[a];
    if k == E_STR {
        wm_literal(op);
    } else if k < E_NAME {
        wm_const(op);
    } else if k == E_NAME {
        wm_read(binding[n]);
    } else if (k == E_CALL && op == K_IF) || (k == E_BINARY && (op == T_AND || op == T_OR)) {
        wm_choice(n);
    } else if k == E_MATCH {
        wm_match(n, 0, 0);
    } else if k == E_QUANTIFIER {
        wm_quantifier(n);
    } else if k == E_CALL {
        wm_call(n);
    } else if k == E_INDEX {
        wm_index(n);
        wm_load(element_size(t), 8);
    } else if k == E_FIELD {
        wm_eval(a);
        byte(0xa7);
        wm_load(8, slot[binding[n]] * 8);
    } else if k == E_UNARY {
        wm_eval(a);
        wm_unary(op, t);
    } else if k == E_BINARY {
        wm_eval(a);
        wm_eval(right[n]);
        if t == STR {
            wm_runtime("equal");
            if op == T_NE {
                append("\x50\xad");
            }
        } else {
            wm_binary(op, t);
        }
    } else {
        panic("internal error: unknown Wasm expression");
    }
}
