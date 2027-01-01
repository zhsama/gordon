// Arrays store only scalars and record fields cannot be reassigned.
// Rebinding an outer variable extends the lifetime through exactly the
// intervening loops. The loop containing its declaration can still rewind.
fn retain_through(loop: i64, owner: i64) {
    var n = loop;
    while n != owner {
        slot[n] = 1;
        n = region_of[n];
    }
}

// A non-allocating function can only return a reference reachable from
// its arguments or from static storage. A caller-provided result slot
// still counts as fresh storage, even if it avoids a heap allocation.
fn borrows_result(n: i64) -> bool {
    let d = binding[n];
    if tag[d] != D_FN {
        return val[n] == K_IF;
    }
    return allocations[val[d]] == 0 && !returns_constructor(d) && !function_publishes(d);
}

fn reference_base(n: i64) -> i64 {
    var base = n;
    while tag[base] == E_FIELD {
        // Record fields are immutable and live at least as long as the record.
        base = left[base];
    }
    return base;
}

// The function ID denotes storage borrowed across a tail jump. Zero means
// local to this invocation, and a loop ID means local to that iteration.
fn reference_owner(f: i64, n: i64, loop: i64) -> i64 {
    let base = reference_base(n);
    if tag[base] == E_STR {
        return f;
    }
    if tag[base] == E_NAME {
        let d = binding[base];
        if tag[d] == S_LET || tag[d] == S_VAR || tag[d] == D_PARAM {
            return region_of[d];
        }
        if tag[d] == D_GLOBAL || tag[d] == D_CONST {
            return f;
        }
    } else if tag[base] == E_MATCH || (tag[base] == E_CALL && borrows_result(base)) {
        return region_of[base];
    }
    return loop;
}

fn set_parameter_owners(first: i64, owner: i64) {
    var p = first;
    while p != 0 {
        if ty[p] >= STR {
            region_of[p] = owner;
        }
        p = link[p];
    }
}

// Both alternatives come from enclosing scopes. The result must use the
// shorter lifetime even if that branch does not run on every iteration.
fn branch_owner(f: i64, loop: i64, a: i64, b: i64) -> i64 {
    if a == b || b == f {
        return a;
    }
    if a == f {
        return b;
    }
    var cursor = loop;
    while cursor != a && cursor != b {
        cursor = region_of[cursor];
    }
    return cursor;
}

// Queue later bindings once per target. A target can reach itself through
// any number of assignments. Separate targets can share a source without
// sharing the lifetime of their other alternatives.
var alias_seen: vec32 = vec32(0);
var pending_aliases: vec32 = vec32(0);
var pending_count: i64 = 0;
var alias_budget: i64 = 0;

fn later_owner(f: i64, loop: i64, d: i64, src: i64) -> i64 {
    if tag[src] != S_LET && tag[src] != S_VAR && !(tag[src] == D_PARAM && extra[src] != 0) {
        return loop;
    }
    // Only bindings after d can enter this queue. Index from the end of
    // the function so unrelated functions share the same scratch space.
    let end = last_local[val[f]];
    let need = end - binding[d];
    if need > len(alias_seen) {
        let cap = grow_capacity(len(alias_seen), need);
        alias_seen = vec32(cap);
        pending_aliases = vec32(cap);
    }
    let idx = end - binding[src];
    if alias_seen[idx] == d || alias_seen[idx] == f {
        return f;
    }
    if alias_budget == 0 {
        return loop;
    }
    alias_seen[idx] = d;
    pending_aliases[pending_count] = src;
    pending_count = pending_count + 1;
    return f;
}

fn update_owner(f: i64, loop: i64, d: i64, n: i64, fields: i64, later: bool) -> i64 {
    if later {
        if alias_budget == 0 {
            return loop;
        }
        alias_budget = alias_budget - 1;
    }
    if ty[n] < STR {
        return f;
    }
    let base = reference_base(n);
    let k = tag[base];
    if k == E_STR {
        return f;
    }
    if k == E_NAME {
        let src = binding[base];
        if src == d || tag[src] == D_GLOBAL || tag[src] == D_CONST {
            return f;
        }
        if binding[src] < binding[d] {
            return reference_owner(f, base, loop);
        }
        // Arm bindings follow all enclosing locals. A visible field from
        // this match or a nested arm is covered by its subject's owner.
        if fields != 0 && tag[src] == D_PARAM && binding[src] >= binding[fields] {
            return f;
        }
        return later_owner(f, loop, d, src);
    }
    var result = f;
    if k == E_CALL && borrows_result(base) {
        var arg = left[base];
        while arg != 0 && result != loop {
            let source = update_owner(f, loop, d, arg, fields, later);
            result = branch_owner(f, loop, result, source);
            arg = link[arg];
        }
    } else if k == E_MATCH {
        result = update_owner(f, loop, d, left[base], fields, later);
        var arm = right[base];
        while arm != 0 && result != loop {
            let first = if fields == 0 { left[arm] } else { fields };
            let body = update_owner(f, loop, d, right[arm], first, later);
            result = branch_owner(f, loop, result, body);
            arm = link[arm];
        }
    } else {
        return loop;
    }
    return result;
}

