// LEA computes a wrapping sum without modifying the flags from a comparison.
// Restrict speculative evaluation to register reads and non-trapping arithmetic.

// Return k >= 0 when value == 2^k, or -1 otherwise.
fn pow2_shift(value: i64) -> i64 {
    if value <= 0 || (value & (value - 1)) != 0 {
        return -1;
    }
    var shift = 0;
    var v = value;
    while v > 1 {
        v = v >> 1;
        shift = shift + 1;
    }
    return shift;
}

// Masking off exactly the sign extension of a constant right shift leaves
// a logical shift. Return the inner shift node so callers read its source
// and shift count directly without non-reentrant global state.
fn logical_shift_side(shifted: i64, mask: i64) -> i64 {
    if tag[mask] == E_INT && tag[shifted] == E_BINARY && val[shifted] == T_SHR && tag[
        right[shifted]
    ] == E_INT {
        let count = val[right[shifted]] & 63;
        if count != 0 && val[mask] == (1 << (64 - count)) - 1 {
            return shifted;
        }
    }
    return 0;
}

fn logical_shift_node(a: i64, b: i64) -> i64 {
    let shifted = logical_shift_side(a, b);
    if shifted != 0 {
        return shifted;
    }
    return logical_shift_side(b, a);
}

// Emit a word-typed binary op with a 32-bit immediate right operand into dest.
fn emit_const_binary(op: i64, group: i64, a: i64, b: i64, dest: i64) {
    if group >= 0 {
        generate_into(a, dest);
        immediate_op(group, dest, val[b]);
        return;
    }
    if op == T_SHL || op == T_SHR {
        if !scalar_only && op == T_SHL && (val[b] & 63) == 1 && local_register(a) != 0 {
            let reg = local_register(a);
            add_regs(dest, reg, reg, 0);
            return;
        }
        generate_into(a, dest);
        shift_into(dest, if ty[a] == U64 && op == T_SHR { ASM_LSR } else { op }, val[b], true);
        return;
    }
    let reg = local_register(a);
    let sh = if scalar_only { -1 } else { pow2_shift(val[b]) };
    if sh == 0 {
        generate_into(a, dest);
        return;
    }
    if sh == 1 && reg != 0 {
        add_regs(dest, reg, reg, 0);
        return;
    }
    // Shift in place when a is already in dest or freshly computed there;
    // keep 1-uop IMUL when copying from a distinct register to avoid mov+shl.
    if sh > 0 && (reg == 0 || reg == dest) {
        if reg == 0 {
            generate_into(a, dest);
        }
        shift_into(dest, T_SHL, sh, true);
        return;
    }
    if reg == 0 {
        generate_into(a, dest);
    }
    times_const(dest, if reg != 0 { reg } else { dest }, val[b]);
}

// Stateless scale/register decoders for single-instruction scaled LEA.
fn scaled_scale(n: i64) -> i64 {
    if tag[n] != E_BINARY {
        return 0;
    }
    let op = val[n];
    var r = left[n];
    var c = right[n];
    if op == '*' && tag[r] == E_INT && !scalar_only {
        r = right[n];
        c = left[n];
    }
    if tag[c] != E_INT || local_register(r) == 0 {
        return 0;
    }
    let k = val[c];
    if op == '*' && k == 2 {
        return 2;
    }
    if scalar_only {
        return 0;
    }
    if op == '*' && (k == 4 || k == 8) {
        return k;
    }
    if op == T_SHL {
        let sh = k & 63;
        if sh >= 1 && sh <= 3 {
            return 1 << sh;
        }
    }
    return 0;
}

fn scaled_register(n: i64) -> i64 {
    if val[n] == '*' && tag[left[n]] == E_INT {
        return local_register(right[n]);
    }
    return local_register(left[n]);
}

fn simple_sum(a: i64, b: i64) -> bool {
    if tag[b] == E_INT && fits32(val[b]) {
        return local_register(a) != 0 || scaled_scale(a) != 0;
    }
    if !scalar_only && tag[a] == E_INT && fits32(val[a]) {
        return local_register(b) != 0 || scaled_scale(b) != 0;
    }
    if local_register(a) != 0 {
        return local_register(b) != 0 || (!scalar_only && scaled_scale(b) != 0);
    }
    return !scalar_only && local_register(b) != 0 && scaled_scale(a) != 0;
}

