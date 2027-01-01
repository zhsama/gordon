// Bounded quantifiers use signed, half-open ranges. The binder is only
// visible in the predicate. Capturing both endpoints once also avoids
// computing a range length that might overflow an i64.
var quantifier_depth: i64 = 0;

fn parse_quantifier(at: i64, kind: i64) -> i64 {
    expect('(');
    let where = position;
    let name = local_name();
    if !take(K_IN) {
        fail(position, "expected 'in' after the bound variable");
    }
    let low = expression(1);
    if !take(T_RANGE) {
        fail(position, "expected '..' in a quantified range");
    }
    let high = expression(1);
    expect(',');
    var accumulator = 0;
    if kind == K_FOLD_LEFT {
        let place = position;
        let id = local_name();
        expect('=');
        let seed = expression(1);
        expect(',');
        accumulator = make(S_LET, place, id, seed, 0, 0);
    }
    let predicate = expression(1);
    expect(')');
    let item = make(S_LET, where, name, predicate, accumulator, 0);
    ty[item] = I64;
    return make(E_QUANTIFIER, at, kind, low, high, item);
}

fn check_quantifier(n: i64, expected: i64) -> i64 {
    if current_fn == 0 {
        bad(n, "quantified expressions require a function scope");
    }
    let item = extra[n];
    if val[item] == RESULT_ID {
        bad(item, "result cannot be a bound variable");
    }
    quantifier_depth = quantifier_depth + 1;
    check_expr(left[n], I64);
    require_type(left[n], I64);
    check_expr(right[n], I64);
    require_type(right[n], I64);
    // Both binders are in scope only in the step expression.
    let accumulator = right[item];
    if accumulator != 0 {
        if val[accumulator] == RESULT_ID {
            bad(accumulator, "result cannot be a bound variable");
        }
        let hint = if scalar_type(expected) { expected } else { 0 };
        let t = argument_type(left[accumulator], hint);
        if !scalar_type(t) {
            bad(left[accumulator], "fold_left seed must be i64, u64, f64 or bool");
        }
        ty[accumulator] = t;
    }
    let mark = active;
    if !proof_clause {
        reserve(n);
        // A fold reads its private limit just like a lowered range. Without
        // a register candidate even a small closed-form sum needs a frame.
        if accumulator != 0 && !scalar_only {
            let idx = next_local();
            local_ids[idx] = n;
            frequency[idx] = 1;
        }
    }
    introduce(item);
    var step_type = BOOL;
    if accumulator != 0 {
        introduce(accumulator);
        step_type = ty[accumulator];
    }
    loops = loops + 1;
    check_expr(left[item], step_type);
    require_type(left[item], step_type);
    loops = loops - 1;
    leave_scope(mark);
    quantifier_depth = quantifier_depth - 1;
    if val[n] == K_COUNT_IF {
        return I64;
    }
    return step_type;
}

fn fold_source(item: i64) -> i64 {
    let step = left[item];
    if val[step] != '+' {
        return 0;
    }
    var term = sum_term(step, right[item]);
    // Reinterpreting a signed element preserves its contribution modulo 2^64.
    if tag[term] == E_CALL && val[term] == U64 {
        term = left[term];
    }
    return reduction_source(term, item);
}

fn byte_key(pred: i64) -> i64 {
    return if tag[left[pred]] == E_INDEX { right[pred] } else { left[pred] };
}

// A single pure byte comparison has no side effects. The prefix is
// taken only when every indexed load in that prefix is in bounds.
fn byte_comparison(item: i64) -> i64 {
    let pred = left[item];
    if scalar_only {
        return 0;
    }
    let access = byte_access(pred, item);
    if access == 0 || !refers(right[access], item) || tag[other_operand(pred, access)] == E_INDEX {
        return 0;
    }
    return access;
}

fn other_operand(pred: i64, access: i64) -> i64 {
    if left[pred] == access {
        return right[pred];
    }
    return left[pred];
}

