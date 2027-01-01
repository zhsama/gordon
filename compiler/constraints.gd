// Type equations are local to a connected group of expressions. A term has
// a nominal head (zero for an unknown), consecutive argument terms, a parent
// and a cached solution. Only solved applications enter the normal name table.
const TERM_SIZE: i64 = 4;
var terms: vec32 = vec32(0);
var term_end: i64 = 1;
var pending_calls: i64 = 0;

fn new_terms(count: i64) -> i64 {
    let start = term_end;
    let end = start + TERM_SIZE * count;
    if end > len(terms) {
        var size = len(terms) * 2 + 128;
        while size < end {
            size = size * 2;
        }
        terms = resize_ids(terms, if start == 1 { 0 } else { start }, size);
    }
    while term_end < end {
        terms[term_end] = 0;
        term_end = term_end + 1;
    }
    return start;
}

fn term_root(term: i64) -> i64 {
    var root = term;
    while terms[root + 2] != 0 {
        root = terms[root + 2];
    }
    var t = term;
    while t != root {
        let next = terms[t + 2];
        terms[t + 2] = root;
        t = next;
    }
    return root;
}

fn term_head(t: i64) -> i64 {
    let head = terms[t];
    let base = base_name(head);
    return if base == 0 { head } else { base };
}

fn unify(a: i64, b: i64, site: i64, depth: i64) {
    let x = term_root(a);
    let y = term_root(b);
    if x == y {
        return;
    }
    if terms[x] == 0 {
        terms[x + 2] = y;
        return;
    }
    if terms[y] == 0 {
        terms[y + 2] = x;
        return;
    }
    let head = term_head(x);
    let both_known = terms[x + 3] != 0 && terms[y + 3] != 0;
    if head != term_head(y) || (both_known && terms[x + 3] != terms[y + 3]) {
        let wanted = concat("conflicting types: expected ", spelling(terms[x]));
        bad(site, concat(wanted, concat(", got ", spelling(terms[y]))));
    }
    // Merge before descending. A recursive equation can connect two
    // already visited parents; the solution pass rejects cyclic types.
    terms[y + 2] = x;
    if !both_known && (terms[x + 1] != 0 || terms[y + 1] != 0) {
        if depth >= 512 {
            bad(site, "inferred type too deep");
        }
        var p = left[template_of[head]];
        var u = term_children(x);
        var v = term_children(y);
        while p != 0 {
            unify(u, v, site, depth + 1);
            u = u + TERM_SIZE;
            v = v + TERM_SIZE;
            p = link[p];
        }
    }
}

// Each mention of a formal in this signature shares one variable. Different
// calls of the same generic declaration have independent variables.
fn shape_term(id: i64, params: i64, vars: i64) -> i64 {
    let formal = type_parameter(params, id);
    if formal != 0 {
        return vars + (formal - params) * TERM_SIZE;
    }
    let t = new_terms(1);
    terms[t] = id;
    if params == 0 {
        terms[t + 3] = id;
    } else if base_name(id) != 0 {
        shape_children(t, params, vars);
    }
    return t;
}

fn shape_children(t: i64, params: i64, vars: i64) {
    var arg = supplied[terms[t]];
    var child = new_terms(list_size(arg));
    terms[t + 1] = child;
    while arg != 0 {
        let part = shape_term(val[arg], params, vars);
        terms[child + 2] = part;
        child = child + TERM_SIZE;
        arg = link[arg];
    }
}

// Known type ids compare in constant time. Decompose one level only when
// a formal contains holes, even for deeply nested types built in stages.
fn term_children(t: i64) -> i64 {
    if terms[t + 1] == 0 {
        shape_children(t, 0, 0);
    }
    return terms[t + 1];
}

// A shared result may contain a hole introduced by a different branch.
// Only on failure, locate the call whose own parameter is still unbound.
fn missing_term(term: i64) {
    let root = term_root(term);
    var entry = terms[pending_calls];
    while entry != 0 {
        let n = terms[entry + 1];
        var p = left[template_of[val[n]]];
        var v = terms[entry + 2];
        while p != 0 {
            if term_root(v) == root {
                missing_argument(n, p);
            }
            p = link[p];
            v = v + TERM_SIZE;
        }
        entry = terms[entry];
    }
}

fn solved_application(n: i64, base: i64, params: i64, vars: i64, depth: i64) -> i64 {
    let count = list_size(params);
    let start = push_arg_slots(count);
    var p = params;
    var v = vars;
    var idx = start;
    while p != 0 {
        let id = solved_type(n, v, depth);
        if id == 0 {
            missing_term(v);
            missing_argument(n, p);
        }
        arg_scratch[idx] = id;
        p = link[p];
        v = v + TERM_SIZE;
        idx = idx + 1;
    }
    let id = applied_name_slice(base, start, count, location(n));
    arg_scratch_top = start;
    return id;
}

fn solved_type(n: i64, term: i64, depth: i64) -> i64 {
    let t = term_root(term);
    if terms[t + 1] == 0 {
        return terms[t];
    }
    let cached = terms[t + 3];
    if cached == 1 {
        bad(n, "cannot infer an infinite type");
    }
    if cached != 0 {
        return cached;
    }
    if depth >= 512 {
        bad(n, "inferred type too deep");
    }
    terms[t + 3] = 1;
    let base = term_head(t);
    let id = solved_application(n, base, left[template_of[base]], terms[t + 1], depth + 1);
    terms[t + 3] = id;
    return id;
}

fn collect_parameters(n: i64, decl: i64, params: i64, vars: i64) {
    var formal = left[decl];
    var arg = left[n];
    while formal != 0 && arg != 0 {
        let t = shape_term(ty[formal], params, vars);
        collect_expr(arg, t);
        formal = link[formal];
        arg = link[arg];
    }
    if formal != 0 || arg != 0 {
        arity_error(n);
    }
}