fn emit_sum(a: i64, b: i64, dest: i64) {
    var x = a;
    var y = b;
    if tag[x] == E_INT {
        x = b;
        y = a;
    }
    let src = local_register(x);
    if tag[y] == E_INT {
        if src != 0 {
            memory(0x8d, dest, src, val[y]);
        } else {
            scaled_regs(dest, -1, scaled_register(x), scaled_scale(x), val[y]);
        }
        return;
    }
    let rhs = local_register(y);
    if src != 0 && rhs != 0 {
        add_regs(dest, src, rhs, 0);
    } else if src != 0 {
        scaled_regs(dest, src, scaled_register(y), scaled_scale(y), 0);
    } else {
        scaled_regs(dest, rhs, scaled_register(x), scaled_scale(x), 0);
    }
}

fn selectable(n: i64) -> bool {
    if tag[n] != S_SET || local_register(left[n]) == 0 {
        return false;
    }
    let e = right[n];
    if local_register(e) != 0 {
        return true;
    }
    return ty[e] == I64 && tag[e] == E_BINARY && val[e] == '+' && simple_sum(left[e], right[e]);
}

// Use the original register for both addresses when a selection immediately
// follows "var p = i * stride + bias". A later statement could have changed
// either p or i. The checked indices and the addresses wrap at the same width.
fn scaled_selection(stmt: i64, test: i64, update: i64) -> bool {
    let d = local_binding(left[update]);
    if scalar_only || tag[d] != S_VAR || link[d] != stmt {
        return false;
    }
    let step = addend(update);
    if tag[step] != E_INT {
        return false;
    }
    var current = left[test];
    if reduction_source(current, d) == 0 {
        current = right[test];
    }
    let data = reduction_source(current, d);
    let other = other_operand(test, current);
    if data == 0 || registers[data] == 0 || packed_flags(data) || ty[current] != I64 {
        return false;
    }
    if tag[other] != E_INDEX || !refers(left[other], data) || !same_local_value(
        right[other],
        right[update]
    ) {
        return false;
    }
    var product = left[d];
    var bias = 0;
    if tag[product] == E_BINARY && val[product] == '+' && tag[right[product]] == E_INT {
        bias = val[right[product]];
        product = left[product];
    }
    if tag[product] != E_BINARY || val[product] != '*' || tag[right[product]] != E_INT {
        return false;
    }
    let src = local_register(left[product]);
    let stride = val[right[product]];
    let width = storage_width(ty[data]);
    let scale = stride * width;
    let disp = 8 + width * bias;
    let next_disp = disp + width * val[step];
    if src == 0 || stride < 2 || stride > 8 || scale > 8 || (scale & (scale - 1)) != 0 {
        return false;
    }
    if !fits8(disp) || !fits8(next_disp) {
        return false;
    }

    let base = registers[data];
    let index = registers[d];
    memory(0x8d, DX, index, val[step]);
    // A forward step within one aligned group cannot wrap past UINT64_MAX.
    // Across groups, p can be negative even when p + step is in bounds.
    let first = current == left[test];
    if val[step] >= 0 && (bias & (stride - 1)) + val[step] < stride {
        proven_indices = proven_indices + 1;
        check_index(other, base, DX);
    } else {
        check_index(left[test], base, if first { index } else { DX });
        check_index(right[test], base, if first { DX } else { index });
    }
    let op = if width == 1 { 0xb6 } else { 0x8b };
    index_opcode(op, AX, base, src, width);
    index_address(AX, base, src, scale, if first { disp } else { next_disp });
    index_opcode(op, CX, base, src, width);
    index_address(CX, base, src, scale, if first { next_disp } else { disp });
    pair(0x39, AX, CX);
    return true;
}

