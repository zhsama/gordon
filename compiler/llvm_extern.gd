fn ll_extern_type(t: i64) {
    if t == VOID {
        append("void");
    } else if t == F64 {
        append("double");
    } else if word_type(t) {
        append("i64");
    } else {
        append("ptr");
    }
}

fn ll_extern_param(t: i64, args: vec, i: i64) {
    if i != 0 {
        append(", ");
    }
    ll_extern_type(t);
    if len(args) != 0 {
        byte(' ');
        ll_ref(args[i]);
    }
}

// Declarations use the same expanded parameter list with no operands.
fn ll_extern_signature(f: i64, args: vec) {
    ll_extern_type(ty[f]);
    append(" @");
    append(spelling(val[f]));
    byte('(');
    var p = left[f];
    var i = 0;
    while p != 0 {
        ll_extern_param(ty[p], args, i);
        i = i + 1;
        if ty[p] >= STR {
            ll_extern_param(I64, args, i);
            i = i + 1;
        }
        p = link[p];
    }
    byte(')');
}

fn ll_extern_call(f: i64, first: i64) -> i64 {
    // Mark the import as used without scheduling a Gordon body.
    addresses[val[f]] = 1;
    // All source arguments have already been evaluated in order. Lower them
    // before printing the call so aliases share the original array storage.
    let args = vec(2 * list_size(first));
    var a = first;
    var i = 0;
    while a != 0 {
        let value = ll_values[a];
        if ty[a] >= STR {
            let base = ll_pointer(value);
            args[i] = ll_data(base);
            i = i + 1;
            args[i] = ll_length(a, base);
        } else if ty[a] == F64 {
            args[i] = ll_operand("bitcast i64 ", value, " to double");
        } else {
            args[i] = value;
        }
        i = i + 1;
        a = link[a];
    }
    var r = 0;
    if ty[f] == VOID {
        append("  call ");
    } else {
        r = ll_out("call ");
    }
    ll_extern_signature(f, args);
    byte('\n');
    if ty[f] == F64 {
        // Foreign results preserve their bits, including NaN payloads.
        return ll_operand("bitcast double ", r, " to i64");
    }
    return r;
}
