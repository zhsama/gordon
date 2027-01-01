// Evaluate each source expression into a distinct word before its parent.
// C leaves argument order unspecified. Capturing even simple global reads
// preserves their value across calls that can change the same global.
fn c_id(prefix: i64, id: i64) {
    byte(prefix);
    json_integer(id);
}

fn c_temp(n: i64) {
    c_id('t', n);
}

fn c_start(n: i64) {
    append("G ");
    c_temp(n);
    append(" = ");
}

fn c_bits(bits: i64) {
    if bits >= 0 {
        json_integer(bits);
    } else {
        append("0x");
        let digits = "0123456789abcdef";
        var shift = 60;
        while shift >= 0 {
            byte(digits[(bits >> shift) & 15]);
            shift = shift - 4;
        }
    }
    append("ULL");
}

fn c_operator(op: i64) {
    if op == T_EQ {
        append("==");
    } else if op == T_NE {
        append("!=");
    } else if op == T_LE {
        append("<=");
    } else if op == T_GE {
        append(">=");
    } else {
        byte(op);
    }
}

fn c_operand(n: i64, conversion: str) {
    if len(conversion) != 0 {
        append(conversion);
        byte('(');
    }
    c_temp(n);
    if len(conversion) != 0 {
        byte(')');
    }
}

fn c_binary(n: i64) {
    let a = left[n];
    let b = right[n];
    let op = val[n];
    if ty[a] == STR || (ty[a] == I64 && (op == '/' || op == '%' || op == T_SHR)) {
        if ty[a] == STR {
            if op == T_NE {
                byte('!');
            }
            append("g_equal(");
        } else if op == '/' {
            append("g_div(");
        } else if op == '%' {
            append("g_rem(");
        } else {
            append("g_sar(");
        }
        c_temp(a);
        byte(',');
        c_temp(b);
        byte(')');
        return;
    }
    if op == T_SHL || op == T_SHR {
        c_temp(a);
        append(if op == T_SHL { " << (" } else { " >> (" });
        c_temp(b);
        append(" & 63)");
        return;
    }
    var conversion = "";
    if ty[a] == F64 {
        conversion = "gf";
    } else if ty[a] == I64 && (op == '<' || op == '>' || op == T_LE || op == T_GE) {
        conversion = "gi";
    }
    if ty[n] == F64 {
        append(if observable_float(n) { "gfloat(" } else { "gbits(" });
    }
    c_operand(a, conversion);
    c_operator(op);
    c_operand(b, conversion);
    if ty[n] == F64 {
        byte(')');
    }
}

fn c_branch_result(n: i64, value: i64) {
    c_eval(value);
    c_temp(n);
    byte('=');
    c_temp(value);
    append(";\n");
}

fn c_branch_value(n: i64) {
    let test = left[n];
    let choice = tag[n] == E_CALL;
    var yes = right[n];
    if choice {
        yes = link[test];
    }
    c_eval(test);
    c_start(n);
    c_temp(test);
    append(";\nif (");
    if !choice && val[n] == T_OR {
        byte('!');
    }
    c_temp(test);
    append(") {\n");
    c_branch_result(n, yes);
    byte('}');
    if choice {
        let no = link[yes];
        append(" else {\n");
        c_branch_result(n, no);
        byte('}');
    }
    byte('\n');
}

