var visible: vec32 = vec32(0);
var parameter_owner: vec32 = vec32(0);
var active: i64 = 0;
var frame: i64 = 0;
var loops: i64 = 0;
var region: i64 = 0;
var region_of: vec32 = vec32(0);
var global_count: i64 = 0;

fn reserve(n: i64) {
    frame = frame + 1;
    slot[n] = frame;
}

fn next_local() -> i64 {
    local_cursor = local_cursor + 1;
    if local_cursor >= len(local_ids) {
        let cap = len(local_ids) * 2;
        local_ids = resize_ids(local_ids, local_cursor, cap);
        scope_end = resize_ids(scope_end, local_cursor, cap);
        frequency = resize(frequency, local_cursor, cap);
        if len(array_borrows) != 0 {
            array_borrows = resize_buf(array_borrows, cap);
        }
    }
    return local_cursor;
}

fn expose_local(d: i64) {
    let id = val[d];
    if locals[id] != 0 {
        named_error(d, "duplicate local binding: ", id);
    }
    locals[id] = d;
    if active == len(visible) {
        visible = resize_ids(visible, active, len(visible) * 2);
    }
    visible[active] = id;
    active = active + 1;
}

fn bind_local(d: i64) {
    expose_local(d);
    if region != 0 {
        region_of[d] = region;
    }
    if proof_clause || !emit_code {
        return;
    }
    frame = frame + 1;
    let idx = next_local();
    local_ids[idx] = d;
    binding[d] = idx;
}

fn introduce(d: i64) {
    bind_local(d);
    if emit_code && !proof_clause {
        slot[d] = frame;
    }
}

fn leave_scope(mark: i64) {
    while active > mark {
        active = active - 1;
        locals[visible[active]] = 0;
    }
}

fn check_contracts(first: i64) {
    var n = first;
    while n != 0 {
        contract_kind = tag[n];
        proof_clause = val[n] != 0;
        let expected = if contract_kind == S_DECREASES {
            I64
        } else if contract_kind == S_MODIFIES {
            0
        } else {
            BOOL
        };
        check_expr(left[n], expected);
        if expected != 0 {
            require_type(left[n], expected);
        }
        if contract_kind == S_DECREASES {
            reserve(n);
        }
        contract_kind = 0;
        proof_clause = false;
        n = link[n];
    }
}

fn find_rule(n: i64, kind: i64) -> i64 {
    var rule = extra[n];
    while rule != 0 && tag[rule] != kind {
        rule = link[rule];
    }
    return rule;
}

fn measure_rule(n: i64) -> i64 {
    return find_rule(n, S_DECREASES);
}

fn check_assignment(n: i64) {
    let target = left[n];
    let t = check_expr(target, 0);
    if tag[target] == E_NAME {
        let d = binding[target];
        if tag[d] != D_GLOBAL && tag[d] != S_VAR {
            named_error(target, "cannot reassign immutable binding: ", val[target]);
        }
        if t >= STR {
            if region != 0 && region_of[d] < region {
                bad(target, "reference may escape its arena through assignment");
            }
            if tag[d] == D_GLOBAL {
                mark_publisher(current_fn);
            }
        }
    } else if tag[target] != E_INDEX || ty[left[target]] == STR {
        bad(target, "assignment requires a var, buf, vec32, vec or vecf element");
    }
    if check_expr(right[n], t) != t {
        type_mismatch(right[n], t);
    }
}

var has_ghost_steps: bool = false;

const FALLS: i64 = 1;
const BREAKS: i64 = 2;

