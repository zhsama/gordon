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

fn variable_owner(f: i64, d: i64, loop: i64) -> i64 {
    var owner = reference_owner(f, left[d], loop);
    var update = extra[d];
    while update != 0 && owner != loop {
        let base = reference_base(right[update]);
        if tag[base] == E_NAME {
            let src = binding[base];
            if src != d && tag[src] != D_GLOBAL && tag[src] != D_CONST {
                // Local IDs follow declaration order. A later binding may
                // borrow from a nested iteration we have not visited yet.
                if binding[src] >= binding[d] {
                    return loop;
                }
                owner = branch_owner(f, loop, owner, reference_owner(f, base, loop));
            }
        } else if tag[base] != E_STR {
            return loop;
        }
        update = binding[update];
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
