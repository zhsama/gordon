// Only a total expression independent of the accumulator may be sampled
// outside an iteration. Degrees above three include unsupported expressions.
var series_loops: i64 = 0;

// 3 * SERIES_INV3 == 1 modulo 2^64. Divide exact multiples of three
// after wrapping, but cancel any factors of two before multiplying.
const SERIES_INV3: i64 = 0xaaaaaaaaaaaaaaab;

fn series_degree(n: i64, item: i64, dest: i64) -> i64 {
    let kind = tag[n];
    if kind == E_INT {
        return 0;
    }
    if kind == E_NAME && binding[n] != dest {
        return bit(binding[n] == item);
    }
    if kind == E_UNARY || (kind == E_CALL && word_type(val[n])) {
        return series_degree(left[n], item, dest);
    }
    if kind != E_BINARY {
        return 4;
    }
    let op = val[n];
    if op != '+' && op != '-' && op != '*' && op != T_SHL {
        return 4;
    }
    let a = series_degree(left[n], item, dest);
    let b = series_degree(right[n], item, dest);
    if op == '*' {
        return a + b;
    }
    if op == T_SHL && b != 0 {
        return 4;
    }
    return if a > b { a } else { b };
}

// A successful plan contains no nested loop or quantifier. Each backend
// can sample it at up to four points without overwriting the plan.
var series_start: i64 = 0;
var series_limit: i64 = 0;
var series_item: i64 = 0;
var series_dest: i64 = 0;
var series_term: i64 = 0;
var series_order: i64 = 0;
var series_subtract: bool = false;

fn matches_series(n: i64) -> bool {
    if scalar_only {
        return false;
    }
    var expr = 0;
    if tag[n] == E_QUANTIFIER {
        if val[n] != K_FOLD_LEFT {
            return false;
        }
        series_item = extra[n];
        series_start = series_item;
        series_limit = n;
        series_dest = right[series_item];
        expr = left[series_item];
    } else {
        let item = val[n];
        if item == 0 || extra[n] != 0 {
            return false;
        }
        let update = link[link[item]];
        if tag[update] != S_SET || link[update] != 0 || tag[left[update]] != E_NAME {
            return false;
        }
        series_dest = binding[left[update]];
        if tag[series_dest] != S_VAR {
            return false;
        }
        series_item = item;
        series_start = binding[left[left[n]]];
        series_limit = binding[right[left[n]]];
        expr = right[update];
    }
    series_term = sum_term(expr, series_dest);
    if series_term == 0 {
        return false;
    }
    let degree = series_degree(series_term, series_item, series_dest);
    if degree > 3 {
        return false;
    }
    series_order = degree;
    series_subtract = val[expr] == '-';
    return true;
}

fn plan_series(n: i64) -> bool {
    if !matches_series(n) {
        return false;
    }
    series_loops = series_loops + 1;
    return true;
}

// Form the binomial weights without losing bit 63 of an unsigned count.
// The arithmetic shift followed by a mask also works on 32-bit targets.
fn series_half() {
    asm_imm(1, 1);
    asm_binary(T_SHR, I64);
    asm_imm(1, 0x7fffffffffffffff);
    asm_binary('&', I64);
}

// T(n) = binom(n, 2). Leave the original n in logical register 2.
fn series_pairs() {
    asm_move(2, 0);
    series_half();
    asm_move(3, 0);
    asm_add_offset(0, 2, -1);
    asm_imm(1, 1);
    asm_binary('|', I64);
    asm_move(1, 3);
    asm_binary('*', I64);
}

