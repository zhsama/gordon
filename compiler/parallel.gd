// Outlined ranges share immutable captures. Every array access must be to
// element i itself, including reads. This also covers identical arguments:
// aliases share a length and element width, and arrays have no offset views.
var parallel_workers: i64 = 1;
var parallel_worker: bool = false;
var parallel_loops: i64 = 0;
var parallel_reductions: i64 = 0;
var parallel_queue: vec32 = vec32(0);
var parallel_first: vec32 = vec32(0);
var parallel_limit: vec32 = vec32(0);
var parallel_grain: vec32 = vec32(0);
var parallel_dest: vec32 = vec32(0);
var parallel_op: buf = buf(0);
var parallel_capture: vec32 = vec32(0);
var parallel_end: i64 = 0;
var parallel_budget: i64 = 0;
var parallel_writes: bool = false;

fn worker_count(s: str) -> i64 {
    var value = 0;
    var i = 0;
    while i < len(s) {
        let digit = s[i] - '0';
        value = value * 10 + digit;
        if digit < 0 || digit > 9 || value > 64 {
            fail(0, "--workers expects an ASCII decimal integer in 1..64");
        }
        i = i + 1;
    }
    if value == 0 {
        fail(0, "--workers expects an ASCII decimal integer in 1..64");
    }
    return value;
}

fn parallel_sequence(d: i64) -> bool {
    return array_type(ty[d]) || ty[d] == STR;
}

fn parallel_identity(n: i64) -> i64 {
    let op = parallel_op[n];
    return if op == '*' { 1 } else if op == '&' { -1 } else { 0 };
}

fn parallel_read(n: i64, d: i64) -> bool {
    if !immutable_local(d) && tag[d] != S_VAR {
        return false;
    }
    if binding[d] == 0 || d == parallel_dest[n] || packed_flags(d) {
        return false;
    }
    // Bindings are numbered in scope order. The range item is the first
    // private local. All earlier locals must be copied from the caller.
    if binding[d] >= binding[val[n]] {
        return true;
    }
    var j = parallel_first[n];
    while j < parallel_end {
        if parallel_capture[j] == d {
            return true;
        }
        j = j + 1;
    }
    if j - parallel_first[n] == 32 {
        return false;
    }
    parallel_capture[j] = d;
    parallel_end = j + 1;
    return true;
}

fn parallel_index(n: i64, x: i64) -> bool {
    let a = left[x];
    return tag[a] == E_NAME && parallel_sequence(binding[a]) && refers(right[x], val[n]) && parallel_read(
        n,
        binding[a]
    );
}

fn parallel_expr(n: i64, x: i64) -> bool {
    parallel_budget = parallel_budget - 1;
    if parallel_budget < 0 || !scalar_type(ty[x]) {
        return false;
    }
    let k = tag[x];
    let a = left[x];
    let id = val[x];
    if k == E_NAME {
        return parallel_read(n, binding[x]);
    }
    if k == E_INDEX {
        return parallel_index(n, x);
    }
    if k == E_UNARY {
        return parallel_expr(n, a);
    }
    if k == E_BINARY {
        let b = right[x];
        if (id == '/' || id == '%') && ty[a] != F64 && (tag[b] != E_INT || val[b] <= 0) {
            return false;
        }
        return parallel_expr(n, a) && parallel_expr(n, b);
    }
    if k == E_CALL {
        if id == B_LEN {
            return tag[a] == E_NAME && parallel_sequence(binding[a]) && parallel_read(n, binding[a]);
        }
        if id != K_IF && !word_type(id) && !fit_test(id) && !bit_intrinsic(id) && (
            !float_intrinsic(id) || id == B_TO_I64
        ) {
            return false;
        }
        var arg_id = a;
        while arg_id != 0 {
            if !parallel_expr(n, arg_id) {
                return false;
            }
            arg_id = link[arg_id];
        }
        return true;
    }
    return k == E_INT || k == E_FLOAT || k == E_BOOL;
}

