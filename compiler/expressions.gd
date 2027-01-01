// General binary evaluation leaves the left value in RAX and returns the
// register holding the right value. Calls can change globals, never locals.
fn operands(a: i64, b: i64) -> i64 {
    let rhs = local_register(b);
    if rhs != 0 {
        generate(a);
        return rhs;
    }
    if tag[b] <= E_NAME {
        generate(a);
        atom(b, CX);
    } else if is_literal(a) || (tag[a] == E_NAME && tag[binding[a]] != D_GLOBAL) {
        if !scalar_only && generate_in_cx(b) {
            atom(a, AX);
            return CX;
        }
        generate(b);
        mov(CX, AX);
        atom(a, AX);
    } else {
        generate(a);
        if !scalar_only && generate_in_cx(b) {
            return CX;
        }
        push(AX);
        generate(b);
        mov(CX, AX);
        pop(AX);
    }
    return CX;
}

// Preserve RAX across the right operand of a binary operation or a store.
// Validate each step before recursing so failure leaves no emitted code.
// Calls, packed flags and operations needing more scratch space fall back.
fn generate_in_cx(n: i64) -> bool {
    if tag[n] <= E_NAME {
        atom(n, CX);
        return true;
    }
    let a = left[n];
    let b = right[n];
    if tag[n] == E_INDEX {
        let width = storage_width(ty[a]);
        var base = local_register(a);
        var idx_expr = b;
        var disp = 8;
        var proven = false;
        if registers[n] != 0 {
            base = registers[n];
        } else if base == 0 || packed_flags(binding[a]) {
            return false;
        } else if !scalar_only && in_bounds(a, b) {
            proven = true;
            let inner = split_const_index(b);
            if inner != 0 && split_const_delta >= -128 && split_const_delta <= 128 {
                let d = 8 + split_const_delta * width;
                if fits8(d) {
                    idx_expr = inner;
                    disp = d;
                }
            }
        }
        var index = if registers[n] != 0 { registers[b] } else { local_register(idx_expr) };
        if index == 0 {
            if !generate_in_cx(idx_expr) {
                return false;
            }
            index = CX;
        }
        if proven {
            proven_indices = proven_indices + 1;
        } else {
            check_index(n, base, index);
        }
        read_element_disp(CX, base, index, width, disp);
        return true;
    }
    if tag[n] != E_BINARY || !word_type(ty[n]) {
        return false;
    }
    let op = val[n];
    if op == '&' {
        let shifted = logical_shift_node(a, b);
        if shifted != 0 && generate_in_cx(left[shifted]) {
            shift_into(CX, ASM_LSR, val[right[shifted]] & 63, true);
            return true;
        }
    }
    let group = arithmetic_group(op);
    if tag[b] == E_INT && fits32(val[b]) {
        if group < 0 && op != '*' && op != T_SHL && op != T_SHR {
            return false;
        }
        if !generate_in_cx(a) {
            return false;
        }
        if group >= 0 {
            immediate_op(group, CX, val[b]);
        } else if op == '*' {
            let sh = pow2_shift(val[b]);
            if sh == 0 {
                return true;
            }
            if sh > 0 {
                shift_into(CX, T_SHL, sh, true);
            } else {
                times_const(CX, CX, val[b]);
            }
        } else {
            shift_into(CX, if ty[a] == U64 && op == T_SHR { ASM_LSR } else { op }, val[b], true);
        }
        return true;
    }
    if group >= 0 && tag[b] == E_NAME && generate_in_cx(a) {
        combine_name(group, CX, b);
        return true;
    }
    if group >= 0 && op != '-' && local_binding(a) != 0 && generate_in_cx(b) {
        combine_name(group, CX, a);
        return true;
    }
    if op == '*' && local_register(b) != 0 && generate_in_cx(a) {
        multiply_into(CX, local_register(b));
        return true;
    }
    return false;
}

fn compare_code(op: i64) -> i64 {
    if op == T_EQ {
        return CC_EQ;
    }
    if op == T_NE {
        return CC_NE;
    }
    if op == '<' {
        return CC_LT;
    }
    if op == '>' {
        return CC_GT;
    }
    if op == T_LE {
        return CC_LE;
    }
    if op == T_GE {
        return CC_GE;
    }
    return 0;
}