fn c_quantifier(n: i64) {
    let k = val[n];
    let item = extra[n];
    let acc = right[item];
    let body = left[item];
    c_eval(left[n]);
    c_eval(right[n]);
    if acc != 0 {
        c_eval(left[acc]);
    }
    c_start(n);
    if acc != 0 {
        c_temp(left[acc]);
    } else {
        json_integer(bit(k == K_FORALL));
    }
    append(";\n");
    if identity_quantifier(n) {
        return;
    }
    if counts_entire_range(n) {
        append("if (");
        c_operand(left[n], "gi");
        byte('<');
        c_operand(right[n], "gi");
        append(") ");
        c_temp(n);
        byte('=');
        c_temp(right[n]);
        byte('-');
        c_temp(left[n]);
        append(";\n");
        return;
    }
    if acc != 0 && plan_series(n) {
        c_series('t', left[n], right[n], n);
        return;
    }
    append("for (G ");
    c_id('v', item);
    byte('=');
    c_temp(left[n]);
    append("; gi(");
    c_id('v', item);
    append(") < gi(");
    c_temp(right[n]);
    append("); ++");
    c_id('v', item);
    append(") {\n");
    if acc != 0 {
        append("G ");
        c_id('v', acc);
        byte('=');
        c_temp(n);
        append(";\n");
    }
    c_eval(body);
    if k == K_FORALL || k == K_EXISTS {
        append("if (");
        if k == K_FORALL {
            byte('!');
        }
        c_temp(body);
        append(") { ");
        c_temp(n);
        byte('=');
        json_integer(bit(k == K_EXISTS));
        append("; break; }\n");
    } else {
        c_temp(n);
        if k == K_COUNT_IF {
            byte('+');
        }
        byte('=');
        c_temp(body);
        append(";\n");
    }
    append("}\n");
}

fn c_args(first: i64) {
    var p = first;
    while p != 0 {
        if p != first {
            byte(',');
        }
        c_temp(p);
        p = link[p];
    }
}

fn c_call_user(f: i64, first: i64) {
    schedule_function(f);
    c_id('p', f);
    byte('(');
    c_args(first);
    if measure_rule(f) != 0 {
        if first != 0 {
            byte(',');
        }
        if previous_measure(f) != 0 {
            append("g_measure");
        } else {
            append("UINT64_MAX");
        }
    }
    byte(')');
}

fn c_construct(n: i64) {
    let d = binding[n];
    c_start(n);
    append("g_record(");
    json_integer(constructor_width(n));
    append(");\n");
    var i = 0;
    var a = left[n];
    let variant = tag[d] == D_VARIANT;
    while (i == 0 && variant) || a != 0 {
        append("g_fields(");
        c_temp(n);
        append(")[");
        json_integer(i);
        append("]=");
        if i == 0 && variant {
            json_integer(slot[d]);
        } else {
            c_temp(a);
            a = link[a];
        }
        append(";\n");
        i = i + 1;
    }
}

fn c_builtin_name(id: i64, t: i64) -> str {
    if t != U64 || !integer_intrinsic(id) {
        return spelling(id);
    }
    let op = checked_operator(id);
    if op == '+' {
        return if fit_test(id) { "uadd_fits" } else { "checked_uadd" };
    }
    if op == '-' {
        return if fit_test(id) { "usub_fits" } else { "checked_usub" };
    }
    return if fit_test(id) { "umul_fits" } else { "checked_umul" };
}

