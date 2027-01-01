// Consecutive transfers and reductions share a cursor and a frozen limit.
// A reduction's mutable state must be in distinct locals, never globals.
var scalar_only: bool = false;
var vector_loops: i64 = 0;
var copy_loops: i64 = 0;

// Compare bindings, not register numbers. A loop can use stack slots
// under register pressure without changing its data dependencies.
fn local_binding(n: i64) -> i64 {
    if tag[n] == E_NAME && tag[binding[n]] != D_GLOBAL {
        return binding[n];
    }
    return 0;
}

fn sum_term(e: i64, dest: i64) -> i64 {
    if dest == 0 || !word_type(ty[e]) || tag[e] != E_BINARY {
        return 0;
    }
    if (val[e] == '+' || val[e] == '-') && refers(left[e], dest) {
        return right[e];
    }
    if val[e] == '+' && refers(right[e], dest) {
        return left[e];
    }
    return 0;
}

fn addend(stmt: i64) -> i64 {
    if tag[stmt] != S_SET || val[right[stmt]] != '+' || ty[right[stmt]] != I64 {
        return 0;
    }
    return sum_term(right[stmt], local_binding(left[stmt]));
}

fn one_literal(e: i64) -> bool {
    return tag[e] == E_INT && val[e] == 1;
}

fn reduction_source(e: i64, index_decl: i64) -> i64 {
    if tag[e] != E_INDEX {
        return 0;
    }
    let i = right[e];
    if tag[i] != E_NAME || binding[i] != index_decl {
        return 0;
    }
    return local_binding(left[e]);
}

fn loop_changes(d: i64, cursor_decl: i64, count: i64, sum: i64) -> bool {
    return d != 0 && (d == cursor_decl || d == count || d == sum);
}

fn accumulate(d: i64, src: i64) {
    if registers[d] != 0 {
        pair(0x01, registers[d], src);
    } else {
        read_value(d, CX);
        pair(0x01, CX, src);
        save_value(d, CX);
    }
}

fn vector_prefix(n: i64, assembly: bool) {
    if scalar_only || extra[n] != 0 {
        return;
    }
    let test = left[n];
    if tag[test] != E_BINARY || (val[test] != '<' && val[test] != T_LE) {
        return;
    }
    let cursor_decl = local_binding(left[test]);
    if cursor_decl == 0 {
        return;
    }
    let limit = right[test];
    let length = tag[limit] == E_CALL && val[limit] == B_LEN && local_binding(left[limit]) != 0;
    if !length && local_binding(limit) == 0 && tag[limit] != E_INT {
        return;
    }
    var action = right[n];
    var index_decl = binding[left[test]];
    if val[n] != 0 {
        // A lowered range starts with the user binding and a private step.
        index_decl = val[n];
        action = link[link[action]];
        if link[action] != 0 {
            return;
        }
    } else {
        let step = link[action];
        if link[step] != 0 || !one_literal(addend(step)) || local_binding(left[step]) != cursor_decl {
            return;
        }
    }

    var data = 0;
    var source_array = 0;
    var needle = 0;
    var count = 0;
    var sum = 0;
    var predicate = 0;
    if tag[action] == S_SET && tag[left[action]] == E_INDEX {
        data = reduction_source(left[action], index_decl);
        source_array = reduction_source(right[action], index_decl);
        if data == 0 || source_array == 0 || packed_flags(data) || packed_flags(source_array) {
            return;
        }
        if storage_width(ty[data]) != storage_width(ty[source_array]) {
            return;
        }
    } else if tag[action] == S_IF && extra[action] == 0 {
        predicate = left[action];
        if tag[predicate] != E_BINARY || (val[predicate] != T_EQ && val[predicate] != T_NE) {
            return;
        }
        needle = byte_key(predicate);
        data = reduction_source(other_operand(predicate, needle), index_decl);
        if !byte_sequence(ty[data]) {
            return;
        }
        if tag[needle] != E_INT && local_binding(needle) == 0 {
            return;
        }
        if tag[needle] == E_NAME && binding[needle] == index_decl {
            return;
        }
        var s = right[action];
        while s != 0 {
            let term = addend(s);
            if one_literal(term) && count == 0 {
                count = local_binding(left[s]);
            } else if tag[term] == E_NAME && binding[term] == index_decl && sum == 0 {
                sum = local_binding(left[s]);
            } else {
                return;
            }
            s = link[s];
        }
        if count == 0 && sum == 0 {
            return;
        }
    } else {
        data = reduction_source(addend(action), index_decl);
        count = local_binding(left[action]);
    }
    if data == 0 || count == cursor_decl || sum == cursor_decl || (
        count == sum && source_array == 0
    ) {
        return;
    }
    if loop_changes(local_binding(limit), cursor_decl, count, sum) {
        return;
    }
    if loop_changes(local_binding(needle), cursor_decl, count, sum) {
        return;
    }

    if assembly {
        if source_array == 0 && sum == 0 {
            asm_reduction(test, data, cursor_decl, count, predicate);
        }
        return;
    }
    if length {
        read_value(binding[left[limit]], DX);
        load(DX, DX, 0);
    } else {
        atom(limit, DX);
    }
    if val[test] == T_LE {
        immediate_op(0, DX, 1);
    }
    emit_reduction(data, cursor_decl, count, sum, source_array, predicate);
}