// An i64 comparison keeps its computed operands in RAX and RCX.
// A register on the left frees RAX for the right. See comparison_register.
fn compare(n: i64) -> i64 {
    let a = left[n];
    let b = right[n];
    let cc = if ty[a] == U64 {
        x64_condition(unsigned_operator(val[n]))
    } else {
        compare_code(val[n])
    };
    if ty[a] == F64 {
        return float_compare(n);
    }
    if ty[a] == STR {
        let reg = operands(a, b);
        mov(DI, AX);
        mov(SI, reg);
        runtime_call(RT_EQ);
        pair(0x85, AX, AX);
        return cc ^ 1;
    }
    if low_bit_test(n) {
        let input = left[a];
        let reg = local_register(input);
        if reg == 0 {
            generate(input);
        }
        test_odd(reg);
        return cc;
    }
    var lhs = local_register(a);
    if is_literal(b) && fits32(val[b]) {
        if lhs == 0 {
            generate(a);
        }
        if val[b] == 0 {
            pair(0x85, lhs, lhs);
        } else {
            immediate_op(7, lhs, val[b]);
        }
    } else if tag[b] == E_NAME && local_register(b) == 0 {
        if lhs == 0 {
            generate(a);
        }
        memory_value(0x3b, lhs, binding[b]);
    } else if lhs != 0 {
        let rhs = local_register(b);
        if rhs == 0 {
            generate(b);
        }
        pair(0x39, lhs, rhs);
    } else {
        let rhs = operands(a, b);
        pair(0x39, AX, rhs);
    }
    return cc;
}

fn condition(n: i64, when: bool, head: i64) -> i64 {
    let op = val[n];
    if tag[n] == E_BOOL {
        if when == (op != 0) {
            return branch(ALWAYS, head);
        }
        return head;
    }
    if tag[n] == E_CALL && op >= USER_NAME {
        let tail = inline_leaf(n, CC_EQ + bit(when), head);
        if tail >= 0 {
            return tail;
        }
    }
    if tag[n] == E_CALL && fit_test(op) {
        return branch(checked_flags(n) ^ bit(!when), head);
    }
    if tag[n] == E_UNARY && op == '!' {
        return condition(left[n], !when, head);
    }
    if tag[n] == E_BINARY {
        if op == T_AND || op == T_OR {
            let combined = logical_flags(n);
            if combined != 0 {
                return branch(combined ^ bit(!when), head);
            }
            let early = op == T_OR;
            if early == when {
                let first = condition(left[n], when, head);
                return condition(right[n], when, first);
            }
            let skip = condition(left[n], early, 0);
            let tail = condition(right[n], when, head);
            resolve(skip, offset);
            return tail;
        }
        if compare_code(op) != 0 {
            let cc = compare(n);
            return branch(cc ^ bit(!when), head);
        }
    }
    let reg = local_register(n);
    if reg == 0 {
        generate(n);
    }
    pair(0x85, reg, reg);
    return branch(CC_EQ + bit(when), head);
}

fn guard(n: i64, handler: i64) {
    let ok = condition(n, true, 0);
    jump_opcode(ALWAYS);
    runtime_ref(handler);
    resolve(ok, offset);
}

fn arithmetic_group(op: i64) -> i64 {
    if op == '+' {
        return 0;
    }
    if op == '|' {
        return 1;
    }
    if op == '&' {
        return 4;
    }
    if op == '-' {
        return 5;
    }
    if op == '^' {
        return 6;
    }
    return -1;
}

// The r/m-source form reads a spilled or global value at its precise
// evaluation point, without staging it through a scratch register.
fn combine_name(group: i64, dest: i64, name: i64) {
    let src = local_register(name);
    if src != 0 {
        pair(group * 8 + 1, dest, src);
    } else {
        memory_value(group * 8 + 3, dest, binding[name]);
    }
}

