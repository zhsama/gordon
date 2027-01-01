// Return and parameter types constrain the same substitutions. Nested
// applications must refer to the same nominal type constructor.
fn infer_type(shape: i64, actual: i64, params: i64, start: i64, site: i64) -> bool {
    if shape < USER_NAME {
        return shape == actual;
    }
    let formal = type_parameter(params, shape);
    if formal != 0 {
        let idx = start + (formal - params);
        let prev = arg_scratch[idx];
        if prev != 0 && prev != actual {
            let head = concat("conflicting types for ", spelling(shape));
            let pair = concat(spelling(prev), concat(" and ", spelling(actual)));
            bad(site, concat(head, concat(": ", pair)));
        }
        arg_scratch[idx] = actual;
        return true;
    }
    let base = base_name(shape);
    if base == 0 {
        return shape == actual;
    }
    if base != base_name(actual) {
        return false;
    }
    var p = supplied[shape];
    var a = supplied[actual];
    while p != 0 {
        if !infer_type(val[p], val[a], params, start, site) {
            return false;
        }
        p = link[p];
        a = link[a];
    }
    return true;
}

fn template_declaration(n: i64, t: i64) -> i64 {
    var decl = right[t];
    if tag[decl] == D_ENUM {
        let base = base_name(val[n]);
        let variant = if base == 0 { val[n] } else { base };
        decl = template_items[variant];
        if tag[decl] != D_VARIANT {
            named_error(n, "expected a variant constructor of ", val[n]);
        }
    }
    return decl;
}

// A concrete copy preserves the relative positions of its constructors.
// For a struct the constructor is the declaration itself, with offset zero.
fn concrete_constructor(t: i64, decl: i64, owner: i64) -> i64 {
    return val[items[owner] + (decl - right[t])];
}

fn missing_argument(n: i64, p: i64) {
    let head = concat("missing type arguments for ", spelling(val[n]));
    bad(n, concat(head, concat(": cannot infer ", spelling(val[p]))));
}

fn comparison_operator(op: i64) -> bool {
    return op == '<' || op == '>' || op == T_LE || op == T_GE || op == T_EQ || op == T_NE;
}

fn accepts_context(n: i64) -> bool {
    if templates == 0 || ty[n] != 0 {
        return false;
    }
    if tag[n] == E_BINARY {
        let op = val[n];
        return op != T_AND && op != T_OR && !comparison_operator(op);
    }
    if tag[n] == E_UNARY {
        return val[n] != '!';
    }
    if tag[n] == E_FIELD {
        var receiver = left[n];
        while tag[receiver] == E_FIELD {
            receiver = left[receiver];
        }
        return accepts_context(receiver);
    }
    if tag[n] != E_CALL {
        return tag[n] == E_MATCH || (tag[n] == E_QUANTIFIER && val[n] == K_FOLD_LEFT);
    }
    let id = val[n];
    return id == K_IF || (integer_intrinsic(id) && !fit_test(id)) || (
        bit_intrinsic(id) && !bit_counting(id)
    ) || is_template(id);
}

// Only type checking can visit the right operand first. Runtime evaluation
// and verification retain source order, including effects in either operand.
fn check_pair(a: i64, b: i64, hint: i64) -> i64 {
    // Without templates, the result context cannot refine either operand.
    if templates == 0 {
        let t = check_expr(a, hint);
        if hint != 0 && hint != t {
            type_mismatch(a, hint);
        }
        if check_expr(b, t) != t {
            type_mismatch(b, t);
        }
        return t;
    }
    var expected = hint;
    if expected == 0 && accepts_context(a) {
        if !accepts_context(b) {
            let actual = argument_type(b, 0);
            check_argument(a, actual);
            return actual;
        }
        expected = common_type(a, b);
    }
    let t = argument_type(a, expected);
    if expected != 0 {
        require_type(a, expected);
    }
    check_argument(b, t);
    return t;
}

