// Reverse call edges propagate the effect "may publish a reference" even
// across recursive cycles. An arena may call only functions without this effect.
// Each checked call contributes at most one edge. Keep edges contiguous:
// indexing the caller and predecessor by AST id dirties mostly empty pages.
var call_count: i64 = 0;
var call_site: vec32 = vec32(0);
var incoming: vec32 = vec32(0);
var prev_call: vec32 = vec32(0);
var caller: vec32 = vec32(0);
var publishes: buf = buf(0);
var pure_count: i64 = 0;
var allocations: vec32 = vec32(0);
var immutable_types: buf = buf(0);
var immutable_work: vec32 = vec32(16);

// For a function, binding is zero for ordinary code and one plus the
// number of unresolved outgoing calls for a pure expression.
fn pure_function(d: i64) -> bool {
    return tag[d] == D_FN && binding[d] != 0;
}

// Returning a selected immutable value does not create an alias through
// which a caller could write. Visit recursive type graphs without unfolding.
fn immutable_result(t: i64) -> bool {
    if t < USER_NAME {
        return word_type(t) || t == F64 || t == BOOL || t == STR;
    }
    if len(immutable_types) < next_name {
        immutable_types = resize_buf(immutable_types, len(items));
    }
    if immutable_types[t] != 0 {
        return true;
    }
    // This walk is non-reentrant. Its queue records exactly the provisional
    // cache entries to roll back if any sibling of a cycle contains an array.
    immutable_work[0] = t;
    immutable_types[t] = 1;
    var end = 1;
    var i = 0;
    while i < end {
        let d = items[immutable_work[i]];
        var part = if tag[d] == D_ENUM { left[d] } else { d };
        while part != 0 {
            var p = left[part];
            while p != 0 {
                let child = ty[p];
                if array_type(child) {
                    while end > 0 {
                        end = end - 1;
                        immutable_types[immutable_work[end]] = 0;
                    }
                    return false;
                }
                if child >= USER_NAME && immutable_types[child] == 0 {
                    if end == len(immutable_work) {
                        immutable_work = resize_ids(immutable_work, end, end * 2);
                    }
                    immutable_types[child] = 1;
                    immutable_work[end] = child;
                    end = end + 1;
                }
                p = link[p];
            }
            if part == d {
                break;
            }
            part = link[part];
        }
        i = i + 1;
    }
    return true;
}

// Index publishing state by function name and allocate it only if any
// function stores a reference into a global.
fn mark_publisher(f: i64) {
    if len(publishes) == 0 {
        publishes = buf(len(items));
    }
    publishes[val[f]] = 1;
}

fn function_publishes(f: i64) -> bool {
    return len(publishes) != 0 && publishes[val[f]] != 0;
}

fn ensure_regions() {
    if len(region_of) == 0 {
        region_of = vec32(len(tag));
    }
}

fn record_call(n: i64, callee: i64) {
    let name = val[callee];
    let edge = call_count + 1;
    if edge == len(call_site) {
        let cap = len(call_site) * 2;
        call_site = resize_ids(call_site, edge, cap);
        prev_call = resize_ids(prev_call, edge, cap);
        caller = resize_ids(caller, edge, cap);
    }
    call_count = edge;
    call_site[edge] = n;
    caller[edge] = current_fn;
    prev_call[edge] = incoming[name];
    incoming[name] = edge;
    if pure_function(current_fn) {
        binding[current_fn] = binding[current_fn] + 1;
    }
    if region != 0 {
        region_of[n] = region;
    }
}

// Resolve pure callees before callers, independent of declaration order.
// No unchecked recursion may enter a specification via a pure expression.
fn check_pure_calls() {
    let queue = vec32(pure_count);
    var end = 0;
    var d = first_decl;
    while d != 0 {
        if pure_function(d) && binding[d] == 1 {
            queue[end] = d;
            end = end + 1;
        }
        d = link[d];
    }
    var i = 0;
    while i < end {
        var edge = incoming[val[queue[i]]];
        while edge != 0 {
            let f = caller[edge];
            if pure_function(f) {
                binding[f] = binding[f] - 1;
                if binding[f] == 1 {
                    queue[end] = f;
                    end = end + 1;
                }
            }
            edge = prev_call[edge];
        }
        i = i + 1;
    }
    if end != pure_count {
        var unresolved = 0;
        d = first_decl;
        while d != 0 {
            if pure_function(d) && binding[d] != 1 {
                // Prefer the source comparison over an incidental caller
                // that depends on the same recursive type.
                let t = ty[left[d]];
                if t >= USER_NAME && binding[items[t]] == d {
                    named_error(d, "equality requires a nonrecursive type: ", t);
                }
                if unresolved == 0 {
                    unresolved = d;
                }
            }
            d = link[d];
        }
        named_error(unresolved, "pure fn depends on a recursive call: ", val[unresolved]);
    }
    if has_equality && emit_code {
        plan_equality(queue);
    }
}

