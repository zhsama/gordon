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

// The target, function and later declaration have distinct node IDs.
// alias_seen uses them to mark a queued dependency, a resolved owner,
// or a bound that only applies in the loop where the walk stopped.
var alias_seen: vec32 = vec32(0);
var pending_aliases: vec32 = vec32(0);
var pending_count: i64 = 0;
var alias_budget: i64 = 0;

fn later_owner(f: i64, loop: i64, d: i64, src: i64, via: i64) -> i64 {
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
    if alias_seen[idx] == d {
        return f;
    }
    if alias_seen[idx] == f {
        return region_of[src];
    }
    if alias_budget == 0 || (alias_seen[idx] == src && region_of[src] == loop) {
        return loop;
    }
    alias_seen[idx] = d;
    // Until this declaration gets an owner, remember its first predecessor.
    region_of[src] = via;
    pending_aliases[pending_count] = src;
    pending_count = pending_count + 1;
    return f;
}

// via owns the expression being inspected. Charge lookahead only while
// following later bindings. A zero target rechecks the closed graph and
// must never grow the queue or treat a provisional bound as final.
fn update_owner(f: i64, loop: i64, d: i64, n: i64, fields: i64, via: i64) -> i64 {
    if d != 0 && d != via {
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
        if src == d || src == via || tag[src] == D_GLOBAL || tag[src] == D_CONST {
            return f;
        }
        // Arm bindings follow all enclosing locals. A visible field from
        // this match or a nested arm is covered by its subject's owner.
        if fields != 0 && tag[src] == D_PARAM && binding[src] >= binding[fields] {
            return f;
        }
        if d == 0 || binding[src] < binding[d] {
            return reference_owner(f, base, loop);
        }
        return later_owner(f, loop, d, src, via);
    }
    var result = f;
    if k == E_CALL && borrows_result(base) {
        var arg = left[base];
        while arg != 0 && result != loop {
            let source = update_owner(f, loop, d, arg, fields, via);
            result = branch_owner(f, loop, result, source);
            arg = link[arg];
        }
    } else if k == E_MATCH {
        result = update_owner(f, loop, d, left[base], fields, via);
        var arm = right[base];
        while arm != 0 && result != loop {
            let first = if fields == 0 { left[arm] } else { fields };
            let body = update_owner(f, loop, d, right[arm], first, via);
            result = branch_owner(f, loop, result, body);
            arm = link[arm];
        }
    } else {
        return loop;
    }
    return result;
}

fn binding_owner(f: i64, loop: i64, d: i64, src: i64) -> i64 {
    let init = if tag[src] == D_PARAM { extra[src] } else { left[src] };
    var owner = if d == src {
        reference_owner(f, init, loop)
    } else {
        update_owner(f, loop, d, init, 0, src)
    };
    if tag[src] == S_VAR {
        var update = extra[src];
        while update != 0 && owner != loop {
            let source = update_owner(f, loop, d, right[update], 0, src);
            owner = branch_owner(f, loop, owner, source);
            update = binding[update];
        }
    }
    return owner;
}

fn remember_loop_source(f: i64, loop: i64, d: i64, last: i64) {
    // The walk stopped at this dependency. Only its predecessors are
    // known to reach the same bound, and only in this enclosing scope.
    let end = last_local[val[f]];
    var src = last;
    while src != d {
        let via = region_of[src];
        alias_seen[end - binding[src]] = src;
        region_of[src] = loop;
        src = via;
    }
}

fn resolve_aliases(f: i64, loop: i64, d: i64, owner: i64, work: i64) {
    // A consumer's other inputs can be shorter-lived than the shared source.
    // Start at the longest lifetime and use the final target for back edges.
    region_of[d] = owner;
    let end = last_local[val[f]];
    var lo = end;
    var hi = 0;
    var k = 0;
    while k < pending_count {
        let src = pending_aliases[k];
        region_of[src] = f;
        if owner == f {
            alias_seen[end - binding[src]] = f;
        } else {
            if binding[src] < lo {
                lo = binding[src];
            }
            if binding[src] > hi {
                hi = binding[src];
            }
        }
        k = k + 1;
    }
    if owner == f {
        return;
    }
    // Initializers depend on earlier declarations. Visit them in that
    // order when a scan of the intervening locals costs at most as much
    // as the first walk. Sparse sets keep reverse discovery order.
    if hi - lo < work {
        k = pending_count;
        while lo <= hi {
            if alias_seen[end - lo] == d {
                k = k - 1;
                pending_aliases[k] = local_ids[lo];
            }
            lo = lo + 1;
        }
    }
    // A second pass checks for convergence without unbounded cycle walks.
    var changed = false;
    var pass = 0;
    while pass < 2 {
        pass = pass + 1;
        changed = false;
        var i = pending_count;
        while i > 0 {
            i = i - 1;
            let src = pending_aliases[i];
            let bound = binding_owner(f, loop, 0, src);
            if region_of[src] != bound {
                region_of[src] = bound;
                changed = true;
            }
        }
        if !changed {
            break;
        }
    }
    var j = 0;
    while j < pending_count {
        let src = pending_aliases[j];
        j = j + 1;
        // No dependency can be shorter-lived than the target. Other
        // bounds are reusable only once the whole graph has settled.
        if !changed || region_of[src] == owner {
            alias_seen[end - binding[src]] = f;
        }
    }
}

fn variable_owner(f: i64, d: i64, loop: i64) -> i64 {
    if extra[d] == 0 {
        return reference_owner(f, left[d], loop);
    }
    // The parser emits the function after its body. The remaining node
    // span accounts for wide expressions that need few stack slots.
    if alias_budget < 0 {
        let span = f - d;
        let slots = frame_sizes[val[f]];
        alias_budget = 512 + 2 * (if span > slots { span } else { slots });
    }
    pending_count = 0;
    var owner = binding_owner(f, loop, d, d);
    let before = alias_budget;
    var i = 0;
    while owner != loop && i < pending_count {
        let source = binding_owner(f, loop, d, pending_aliases[i]);
        owner = branch_owner(f, loop, owner, source);
        i = i + 1;
    }
    if i != 0 {
        if owner == loop {
            remember_loop_source(f, loop, d, pending_aliases[i - 1]);
        } else {
            resolve_aliases(f, loop, d, owner, before - alias_budget);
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