fn variable_owner(f: i64, d: i64, loop: i64) -> i64 {
    var owner = reference_owner(f, left[d], loop);
    var update = extra[d];
    if owner == loop || update == 0 {
        return owner;
    }
    pending_count = 0;
    var i = 0;
    while owner != loop && (update != 0 || i < pending_count) {
        var value = 0;
        if update != 0 {
            value = right[update];
            update = binding[update];
        } else {
            let src = pending_aliases[i];
            i = i + 1;
            value = if tag[src] == D_PARAM { extra[src] } else { left[src] };
            if tag[src] == S_VAR {
                update = extra[src];
            }
        }
        let source = update_owner(f, loop, d, value, 0, i != 0);
        owner = branch_owner(f, loop, owner, source);
    }
    // Only a graph made entirely of borrowed inputs is independent of
    // this target's scope. Never cache a shorter bound on a shared source.
    if owner == f && i != 0 {
        let end = last_local[val[f]];
        while i > 0 {
            i = i - 1;
            alias_seen[end - binding[pending_aliases[i]]] = f;
        }
    }
    return owner;
}

fn retain_assignment(f: i64, n: i64, loop: i64) {
    let source = reference_owner(f, right[n], loop);
    if source == f || source == 0 {
        return;
    }
    let owner = region_of[binding[left[n]]];
    // Either the target is inside the source's lifetime, or the source
    // must outlive its own loop. Younger loops can always rewind.
    var cursor = loop;
    while cursor != owner && cursor != source {
        cursor = region_of[cursor];
    }
    retain_through(cursor, owner);
}

// A returned reference may own storage from any active loop. Preserve it
// only on that exit. Explicit arenas already prohibit returning references.
fn should_reset_on_return(a: i64) -> bool {
    if arena_top == 0 || ty[current_fn] < STR {
        return arena_top != 0;
    }
    let source = reference_owner(current_fn, a, arena_top);
    return source == current_fn || source == 0;
}

// Only simple expressions keep every evaluated child in left/right/link.
fn may_read_reference(first: i64, d: i64) -> bool {
    var n = first;
    while n != 0 {
        if tag[n] > E_FIELD || refers(n, d) {
            return true;
        }
        if tag[n] > E_NAME && (may_read_reference(left[n], d) || may_read_reference(right[n], d)) {
            return true;
        }
        n = link[n];
    }
    return false;
}

// A counted range tests only its private cursor and bound. If the body
// always replaces its sole escaping reference and never reads the old
// value, entering another iteration kills everything from the last one.
fn replaced_reference(f: i64, loop: i64) -> i64 {
    if val[loop] == 0 || extra[loop] != 0 || function_publishes(f) {
        return 0;
    }
    let first = link[link[right[loop]]];
    // Mark/reset overhead dominates tiny replacements. Only enable it
    // for a known array larger than the entire stack allocation budget.
    var large_array = false;
    var write = 0;
    var n = first;
    while n != 0 {
        let k = tag[n];
        let value = if k == S_SET { right[n] } else { left[n] };
        if tag[value] == E_CALL && array_type(val[value]) {
            let size = left[value];
            if tag[size] == E_INT && val[size] > LOCAL_ARRAY_BYTES / element_size(val[value]) {
                large_array = true;
            }
        }
        if k == S_SET && tag[left[n]] == E_NAME && ty[left[n]] >= STR {
            if write != 0 {
                return 0;
            }
            write = n;
        } else if k != S_LET && k != S_VAR && k != S_SET && k != S_EXPR {
            return 0;
        }
        n = link[n];
    }
    if !large_array || write == 0 {
        return 0;
    }
    let d = binding[left[write]];
    if tag[d] != S_VAR || may_read_reference(right[write], d) {
        return 0;
    }
    // Subsequent reads see the replacement. No other statement can
    // publish it, skip the assignment or carry an alias across iterations.
    n = first;
    while n != write {
        if may_read_reference(left[n], d) || may_read_reference(right[n], d) {
            return 0;
        }
        n = link[n];
    }
    return d;
}

// A range's binding names the local overwritten by every iteration.
// Reset only after a successful test so the last result survives the exit.
fn reset_at_entry(n: i64) -> bool {
    return binding[n] != 0;
}
