// Lower structural equality to ordinary pure functions. Both arguments are
// evaluated once, before any fields are read. Keeping the definitions in the
// typed tree gives every backend and the verifier the same comparisons.
fn equality_bindings(fields: i64, prefix: str, at: i64) -> i64 {
    var first = 0;
    var tail = 0;
    var p = fields;
    var i = 0;
    while p != 0 {
        let id = private_name(concat(prefix, str_int(i)));
        let local = basic_node(D_PARAM, at, id, 0, 0);
        if tail == 0 {
            first = local;
        } else {
            link[tail] = local;
        }
        tail = local;
        p = link[p];
        i = i + 1;
    }
    return first;
}

// Pair adjacent tests in place. Left-to-right short circuiting is preserved,
// and a wide record need not exceed the expression depth limit.
fn equality_fields(d: i64, a: i64, b: i64, at: i64) -> i64 {
    var p = left[d];
    if p == 0 {
        return basic_node(E_BOOL, at, 1, 0, 0);
    }
    let tests = vec32(list_size(p));
    var x = a;
    var y = b;
    var count = 0;
    while p != 0 {
        var lhs = basic_node(E_NAME, at, val[x], 0, 0);
        var rhs = basic_node(E_NAME, at, val[y], 0, 0);
        if tag[d] == D_STRUCT {
            lhs = basic_node(E_FIELD, at, val[p], lhs, 0);
            rhs = basic_node(E_FIELD, at, val[p], rhs, 0);
            binding[lhs] = p;
            binding[rhs] = p;
        } else {
            x = link[x];
            y = link[y];
        }
        tests[count] = basic_node(E_BINARY, at, T_EQ, lhs, rhs);
        count = count + 1;
        p = link[p];
    }
    let first = tests[0];
    while count > 1 {
        var i = 0;
        while i + 1 < count {
            tests[i / 2] = basic_node(E_BINARY, at, T_AND, tests[i], tests[i + 1]);
            i = i + 2;
        }
        if i < count {
            tests[i / 2] = tests[i];
        }
        count = (count + 1) / 2;
    }
    // Only the fields of this record or this variant share a path.
    // Their node ids form a contiguous interval, even for a wide record.
    if first != tests[0] {
        extra[tests[0]] = first;
    }
    return tests[0];
}

fn equality_cases(d: i64, a: i64, b: i64, at: i64) -> i64 {
    var first = 0;
    var tail = 0;
    var v = left[d];
    while v != 0 {
        let lhs = equality_bindings(left[v], "$a", at);
        let rhs = equality_bindings(left[v], "$b", at);
        let equal = equality_fields(v, lhs, rhs, at);
        let inner = basic_node(S_CASE, at, val[v], rhs, equal);
        // The second match rejects every other tag in one arm. Never read
        // inactive payloads, or assume that comparing an object to itself
        // succeeds (a floating field can contain NaN).
        if slot[d] > 1 {
            let no = basic_node(E_BOOL, at, 0, 0, 0);
            let fallback = basic_node(S_CASE, at, K_ELSE, 0, no);
            link[inner] = fallback;
        }
        let y = basic_node(E_NAME, at, val[b], 0, 0);
        let other = basic_node(E_MATCH, at, 0, y, inner);
        let arm = basic_node(S_CASE, at, val[v], lhs, other);
        if tail == 0 {
            first = arm;
        } else {
            link[tail] = arm;
        }
        tail = arm;
        v = link[v];
    }
    let x = basic_node(E_NAME, at, val[a], 0, 0);
    return basic_node(E_MATCH, at, 0, x, first);
}

fn equality_function(t: i64, at: i64) -> i64 {
    let d = items[t];
    if binding[d] != 0 {
        return binding[d];
    }
    let key = buf(sizes[t] + 4);
    key[0] = '$';
    key[1] = 'e';
    key[2] = 'q';
    key[3] = ':';
    copy_spelling(key, 4, t);
    let name = private_name(text(key, len(key)));
    let a = basic_node(D_PARAM, at, private_name("$lhs"), 0, 0);
    let b = basic_node(D_PARAM, at, private_name("$rhs"), 0, 0);
    ty[a] = t;
    ty[b] = t;
    link[a] = b;
    let value = if tag[d] == D_STRUCT {
        equality_fields(d, a, b, at)
    } else {
        equality_cases(d, a, b, at)
    };
    let result_node = basic_node(S_RETURN, at, 0, value, 0);
    has_equality = true;
    let fn_node = basic_node(D_FN, at, name, a, result_node);
    ty[fn_node] = BOOL;
    binding[fn_node] = 1;
    binding[d] = fn_node;
    append_decl(fn_node);
    checker_tables(len(sizes), len(tag));
    index_declarations(fn_node);
    return fn_node;
}

fn compare_values(n: i64, t: i64) -> i64 {
    let at = location(n);
    let a = left[n];
    let b = right[n];
    let fn_node = equality_function(t, at);
    var call = n;
    if val[n] == T_NE {
        call = basic_node(E_CALL, at, val[fn_node], a, 0);
        checker_tables(len(sizes), len(tag));
        tag[n] = E_UNARY;
        val[n] = '!';
        left[n] = call;
    } else {
        tag[n] = E_CALL;
        val[n] = val[fn_node];
    }
    right[n] = 0;
    link[a] = b;
    ty[call] = BOOL;
    return check_call(call, BOOL);
}

// Emit a new load for each use. The C emitter declares one temporary per
// expression id. These operands are always immutable locals or their fields.
fn comparison_load(n: i64) -> i64 {
    let at = location(n);
    var base = 0;
    if tag[n] == E_FIELD {
        base = comparison_load(left[n]);
    }
    let load = basic_node(tag[n], at, val[n], base, 0);
    binding[load] = binding[n];
    ty[load] = ty[n];
    return load;
}

fn comparison_test(at: i64, op: i64, a: i64, b: i64) -> i64 {
    let test = basic_node(E_BINARY, at, op, a, b);
    ty[test] = BOOL;
    return test;
}

// A DAG such as Pair(child, child) can have exponentially more paths
// than objects. The preceding comparison succeeded, so an identical pair
// of references need not be traversed again. Comparing a single reference
// with itself would be unsound for records containing NaN. Only codegen
// uses raw identity checks. The proof IR keeps value comparisons throughout.
fn reuse_equal_fields(n: i64, first: i64, compared: vec32) -> i64 {
    if tag[n] == E_BINARY && val[n] == T_AND {
        let lhs = reuse_equal_fields(left[n], first, compared);
        let rhs = reuse_equal_fields(right[n], first, compared);
        left[n] = lhs;
        right[n] = rhs;
        return n;
    }
    if tag[n] != E_CALL {
        return n;
    }
    // The only calls in a generated conjunction are field comparisons.
    // A lower id belongs to a different group, possibly a different arm.
    let prev = compared[val[n]];
    compared[val[n]] = n;
    if prev < first {
        return n;
    }
    let at = location(n);
    let x = left[n];
    let y = left[prev];
    let a = comparison_test(at, T_EQ, comparison_load(x), comparison_load(y));
    let b = comparison_test(at, T_EQ, comparison_load(link[x]), comparison_load(link[y]));
    let both = comparison_test(at, T_AND, a, b);
    return comparison_test(at, T_OR, both, n);
}