fn collect_call(n: i64, term: i64) {
    let t = template_of[val[n]];
    let d = template_declaration(n, t);
    let params = left[t];
    let vars = new_terms(list_size(params));
    if tag[d] == D_FN {
        if ty[d] == VOID {
            bad(n, "void has no values");
        }
        unify(term, shape_term(ty[d], params, vars), n, 0);
    } else {
        let app = new_terms(1);
        terms[app] = val[t];
        terms[app + 1] = vars;
        unify(term, app, n, 0);
    }
    collect_parameters(n, d, params, vars);
    // Postorder preserves declaration order for independent siblings.
    let entry = new_terms(1);
    terms[terms[pending_calls + 2]] = entry;
    terms[entry + 1] = n;
    terms[entry + 2] = vars;
    terms[pending_calls + 2] = entry;
}

fn collect_projection(n: i64, term: i64) {
    let receiver = new_terms(1);
    // accepts_context already followed the entire projection to its base.
    // Repeating that walk for each nested field would be quadratic.
    collect_context(left[n], receiver);
    let root = term_root(receiver);
    // A concrete struct already stores substituted field types. Going back to
    // its template would expand every type argument for each field access.
    let known = terms[root + 3];
    let head = if known != 0 { known } else { term_head(root) };
    if head == 0 {
        missing_term(root);
    }
    let t = if is_template(head) { template_of[head] } else { 0 };
    let d = if t == 0 { items[head] } else { right[t] };
    if tag[d] != D_STRUCT {
        bad(left[n], "field access expects a struct");
    }
    // The field shape shares the receiver's variables. Bind the concrete
    // field only during normal checking, after specialization.
    let field = struct_field(d, n);
    let vars = if t == 0 { 0 } else { term_children(root) };
    unify(term, shape_term(ty[field], left[t], vars), n, 0);
}

fn collect_expr(n: i64, term: i64) {
    if !accepts_context(n) {
        let id = argument_type(n, 0);
        if id == VOID {
            bad(n, "void has no values");
        }
        unify(term, shape_term(id, 0, 0), n, 0);
        return;
    }
    collect_context(n, term);
}

fn collect_context(n: i64, term: i64) {
    if expr_depth >= 768 {
        bad(n, "expression too deep");
    }
    expr_depth = expr_depth + 1;
    if tag[n] == E_BINARY {
        collect_expr(left[n], term);
        collect_expr(right[n], term);
    } else if tag[n] == E_UNARY {
        collect_expr(left[n], term);
    } else if tag[n] == E_FIELD {
        collect_projection(n, term);
    } else if tag[n] == E_MATCH {
        collect_arms(n, term);
    } else if tag[n] == E_QUANTIFIER {
        // A fold's step consumes the seed type, never the reverse.
        quantifier_depth = quantifier_depth + 1;
        collect_expr(left[right[extra[n]]], term);
        quantifier_depth = quantifier_depth - 1;
    } else if bit_intrinsic(val[n]) && !rotation(val[n]) {
        if left[n] == 0 || link[left[n]] != 0 {
            arity_error(n);
        }
        collect_expr(left[n], term);
    } else if val[n] == K_IF || integer_intrinsic(val[n]) || rotation(val[n]) {
        let a = if val[n] == K_IF { link[left[n]] } else { left[n] };
        if link[a] == 0 || link[link[a]] != 0 {
            arity_error(n);
        }
        collect_expr(a, term);
        collect_expr(link[a], term);
    } else {
        collect_call(n, term);
    }
    expr_depth = expr_depth - 1;
}

// A leaf such as a match subject can start an independent group. The
// sentinel holds the first entry, the parent queue and the last entry.
fn begin_terms() -> i64 {
    let mark = new_terms(1);
    terms[mark + 1] = pending_calls;
    terms[mark + 2] = mark;
    pending_calls = mark;
    return mark;
}

fn finish_terms(mark: i64) {
    while terms[mark] != 0 {
        let entry = terms[mark];
        let n = terms[entry + 1];
        let t = template_of[val[n]];
        let app = solved_application(n, val[n], left[t], terms[entry + 2], 0);
        // Instantiate inside out so a deep, finite chain of source calls
        // does not use up the limit on recursively generated declarations.
        let id = specialize_call(n, app);
        val[n] = id;
        terms[mark] = terms[entry];
    }
    pending_calls = terms[mark + 1];
    term_end = mark;
    checker_tables(len(sizes), len(tag));
}

fn infer_peers(n: i64, decl: i64, params: i64, start: i64) {
    let mark = begin_terms();
    let count = list_size(params);
    let vars = new_terms(count);
    var i = 0;
    var v = vars;
    while i < count {
        if arg_scratch[start + i] != 0 {
            unify(v, shape_term(arg_scratch[start + i], 0, 0), n, 0);
        }
        v = v + TERM_SIZE;
        i = i + 1;
    }
    collect_parameters(n, decl, params, vars);
    i = 0;
    v = vars;
    while i < count {
        let id = solved_type(n, v, 0);
        arg_scratch[start + i] = id;
        v = v + TERM_SIZE;
        i = i + 1;
    }
    finish_terms(mark);
}

fn common_type(a: i64, b: i64) -> i64 {
    let mark = begin_terms();
    let term = new_terms(1);
    if b == 0 {
        collect_arms(a, term);
    } else {
        collect_expr(a, term);
        collect_expr(b, term);
    }
    let id = solved_type(a, term, 0);
    finish_terms(mark);
    return id;
}