fn check_statement(n: i64) -> i64 {
    let k = tag[n];
    let a = left[n];
    let ghost_step = k == S_GHOST_LET || k == S_GHOST_ASSERT;
    if ghost_step {
        // Proof steps may inspect old(modified), as in a loop invariant.
        has_ghost_steps = true;
        contract_kind = S_INVARIANT;
        proof_clause = true;
    }
    if k == S_GHOST_ASSERT {
        if check_expr(a, BOOL) != BOOL {
            type_mismatch(a, BOOL);
        }
    } else if k == S_LET || k == S_VAR || k == S_GHOST_LET {
        if ty[n] != 0 {
            valid_type(n, ty[n]);
        }
        let t = check_expr(a, ty[n]);
        if t == VOID {
            bad(a, "cannot bind a void expression");
        }
        if ty[n] == 0 {
            ty[n] = t;
        } else if t != ty[n] {
            type_mismatch(a, ty[n]);
        }
        if k == S_GHOST_LET && !immutable_result(t) {
            bad(n, "ghost let requires an immutable value without mutable arrays");
        }
        if k == S_LET && tag[a] == E_CALL {
            if t >= USER_NAME {
                remember_value(current_fn, n);
            } else if array_type(val[a]) {
                remember_array(current_fn, n);
            }
        }
        introduce(n);
    } else if k == S_SET {
        check_assignment(n);
    } else if k == S_EXPR {
        // Equality can become a call during checking. Only source calls
        // are legal as standalone statements.
        let call = tag[a] == E_CALL && val[a] != K_IF;
        check_expr(a, 0);
        if !call {
            bad(a, "expected an assignment or function call");
        }
        if val[a] == B_EXIT || val[a] == B_PANIC {
            return 0;
        }
    } else if k == S_RETURN {
        let t = ty[current_fn];
        if a == 0 {
            if t != VOID {
                bad(n, "return value required");
            }
        } else {
            if t == VOID {
                bad(n, "void function cannot return a value");
            }
            if check_expr(a, t) != t {
                type_mismatch(a, t);
            }
            if t >= USER_NAME {
                record_return(current_fn, a);
            }
            if region != 0 && t >= STR {
                bad(n, "reference may escape its arena through return");
            }
        }
        return 0;
    } else if k == S_IF {
        if check_expr(a, BOOL) != BOOL {
            type_mismatch(a, BOOL);
        }
        let yes = check_block(right[n]);
        let no = check_block(extra[n]);
        if tag[a] == E_BOOL {
            return if val[a] != 0 { yes } else { no };
        }
        return yes | no;
    } else if k == S_MATCH {
        return check_match(n, 0);
    } else if k == S_WHILE {
        if check_expr(a, BOOL) != BOOL {
            type_mismatch(a, BOOL);
        }
        check_loop_rules(n);
        loops = loops + 1;
        let path = check_block(right[n]);
        loops = loops - 1;
        if tag[a] == E_BOOL && val[a] == 1 && (path & BREAKS) == 0 {
            return 0;
        }
    } else if k == S_BREAK || k == S_CONTINUE {
        if loops == 0 {
            bad(n, "break and continue require an enclosing loop");
        }
        if k == S_BREAK {
            return BREAKS;
        }
        return 0;
    } else if k == S_ARENA {
        ensure_regions();
        reserve(n);
        region = region + 1;
        let flow = check_block(a);
        region = region - 1;
        return flow;
    }
    if ghost_step {
        contract_kind = 0;
        proof_clause = false;
    }
    return FALLS;
}

fn check_block(first: i64) -> i64 {
    let mark = active;
    var flow = FALLS;
    var n = first;
    while n != 0 {
        let next_flow = check_statement(n);
        if (flow & FALLS) != 0 {
            flow = (flow & BREAKS) | next_flow;
        }
        n = link[n];
    }
    // Only statement blocks participate. Parameters, pattern fields and
    // quantifier binders keep their original per-function reservations.
    var i = mark;
    while emit_code && i < active {
        let d = locals[visible[i]];
        if tag[d] != S_GHOST_LET {
            scope_end[binding[d]] = local_cursor;
        }
        i = i + 1;
    }
    leave_scope(mark);
    return flow;
}

fn check_fn(d: i64) {
    current_fn = d;
    frame = 0;
    in_pure_fn = pure_function(d);
    if in_pure_fn {
        if !immutable_result(ty[d]) {
            bad(d, "pure fn must return an immutable value without mutable arrays");
        }
        pure_count = pure_count + 1;
    }
    var p = left[d];
    while p != 0 {
        if val[p] == RESULT_ID && extra[d] != 0 {
            bad(p, "result is reserved in functions with contracts");
        }
        // Parameters occupy the first slots, in order, in every frame.
        // Only materialize their slot numbers when emitting a prologue.
        bind_local(p);
        p = link[p];
    }
    if extra[d] != 0 {
        bind_modifiers(d);
        check_contracts(extra[d]);
        if measure_rule(d) != 0 {
            measured_functions = measured_functions + 1;
        }
    }
    let flow = check_block(right[d]);
    if ty[d] != VOID && (flow & FALLS) != 0 {
        bad(d, "not all paths return a value");
    }
    if emit_code {
        frame_sizes[val[d]] = frame;
        last_local[val[d]] = local_cursor;
        next_local();
    }
    leave_scope(0);
    in_pure_fn = false;
    current_fn = 0;
}

fn declare_top(d: i64) {
    let name = val[d];
    if name < USER_NAME {
        named_error(d, "reserved name: ", name);
    }
    if items[name] != 0 {
        named_error(d, "duplicate definition: ", name);
    }
    items[name] = d;
}

