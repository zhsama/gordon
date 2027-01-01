// Dead-zero-init elimination for freshly allocated arrays immediately
// overwritten across 0..n by a total, pure range loop.
fn uninit_rhs_safe(e: i64, arr: i64) -> bool {
    if e == 0 {
        return true;
    }
    let k = tag[e];
    if k < E_NAME {
        return true;
    }
    if k == E_NAME {
        return binding[e] != arr;
    }
    if k == E_UNARY || k == E_FIELD {
        return uninit_rhs_safe(left[e], arr);
    }
    if k == E_BINARY {
        let op = val[e];
        let a = left[e];
        let b = right[e];
        if ty[a] == STR {
            return false;
        }
        if (op == '/' || op == '%') && ty[a] != F64 {
            if tag[b] != E_INT || val[b] == 0 {
                return false;
            }
        }
        return uninit_rhs_safe(a, arr) && uninit_rhs_safe(b, arr);
    }
    if k == E_CALL {
        let id = val[e];
        if id != K_IF && id != B_LEN && !word_type(id) && !bit_intrinsic(id) && !(
            float_intrinsic(id) && id != B_TO_I64
        ) {
            return false;
        }
        var a = left[e];
        while a != 0 {
            if !uninit_rhs_safe(a, arr) {
                return false;
            }
            a = link[a];
        }
        return true;
    }
    return false;
}

fn uninit_array_alloc(stmt: i64) -> bool {
    if scalar_only || tag[stmt] != S_LET {
        return false;
    }
    let alloc = left[stmt];
    if tag[alloc] != E_CALL || slot[alloc] != 0 || !array_type(val[alloc]) || packed_flags(stmt) {
        return false;
    }
    if compact_vec && val[alloc] == VEC {
        return false;
    }
    let wrapper = link[stmt];
    if tag[wrapper] != S_IF || extra[wrapper] != 0 || tag[left[wrapper]] != E_BOOL || val[
        left[wrapper]
    ] == 0 {
        return false;
    }
    let init = right[wrapper];
    let limit = link[init];
    let loop = link[limit];
    if tag[init] != S_VAR || tag[limit] != S_LET || tag[loop] != S_WHILE || link[loop] != 0 {
        return false;
    }
    if val[loop] == 0 || extra[loop] != 0 || slot[loop] != 0 {
        return false;
    }
    if !zero_literal(left[init]) {
        return false;
    }
    let hi = left[limit];
    let size = extent(left[alloc]);
    if !(tag[hi] == E_CALL && val[hi] == B_LEN && refers(left[hi], stmt)) {
        if !covered_by_size(extent(hi), size) || !covered_by_size(size, extent(hi)) {
            return false;
        }
    }
    let item = val[loop];
    let action = link[link[item]];
    if action == 0 || link[action] != 0 || tag[action] != S_SET {
        return false;
    }
    let dst = left[action];
    if tag[dst] != E_INDEX || !refers(left[dst], stmt) || !refers(right[dst], item) {
        return false;
    }
    return uninit_rhs_safe(right[action], stmt);
}

fn emit_uninit_array(stmt: i64) {
    let alloc = left[stmt];
    let id = val[alloc];
    save_volatile();
    pass_args(left[alloc]);
    byte(0xe8);
    if id == BUF {
        runtime_ref(RT_BUF_UNINIT);
    } else if id == VEC32 {
        runtime_ref(RT_VEC32_UNINIT);
    } else {
        runtime_ref(RT_VEC_UNINIT);
    }
    restore_volatile();
    save_value(stmt, AX);
}