fn select_updates(stmt: i64) -> bool {
    let c = left[stmt];
    let first = right[stmt];
    let dest = local_register(left[first]);
    if tag[c] != E_BINARY || tag[first] != S_SET || dest == 0 {
        return false;
    }
    let second = link[first];
    if second != 0 && (link[second] != 0 || !selectable(second)) {
        return false;
    }
    var test = c;
    if val[c] == T_AND {
        test = right[c];
    }
    var saved = -1;
    if !selectable(first) {
        saved = comparison_register(test, right[first]);
        // A conditional move into a comparison input can serialize a reduction.
        if saved < 0 || !avoids_register(test, dest) {
            return false;
        }
    }
    var cc = logical_flags(c);
    var skip = 0;
    if cc == 0 {
        if tag[test] != E_BINARY || compare_code(val[test]) == 0 {
            return false;
        }
        if c != test {
            skip = condition(left[c], false, 0);
        }
        if saved < 0 && scaled_selection(stmt, test, first) {
            saved = DX;
            cc = compare_code(val[test]);
        } else {
            cc = compare(test);
        }
    }
    var n = first;
    while n != 0 {
        let e = right[n];
        var src = local_register(e);
        if n == first && saved >= 0 {
            src = saved;
        } else if src == 0 {
            emit_sum(left[e], right[e], AX);
        } else if scalar_only {
            mov(AX, src);
            src = AX;
        }
        cmov(local_register(left[n]), src, cc);
        n = link[n];
    }
    resolve(skip, offset);
    return true;
}

// A repeated expression may have trapped on its first evaluation. Reuse it
// only on an edge where that evaluation completed and nothing has changed.
fn same_local_value(a: i64, b: i64) -> bool {
    let k = tag[a];
    if k != tag[b] || val[a] != val[b] {
        return false;
    }
    if k == E_NAME {
        return binding[a] == binding[b] && tag[binding[a]] != D_GLOBAL;
    }
    if k == E_INT {
        return true;
    }
    if k != E_BINARY && k != E_INDEX {
        return false;
    }
    return same_local_value(left[a], left[b]) && same_local_value(right[a], right[b]);
}

// Return -1 when the value is unavailable. Zero denotes a live RAX.
// Only the right operand could have changed an earlier read through an alias.
fn comparison_register(test: i64, value: i64) -> i64 {
    if scalar_only || tag[value] <= E_NAME || tag[test] != E_BINARY {
        return -1;
    }
    let a = left[test];
    let b = right[test];
    if compare_code(val[test]) == 0 || ty[a] != I64 || low_bit_test(test) {
        return -1;
    }
    if same_local_value(b, value) {
        return if local_register(a) != 0 { AX } else { CX };
    }
    if same_local_value(a, value) && (tag[b] <= E_NAME || same_local_value(b, b)) {
        return AX;
    }
    return -1;
}

fn reuse_comparison(test: i64, stmt: i64) -> bool {
    let kind = tag[stmt];
    if kind != S_LET && kind != S_VAR && kind != S_SET {
        return false;
    }
    var rhs = left[stmt];
    if kind == S_SET {
        rhs = right[stmt];
    }
    let reg = comparison_register(test, rhs);
    if reg < 0 {
        return false;
    }
    if kind != S_SET {
        save_value(stmt, reg);
        keep_register(stmt);
        return true;
    }
    let target = left[stmt];
    if tag[target] == E_NAME {
        save_value(binding[target], reg);
        return true;
    }
    // Both address components must be ready without clobbering RAX. The
    // destination still needs its own bounds check, only on this edge.
    if local_register(left[target]) == 0 || local_register(right[target]) == 0 {
        return false;
    }
    mov(AX, reg);
    access_element(target, rhs, true);
    return true;
}

// A range can update one local index with an if statement or a choice
// expression. A following sum may observe the selected element each time.
fn select_range(loop: i64, entered: bool) -> bool {
    let item = val[loop];
    if scalar_only || item == 0 || extra[loop] != 0 || slot[loop] != 0 {
        return false;
    }
    let first = link[link[item]];
    var update = first;
    var step = right[first];
    if tag[first] == S_IF {
        update = right[first];
        if extra[first] != 0 || link[update] != 0 || !refers(right[update], item) {
            return false;
        }
        step = first;
    }
    let best = local_binding(left[update]);
    if tag[update] != S_SET || tag[best] != S_VAR {
        return false;
    }
    return select_index(item, binding[right[left[loop]]], best, step, link[first], entered);
}