fn signature(d: i64) {
    if tag[d] == D_ENUM {
        var v = left[d];
        while v != 0 {
            var field = left[v];
            while field != 0 {
                valid_type(field, ty[field]);
                field = link[field];
            }
            v = link[v];
        }
        return;
    }
    if tag[d] == D_EXTERN {
        check_extern(d);
    } else if tag[d] != D_STRUCT && (tag[d] != D_FN || ty[d] != VOID) {
        valid_type(d, ty[d]);
    }
    if tag[d] == D_FN || tag[d] == D_EXTERN || tag[d] == D_STRUCT {
        var index = 0;
        let first = left[d];
        var p = first;
        while p != 0 {
            valid_type(p, ty[p]);
            if index > 0 {
                if index < 16 {
                    var prev = first;
                    while prev != p {
                        if val[prev] == val[p] {
                            named_error(p, "duplicate name: ", val[p]);
                        }
                        prev = link[prev];
                    }
                } else {
                    if index == 16 {
                        if len(parameter_owner) < len(items) {
                            parameter_owner = resize_ids(
                                parameter_owner,
                                len(parameter_owner),
                                len(items)
                            );
                        }
                        var prev = first;
                        while prev != p {
                            parameter_owner[val[prev]] = d;
                            prev = link[prev];
                        }
                    }
                    if parameter_owner[val[p]] == d {
                        named_error(p, "duplicate name: ", val[p]);
                    }
                    parameter_owner[val[p]] = d;
                }
            }
            if tag[d] == D_STRUCT {
                slot[p] = index;
            }
            index = index + 1;
            p = link[p];
        }
    }
}

fn check_entry(f: i64, entry: i64) {
    if tag[f] != D_FN || (location(f) >> 48) == 0 {
        fail(0, concat("missing entry function: ", spelling(entry)));
    }
    if left[f] != 0 || (ty[f] != I64 && ty[f] != VOID) {
        bad(f, "entry must take no parameters and return i64 or void");
    }
}

// Specialization and derived comparisons can add new declarations and
// private local names while we check a body. Preserve active bindings
// when growing the tables with the syntax and name arenas.
fn checker_tables(names: i64, capacity: i64) {
    if next_name > len(locals) {
        locals = resize_ids(locals, len(locals), names);
    }
    if next_name > len(items) {
        items = resize_ids(items, len(items), names);
        incoming = resize_ids(incoming, len(incoming), names);
        if len(parameter_owner) != 0 {
            parameter_owner = resize_ids(parameter_owner, len(parameter_owner), names);
        }
        if emit_code {
            last_local = resize_ids(last_local, len(last_local), names);
            frame_sizes = resize_ids(frame_sizes, len(frame_sizes), names);
            allocations = resize_ids(allocations, len(allocations), names);
        }
        if len(publishes) != 0 {
            publishes = resize_buf(publishes, names);
        }
        if len(value_head) != 0 {
            value_head = resize_ids(value_head, len(value_head), names);
            return_width = resize_ids(return_width, len(return_width), names);
            destination = resize_ids(destination, len(destination), names);
        }
    }
    if len(payload_uses) != 0 && nodes >= len(payload_uses) {
        payload_uses = resize_buf(payload_uses, capacity);
    }
    if len(region_of) != 0 && nodes >= len(region_of) {
        region_of = resize_ids(region_of, len(region_of), capacity);
    }
    if len(contract_reads) != 0 && nodes >= len(contract_reads) {
        contract_reads = resize_buf(contract_reads, capacity);
    }
}

fn index_declarations(first: i64) {
    var d = first;
    while d != 0 {
        declare_top(d);
        if tag[d] == D_STRUCT || tag[d] == D_ENUM {
            init_values();
        }
        if tag[d] == D_ENUM {
            var variant = left[d];
            while variant != 0 {
                declare_top(variant);
                variant = link[variant];
            }
        }
        if tag[d] == D_CONST {
            has_consts = true;
        } else if tag[d] == D_GLOBAL {
            slot[d] = global_count;
            global_count = global_count + 1;
        }
        d = link[d];
    }
    d = first;
    while d != 0 {
        signature(d);
        d = link[d];
    }
}

fn check_program(entry: i64, library: bool) -> i64 {
    var capacity = nodes + 1;
    var names = next_name;
    // The temporary template index is separate from the concrete namespace.
    if len(items) != 0 {
        items = vec32(0);
        // A small batch of inferred instances should not copy every table.
        // Bound the extra space to one 4 KiB page per column of node IDs.
        capacity = capacity + 1024;
        names = names + 256;
    }
    locals = vec32(names);
    visible = vec32(64);
    let call_cap = nodes / 8 + 64;
    call_site = vec32(call_cap);
    prev_call = vec32(call_cap);
    caller = vec32(call_cap);
    if emit_code {
        let local_cap = nodes / 4 + 64;
        local_ids = vec32(local_cap);
        scope_end = vec32(local_cap);
        frequency = vec(local_cap);
    }
    if !scalar_only {
        payload_uses = buf(capacity);
    }
    checker_tables(names, capacity);
    index_declarations(first_decl);
    check_imports();
    // Inference appends new bodies to this same worklist. A recursive call
    // reuses the already indexed signature, without re-entering check_fn.
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_GLOBAL || tag[d] == D_CONST {
            check_initializer(d, 0);
        } else if tag[d] == D_FN {
            check_fn(d);
        }
        d = link[d];
    }
    hide_templates();
    if pure_count != 0 {
        check_pure_calls();
    }
    check_regions();
    classify_recursion();
    if len(value_head) != 0 {
        discount_borrowed_calls();
    }
    let f = items[entry];
    if !library {
        check_entry(f, entry);
    }
    return f;
}