fn c_call(n: i64) {
    let id = val[n];
    let a = left[n];
    if export_count != 0 && host_operation(id) {
        named_error(n, "C library cannot call host operation: ", id);
    }
    if id == B_OLD {
        c_start(n);
        c_id('v', binding[n]);
        append(";\n");
        return;
    }
    var p = a;
    while p != 0 {
        c_eval(p);
        p = link[p];
    }
    if is_constructor(n) {
        c_construct(n);
        return;
    }
    if ty[n] != VOID {
        c_start(n);
    }
    if tag[binding[n]] == D_EXTERN {
        c_extern_call(n);
    } else if id >= USER_NAME {
        c_call_user(binding[n], a);
    } else if export_count != 0 && id == B_PANIC {
        // Only a literal has a NUL terminator and outlives arena cleanup.
        if tag[a] == E_STR {
            append("g_fail((const char *)g_data(");
            c_temp(a);
            append("))");
        } else {
            append("g_fail(\"panic\")");
        }
    } else if id == B_ASSERT {
        append("if (!");
        c_temp(a);
        append(") g_fail(\"assertion failed\")");
    } else if id >= B_PRINT && id <= B_EPRINTLN {
        if ty[a] == F64 || ty[a] == U64 {
            let f = items[number_print_entry(ty[a])];
            schedule_function(f);
            c_id('p', f);
            byte('(');
            c_temp(a);
            byte(',');
            json_integer(id - B_PRINT);
        } else {
            if ty[a] == I64 {
                append("g_print_int(");
            } else if ty[a] == BOOL {
                append("g_print_bool(");
            } else {
                append("g_print_str(");
            }
            c_temp(a);
            byte(',');
            json_integer(1 + bit(id >= B_EPRINT));
            byte(',');
            json_integer(id & 1);
        }
        byte(')');
    } else if array_type(id) {
        append("g_array(");
        c_temp(a);
        byte(',');
        json_integer(element_size(id));
        byte(')');
    } else if number_io(id) {
        c_call_user(items[number_io_entry(id)], a);
    } else if id == B_TO_F64 {
        append("gbits((double)gi(");
        c_temp(a);
        append("))");
    } else if id == B_SQRT {
        append(if observable_float(n) { "gfloat(sqrt(gf(" } else { "gbits(sqrt(gf(" });
        c_temp(a);
        append(")))");
    } else if id == B_F64_BITS || id == B_F64_FROM_BITS || word_type(id) {
        c_temp(a);
    } else {
        // Builtin identifiers are compiler-owned ASCII names.
        c_referenced[id] = 1;
        append("g_");
        append(c_builtin_name(id, ty[a]));
        byte('(');
        c_args(a);
        byte(')');
    }
    append(";\n");
}

fn c_address(n: i64) {
    if !scalar_only && in_bounds(left[n], right[n]) {
        proven_indices = proven_indices + 1;
        append("g_address(");
    } else {
        append("g_at(");
    }
    c_temp(left[n]);
    byte(',');
    c_temp(right[n]);
    byte(',');
    json_integer(element_size(ty[left[n]]));
    byte(')');
}

fn c_eval(n: i64) {
    let k = tag[n];
    let op = val[n];
    let a = left[n];
    if (k == E_CALL && op == K_IF) || (k == E_BINARY && (op == T_AND || op == T_OR)) {
        c_branch_value(n);
        return;
    }
    if k == E_MATCH {
        c_match(n, 0);
        return;
    }
    if k == E_QUANTIFIER {
        c_quantifier(n);
        return;
    }
    if k == E_CALL {
        c_call(n);
        return;
    }
    if k > E_NAME {
        c_eval(a);
        if k == E_BINARY || k == E_INDEX {
            c_eval(right[n]);
        }
    }
    if k == E_BINARY && ty[a] == U64 && (op == '/' || op == '%') {
        append("if (!");
        c_temp(right[n]);
        append(") g_fail(\"division by zero\");\n");
    }
    c_start(n);
    if k == E_STR {
        c_referenced[op] = 1;
        append("(G)(uintptr_t)&");
        c_id('s', op);
    } else if k < E_NAME {
        c_bits(op);
    } else if k == E_NAME {
        c_id('v', binding[n]);
    } else if k == E_UNARY {
        if ty[n] == F64 {
            c_temp(a);
            append("^0x8000000000000000ULL");
        } else {
            byte(op);
            c_temp(a);
        }
    } else if k == E_BINARY {
        c_binary(n);
    } else if k == E_FIELD {
        append("g_fields(");
        c_temp(a);
        append(")[");
        json_integer(slot[binding[n]]);
        byte(']');
    } else if k == E_INDEX {
        append("g_load(");
        c_address(n);
        byte(',');
        json_integer(element_size(ty[a]));
        byte(')');
    } else {
        panic("internal error: unknown portable expression");
    }
    append(";\n");
}