fn integer_sum_handler(width: i64) -> i64 {
    imm(CX, bit(avx2_limit));
    return if width == 8 { RT_WORD_SUM } else { RT_DWORD_SUM };
}

// DX holds the exclusive limit. The runtime returns the first unprocessed
// index in SI, leaving invalid ranges to the original checked loop.
fn emit_reduction(
    data: i64,
    cursor_decl: i64,
    count: i64,
    sum: i64,
    source_array: i64,
    predicate: i64
) {
    save_volatile();
    read_value(data, DI);
    read_value(cursor_decl, SI);
    var handler = RT_BYTE_SUM;
    if source_array != 0 {
        read_value(source_array, CX);
        imm(8, storage_width(ty[data]));
        handler = RT_COPY_ELEMENTS;
    } else if storage_width(ty[data]) >= 4 {
        handler = integer_sum_handler(storage_width(ty[data]));
    } else if predicate != 0 {
        atom(byte_key(predicate), CX);
        imm(8, bit(val[predicate] == T_NE));
        handler = RT_BYTE_MATCHES;
        if sum != 0 {
            handler = RT_BYTE_POSITIONS;
        }
    }
    if packed_flags(data) {
        if predicate == 0 {
            imm(CX, 1);
            imm(8, 0);
        }
        handler = RT_FLAG_POSITIONS;
    }
    byte(0xe8);
    runtime_ref(handler);
    restore_volatile();
    save_value(cursor_decl, SI);
    if count != 0 {
        accumulate(count, AX);
    }
    if sum != 0 {
        accumulate(sum, DX);
    }
    if source_array != 0 {
        copy_loops = copy_loops + 1;
    } else {
        vector_loops = vector_loops + 1;
    }
}

fn asm_can_reduce() -> bool {
    return !scalar_only && asm_direct && (
        asm_arch == ASM_A64 || asm_arch == ASM_X64 || asm_arch == ASM_X32
    );
}

// r2 and r3 hold the nonnegative cursor and exclusive limit. An inclusive
// limit that wraps to INT64_MIN must fail the guard and take the scalar loop.
fn asm_checked_span(test: i64, cursor: i64, skip: i64) {
    let limit = right[test];
    asm_read(cursor, 2);
    asm_unless(T_GE, 2, ASM_ZERO, skip);
    if tag[test] == E_QUANTIFIER {
        asm_read(test, 3);
    } else if tag[limit] == E_CALL {
        asm_atom(left[limit], 3);
        asm_load(3, 3, 0);
    } else {
        asm_atom(limit, 3);
    }
    if tag[test] != E_QUANTIFIER && val[test] == T_LE {
        asm_add_offset(3, 3, 1);
    }
    asm_unless('>', 3, 2, skip);
}