fn check_regions() {
    if len(publishes) == 0 {
        return;
    }
    var bad_site = 0;
    // Only named functions publish, and each enters the queue at most once.
    arena {
        let queue = vec32(next_name);
        var end = 0;
        var d = first_decl;
        while d != 0 {
            if tag[d] == D_FN && publishes[val[d]] != 0 {
                queue[end] = d;
                end = end + 1;
            }
            d = link[d];
        }
        var i = 0;
        while i < end && bad_site == 0 {
            var edge = incoming[val[queue[i]]];
            while edge != 0 {
                let site = call_site[edge];
                if len(region_of) != 0 && region_of[site] != 0 {
                    bad_site = site;
                    break;
                }
                let f = caller[edge];
                if f != 0 && publishes[val[f]] == 0 {
                    publishes[val[f]] = 1;
                    queue[end] = f;
                    end = end + 1;
                }
                edge = prev_call[edge];
            }
            i = i + 1;
        }
    }
    if bad_site != 0 {
        named_error(bad_site, "arena reference may escape via call to ", val[bad_site]);
    }
}

fn returns_constructor(f: i64) -> bool {
    return ty[f] >= USER_NAME && return_width[val[f]] != 0;
}

fn allocates(n: i64) -> bool {
    let d = binding[n];
    if tag[d] == D_FN {
        return allocations[val[d]] != 0 || (slot[n] == 0 && returns_constructor(d));
    }
    return val[n] != K_IF && slot[n] == 0;
}

// Only reference results can leak allocations into a caller that cannot
// publish globals. A direct constructor might need a slot at some sites
// but not others. Revisit such a function at most once if it also starts
// propagating allocations from another callee.
fn propagate_allocations(pending: vec32, count: i64) {
    var i = 0;
    var end = count;
    while i < end {
        let d = pending[i];
        var edge = incoming[val[d]];
        while edge != 0 {
            let f = caller[edge];
            if f != 0 && allocations[val[f]] == 0 && allocates(call_site[edge]) {
                allocations[val[f]] = 1;
                if ty[f] >= STR {
                    pending[end] = f;
                    end = end + 1;
                }
            }
            edge = prev_call[edge];
        }
        i = i + 1;
    }
}

var local_arenas: i64 = 0;

fn mark_slot(f: i64) -> i64 {
    local_arenas = local_arenas + 1;
    slot[f] = slot[f] + 1;
    return slot[f];
}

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

var allow_tail_calls: bool = false;
const SCOPE_ALLOC: i64 = 1;
const TAIL_BORROWS: i64 = 2;
const TAIL_CARRIES: i64 = 4;
const TAIL_ALLOC: i64 = 8;

// Only explicit arenas require a normal call and a reset after it returns.
// Inferred loop marks can be left behind when the frame is reused.
fn direct_tail_call(f: i64, call: i64) -> bool {
    return tag[call] == E_CALL && binding[call] == f && (
        len(region_of) == 0 || region_of[call] == 0
    );
}

// All tail jumps reuse the same mark. A parameter forwarded at one site
// may still carry an allocation made at another site.
fn tail_effect(f: i64, call: i64) -> i64 {
    var a = left[call];
    while a != 0 {
        if ty[a] >= STR && reference_owner(f, a, 0) != f {
            return TAIL_CARRIES;
        }
        a = link[a];
    }
    return TAIL_BORROWS;
}

