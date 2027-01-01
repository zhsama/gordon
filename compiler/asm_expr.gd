fn asm_atom(n: i64, r: i64) {
    if tag[n] == E_NAME {
        asm_read(binding[n], r);
    } else if tag[n] == E_STR {
        let id = val[n];
        asm_strings[id] = 1;
        asm_address(r, 's', id);
    } else {
        asm_imm(r, val[n]);
    }
}

// These expressions only need their destination and dedicated scratch.
fn asm_simple(n: i64) -> bool {
    let k = tag[n];
    if k <= E_NAME {
        return true;
    }
    if tag[left[n]] > E_NAME {
        return false;
    }
    let op = val[n];
    if k == E_BINARY {
        return asm_immediate(n);
    }
    return k == E_FIELD || (k == E_CALL && op == B_LEN);
}

fn asm_delta(n: i64) -> i64 {
    let x = val[right[n]];
    return if val[n] == '+' { x } else { -x };
}

fn asm_immediate(n: i64) -> bool {
    if tag[right[n]] != E_INT {
        return false;
    }
    let op = val[n];
    // LEA needs a signed 32-bit displacement after any negation.
    if op == '+' || op == '-' {
        return fits32(asm_delta(n));
    }
    return !scalar_only && asm_three_address() && (op == T_SHL || op == T_SHR);
}

fn asm_immediate_value(n: i64, dest: i64, base: i64) {
    if val[n] == T_SHL || val[n] == T_SHR {
        let op = if val[n] == T_SHR && ty[n] == U64 { ASM_LSR } else { val[n] };
        asm_shift(op, dest, base, val[right[n]]);
    } else {
        asm_add_offset(dest, base, asm_delta(n));
    }
}

fn asm_simple_value(n: i64, r: i64) {
    if tag[n] <= E_NAME {
        asm_atom(n, r);
        return;
    }
    let a = left[n];
    var base = local_register(a);
    if base == 0 {
        asm_atom(a, r);
        base = r;
    }
    if tag[n] == E_BINARY {
        asm_immediate_value(n, r, base);
    } else {
        asm_load(r, base, if tag[n] == E_FIELD { slot[binding[n]] * 8 } else { 0 });
    }
}

fn asm_deferred(n: i64) -> bool {
    // Calls can replace globals, but cannot rebind a local in this frame.
    return is_literal(n) || (tag[n] == E_NAME && tag[binding[n]] != D_GLOBAL);
}

// The normal arithmetic and indexing paths use registers 0..3 and
// dedicated scratch. A failed guard cannot return to the saved value.
const ASM_HOLD: i64 = 4;

fn asm_preserves_hold(n: i64) -> bool {
    let k = tag[n];
    if k == E_UNARY || k == E_FIELD || (k == E_CALL && val[n] == B_LEN) {
        return asm_preserves_hold(left[n]);
    }
    if k == E_BINARY {
        let op = val[n];
        if ty[left[n]] == STR || op == T_AND || op == T_OR {
            return false;
        }
        // The 32-bit encoders call runtime helpers for integer division.
        if (op == '/' || op == '%') && asm_narrow() {
            return false;
        }
    } else if k != E_INDEX {
        return k <= E_NAME;
    }
    // Only descend into the operand that needs evaluation. A second
    // simultaneous save would overwrite ASM_HOLD.
    if asm_simple(right[n]) {
        return asm_preserves_hold(left[n]);
    }
    return asm_deferred(left[n]) && asm_preserves_hold(right[n]);
}

// Preserve register zero across the RHS. Comparisons and stores can keep
// the result in zero and take the saved value in one.
fn asm_saved_pair(b: i64, lhs: i64) {
    let keep = asm_preserves_hold(b);
    if keep {
        asm_move(ASM_HOLD, 0);
    } else {
        asm_push(false);
    }
    asm_eval(b);
    if lhs == 0 {
        asm_move(1, 0);
    }
    if keep {
        asm_move(lhs, ASM_HOLD);
    } else {
        asm_pop(lhs);
    }
}

fn asm_complex_pair(a: i64, b: i64, lhs: i64) {
    if asm_deferred(a) {
        asm_eval(b);
        if lhs == 0 {
            asm_move(1, 0);
        }
        asm_atom(a, lhs);
    } else {
        asm_eval(a);
        asm_saved_pair(b, lhs);
    }
}

fn asm_pair(a: i64, b: i64, op: i64) {
    if asm_simple(b) {
        asm_eval(a);
        asm_simple_value(b, 1);
        return;
    }
    // Commutative integer operations can consume the RHS in register zero
    // without changing evaluation order. Other pairs pass zero for op.
    let commute = op == '+' || op == '*' || op == '&' || op == '|' || op == '^';
    asm_complex_pair(a, b, bit(commute && word_type(ty[a])));
}

fn asm_source(d: i64, fallback: i64) -> i64 {
    if registers[d] != 0 {
        return registers[d];
    }
    asm_read(d, fallback);
    return fallback;
}