// If every type argument is bound by a direct, independently typed input,
// the nested call can be checked at its source position. Avoid constructing
// a group for fully determined constructors and functions.
fn needs_peers(n: i64) -> bool {
    if !accepts_context(n) {
        return false;
    }
    if tag[n] == E_BINARY {
        return accepts_context(left[n]) && accepts_context(right[n]);
    }
    if tag[n] == E_UNARY {
        return accepts_context(left[n]);
    }
    if tag[n] != E_CALL || !is_template(val[n]) {
        return true;
    }
    let t = template_of[val[n]];
    let decl = template_declaration(n, t);
    let params = left[t];
    var missing = list_size(params);
    let start = push_arg_slots(missing);
    var f = left[decl];
    var a = left[n];
    while missing != 0 && f != 0 && a != 0 {
        let formal = type_parameter(params, ty[f]);
        if formal != 0 {
            let idx = start + (formal - params);
            if arg_scratch[idx] == 0 && !accepts_context(a) {
                arg_scratch[idx] = 1;
                missing = missing - 1;
            }
        }
        f = link[f];
        a = link[a];
    }
    arg_scratch_top = start;
    return missing != 0;
}

fn infer_arguments(n: i64, t: i64, concrete: bool, expected: i64) -> i64 {
    let decl = template_declaration(n, t);
    // A constructor returns its enclosing application, including any type
    // parameters missing from this variant's payload.
    if tag[decl] != D_FN {
        if !concrete {
            if list_size(left[decl]) != list_size(left[n]) {
                arity_error(n);
            }
            return 0;
        }
        if base_name(expected) == val[t] {
            return concrete_constructor(t, decl, expected);
        }
    }
    let params = left[t];
    let count = list_size(params);
    let start = push_arg_slots(count);
    if tag[decl] == D_FN && ty[decl] != VOID && (expected != 0 || !concrete) {
        let result_type = if concrete { expected } else { ty[decl] };
        if !infer_type(ty[decl], result_type, params, start, n) {
            let wanted = concat("expected ", spelling(expected));
            bad(n, concat(wanted, concat(", got ", spelling(ty[decl]))));
        }
        // When the result determines every parameter, the concrete signature
        // supplies the context for nested calls before we check their values.
        var i = 0;
        while i < count && arg_scratch[start + i] != 0 {
            i = i + 1;
        }
        if i == count && concrete {
            let id = applied_name_slice(val[n], start, count, location(n));
            arg_scratch_top = start;
            return id;
        }
    }
    var expr = left[n];
    if concrete {
        while expr != 0 && !needs_peers(expr) {
            expr = link[expr];
        }
        if expr != 0 {
            infer_peers(n, decl, params, start);
            check_inferred(n, params, start);
            let id = applied_name_slice(val[n], start, count, location(n));
            arg_scratch_top = start;
            return id;
        }
    }
    var p = left[decl];
    expr = left[n];
    while p != 0 && expr != 0 {
        // Before the caller itself is instantiated, match each formal
        // against itself. This checks coverage without guessing a value type.
        var actual = ty[p];
        if concrete {
            actual = argument_type(expr, 0);
            if actual == VOID {
                bad(expr, "void has no values");
            }
        }
        if !infer_type(ty[p], actual, params, start, expr) {
            type_mismatch(expr, ty[p]);
        }
        p = link[p];
        expr = link[expr];
    }
    if p != 0 || expr != 0 {
        arity_error(n);
    }
    check_inferred(n, params, start);
    var id = 0;
    if concrete {
        id = applied_name_slice(val[n], start, count, location(n));
    }
    arg_scratch_top = start;
    return id;
}

fn check_inferred(n: i64, params: i64, start: i64) {
    var p = params;
    var idx = start;
    while p != 0 {
        if arg_scratch[idx] == 0 {
            missing_argument(n, p);
        }
        p = link[p];
        idx = idx + 1;
    }
}

fn infer_call(n: i64, t: i64, expected: i64) -> i64 {
    return specialize_call(n, infer_arguments(n, t, true, expected));
}

fn specialize_call(n: i64, id: i64) -> i64 {
    if id < len(items) && items[id] != 0 {
        // An indexed instance already populated family[id], so applied_name_slice
        // added no TYPE_ITEM nodes or names and checker tables remain sized.
        return id;
    }
    let tail = last_decl;
    if current_fn != 0 && base_name(val[current_fn]) != 0 {
        instance_depth = instantiated[val[current_fn]];
    }
    instantiate(id, location(n));
    instance_depth = 0;
    checker_tables(len(sizes), len(tag));
    index_declarations(link[tail]);
    return id;
}