// Emit binary expression n directly into dest. Every path writing dest
// preserves any read of dest inside n, so generate_into is safe even on
// self-referential updates such as x = (x op y) op z.
fn generate_binary(n: i64, dest: i64) {
    let op = val[n];
    let a = left[n];
    let b = right[n];
    if op == T_AND || op == T_OR {
        let combined = logical_flags(n);
        if combined != 0 {
            setcc(combined);
            mov(dest, AX);
            return;
        }
        let early = op == T_OR;
        let short = condition(a, early, 0);
        generate(b);
        let end = branch(ALWAYS, 0);
        resolve(short, offset);
        imm(AX, bit(early));
        resolve(end, offset);
        mov(dest, AX);
        return;
    }
    if compare_code(op) != 0 {
        setcc(compare(n));
        mov(dest, AX);
        return;
    }
    if ty[a] == F64 {
        float_binary(n);
        mov(dest, AX);
        return;
    }
    if op == '|' && !scalar_only && packed_read(n) {
        packed_access();
        mov(dest, AX);
        return;
    }
    let group = arithmetic_group(op);
    if dest != AX && group >= 0 && local_register(a) == dest {
        if tag[b] == E_INT && fits32(val[b]) {
            immediate_op(group, dest, val[b]);
            return;
        }
        if tag[b] == E_NAME {
            combine_name(group, dest, b);
            return;
        }
    }
    if !scalar_only && (op == '*' || (op == '+' && tag[a] == E_BINARY && val[a] == '*')) && scaled_product(
        n,
        dest
    ) {
        return;
    }
    if op == '+' && simple_sum(a, b) {
        emit_sum(a, b, dest);
        return;
    }
    if dest != AX && group >= 0 && local_register(a) == dest && !scalar_only {
        generate(b);
        pair(group * 8 + 1, dest, AX);
        return;
    }
    if op == '/' || op == '%' {
        emit_division(a, b, op == '%');
        mov(dest, AX);
        return;
    }
    if !scalar_only && op == '&' {
        let shifted = logical_shift_node(a, b);
        if shifted != 0 {
            generate_into(left[shifted], dest);
            shift_into(dest, ASM_LSR, val[right[shifted]] & 63, true);
            return;
        }
    }
    if tag[b] == E_INT && fits32(val[b]) {
        emit_const_binary(op, group, a, b, dest);
        return;
    }
    // In (expr op x) op y, combine the trailing words independently of
    // expr's dependency chain. Only wrapping add and bitwise ops associate.
    if !scalar_only && group >= 0 && op != '-' && tag[a] == E_BINARY && val[a] == op && (
        tag[left[a]] > E_NAME && tag[right[a]] == E_NAME && local_register(b) != 0
    ) && (dest == AX || (local_register(right[a]) != dest && local_register(b) != dest)) {
        generate_into(left[a], dest);
        atom(right[a], CX);
        pair(group * 8 + 1, CX, local_register(b));
        pair(group * 8 + 1, dest, CX);
        return;
    }
    if group >= 0 && tag[b] == E_NAME {
        if dest == AX || local_register(b) != dest {
            generate_into(a, dest);
            combine_name(group, dest, b);
            return;
        }
        if op != '-' {
            generate(a);
            pair(group * 8 + 1, dest, AX);
            return;
        }
    }
    // A call on the right can change globals, but never the caller's local.
    if group >= 0 && op != '-' && tag[b] > E_NAME && local_binding(a) != 0 {
        if dest == AX || local_register(a) != dest {
            generate_into(b, dest);
            combine_name(group, dest, a);
            return;
        }
        generate(b);
        pair(group * 8 + 1, dest, AX);
        return;
    }
    if !scalar_only && dest != AX && group >= 0 && tag[a] > E_NAME && tag[b] > E_NAME && avoids_register(
        b,
        dest
    ) {
        generate_into(a, dest);
        generate(b);
        pair(group * 8 + 1, dest, AX);
        return;
    }
    let rhs = operands(a, b);
    if group >= 0 {
        pair(group * 8 + 1, AX, rhs);
    } else if op == '*' {
        multiply(rhs);
    } else {
        mov(CX, rhs);
        shift_by(if ty[a] == U64 && op == T_SHR { ASM_LSR } else { op }, 0, false);
    }
    mov(dest, AX);
}

fn generate_into(n: i64, dest: i64) {
    let k = tag[n];
    if k <= E_NAME {
        atom(n, dest);
    } else if k == E_UNARY {
        if ty[n] == F64 {
            generate(left[n]);
            append("\x48\x0f\xba\xf8\x3f");
            mov(dest, AX);
            return;
        }
        generate_into(left[n], dest);
        if val[n] == '!' {
            immediate_op(6, dest, 1);
        } else {
            rex(0, 0, dest);
            byte(0xf7);
            byte((if val[n] == '-' { 0xd8 } else { 0xd0 }) | (dest & 7));
        }
    } else if k == E_BINARY {
        generate_binary(n, dest);
    } else if k == E_CALL {
        if val[n] == B_SQRT && !scalar_only && xmm_tree(n, 0) {
            float_binary(n);
        } else {
            generate_call(n);
        }
        mov(dest, AX);
    } else if k == E_INDEX {
        access_into(n, 0, false, dest);
    } else if k == E_MATCH {
        generate_match(n);
        mov(dest, AX);
    } else if k == E_QUANTIFIER {
        generate_quantifier(n, true);
        mov(dest, AX);
    } else if k == E_FIELD {
        let reg = local_register(left[n]);
        if reg == 0 {
            generate(left[n]);
        }
        load(dest, reg, slot[binding[n]] * 8);
    }
}

fn generate(n: i64) {
    generate_into(n, AX);
}