// Each use of the accumulator must be the single direct operand of an
// update. A prior capture would let a partial result escape its slice.
fn parallel_update(n: i64, d: i64, expr: i64) -> bool {
    if !word_type(ty[d]) || tag[expr] != E_BINARY {
        return false;
    }
    var op = val[expr];
    var term = sum_term(expr, d);
    if term != 0 {
        // Subtracting an independent term contributes its modular negation.
        op = '+';
    } else if op == '^' || op == '&' || op == '|' || op == '*' {
        if refers(left[expr], d) {
            term = right[expr];
        } else if refers(right[expr], d) {
            term = left[expr];
        }
    }
    if term == 0 {
        return false;
    }
    if parallel_dest[n] == 0 {
        var j = parallel_first[n];
        while j < parallel_end {
            if parallel_capture[j] == d {
                return false;
            }
            j = j + 1;
        }
        parallel_dest[n] = d;
        parallel_op[n] = op;
    }
    return d == parallel_dest[n] && op == parallel_op[n] && parallel_expr(n, term);
}

fn parallel_block(n: i64, first: i64) -> bool {
    var s = first;
    while s != 0 {
        let k = tag[s];
        let a = left[s];
        if k == S_SET {
            if tag[a] == E_INDEX {
                if !parallel_index(n, a) {
                    return false;
                }
                parallel_writes = true;
            } else if tag[a] != E_NAME || tag[binding[a]] != S_VAR {
                return false;
            } else if binding[binding[a]] < binding[val[n]] {
                if !parallel_update(n, binding[a], right[s]) {
                    return false;
                }
                s = link[s];
                continue;
            }
            if !parallel_expr(n, right[s]) {
                return false;
            }
        } else if k == S_LET || k == S_VAR {
            if !parallel_expr(n, a) {
                return false;
            }
        } else if k == S_IF || k == S_WHILE {
            if k == S_WHILE {
                if val[s] == 0 || extra[s] != 0 || slot[s] != 0 {
                    return false;
                }
                parallel_grain[n] = 256;
            }
            if !parallel_expr(n, a) || !parallel_block(n, right[s]) || !parallel_block(n, extra[s]) {
                return false;
            }
        } else if k != S_GHOST_ASSERT && k != S_GHOST_LET {
            return false;
        }
        s = link[s];
    }
    return true;
}

fn plan_parallel(n: i64) -> bool {
    if parallel_workers <= 1 || parallel_worker || scalar_only || val[n] == 0 || extra[n] != 0 || slot[
        n
    ] != 0 {
        return false;
    }
    if len(parallel_queue) == 0 {
        parallel_queue = vec32(nodes + 1);
        parallel_first = vec32(nodes + 1);
        parallel_limit = vec32(nodes + 1);
        parallel_grain = vec32(nodes + 1);
        parallel_dest = vec32(nodes + 1);
        parallel_op = buf(nodes + 1);
        parallel_capture = vec32(nodes + 1);
    }
    if parallel_grain[n] != 0 {
        return true;
    }
    // An exact closed form is cheaper than starting even one worker.
    if matches_series(n) {
        return false;
    }
    parallel_first[n] = parallel_end;
    parallel_grain[n] = 16384;
    parallel_budget = 512;
    parallel_writes = false;
    // Skip the synthetic item and cursor increment inserted by range.gd.
    if !parallel_block(n, link[link[val[n]]]) || (!parallel_writes && parallel_dest[n] == 0) {
        parallel_end = parallel_first[n];
        parallel_grain[n] = 0;
        parallel_dest[n] = 0;
        parallel_op[n] = 0;
        return false;
    }
    parallel_limit[n] = parallel_end;
    parallel_queue[parallel_loops] = n;
    parallel_loops = parallel_loops + 1;
    if parallel_dest[n] != 0 {
        parallel_reductions = parallel_reductions + 1;
    }
    return true;
}