// Evaluate both bounds before using these shortcuts. A folded predicate
// equal to the empty result cannot change it, regardless of the range.
fn identity_quantifier(n: i64) -> bool {
    let k = val[n];
    let pred = left[extra[n]];
    return k != K_FOLD_LEFT && tag[pred] == E_BOOL && val[pred] == bit(k == K_FORALL);
}

fn counts_entire_range(n: i64) -> bool {
    let pred = left[extra[n]];
    return val[n] == K_COUNT_IF && tag[pred] == E_BOOL && val[pred] != 0;
}

fn generate_count(n: i64, item: i64) {
    if counts_entire_range(n) {
        // SUB sets signed comparison flags even if the difference wraps.
        // The count limit is stack-resident, so its assignment leaves it in RAX.
        imm(DX, 0);
        read_value(item, CX);
        pair(0x29, AX, CX);
        cmov_ax(DX, CC_GT);
        mov(AX, DX);
        return;
    }
    let pred = left[item];
    let access = byte_comparison(item);
    if access == 0 {
        imm(AX, 0);
    } else {
        save_volatile();
        read_value(binding[left[access]], DI);
        read_value(item, SI);
        read_value(n, DX);
        atom(other_operand(pred, access), CX);
        imm(8, bit(val[pred] == T_NE));
        byte(0xe8);
        runtime_ref(RT_BYTE_MATCHES);
        restore_volatile();
        save_value(item, SI);
        vector_loops = vector_loops + 1;
    }
    // A nested predicate may need all scratch registers. Its boolean
    // result is normalized so adding it is a conditional increment.
    push(AX);
    let test = offset;
    read_value(item, AX);
    read_value(n, CX);
    pair(0x39, AX, CX);
    let done = branch(CC_GE, 0);
    generate(pred);
    memory(0x01, AX, SP, 0);
    read_value(item, AX);
    immediate_op(0, AX, 1);
    save_value(item, AX);
    resolve(branch(ALWAYS, 0), test);
    resolve(done, offset);
    pop(AX);
}

fn bound_register(d: i64, scratch: i64) -> i64 {
    if registers[d] != 0 {
        return registers[d];
    }
    read_value(d, scratch);
    return scratch;
}

fn generate_quantifier(n: i64, seed_fold: bool) {
    if n == stream_result {
        stream_result = 0;
        read_value(n, AX);
        return;
    }
    let item = extra[n];
    let witness = val[n] == K_EXISTS;
    assign_value(item, left[n]);
    assign_value(n, right[n]);
    if identity_quantifier(n) {
        imm(AX, bit(val[n] == K_FORALL));
        return;
    }
    if val[n] == K_COUNT_IF {
        generate_count(n, item);
        return;
    }
    let accumulator = right[item];
    var hit = 0;
    if accumulator != 0 {
        if seed_fold {
            assign_value(accumulator, left[accumulator]);
        }
        if !scalar_only {
            if emit_series(n) || select_index(item, n, accumulator, left[item], 0, false) {
                read_value(accumulator, AX);
                return;
            }
            let data = fold_source(item);
            if data != 0 {
                read_value(n, DX);
                emit_reduction(data, item, accumulator, 0, 0, 0);
            }
        }
    } else {
        if word_pair(left[item], item) {
            scan_words(left[item], item, item, n, witness);
        } else {
            hit = scan_bytes(left[item], item, item, n, witness, false);
        }
    }
    let entry = branch(ALWAYS, 0);
    let body = offset;
    var found = 0;
    if accumulator != 0 {
        assign_value(accumulator, left[item]);
    } else {
        found = condition(left[item], witness, hit);
    }
    let cursor = bound_register(item, AX);
    immediate_op(0, cursor, 1);
    save_value(item, cursor);
    resolve(entry, offset);
    let index = bound_register(item, AX);
    pair(0x39, index, bound_register(n, CX));
    resolve(branch(CC_LT, 0), body);
    if accumulator != 0 {
        read_value(accumulator, AX);
        return;
    }
    imm(AX, bit(!witness));
    let done = branch(ALWAYS, 0);
    resolve(found, offset);
    imm(AX, bit(witness));
    resolve(done, offset);
}