// A boolean quantifier has two exits. A condition can route either exit
// to its caller directly. Only a value context needs to load a result.
fn asm_quantifier(n: i64, done: i64, hit: i64) {
    let k = val[n];
    let item = extra[n];
    let acc = right[item];
    let test = asm_label();
    asm_eval(left[n]);
    asm_write(item, 0);
    asm_eval(right[n]);
    asm_write(n, 0);
    if identity_quantifier(n) {
        if k == K_COUNT_IF {
            asm_push(true);
        } else {
            asm_jump(done);
        }
        return;
    }
    if acc != 0 {
        asm_eval(left[acc]);
        asm_write(acc, 0);
        if asm_series(n) {
            return;
        }
        if asm_can_reduce() {
            let data = fold_source(item);
            if data != 0 {
                asm_reduction(n, data, item, acc, 0);
            }
        }
    } else if k == K_COUNT_IF {
        asm_push(true);
        if counts_entire_range(n) {
            asm_read(n, 0);
            asm_read(item, 1);
            asm_unless('<', 1, 0, done);
            asm_binary('-', I64);
            asm_store(0, ASM_SP, 0);
            return;
        }
        if asm_can_reduce() {
            let access = byte_comparison(item);
            if access != 0 {
                asm_reduction(n, binding[left[access]], item, 0, left[item]);
            }
        }
    } else if asm_can_reduce() {
        asm_search(n);
    }
    asm_place(test);
    let cursor_reg = asm_source(item, 0);
    asm_unless('<', cursor_reg, asm_source(n, 1), done);
    if acc != 0 {
        asm_eval(left[item]);
        asm_write(acc, 0);
    } else if k == K_COUNT_IF {
        asm_eval(left[item]);
        asm_load(1, ASM_SP, 0);
        asm_binary('+', I64);
        asm_store(0, ASM_SP, 0);
    } else {
        asm_condition(left[item], k == K_EXISTS, hit);
    }
    if cursor_reg != 0 {
        asm_add_offset(cursor_reg, cursor_reg, 1);
    } else {
        asm_read(item, 0);
        asm_add_offset(0, 0, 1);
        asm_write(item, 0);
    }
    asm_jump(test);
}

fn asm_quantified_value(n: i64) {
    let k = val[n];
    let acc = right[extra[n]];
    let done = asm_label();
    let hit = asm_label();
    asm_quantifier(n, done, hit);
    asm_place(done);
    if acc != 0 {
        asm_read(acc, 0);
    } else if k == K_COUNT_IF {
        asm_pop(0);
    } else {
        let join = asm_label();
        asm_imm(0, bit(k == K_FORALL));
        asm_jump(join);
        asm_place(hit);
        asm_imm(0, bit(k == K_EXISTS));
        asm_place(join);
    }
}

fn asm_inverse(op: i64) -> i64 {
    if op == T_EQ {
        return T_NE;
    }
    if op == T_NE {
        return T_EQ;
    }
    if op == '<' {
        return T_GE;
    }
    if op == T_GE {
        return '<';
    }
    if op == '>' {
        return T_LE;
    }
    if op == T_LE {
        return '>';
    }
    panic("internal error: unknown comparison");
}

fn asm_compare(n: i64, when: bool, label: i64) {
    let a = left[n];
    let b = right[n];
    let floating = ty[a] == F64;
    // For unordered floats, negate the machine condition, not the relation.
    var op = if when && !floating { asm_inverse(val[n]) } else { val[n] };
    if ty[a] == U64 {
        op = unsigned_operator(op);
    }
    var lhs = local_register(a);
    var rhs = 0;
    if asm_simple(b) {
        if lhs == 0 {
            asm_eval(a);
        }
        if tag[b] == E_NAME {
            rhs = asm_source(binding[b], 1);
        } else if floating || !is_literal(b) || ty[a] == U64 {
            asm_simple_value(b, 1);
            rhs = 1;
        } else {
            asm_unless_constant(op, lhs, val[b], label);
            return;
        }
    } else if lhs != 0 {
        asm_eval(b);
    } else {
        asm_complex_pair(a, b, 1);
        lhs = 1;
    }
    if !floating {
        asm_unless(op, lhs, rhs, label);
    } else {
        asm_float_branch(op, lhs, rhs, when, label);
    }
}

