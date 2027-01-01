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
    let fn_node = equality_body(t, at, name, false);
    has_equality = true;
    binding[fn_node] = 1;
    binding[d] = fn_node;
    append_decl(fn_node);
    checker_tables(len(sizes), len(tag));
    index_declarations(fn_node);
    return fn_node;
}

fn equality_body(t: i64, at: i64, name: i64, cached: bool) -> i64 {
    let d = items[t];
    let a = basic_node(D_PARAM, at, private_name("$lhs"), 0, 0);
    let b = basic_node(D_PARAM, at, private_name("$rhs"), 0, 0);
    ty[a] = t;
    ty[b] = t;
    link[a] = b;
    var value = if tag[d] == D_STRUCT {
        equality_fields(d, a, b, at)
    } else {
        equality_cases(d, a, b, at)
    };
    if cached {
        let table = basic_node(D_PARAM, at, private_name("$table"), 0, 0);
        ty[table] = VEC32;
        link[b] = table;
        let load = basic_node(E_NAME, at, val[table], 0, 0);
        let kind = basic_node(E_INT, at, t, 0, 0);
        let x = reference_word(a, at);
        let y = reference_word(b, at);
        link[load] = kind;
        link[kind] = x;
        link[x] = y;
        let seen = basic_node(E_CALL, at, private_name("$eq_seen"), load, 0);
        value = basic_node(E_BINARY, at, T_OR, seen, value);
    }
    let result_node = basic_node(S_RETURN, at, 0, value, 0);
    let fn_node = basic_node(D_FN, at, name, a, result_node);
    ty[fn_node] = BOOL;
    return fn_node;
}

fn compare_values(n: i64, t: i64) -> i64 {
    let at = location(n);
    let a = left[n];
    let b = right[n];
    var fn_node = equality_function(t, at);
    if len(equality_workers) != 0 && equality_workers[t] != 0 {
        fn_node = equality_workers[t];
        let table = basic_node(E_NAME, at, private_name("$table"), 0, 0);
        link[b] = table;
        checker_tables(len(sizes), len(tag));
    }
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

// Only compiler-generated code can use the unmodified word holding a
// reference. The key includes the concrete type and both references.
// Never infer equality from x == y alone, since a field can contain NaN.
fn reference_word(p: i64, at: i64) -> i64 {
    let load = basic_node(E_NAME, at, val[p], 0, 0);
    binding[load] = p;
    ty[load] = I64;
    return load;
}

var equality_workers: vec32 = vec32(0);
const EQUALITY_THRESHOLD: i64 = 64;

fn derived_equality(f: i64) -> bool {
    let t = ty[left[f]];
    return t >= USER_NAME && binding[items[t]] == f;
}

// Pure callees precede callers. Bound the number of aggregate leaves
// reached without sharing, taking the maximum over mutually exclusive
// variants. Small values and chains need no allocation or extra argument.
fn plan_equality(order: vec32) {
    let leaves = vec32(next_name);
    var i = 0;
    while i < len(order) {
        let f = order[i];
        if derived_equality(f) {
            let t = ty[left[f]];
            let d = items[t];
            var arm = if tag[d] == D_STRUCT { d } else { left[d] };
            var count = 1;
            while arm != 0 && count < EQUALITY_THRESHOLD {
                var fields = 0;
                var p = left[arm];
                while p != 0 && fields < EQUALITY_THRESHOLD {
                    fields = fields + leaves[ty[p]];
                    p = link[p];
                }
                if fields > count {
                    count = fields;
                }
                if arm == d {
                    break;
                }
                arm = link[arm];
            }
            if count >= EQUALITY_THRESHOLD {
                if len(equality_workers) == 0 {
                    equality_workers = vec32(next_name);
                }
                equality_workers[t] = f;
                count = EQUALITY_THRESHOLD;
            }
            leaves[t] = count;
        }
        i = i + 1;
    }
}

// Only a source-level comparison needs a fresh table. Its operands stay
// in place, preserving evaluation order and the lifetime of temporaries.
fn equality_entry(template: i64, original: i64, worker: i64, t: i64) {
    var edge = incoming[val[original]];
    while edge != 0 && derived_equality(caller[edge]) {
        edge = prev_call[edge];
    }
    if edge == 0 {
        return;
    }
    let start = nodes + 1;
    let delta = start - extra[template];
    copy_template(template, delta);
    let entry = right[template] + delta;
    let name = private_name(concat("$eq_entry:", str_int(t)));
    val[entry] = name;
    ty[left[entry]] = t;
    ty[link[left[entry]]] = t;
    let call = private_name("$eq_worker");
    var n = start;
    while n < entry {
        if tag[n] == E_CALL && val[n] == call {
            val[n] = val[worker];
        }
        n = n + 1;
    }
    append_decl(entry);
    checker_tables(len(sizes), len(tag));
    edge = incoming[val[original]];
    incoming[name] = edge;
    incoming[val[original]] = 0;
    while edge != 0 {
        let site = call_site[edge];
        val[site] = name;
        binding[site] = entry;
        edge = prev_call[edge];
    }
}

// Run after proof serialization. The checked, pure two-argument functions
// remain the specification. Code generation shares one table throughout
// each large comparison, including sibling paths and nested enum payloads.
fn lower_equality() {
    let last = last_decl;
    parse_file(0, RT_EQUALITY);
    let template = templates;
    templates = link[template];
    var t = USER_NAME;
    while t < len(equality_workers) {
        let original = equality_workers[t];
        if original != 0 {
            let name = private_name(concat("$eq_worker:", str_int(t)));
            let worker = equality_body(t, location(original), name, true);
            append_decl(worker);
            equality_workers[t] = worker;
            equality_entry(template, original, worker, t);
        }
        t = t + 1;
    }
    var n = extra[template];
    while n < template {
        tag[n] = 0;
        n = n + 1;
    }
    checker_tables(len(sizes), len(tag));
    let first = link[last];
    index_declarations(first);
    var f = first;
    while f != 0 {
        check_fn(f);
        f = link[f];
    }
    if len(recursion_group) != 0 {
        recursion_group = resize_ids(recursion_group, len(recursion_group), next_name);
    }
}
