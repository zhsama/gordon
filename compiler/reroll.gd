// Recover a loop from a run of repeated scalar assignments. Allow one
// literal to advance by a fixed modular stride and a single-argument leaf
// to wrap the expression. The rest of the AST must be identical.
var rerolled: i64 = 0;
var changing: i64 = 0;
var stride: i64 = 0;
var recurrence_input: i64 = 0;

fn recurrence(stmt: i64, dest: i64) -> i64 {
    if tag[stmt] != S_SET || !refers(left[stmt], dest) {
        return 0;
    }
    let e = right[stmt];
    if tag[e] != E_CALL {
        recurrence_input = dest;
        return e;
    }
    let f = binding[e];
    if tag[f] != D_FN || extra[f] != 0 || !refers(left[e], dest) || link[left[e]] != 0 {
        return 0;
    }
    let ret = right[f];
    if tag[ret] != S_RETURN || link[ret] != 0 {
        return 0;
    }
    recurrence_input = left[f];
    return left[ret];
}

fn same_step(a: i64, b: i64, input: i64, index: i64) -> bool {
    let k = tag[a];
    if k != tag[b] {
        return false;
    }
    if k == E_NAME {
        return binding[a] == input && binding[b] == recurrence_input;
    }
    if k == E_INT {
        if a == changing {
            return val[b] == val[a] + index * stride;
        }
        if val[a] == val[b] {
            return true;
        }
        if index != 1 || changing != 0 {
            return false;
        }
        changing = a;
        stride = val[b] - val[a];
        return true;
    }
    if val[a] != val[b] {
        return false;
    }
    if k == E_UNARY {
        return same_step(left[a], left[b], input, index);
    }
    return k == E_BINARY && same_step(left[a], left[b], input, index) && same_step(
        right[a],
        right[b],
        input,
        index
    );
}

fn emit_recurrence(expr: i64, input: i64, dest: i64, count: i64) {
    // Integer expression generation only needs RAX, RCX and RDX as scratch.
    // No calls, loads from mutable state, contracts or allocations can occur.
    let prior = registers[input];
    let saved = binding[changing];
    registers[input] = registers[dest];
    if changing != 0 {
        imm(DI, val[changing]);
        tag[changing] = E_NAME;
        binding[changing] = changing;
        registers[changing] = DI;
    }
    imm(SI, count);
    let body = offset;
    assign_value(dest, expr);
    registers[input] = prior;
    if changing != 0 {
        tag[changing] = E_INT;
        binding[changing] = saved;
        registers[changing] = 0;
        if fits32(stride) {
            immediate_op(0, DI, stride);
        } else {
            imm(CX, stride);
            pair(0x01, DI, CX);
        }
    }
    immediate_op(5, SI, 1);
    resolve(branch(CC_NE, 0), body);
    rerolled = rerolled + count;
}

fn reroll(first: i64) -> i64 {
    let d = binding[left[first]];
    if scalar_only || registers[d] == 0 || ty[d] != I64 || histogram_call != 0 {
        return first;
    }
    let expr = recurrence(first, d);
    if expr == 0 {
        return first;
    }
    let input = recurrence_input;
    changing = 0;
    var n = link[first];
    var count = 1;
    while n != 0 {
        let next = recurrence(n, d);
        if next == 0 || !same_step(expr, next, input, count) {
            break;
        }
        count = count + 1;
        n = link[n];
    }
    if count < 8 {
        return first;
    }
    emit_recurrence(expr, input, d, count);
    return n;
}

// Carry a shifted view of a masked recurrence alongside its normal value.
// SI and DI must survive the entire loop. Reject calls, loads and other
// expressions outside the integer emitter, even in the guard and step.
var shifted_loops: i64 = 0;

fn shifted_use(n: i64, dest: i64) -> i64 {
    if tag[n] == E_INT || (tag[n] == E_NAME && ty[n] == I64) {
        return 0;
    }
    if tag[n] != E_BINARY {
        return -1;
    }
    let a = left[n];
    let b = right[n];
    if val[n] == T_SHR && refers(a, dest) && tag[b] == E_INT {
        return n;
    }
    let x = shifted_use(a, dest);
    let y = shifted_use(b, dest);
    if x < 0 || y < 0 {
        return -1;
    }
    if x == 0 {
        return y;
    }
    return x;
}

fn masked_recurrence(loop: i64) -> bool {
    let update = right[loop];
    let dest = local_binding(left[update]);
    let expr = right[update];
    if scalar_only || tag[update] != S_SET || registers[dest] == 0 || tag[expr] != E_BINARY || val[
        expr
    ] != '&' || tag[right[expr]] != E_INT {
        return false;
    }
    let mask = val[right[expr]];
    if mask <= 0 || (mask & (mask + 1)) != 0 {
        return false;
    }
    let term = left[expr];
    var product = term;
    if tag[term] == E_BINARY && arithmetic_group(val[term]) >= 0 && (
        local_register(right[term]) != 0 || tag[right[term]] == E_INT
    ) {
        product = left[term];
    }
    if tag[product] != E_BINARY || val[product] != '*' || tag[right[product]] != E_INT {
        return false;
    }
    let shift = shifted_use(left[product], dest);
    if shift <= 0 || shifted_use(left[loop], 0) < 0 {
        return false;
    }
    let step = link[update];
    if step != 0 && (
        tag[step] != S_SET || link[step] != 0 || local_register(left[step]) == 0 || refers(
            left[step],
            dest
        ) || shifted_use(right[step], 0) < 0
    ) {
        return false;
    }
    let count = val[right[shift]] & 63;
    var pad = 0;
    while mask << pad >= 0 {
        pad = pad + 1;
    }
    if count == 0 || count + pad >= 64 {
        return false;
    }

    // The incoming value may be negative or wider than the mask. Its
    // arithmetic shift is total, including when the loop is skipped.
    generate(shift);
    mov(DI, AX);
    imm(SI, val[right[product]] << pad);
    let entry = branch(ALWAYS, 0);
    let body = offset;
    tag[shift] = E_NAME;
    binding[shift] = shift;
    registers[shift] = DI;
    generate(left[product]);
    tag[shift] = E_BINARY;
    binding[shift] = 0;
    registers[shift] = 0;
    multiply(SI);
    if term != product {
        let b = right[term];
        if tag[b] == E_INT {
            imm(CX, val[b] << pad);
        } else {
            mov(CX, local_register(b));
            append("\x48\xc1\xe1");
            byte(pad);
        }
        pair(arithmetic_group(val[term]) * 8 + 1, AX, CX);
    }
    // Left alignment distributes over wrapping add/sub and bitwise ops.
    // RAX now holds (term & mask) << pad. Both logical shifts can issue
    // independently because the masked result has a clear sign bit.
    mov(DI, AX);
    append("\x48\xc1\xef");
    byte(count + pad);
    unsigned_shift_ax(pad);
    save_value(dest, AX);
    if step != 0 {
        assign_value(binding[left[step]], right[step]);
    }
    resolve(entry, offset);
    resolve(condition(left[loop], true, 0), body);
    shifted_loops = shifted_loops + 1;
    return true;
}
