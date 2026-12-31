// At the header, the user name denotes the next index, including the
// final header at the upper bound. The body instead sees an immutable
// copy made before the private cursor advances.
fn check_loop_rules(n: i64) {
    let item = val[n];
    if item == 0 || extra[n] == 0 {
        check_contracts(extra[n]);
        return;
    }
    let name = val[item];
    if locals[name] != 0 {
        named_error(item, "duplicate local binding: ", name);
    }
    locals[name] = binding[left[left[n]]];
    check_contracts(extra[n]);
    locals[name] = 0;
}

// Import declarations and unrelated expressions must not renumber IR locals.
var range_id: i64 = 0;

fn internal_name(prefix: str) -> i64 {
    let s = concat(prefix, str_int(range_id));
    return intern(s, 0, len(s), 0);
}

// Lower a half-open range into an ordinary scope and a while. Advancing the
// private cursor before the user's body gives continue the right semantics.
// The guard implies cursor < INT64_MAX, so the increment cannot wrap.
fn range_loop(at: i64) -> i64 {
    let index_at = position;
    let id = local_name();
    if !take(K_IN) {
        fail(position, "expected 'in' after the loop variable");
    }
    let lo = expression(1);
    if !take(T_RANGE) {
        fail(position, "expected '..' in a range");
    }
    let hi = expression(1);
    let rules = contracts(true);
    let body = block();
    range_id = range_id + 1;
    let counter = internal_name("$index");
    let bound = internal_name("$bound");
    let init = make(S_VAR, at, counter, lo, 0, 0);
    let limit = make(S_LET, at, bound, hi, 0, 0);
    ty[init] = I64;
    ty[limit] = I64;

    let a = make(E_NAME, at, counter, 0, 0, 0);
    let b = make(E_NAME, at, bound, 0, 0, 0);
    let cond = make(E_BINARY, at, '<', a, b, 0);
    let item = make(S_LET, index_at, id, make(E_NAME, at, counter, 0, 0, 0), 0, 0);
    let one = make(E_INT, at, 1, 0, 0, 0);
    let add = make(E_BINARY, at, '+', make(E_NAME, at, counter, 0, 0, 0), one, 0);
    let step = make(S_SET, at, 0, make(E_NAME, at, counter, 0, 0, 0), add, 0);
    let loop = make(S_WHILE, at, item, cond, item, rules);
    extra[item] = loop;
    link[init] = limit;
    link[limit] = loop;
    link[item] = step;
    link[step] = body;
    let yes = make(E_BOOL, at, 1, 0, 0, 0);
    return make(S_IF, at, 0, yes, init, 0);
}