// The count is in register 0, and the item holds the lower bound. Only
// sampling needs the Linux x86-64 local-variable convention. Registers
// 0..3 in the shared arithmetic emitter are all scratch under both ABIs.
fn polynomial_sum(linux_x86: bool) {
    asm_stack(-48);
    asm_store(0, ASM_SP, 0);
    var j = 0;
    while j <= series_order {
        if linux_x86 {
            if j > 0 {
                read_value(series_item, AX);
                immediate_op(0, AX, 1);
                save_value(series_item, AX);
            }
            generate(series_term);
        } else {
            if j > 0 {
                asm_read(series_item, 0);
                asm_add_offset(0, 0, 1);
                asm_write(series_item, 0);
            }
            asm_eval(series_term);
        }
        asm_store(0, ASM_SP, 8 + j * 8);
        j = j + 1;
    }
    // Replace f(lo + j) with the j-th forward difference at lo. Descending
    // order keeps the left operand of each subtraction from the prior row.
    var order = 1;
    while order <= series_order {
        j = series_order;
        while j >= order {
            asm_load(0, ASM_SP, 8 + j * 8);
            asm_load(1, ASM_SP, j * 8);
            asm_binary('-', I64);
            asm_store(0, ASM_SP, 8 + j * 8);
            j = j - 1;
        }
        order = order + 1;
    }
    // n*f0 + T(n) * (d1 + (n - 2) * d2 / 3), all modulo 2^64.
    asm_load(0, ASM_SP, 0);
    asm_add_offset(0, 0, -2);
    asm_imm(1, SERIES_INV3);
    asm_binary('*', I64);
    asm_load(1, ASM_SP, 24);
    asm_binary('*', I64);
    asm_load(1, ASM_SP, 16);
    asm_binary('+', I64);
    asm_store(0, ASM_SP, 24);
    asm_load(0, ASM_SP, 0);
    series_pairs();
    asm_load(1, ASM_SP, 24);
    asm_binary('*', I64);
    asm_move(1, 2);
    asm_move(2, 0);
    asm_load(0, ASM_SP, 8);
    asm_binary('*', I64);
    asm_move(1, 2);
    asm_binary('+', I64);
    if series_order == 3 {
        // In four consecutive integers ending at n, the even terms are
        // 2h and 2(h-1), h=floor(n/2). This cancels all three factors of
        // two in 4!. The two remaining odd terms come from setting bit 0.
        asm_store(0, ASM_SP, 8);
        asm_load(0, ASM_SP, 0);
        series_half();
        series_pairs();
        asm_load(1, ASM_SP, 32);
        asm_binary('*', I64);
        asm_imm(1, SERIES_INV3);
        asm_binary('*', I64);
        j = 1;
        while j <= 3 {
            asm_move(2, 0);
            asm_load(0, ASM_SP, 0);
            asm_add_offset(0, 0, -j);
            asm_imm(1, 1);
            asm_binary('|', I64);
            asm_move(1, 2);
            asm_binary('*', I64);
            j = j + 2;
        }
        asm_load(1, ASM_SP, 8);
        asm_binary('+', I64);
    }
    asm_stack(48);
}

// For increasing signed bounds the unsigned difference gives the exact
// number of iterations, including ranges longer than INT64_MAX.
fn emit_series(n: i64) -> bool {
    if !plan_series(n) {
        return false;
    }
    read_value(series_start, AX);
    read_value(series_limit, CX);
    pair(0x29, CX, AX);
    let empty = branch(CC_LE, 0);
    // In a fold, sampling the second term overwrites the lower bound.
    if series_order > 0 && series_item != series_start {
        save_value(series_item, AX);
    }
    if series_order >= 2 {
        mov(AX, CX);
        polynomial_sum(true);
    } else {
        emit_linear_sum();
    }
    read_value(series_dest, CX);
    if series_subtract {
        pair(0x29, CX, AX);
    } else {
        pair(0x01, CX, AX);
    }
    save_value(series_dest, CX);
    resolve(empty, offset);
    return true;
}

fn emit_linear_sum() {
    push(CX);
    generate(series_term);
    if series_order == 1 {
        push(AX);
        read_value(series_start, AX);
        immediate_op(0, AX, 1);
        save_value(series_item, AX);
        generate(series_term);
        pop(CX);
        pair(0x29, AX, CX);
        mov(SI, AX);
    } else {
        mov(CX, AX);
    }
    pop(AX);
    if series_order == 1 {
        mov(DI, AX);
    }
    multiply(CX);
    if series_order == 1 {
        // n * first + step * n * (n - 1) / 2 in wrapping arithmetic.
        // Preserve bit 64 until after division (mul rdi; shrd rax,rdx,1).
        mov(CX, AX);
        mov(AX, DI);
        immediate_op(5, DI, 1);
        append("\x48\xf7\xe7\x48\x0f\xac\xd0\x01");
        multiply(SI);
        pair(0x01, AX, CX);
    }
}

// A linear sum equals (n - triangle) * f(lo) + triangle * f(lo + 1).
// Factor out the even divisor before multiplying so no backend needs a
// double-width product. Only the shift needs an unsigned interpretation.
fn asm_series(n: i64) -> bool {
    if !plan_series(n) {
        return false;
    }
    let done = asm_label();
    asm_read(series_limit, 0);
    asm_read(series_start, 1);
    asm_unless('<', 1, 0, done);
    if series_order > 0 && series_item != series_start {
        asm_write(series_item, 1);
    }
    asm_binary('-', I64);
    if series_order >= 2 {
        polynomial_sum(false);
    } else {
        asm_linear_sum();
    }
    if series_subtract {
        asm_unary('-', I64);
    }
    asm_read(series_dest, 1);
    asm_binary('+', I64);
    asm_write(series_dest, 0);
    asm_place(done);
    return true;
}

fn asm_linear_sum() {
    if series_order == 1 {
        series_pairs();
        asm_push(false);
        asm_move(1, 0);
        asm_move(0, 2);
        asm_binary('-', I64);
    }
    asm_push(false);
    asm_eval(series_term);
    asm_pop(1);
    asm_binary('*', I64);
    if series_order == 1 {
        asm_push(false);
        asm_read(series_item, 0);
        asm_add_offset(0, 0, 1);
        asm_write(series_item, 0);
        asm_eval(series_term);
        asm_pop(2);
        asm_pop(1);
        asm_binary('*', I64);
        asm_move(1, 2);
        asm_binary('+', I64);
    }
}