// Branch on the requested truth value. Only the opposite value falls through.
fn asm_condition(n: i64, when: bool, label: i64) {
    let k = tag[n];
    let op = val[n];
    let a = left[n];
    if k == E_BOOL {
        if when == (op != 0) {
            asm_jump(label);
        }
    } else if k == E_UNARY && op == '!' {
        asm_condition(a, !when, label);
    } else if k == E_BINARY && (op == T_AND || op == T_OR) {
        let early = op == T_OR;
        let target = if early == when { label } else { asm_label() };
        asm_condition(a, early, target);
        asm_condition(right[n], when, label);
        if target != label {
            asm_place(target);
        }
    } else if k == E_BINARY && ty[a] == STR {
        asm_pair(a, right[n], 0);
        asm_runtime("equal");
        asm_unless(if when == (op == T_EQ) { T_EQ } else { T_NE }, 0, ASM_ZERO, label);
    } else if k == E_BINARY {
        asm_compare(n, when, label);
    } else if k == E_QUANTIFIER && (op == K_FORALL || op == K_EXISTS) {
        let next = asm_label();
        if when == (op == K_FORALL) {
            asm_quantifier(n, label, next);
        } else {
            asm_quantifier(n, next, label);
        }
        asm_place(next);
    } else if k == E_CALL && op == K_IF {
        let no = asm_label();
        let done = asm_label();
        asm_condition(a, false, no);
        asm_condition(link[a], when, label);
        asm_jump(done);
        asm_place(no);
        asm_condition(link[link[a]], when, label);
        asm_place(done);
    } else {
        let reg = local_register(n);
        if reg == 0 {
            asm_eval(n);
        }
        asm_unless(if when { T_EQ } else { T_NE }, reg, ASM_ZERO, label);
    }
}

fn asm_require(n: i64, code: i64) {
    let ok = asm_label();
    asm_condition(n, true, ok);
    asm_fail(code);
    asm_place(ok);
}

fn asm_choice(n: i64) {
    let test = left[n];
    let done = asm_label();
    if tag[n] == E_CALL {
        let no = asm_label();
        asm_condition(test, false, no);
        asm_eval(link[test]);
        asm_jump(done);
        asm_place(no);
        asm_eval(link[link[test]]);
    } else if tag[test] != E_BINARY && tag[test] != E_UNARY {
        // A computed boolean is already the result on the short-circuit edge.
        asm_eval(test);
        asm_unless(if val[n] == T_OR { T_EQ } else { T_NE }, 0, ASM_ZERO, done);
        asm_eval(right[n]);
    } else {
        let early = val[n] == T_OR;
        let more = asm_label();
        asm_condition(test, !early, more);
        asm_imm(0, bit(early));
        asm_jump(done);
        asm_place(more);
        asm_eval(right[n]);
    }
    asm_place(done);
}

// Register locals are callee-saved and expressions cannot rebind them.
// Otherwise the pair occupies zero and one in source order, except for
// commutative integer operations.
fn asm_right_register(a: i64, b: i64, lhs: i64, op: i64) -> i64 {
    let rhs = local_register(b);
    if lhs != 0 {
        if rhs == 0 {
            asm_eval(b);
        }
    } else if rhs != 0 {
        asm_eval(a);
    } else {
        asm_pair(a, b, op);
        return 1;
    }
    return rhs;
}

// Keep local operands in their assigned registers through both the unsigned
// check and the access. A store captures the checked address before its RHS.
fn asm_index(n: i64, load: bool, dest: i64) -> i64 {
    let a = left[n];
    let b = right[n];
    let width = element_size(ty[a]);
    let base = local_register(a);
    let index = asm_right_register(a, b, base, 0);
    if !scalar_only && in_bounds(a, b) {
        proven_indices = proven_indices + 1;
    } else {
        asm_load(2, base, 0);
        asm_guard(ASM_ULT, index, 2, 1);
    }
    if load {
        asm_load_element(base, index, width, dest);
    } else {
        asm_index_address(base, index, width);
    }
    return width;
}

fn asm_eval(n: i64) {
    asm_value(n, 0);
}

fn asm_value(n: i64, dest: i64) {
    let k = tag[n];
    let op = val[n];
    let a = left[n];
    if asm_simple(n) {
        asm_simple_value(n, dest);
        return;
    } else if k == E_UNARY {
        asm_eval(a);
        asm_unary(op, ty[n]);
    } else if (k == E_BINARY && (op == T_AND || op == T_OR)) || (k == E_CALL && op == K_IF) {
        asm_choice(n);
    } else if k == E_BINARY {
        if op == '|' && asm_packing() && packed_read(n) {
            asm_packed_access();
            asm_move(dest, 0);
            return;
        }
        let operation = if ty[a] == U64 { unsigned_operator(op) } else { op };
        if !scalar_only && word_type(ty[a]) && asm_three_address() {
            if asm_immediate(n) {
                asm_eval(a);
                asm_immediate_value(n, dest, 0);
            } else {
                let lhs = local_register(a);
                let rhs = asm_right_register(a, right[n], lhs, op);
                asm_integer_op(operation, dest, lhs, rhs);
            }
            return;
        }
        asm_pair(a, right[n], op);
        asm_binary(operation, ty[a]);
    } else if k == E_CALL {
        asm_call(n);
    } else if k == E_FIELD {
        asm_eval(a);
        asm_load(0, 0, slot[binding[n]] * 8);
    } else if k == E_INDEX {
        asm_index(n, true, dest);
        return;
    } else if k == E_MATCH {
        asm_match(n, 0, 0);
    } else if k == E_QUANTIFIER {
        asm_quantified_value(n);
    } else {
        panic("internal error: unknown assembly expression");
    }
    asm_move(dest, 0);
}