// Carry the element alongside its index so the next load only depends on
// the cursor. Both reads must use the same array and the body cannot write
// through an alias. A fold has private item, limit and accumulator slots.
fn select_index(item: i64, limit: i64, best: i64, step: i64, next: i64, entered: bool) -> bool {
    let test = left[step];
    var cc = compare_code(val[test]);
    if tag[test] != E_BINARY || cc == 0 || ty[left[test]] != I64 {
        return false;
    }
    if tag[step] != S_IF {
        if tag[step] != E_CALL || val[step] != K_IF {
            return false;
        }
        let yes = link[test];
        let no = link[yes];
        if refers(yes, best) && refers(no, item) {
            cc = cc ^ 1;
        } else if !refers(yes, item) || !refers(no, best) {
            return false;
        }
    }
    var candidate = left[test];
    if reduction_source(candidate, item) == 0 {
        candidate = right[test];
    }
    let current = other_operand(test, candidate);
    let data = reduction_source(candidate, item);
    if data == 0 || reduction_source(current, best) != data || packed_flags(data) {
        return false;
    }
    let sum = local_binding(left[next]);
    if next != 0 && (link[next] != 0 || sum == best || reduction_source(addend(next), best) != data) {
        return false;
    }

    let cursor = bound_register(item, SI);
    var empty = 0;
    if !entered {
        pair(0x39, cursor, bound_register(limit, AX));
        empty = branch(CC_GE, 0);
    }
    dbg_note(step);
    let index = bound_register(best, DI);
    let base = bound_register(data, CX);
    let width = storage_width(ty[data]);
    // The seed may be invalid on an empty range. On the first iteration
    // preserve the original order of any remaining bounds checks.
    if candidate == left[test] && !in_bounds(left[candidate], right[candidate]) {
        check_index(candidate, base, cursor);
    }
    check_index(current, base, index);
    read_element(DX, base, index, width);
    let body = offset;
    check_index(candidate, base, cursor);
    read_element(AX, base, cursor, width);
    if candidate == left[test] {
        pair(0x39, AX, DX);
    } else {
        pair(0x39, DX, AX);
    }
    cmov(index, cursor, cc);
    cmov(DX, AX, cc);
    if next != 0 {
        dbg_note(next);
        // CX may hold the array base across the backedge.
        if registers[sum] == 0 {
            memory_value(0x01, DX, sum);
        } else {
            pair(0x01, registers[sum], DX);
        }
    }
    immediate_op(0, cursor, 1);
    pair(0x39, cursor, bound_register(limit, AX));
    resolve(branch(CC_LT, 0), body);
    save_value(best, index);
    resolve(empty, offset);
    return true;
}

fn scaled_product(n: i64, dest: i64) -> bool {
    var mul = n;
    var bias = 0;
    if val[n] == '+' {
        if tag[right[n]] != E_INT || !fits32(val[right[n]]) {
            return false;
        }
        bias = val[right[n]];
        mul = left[n];
    }
    let factor = if tag[left[mul]] == E_INT { left[mul] } else { right[mul] };
    if tag[factor] != E_INT {
        return false;
    }
    let scale = val[factor] - 1;
    if scale != 2 && scale != 4 && scale != 8 {
        return false;
    }
    let input = other_operand(mul, factor);
    let src = local_register(input);
    if src == 0 {
        generate(input);
    }
    scaled_regs(dest, src, src, scale, bias);
    return true;
}

// These operands can be evaluated after the test using only MOV and LEA.
// In particular, zero must not use the usual flag-clobbering XOR idiom.
fn choice_source(e: i64, scratch: i64) -> i64 {
    let reg = local_register(e);
    if reg != 0 {
        return reg;
    }
    if tag[e] == E_BINARY {
        emit_sum(left[e], right[e], scratch);
    } else if tag[e] != E_NAME && val[e] == 0 {
        byte(0xb8 + scratch);
        emit32(0);
    } else {
        atom(e, scratch);
    }
    return scratch;
}

fn select_assignment(n: i64) -> bool {
    let yes = right[n];
    let no = extra[n];
    let test = left[n];
    if scalar_only || tag[test] != E_BINARY || compare_code(val[test]) == 0 || tag[yes] != S_SET || tag[
        no
    ] != S_SET || link[yes] != 0 || link[no] != 0 {
        return false;
    }
    let d = local_binding(left[yes]);
    if d == 0 || !refers(left[no], d) || (!word_type(ty[d]) && ty[d] != BOOL) {
        return false;
    }
    let a = right[yes];
    let b = right[no];
    if (tag[a] > E_NAME && !selectable(yes)) || (tag[b] > E_NAME && !selectable(no)) {
        return false;
    }
    let cc = compare(test);
    let x = choice_source(a, AX);
    let y = choice_source(b, CX);
    mov(AX, x);
    cmov(AX, y, cc ^ 1);
    save_value(d, AX);
    return true;
}
