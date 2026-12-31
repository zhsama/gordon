// Fuse a single-use input with a total byte reduction. All payload uses
// must be in the reduction. Each iteration may read only its own byte,
// update private counters and carry a boolean across iterations.
var stream_loops: i64 = 0;

// The next statement consumes the result through normal expression lowering.
var stream_result: i64 = 0;

fn input_call(n: i64) -> bool {
    return tag[n] == E_CALL && (val[n] == B_READ || val[n] == B_STDIN);
}

fn stream_range(d: i64, start: i64, end: i64) -> bool {
    return zero_literal(start) && tag[end] == E_CALL && val[end] == B_LEN && refers(left[end], d);
}

// Only the entire expression of a statement may consume a stream here.
// A nested use can be conditional or be preceded by observable effects.
fn stream_query(stmt: i64) -> i64 {
    var expr = left[stmt];
    if tag[stmt] == S_EXPR && tag[expr] == E_CALL && val[expr] >= B_PRINT && val[expr] <= B_EPRINTLN {
        expr = left[expr];
    } else if tag[stmt] != S_LET && tag[stmt] != S_VAR && tag[stmt] != S_RETURN {
        return 0;
    }
    return if tag[expr] == E_QUANTIFIER { expr } else { 0 };
}

fn stream_plan(d: i64, first: i64) -> i64 {
    // No observable computation may move before completion of the input.
    var wrapper = first;
    while (tag[wrapper] == S_VAR || tag[wrapper] == S_LET) && (
        tag[left[wrapper]] == E_INT || tag[left[wrapper]] == E_BOOL
    ) {
        wrapper = link[wrapper];
    }
    let q = stream_query(wrapper);
    if q != 0 && payload_uses[d] == 1 && stream_range(d, left[q], right[q]) {
        let item = extra[q];
        if val[q] == K_COUNT_IF && refers(left[byte_comparison(item)], d) {
            return wrapper;
        }
        // A seed that could trap, allocate or observe len(d) must wait for EOF.
        if val[q] == K_FOLD_LEFT && tag[left[right[item]]] <= E_NAME && fold_source(item) == d {
            return wrapper;
        }
    }
    let loop = range_body(wrapper);
    if loop == 0 || tag[left[wrapper]] != E_BOOL || val[left[wrapper]] == 0 || extra[wrapper] != 0 {
        return 0;
    }
    let test = left[loop];
    let start = left[binding[left[test]]];
    let end = left[binding[right[test]]];
    if !stream_range(d, start, end) {
        return 0;
    }
    // Restarting the private index cannot affect a wrapping byte sum.
    let action = link[link[right[loop]]];
    if payload_uses[d] == 1 && link[action] == 0 && reduction_source(addend(action), val[loop]) == d {
        return wrapper;
    }
    if plan_masks(loop, true) == 0 || mask_data != d || payload_uses[d] == 255 || payload_uses[d] != mask_reads {
        return 0;
    }
    return wrapper;
}

// A single string parameter may receive a stream handle only if every
// call site constructs the input directly. Record both ends together so
// the ordinary string calling convention remains intact everywhere else.
fn plan_stream_parameter(f: i64) {
    let p = left[f];
    if link[p] != 0 || extra[f] != 0 {
        return;
    }
    let calls = incoming[val[f]];
    if calls == 0 {
        return;
    }
    var edge = calls;
    while edge != 0 {
        if !input_call(left[call_site[edge]]) {
            return;
        }
        edge = prev_call[edge];
    }
    let wrapper = stream_plan(p, right[f]);
    if wrapper == 0 {
        return;
    }
    extra[p] = wrapper;
    edge = calls;
    while edge != 0 {
        extra[left[call_site[edge]]] = wrapper;
        edge = prev_call[edge];
    }
}

fn open_stream(call: i64) {
    if val[call] == B_READ {
        generate(left[call]);
        mov(DI, AX);
        runtime_call(RT_STREAM_FILE);
    } else {
        runtime_call(RT_STREAM_STDIN);
    }
}

// Keep packet handling out of programs that only read paths, including
// reductions called exclusively with read_file results.
fn stream_next(d: i64) -> i64 {
    if tag[d] == D_PARAM {
        var edge = incoming[val[current_fn]];
        while edge != 0 {
            if val[left[call_site[edge]]] == B_STDIN {
                return RT_STREAM_NEXT;
            }
            edge = prev_call[edge];
        }
    } else if val[d] == B_STDIN {
        return RT_STREAM_NEXT;
    }
    return RT_STREAM_READ;
}

// Length-only reads still have to consume every record and observe errors.
fn drain_input(call: i64) {
    open_stream(call);
    let refill = offset;
    mov(DI, AX);
    runtime_call(stream_next(call));
    resolve(branch(CC_NE, 0), refill);
}

fn stream_reduction(d: i64) -> i64 {
    let call = left[d];
    if scalar_only || !input_call(call) {
        return d;
    }
    if payload_uses[d] == 0 {
        drain_input(call);
        save_value(d, AX);
        keep_register(d);
        return link[d];
    }
    let wrapper = stream_plan(d, link[d]);
    if wrapper == 0 {
        return d;
    }
    open_stream(call);
    save_value(d, AX);
    return stream_body(d, link[d], wrapper);
}

fn stream_body(d: i64, first: i64, wrapper: i64) -> i64 {
    keep_register(d);
    var local = first;
    while local != wrapper {
        assign_value(local, left[local]);
        keep_register(local);
        local = link[local];
    }
    let q = stream_query(wrapper);
    // A fold carries its declared accumulator through refills. A count
    // returns a fresh partial value for each chunk, so keep a separate total.
    let count = q != 0 && val[q] == K_COUNT_IF;
    if count {
        imm(AX, 0);
        push(AX);
    } else if q != 0 {
        let acc = right[extra[q]];
        assign_value(acc, left[acc]);
    }
    // Start with the first chunk or a complete string. The refill returns
    // the next chunk or the final length header with ZF set. Saving it
    // uses only MOV, including when the binding lives on the stack.
    let body = offset;
    if q == 0 {
        generate_block(right[wrapper]);
    } else {
        generate_quantifier(q, false);
        if count {
            memory(0x01, AX, SP, 0);
        }
    }
    read_value(d, DI);
    runtime_call(stream_next(if tag[d] == S_LET { left[d] } else { d }));
    save_value(d, AX);
    resolve(branch(CC_NE, 0), body);
    stream_loops = stream_loops + 1;
    if q != 0 {
        // The private upper bound is dead at EOF. Reuse its slot across
        // the frame mark and any caller saves for the consuming statement.
        if count {
            pop(AX);
        } else {
            read_value(right[extra[q]], AX);
        }
        save_value(q, AX);
        stream_result = q;
        return wrapper;
    }
    return link[wrapper];
}
