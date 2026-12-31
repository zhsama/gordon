// A search skips only comparisons whose outcome is known. The scalar loop
// rechecks the first candidate, including short-circuited effects and traps.
const SEARCH_KEY: i64 = 1;
const SEARCH_PAIR: i64 = 2;
const SEARCH_DATA: i64 = 3;

// Preserve r2 (cursor), r3 (limit) and r4 (other address). Compute the
// first payload address in r0 only after checking the entire load span.
fn asm_search_address(access: i64, item: i64, size: i64, skip: i64) {
    let bias = if size == 1 { byte_bias(access, item) } else { 0 };
    let delta = if size == 1 { 0 } else { lane_delta(access, item) };
    asm_read(binding[left[access]], 5);
    asm_load(0, 5, 0);
    if bias == 0 && delta == 0 {
        asm_unless(T_GE, 0, 3, skip);
        asm_move(1, 2);
    } else {
        // len - limit is representable for nonnegative operands. Compare
        // the offset against it before adding to a potentially huge cursor.
        asm_move(1, 3);
        asm_binary('-', I64);
        if bias != 0 {
            asm_atom(bias, 1);
            asm_unless(T_GE, 1, ASM_ZERO, skip);
        } else {
            if delta < 0 {
                asm_unless_constant(T_GE, 2, -delta, skip);
            }
            asm_imm(1, delta);
        }
        asm_unless(T_GE, 0, 1, skip);
        asm_move(0, 2);
        asm_binary('+', I64);
        asm_move(1, 0);
    }
    asm_move(0, 5);
    asm_index_address(0, 1, size);
    if asm_arch != ASM_X64 {
        asm_add_offset(0, 0, 8);
    }
}

fn asm_search_key(key: i64, reg: i64, skip: i64) {
    asm_atom(key, reg);
    if tag[key] != E_INT {
        if asm_arch == ASM_X32 {
            // The generic immediate comparison needs r1, now a live pointer.
            asm_imm(ASM_ADDR, 256);
            asm_unless(ASM_ULT, reg, ASM_ADDR, skip);
        } else {
            asm_unless_constant(ASM_ULT, reg, 256, skip);
        }
    }
}

fn asm_search(n: i64) {
    let quantified = tag[n] == E_QUANTIFIER;
    var item = if quantified { extra[n] } else { val[n] };
    let filter = if quantified { left[item] } else { search_test(n) };
    if filter == 0 {
        return;
    }
    let test = left[n];
    let cursor = if quantified { item } else { binding[left[test]] };
    if item == 0 {
        item = cursor;
    }
    // Quantifiers only accept a complete comparison. In an early exit,
    // search_test already isolated a necessary leftmost condition.
    let paired = !quantified && val[filter] == T_AND;
    let pred = if paired { left[filter] } else { filter };
    var a = byte_access(pred, item);
    var b = 0;
    var second = 0;
    var size = 1;
    var mode = SEARCH_DATA;
    if a == 0 {
        if !word_pair(pred, item) {
            return;
        }
        a = left[pred];
        b = right[pred];
        size = storage_width(ty[left[a]]);
    } else {
        let key = other_operand(pred, a);
        if tag[key] == E_INDEX {
            b = key;
        } else {
            mode = SEARCH_KEY;
            if paired {
                b = paired_byte(pred, right[filter], item);
                if b != 0 {
                    mode = SEARCH_PAIR;
                    second = other_operand(right[filter], b);
                }
            }
        }
    }
    let skip = asm_label();
    asm_checked_span(if quantified { n } else { test }, cursor, skip);
    if b != 0 {
        asm_search_address(b, item, size, skip);
        asm_move(4, 0);
    }
    asm_search_address(a, item, size, skip);
    asm_move(1, 0);
    if mode != SEARCH_DATA {
        asm_search_key(other_operand(pred, a), 0, skip);
        if mode == SEARCH_PAIR {
            asm_search_key(second, 5, skip);
        }
    }
    let op = if quantified && val[n] == K_FORALL { asm_inverse(val[pred]) } else { val[pred] };
    if asm_arch == ASM_A64 {
        neon_search(size, op, mode);
    } else {
        sse_search(size, op, mode);
    }
    asm_write(cursor, 2);
    asm_place(skip);
    vector_loops = vector_loops + 1;
}