fn asm_reduction(test: i64, data: i64, cursor: i64, count: i64, predicate: i64) {
    let skip = asm_label();
    asm_checked_span(test, cursor, skip);
    if predicate != 0 {
        asm_atom(byte_key(predicate), 4);
        asm_unless_constant(ASM_ULT, 4, 256, skip);
    }
    asm_read(data, 1);
    asm_load(0, 1, 0);
    asm_unless(T_GE, 0, 3, skip);

    // r1 holds the object, r2..r3 the checked range and r4 the byte key.
    let size = element_size(ty[data]);
    if asm_arch == ASM_A64 {
        neon_reduction(size, val[predicate], cursor, skip);
    } else {
        sse_reduction(size, val[predicate], cursor, skip);
    }
    if count == 0 {
        // count_if starts with a private zero on the expression stack.
        asm_store(0, ASM_SP, 0);
    } else {
        asm_read(count, 1);
        asm_binary('+', I64);
        asm_write(count, 0);
    }
    asm_place(skip);
    vector_loops = vector_loops + 1;
}

fn prior_element(target: i64, read: i64) -> bool {
    let prior = right[read];
    if tag[read] != E_INDEX || !same_local_value(left[target], left[read]) {
        return false;
    }
    if tag[prior] != E_BINARY || val[prior] != '-' || !one_literal(right[prior]) {
        return false;
    }
    return same_local_value(right[target], left[prior]);
}

// A single store advances by one element. The predecessor's address
// register can hold the carried value. All other reads, including
// aliases of the output, still observe each store in order.
fn carry_element(loop: i64, entered: bool) -> bool {
    let item = val[loop];
    if scalar_only || item == 0 || slot[loop] != 0 || extra[loop] != 0 {
        return false;
    }
    let cursor = registers[item];
    let stmt = link[link[item]];
    let target = left[stmt];
    let e = right[stmt];
    if cursor == 0 || tag[stmt] != S_SET || link[stmt] != 0 || tag[target] != E_INDEX || ty[e] != I64 {
        return false;
    }
    let data = left[target];
    let group = arithmetic_group(val[e]);
    if tag[e] != E_BINARY || (group < 0 && val[e] != '*') || packed_flags(binding[data]) {
        return false;
    }
    var read = left[e];
    if !prior_element(target, read) {
        read = right[e];
        if val[e] == '-' || !prior_element(target, read) {
            return false;
        }
    }
    let term = other_operand(e, read);
    if inline_budget(term, nodes, false) < 0 {
        return false;
    }
    var base = registers[target];
    if base == 0 {
        base = local_register(data);
        if base == 0 || !refers(right[target], item) || !in_bounds(data, right[target]) {
            return false;
        }
    }
    var carry = registers[read];
    if carry == 0 {
        if !in_bounds(data, right[read]) {
            return false;
        }
        // A statically safe read has no address register to reclaim.
        carry = SI;
        var i = 0;
        while i < guarded_count {
            if registers[range_accesses[i]] == carry {
                return false;
            }
            i = i + 1;
        }
    }

    var empty = 0;
    if !entered {
        empty = condition(left[loop], false, 0);
    }
    dbg_note(stmt);
    // Both accesses are proven safe. Load the predecessor directly
    // from one element before the first store, even for a shifted base.
    proven_indices = proven_indices + 2;
    let width = storage_width(ty[data]);
    index_opcode(if width == 1 { 0xb6 } else { 0x8b }, carry, base, cursor, width);
    index_address(carry, base, cursor, width, 8 - width);
    let body = offset;
    generate(term);
    // The low bits of wrapping arithmetic and bitwise operations depend
    // only on the low bits of both inputs. The store truncates as usual.
    if group < 0 {
        multiply_into(carry, AX);
    } else {
        pair(group * 8 + 1, carry, AX);
    }
    indexed(if width == 1 { 0x88 } else { 0x89 }, carry, base, cursor, width);
    immediate_op(0, cursor, 1);
    resolve(condition(left[loop], true, 0), body);
    resolve(empty, offset);
    return true;
}
