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

// Every initializer and assignment contributes a possible source, including
// writes after a read. The shortest input lifetime wins, capped at the
// declaration scope. The frame is depth 1 and each loop adds one level.
// Until a binding is resolved, ref_limit holds its declaration depth and
// region_of holds the enclosing loop. Settled slots return to depth zero.
var ref_base: i64 = 0;
var ref_limit: vec32 = vec32(0);
var ref_first_edge: vec32 = vec32(0);
var ref_target: vec32 = vec32(0);
var ref_next_edge: vec32 = vec32(0);
var ref_edges: i64 = 0;
var pending_owners: vec32 = vec32(0);
var next_pending_owner: vec32 = vec32(0);
var deepest_pending: i64 = 0;

fn ref_slot(d: i64) -> i64 {
    return binding[d] - ref_base;
}

fn settle_owner(d: i64, depth: i64, loop: i64) {
    if depth >= len(pending_owners) {
        pending_owners = resize_ids(
            pending_owners,
            len(pending_owners),
            grow_capacity(len(pending_owners), depth + 1)
        );
    }
    if depth > deepest_pending {
        deepest_pending = depth;
    }
    let i = ref_slot(d);
    ref_limit[i] = 0;
    region_of[d] = loop;
    next_pending_owner[i] = pending_owners[depth];
    pending_owners[depth] = d;
}

fn declare_reference(d: i64, level: i64, loop: i64) {
    let i = ref_slot(d);
    ref_limit[i] = level;
    ref_first_edge[i] = 0;
    region_of[d] = loop;
}

fn add_reference_use(src: i64, d: i64) {
    // A parameter can never shorten the lifetime of its users.
    if region_of[src] == current_fn {
        return;
    }
    let i = ref_slot(src);
    // Repeated writes and repeated arguments need only one edge.
    if ref_first_edge[i] != 0 && ref_target[ref_first_edge[i]] == d {
        return;
    }
    ref_edges = ref_edges + 1;
    if ref_edges >= len(ref_target) {
        let size = grow_capacity(len(ref_target), len(ref_first_edge));
        ref_target = resize_ids(ref_target, len(ref_target), size);
        ref_next_edge = resize_ids(ref_next_edge, len(ref_next_edge), size);
    }
    ref_target[ref_edges] = d;
    ref_next_edge[ref_edges] = ref_first_edge[i];
    ref_first_edge[i] = ref_edges;
}

fn collect_sources(d: i64, n: i64, level: i64, loop: i64) {
    if ty[n] < STR || ref_limit[ref_slot(d)] == 0 {
        return;
    }
    let base = reference_base(n);
    let k = tag[base];
    if k == E_NAME {
        let src = binding[base];
        if tag[src] == S_VAR || tag[src] == S_LET || tag[src] == D_PARAM {
            add_reference_use(src, d);
        }
    } else if k == E_CALL && borrows_result(base) {
        var arg = left[base];
        while arg != 0 {
            collect_sources(d, arg, level, loop);
            arg = link[arg];
        }
    } else if k == E_MATCH {
        collect_match_sources(d, base, level, loop);
    } else if k != E_STR {
        let depth = ref_limit[ref_slot(d)];
        settle_owner(d, depth, region_of[d]);
    }
}

// Expand the subject once. All its reference fields share the same
// lifetime, but only a field used in a result can carry it out of an arm.
fn collect_match_sources(d: i64, n: i64, level: i64, loop: i64) {
    var field = 0;
    var arm = right[n];
    while arm != 0 {
        var p = left[arm];
        while p != 0 {
            if ty[p] >= STR {
                declare_reference(p, level, loop);
                if field == 0 {
                    field = p;
                    collect_sources(field, left[n], level, loop);
                } else {
                    add_reference_use(field, p);
                }
            }
            p = link[p];
        }
        if d == 0 {
            collect_writes(right[arm], level, loop);
        } else {
            collect_sources(d, right[arm], level, loop);
        }
        arm = link[arm];
    }
}

fn collect_writes(first: i64, level: i64, loop: i64) {
    var n = first;
    while n != 0 {
        let k = tag[n];
        let a = left[n];
        if (k == S_VAR || k == S_LET) && ty[n] >= STR {
            declare_reference(n, level, loop);
            collect_sources(n, a, level, loop);
        } else if k == S_SET && tag[a] == E_NAME && ty[a] >= STR && tag[binding[a]] == S_VAR {
            collect_sources(binding[a], right[n], level, loop);
        } else if k == S_WHILE {
            collect_writes(right[n], level + 1, n);
        } else if k == S_IF {
            collect_writes(right[n], level, loop);
            collect_writes(extra[n], level, loop);
        } else if k == S_MATCH {
            collect_match_sources(0, n, level, loop);
        } else if k == S_ARENA {
            collect_writes(a, level, loop);
        }
        n = link[n];
    }
}

fn resolve_reference_writes(f: i64, first: i64) {
    let end = last_local[val[f]];
    ref_base = end;
    var needed = false;
    while local_ids[ref_base] != 0 {
        let d = local_ids[ref_base];
        if tag[d] == S_VAR && extra[d] != 0 {
            needed = true;
        }
        ref_base = ref_base - 1;
    }
    if !needed {
        return;
    }
    let count = end - ref_base + 1;
    if count > len(ref_limit) {
        let cap = grow_capacity(len(ref_limit), count);
        ref_limit = vec32(cap);
        ref_first_edge = vec32(cap);
        next_pending_owner = vec32(cap);
    }
    ref_edges = 0;
    collect_writes(first, 1, 0);
    // Edges can only preserve or reduce depth. Starting at the deepest
    // pending scope makes the first visit final, even for cycles. Each
    // reached binding and its outgoing edges are processed once.
    while deepest_pending > 0 {
        let src = pending_owners[deepest_pending];
        if src == 0 {
            deepest_pending = deepest_pending - 1;
        } else {
            pending_owners[deepest_pending] = next_pending_owner[ref_slot(src)];
            var edge = ref_first_edge[ref_slot(src)];
            while edge != 0 {
                let d = ref_target[edge];
                let depth = ref_limit[ref_slot(d)];
                if depth > 0 {
                    if depth < deepest_pending {
                        settle_owner(d, depth, region_of[d]);
                    } else {
                        settle_owner(d, deepest_pending, region_of[src]);
                    }
                }
                edge = ref_next_edge[edge];
            }
        }
    }
    // Unreached components can only borrow parameters or static data.
    var i = 1;
    while i < count {
        if ref_limit[i] != 0 {
            ref_limit[i] = 0;
            region_of[local_ids[ref_base + i]] = f;
        }
        i = i + 1;
    }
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
