// Each function heads a list of constructor calls, returned temporaries and
// immutable bindings whose uses can be checked after region inference.
// Keep candidate value links contiguous by edge index instead of dirtying
// a node-indexed table across sparse functions.
var value_head: vec32 = vec32(0);
var value_node: vec32 = vec32(0);
var value_prev: vec32 = vec32(0);
var value_count: i64 = 0;
var return_width: vec32 = vec32(0);
var destination: vec32 = vec32(0);
var stack_values: i64 = 0;
var stack_arrays: i64 = 0;
var array_borrows: buf = buf(0);
const LOCAL_WORDS: i64 = 32;
const LOCAL_ARRAY_BYTES: i64 = (LOCAL_WORDS - 1) * 8;

fn init_values() {
    if !scalar_only && len(value_head) == 0 {
        value_head = vec32(len(items));
        return_width = vec32(len(items));
        destination = vec32(len(items));
    }
}

fn remember_value(f: i64, n: i64) {
    if f != 0 && !scalar_only && !proof_clause {
        let edge = value_count + 1;
        if edge >= len(value_node) {
            if len(value_node) == 0 {
                value_node = vec32(256);
                value_prev = vec32(256);
            } else {
                let cap = len(value_node) * 2;
                value_node = resize_ids(value_node, edge, cap);
                value_prev = resize_ids(value_prev, edge, cap);
            }
        }
        value_count = edge;
        let id = val[f];
        value_node[edge] = n;
        value_prev[edge] = value_head[id];
        value_head[id] = edge;
    }
}

fn remember_array(f: i64, d: i64) {
    if scalar_only {
        return;
    }
    init_values();
    if len(array_borrows) == 0 {
        array_borrows = buf(len(local_ids));
    }
    remember_value(f, d);
}

// Keep the full payload use count for flag packing and periodic fills.
// A borrowed array can be mutated, but cannot outlive this activation.
fn borrow_array(n: i64) {
    if proof_clause {
        // The flag pass scans all nodes, including detached proof expressions.
        // E_NAME has no frame slot of its own, so mark erased reads here.
        if tag[n] == E_NAME && ty[n] == BUF {
            slot[n] = 1;
        }
        return;
    }
    if len(array_borrows) != 0 && tag[n] == E_NAME {
        let d = binding[n];
        if tag[d] == S_LET {
            let local = binding[d];
            if array_borrows[local] != 255 {
                array_borrows[local] = array_borrows[local] + 1;
            }
        }
    }
}

fn local_array_size(d: i64) -> i64 {
    if payload_uses[d] == 255 || payload_uses[d] != array_borrows[binding[d]] || packed_flags(d) {
        return 0;
    }
    let length = left[left[d]];
    let unit = element_size(ty[d]);
    if tag[length] != E_INT || val[length] < 0 || val[length] > LOCAL_ARRAY_BYTES / unit {
        return 0;
    }
    return 1 + (val[length] * unit + 7) / 8;
}

fn consume_fields(f: i64, n: i64) {
    if tag[n] == E_NAME {
        count_payload_use(binding[n], -1);
    } else if tag[n] == E_CALL {
        remember_value(f, n);
    }
}

fn is_constructor(n: i64) -> bool {
    let k = tag[binding[n]];
    return tag[n] == E_CALL && (k == D_STRUCT || k == D_VARIANT);
}

fn constructor_width(n: i64) -> i64 {
    return list_size(left[n]) + bit(tag[binding[n]] == D_VARIANT);
}

// Only direct constructors write into a caller's slot. A different return
// path can still return a heap reference or an argument unchanged.
fn record_return(f: i64, n: i64) {
    if !scalar_only && is_constructor(n) && measure_rule(f) == 0 {
        let size = constructor_width(n);
        // A direct result allocates only at sites without a caller slot.
        if size != 0 {
            allocations[val[f]] = allocations[val[f]] - 1;
        }
        if size > return_width[val[f]] {
            return_width[val[f]] = size;
        }
    }
}

// After region effects reach a fixed point, a call with a scalar or void
// result and no global publication cannot retain its arguments. A tail call
// to the same function may reuse this frame before consuming the arguments.
fn has_borrowable_param(f: i64) -> bool {
    var p = left[f];
    while p != 0 {
        if ty[p] >= USER_NAME || array_type(ty[p]) {
            return true;
        }
        p = link[p];
    }
    return false;
}

fn discount_borrowed_calls() {
    var f = first_decl;
    while f != 0 {
        if tag[f] == D_FN && ty[f] < STR && !function_publishes(f) && has_borrowable_param(f) {
            var edge = incoming[val[f]];
            while edge != 0 {
                if caller[edge] != f {
                    var a = left[call_site[edge]];
                    while a != 0 {
                        if ty[a] >= USER_NAME {
                            consume_fields(caller[edge], a);
                        } else if array_type(ty[a]) {
                            borrow_array(a);
                        }
                        a = link[a];
                    }
                }
                edge = prev_call[edge];
            }
        }
        f = link[f];
    }
}

fn extend_frame(f: i64, width: i64) -> i64 {
    let id = val[f];
    frame_sizes[id] = frame_sizes[id] + width;
    return frame_sizes[id];
}

fn place_local_values(f: i64) {
    // Bound the extra frame space even in deeply recursive functions.
    var remaining = LOCAL_WORDS;
    var edge = value_head[val[f]];
    while edge != 0 && remaining > 0 {
        let d = value_node[edge];
        var init = d;
        if tag[d] == S_LET {
            init = left[d];
            if ty[d] >= USER_NAME && payload_uses[d] != 0 {
                edge = value_prev[edge];
                continue;
            }
        }
        let callee = binding[init];
        var width = 0;
        if array_type(ty[d]) {
            width = local_array_size(d);
        } else if is_constructor(init) {
            width = constructor_width(init);
        } else if tag[callee] == D_FN {
            width = return_width[val[callee]];
        }
        if width > 0 && width <= remaining {
            slot[init] = extend_frame(f, width);
            remaining = remaining - width;
            if tag[callee] == D_FN && destination[val[callee]] == 0 {
                destination[val[callee]] = extend_frame(callee, 1);
            }
        }
        edge = value_prev[edge];
    }
}

fn result_destination(f: i64) -> i64 {
    if len(destination) != 0 {
        return destination[val[f]];
    }
    return 0;
}