fn check_index(n: i64, base: i64, index: i64) {
    let a = left[n];
    let b = right[n];
    // Unsigned comparison also rejects negative indices.
    if !scalar_only && in_bounds(a, b) {
        proven_indices = proven_indices + 1;
    } else {
        memory(0x3b, index, base, 0);
        trap_if(3, RT_BOUNDS);
    }
}

fn read_element_disp(dest: i64, base: i64, index: i64, width: i64, disp: i64) {
    if width == 1 {
        indexed_disp(0xb6, dest, base, index, 1, disp);
    } else {
        indexed_disp(0x8b, dest, base, index, width, disp);
    }
}

fn read_element(dest: i64, base: i64, index: i64, width: i64) {
    read_element_disp(dest, base, index, width, 8);
}

// A store reusing a comparison has its value in RAX and both address
// components in local registers. All other stores check the address first.
fn access_into(n: i64, rhs: i64, rhs_in_ax: bool, dest: i64) {
    let a = left[n];
    let b = right[n];
    let width = storage_width(ty[a]);
    let is_packed = tag[a] == E_NAME && packed_flags(binding[a]);
    var idx_expr = b;
    var disp = 8;
    var proven = false;
    if !scalar_only && registers[n] == 0 && !is_packed && in_bounds(a, b) {
        proven = true;
        let inner = split_const_index(b);
        if inner != 0 && split_const_delta >= -128 && split_const_delta <= 128 {
            let d = 8 + split_const_delta * width;
            if fits8(d) {
                idx_expr = inner;
                disp = d;
            }
        }
    }
    var base = local_register(a);
    var index = local_register(idx_expr);
    if registers[n] != 0 {
        base = registers[n];
        index = registers[b];
    } else if base != 0 {
        if index == 0 {
            generate(idx_expr);
        }
    } else if index != 0 {
        generate(a);
    } else {
        index = operands(a, idx_expr);
    }
    if proven {
        proven_indices = proven_indices + 1;
    } else {
        check_index(n, base, index);
    }
    if is_packed {
        flag_access(base, index, rhs != 0);
        if rhs == 0 {
            mov(dest, AX);
        }
        return;
    }
    if rhs == 0 {
        read_element_disp(dest, base, index, width, disp);
        return;
    }
    if !scalar_only && !rhs_in_ax && disp == 8 && update_element(n, rhs, base, index, width) {
        return;
    }
    var reg = local_register(rhs);
    if tag[rhs] <= E_NAME {
        if reg == 0 {
            reg = DX;
            atom(rhs, reg);
        }
    } else if base != AX && index != AX && index != CX {
        // Register-resident locals survive arbitrary RHS evaluation.
        if !rhs_in_ax {
            generate(rhs);
        }
    } else if !scalar_only && index != CX && generate_in_cx(rhs) {
        reg = CX;
    } else {
        // Capture the checked address before a call can replace the base.
        indexed_disp(0x8d, AX, base, index, width, disp);
        push(AX);
        generate(rhs);
        pop(CX);
        if width == 8 {
            store(AX, CX, 0);
        } else if width == 4 {
            append("\x89\x01");
        } else {
            memory(0x88, AX, CX, 0);
        }
        return;
    }
    if width == 1 {
        indexed_disp(0x88, reg, base, index, 1, disp);
    } else {
        indexed_disp(0x89, reg, base, index, width, disp);
    }
}

fn access_element(n: i64, rhs: i64, rhs_in_ax: bool) {
    access_into(n, rhs, rhs_in_ax, AX);
}

// The destination was already checked. Its repeated local expression
// cannot change before the store: generate_in_cx permits reads but no
// calls or writes, even when the other operand aliases the destination.
// Truncation commutes with wrapping add/sub and bitwise operations.
fn update_element(n: i64, rhs: i64, base: i64, index: i64, width: i64) -> bool {
    if tag[rhs] != E_BINARY || ty[rhs] != I64 {
        return false;
    }
    let group = arithmetic_group(val[rhs]);
    if group < 0 {
        return false;
    }
    var term = right[rhs];
    if !same_local_value(n, left[rhs]) {
        if val[rhs] == '-' || !same_local_value(n, term) {
            return false;
        }
        term = left[rhs];
    }
    if tag[term] == E_INT && (width < 8 || fits32(val[term])) {
        if width == 1 || fits8(val[term]) {
            indexed(if width == 1 { 0x80 } else { 0x83 }, group, base, index, width);
            byte(val[term]);
        } else {
            indexed(0x81, group, base, index, width);
            emit32(val[term]);
        }
        return true;
    }
    var reg = local_register(term);
    if reg == 0 {
        if index == CX || !generate_in_cx(term) {
            return false;
        }
        reg = CX;
    }
    indexed(group * 8 + bit(width != 1), reg, base, index, width);
    return true;
}