fn scope_effects(f: i64, first: i64, loop: i64) -> i64 {
    var effects = 0;
    var n = first;
    while n != 0 {
        let k = tag[n];
        let a = left[n];
        if k == S_ARENA {
            // Explicit scopes already reclaim their own allocations.
            scope_effects(f, a, loop);
        } else if k == S_WHILE {
            region_of[n] = loop;
            let body = scope_effects(f, a, n) | scope_effects(f, right[n], n);
            if (body & SCOPE_ALLOC) != 0 && slot[n] == 0 {
                slot[n] = mark_slot(f);
                if (body & (TAIL_BORROWS | TAIL_CARRIES)) != 0 {
                    // The backedge reclaims a completed iteration. A tail
                    // jump skips that reset and uses the frame mark instead.
                    effects = effects | (body & ~SCOPE_ALLOC) | TAIL_ALLOC;
                }
            } else {
                slot[n] = 0;
                effects = effects | body;
            }
        } else if k == S_MATCH || k == E_MATCH {
            effects = effects | scope_effects(f, a, loop);
            let owner = reference_owner(f, a, loop);
            var result = f;
            var arm = right[n];
            while arm != 0 {
                set_parameter_owners(left[arm], owner);
                let body = right[arm];
                effects = effects | scope_effects(f, body, loop);
                if k == E_MATCH && ty[n] >= STR {
                    result = branch_owner(f, loop, result, reference_owner(f, body, loop));
                }
                arm = link[arm];
            }
            region_of[n] = result;
        } else if k > E_NAME {
            // Resolve child expressions before their enclosing alias or assignment.
            effects = effects | scope_effects(f, a, loop) | scope_effects(f, right[n], loop);
            if k == S_VAR && ty[n] >= STR {
                region_of[n] = variable_owner(f, n, loop);
            } else if k == S_LET && ty[n] >= STR {
                region_of[n] = reference_owner(f, a, loop);
            } else if k == S_SET && loop != 0 && tag[a] == E_NAME && ty[a] >= STR {
                retain_assignment(f, n, loop);
            } else if k == S_RETURN && allow_tail_calls && direct_tail_call(f, a) {
                effects = effects | tail_effect(f, a);
            } else if k == E_CALL && ty[n] >= STR && borrows_result(n) {
                // Only this walk has the complete lexical loop chain.
                // Tail jumps and returns must reuse the computed owner.
                var result = f;
                var arg = a;
                while arg != 0 {
                    if ty[arg] >= STR {
                        result = branch_owner(f, loop, result, reference_owner(f, arg, loop));
                    }
                    arg = link[arg];
                }
                region_of[n] = result;
            } else if k == E_CALL {
                if loop != 0 && tag[binding[n]] == D_FN && function_publishes(binding[n]) {
                    retain_through(loop, 0);
                }
                if ty[n] >= STR && allocates(n) {
                    effects = effects | SCOPE_ALLOC;
                }
            }
            if k == S_IF {
                effects = effects | scope_effects(f, extra[n], loop);
            }
        }
        n = link[n];
    }
    return effects;
}

// Entry needs a single mark even when both exits can rewind. A reference
// result can outlive the frame even if every tail jump borrows its inputs.
var tail_mark: i64 = 0;
var rewind_on_return: bool = false;

fn plan_scopes(f: i64, effect: i64) -> i64 {
    // Each pending postcondition must see its own original parameters.
    allow_tail_calls = effect == 0 && find_rule(f, S_ENSURES) == 0;
    tail_mark = 0;
    rewind_on_return = false;
    if scalar_only || allocations[val[f]] == 0 {
        return 0;
    }
    ensure_regions();
    set_parameter_owners(left[f], f);
    var first = right[f];
    let stream = extra[left[f]];
    if stream != 0 {
        // The caller opened the stream. Start after its storage is released.
        first = link[stream];
    }
    let effects = scope_effects(f, first, 0);
    if (effects & (SCOPE_ALLOC | TAIL_ALLOC)) == 0 || incoming[val[f]] == 0 || function_publishes(f) {
        return 0;
    }
    rewind_on_return = ty[f] < STR;
    if (effects & (TAIL_BORROWS | TAIL_CARRIES)) == TAIL_BORROWS {
        tail_mark = mark_slot(f);
        return tail_mark;
    }
    if rewind_on_return {
        return mark_slot(f);
    }
    return 0;
}
