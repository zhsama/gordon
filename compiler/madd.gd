// A vec32 store observes only the low dword. Lane-wise multiplication
// followed by wrapping addition therefore agrees with the i64 expression.
// vecf uses two separately rounded operations, including for subtraction.
var madd_loops: i64 = 0;

// Zero denotes the induction variable with no offset. A negative result
// means the address cannot be advanced by exactly one element per step.
fn lane_offset(access: i64, item: i64, kind: i64) -> i64 {
    if tag[access] != E_INDEX || ty[left[access]] != kind || local_binding(left[access]) == 0 {
        return -1;
    }
    let x = right[access];
    if refers(x, item) {
        return 0;
    }
    if tag[x] == E_BINARY && val[x] == '+' {
        if refers(left[x], item) && stride_atom(right[x], item) {
            return right[x];
        }
        if refers(right[x], item) && stride_atom(left[x], item) {
            return left[x];
        }
    }
    return -1;
}

fn load_lane(base: i64, index: i64, dest: i64) {
    if base == 0 {
        mov(dest, index);
    } else {
        atom(base, dest);
        pair(0x01, dest, index);
    }
}

fn update_term(stmt: i64) -> i64 {
    let expr = right[stmt];
    if tag[stmt] != S_SET || tag[expr] != E_BINARY {
        return 0;
    }
    let dst = left[stmt];
    if (val[expr] == '+' || val[expr] == '-') && same_local_value(dst, left[expr]) {
        return right[expr];
    }
    if val[expr] == '+' && same_local_value(dst, right[expr]) {
        return left[expr];
    }
    return 0;
}

fn madd_prefix(loop: i64) -> bool {
    let test = left[loop];
    if scalar_only || tag[test] != E_BINARY || val[test] != '<' {
        return false;
    }
    let cursor_decl = local_binding(left[test]);
    let limit = right[test];
    if cursor_decl == 0 || !stride_atom(limit, cursor_decl) {
        return false;
    }
    var item = val[loop];
    var update = right[loop];
    if item == 0 {
        let step = link[update];
        if !one_literal(addend(step)) || !refers(left[step], cursor_decl) || link[step] != 0 {
            return false;
        }
        item = cursor_decl;
    } else {
        update = link[link[item]];
        if link[update] != 0 {
            return false;
        }
    }
    let dst = left[update];
    let kind = ty[left[dst]];
    if kind != VEC32 && kind != VECF {
        return false;
    }
    let out_offset = lane_offset(dst, item, kind);
    let term = update_term(update);
    if out_offset < 0 || term == 0 {
        return false;
    }
    var scale = 0;
    var src = term;
    if tag[term] == E_BINARY && val[term] == '*' {
        scale = left[term];
        src = right[term];
        if tag[scale] == E_INDEX {
            scale = right[term];
            src = left[term];
        }
        if !stride_atom(scale, item) && tag[scale] != E_FLOAT {
            return false;
        }
    }
    let in_offset = lane_offset(src, item, kind);
    if in_offset < 0 {
        return false;
    }

    // The signed test precedes the unsigned trip count. The runtime checks
    // both full spans and the direction of any overlap before writing.
    let empty = condition(test, false, 0);
    save_volatile();
    atom(left[dst], DI);
    atom(left[src], SI);
    read_value(cursor_decl, AX);
    load_lane(out_offset, AX, DX);
    load_lane(in_offset, AX, CX);
    if scale != 0 {
        atom(scale, AX);
    } else if kind == VECF {
        imm(AX, 0x3ff0000000000000);
    } else {
        imm(AX, 1);
    }
    if val[right[update]] == '-' {
        if kind == VECF {
            append("\x48\x0f\xba\xf8\x3f");
        } else {
            append("\x48\xf7\xd8");
        }
    }
    // The scale, bound and cursor may themselves occupy R8 and R9.
    push(AX);
    read_value(cursor_decl, AX);
    atom(limit, 8);
    pop(9);
    pair(0x29, 8, AX);
    byte(0xe8);
    if kind == VECF {
        if avx2_limit {
            runtime_ref(RT_MADDF_CAPPED);
        } else {
            runtime_ref(RT_MADDF);
        }
    } else if avx2_limit {
        runtime_ref(RT_MADD32_CAPPED);
    } else {
        runtime_ref(RT_MADD32);
    }
    restore_volatile();
    accumulate(cursor_decl, AX);
    resolve(empty, offset);
    madd_loops = madd_loops + 1;
    return true;
}
