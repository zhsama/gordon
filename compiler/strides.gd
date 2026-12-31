// A strided fill may skip scalar checks only if the final cursor is
// representable and all stores are inside the original sequence.
var strided_fills: i64 = 0;

fn stride_atom(n: i64, index: i64) -> bool {
    return tag[n] == E_INT || (tag[n] == E_NAME && binding[n] != index);
}

fn stride_base(n: i64) -> i64 {
    if scalar_only || val[n] != 0 || extra[n] != 0 {
        return 0;
    }
    let test = left[n];
    let store_node = right[n];
    let step = link[store_node];
    if tag[test] != E_BINARY || (val[test] != '<' && val[test] != T_LE) {
        return 0;
    }
    if tag[store_node] != S_SET || tag[step] != S_SET || link[step] != 0 {
        return 0;
    }
    let index = binding[left[test]];
    let access = left[store_node];
    let base = left[access];
    if tag[left[test]] != E_NAME || tag[index] != S_VAR || tag[access] != E_INDEX {
        return 0;
    }
    if tag[base] != E_NAME || !refers(right[access], index) || !refers(left[step], index) {
        return 0;
    }
    let add = right[step];
    if tag[add] != E_BINARY || val[add] != '+' || !refers(left[add], index) {
        return 0;
    }
    let limit = right[test];
    let length = tag[limit] == E_CALL && val[limit] == B_LEN && tag[left[limit]] == E_NAME;
    if !length && !stride_atom(limit, index) {
        return 0;
    }
    let value = right[store_node];
    let delta = right[add];
    if !stride_atom(value, index) || !stride_atom(delta, index) {
        return 0;
    }
    return base;
}

fn stride_prefix(n: i64) {
    let base = stride_base(n);
    if base == 0 {
        return;
    }
    let index = binding[left[left[n]]];
    let limit = right[left[n]];
    let delta = right[right[link[right[n]]]];
    let value = right[right[n]];
    save_volatile();
    atom(base, DI);
    read_value(index, SI);
    if tag[limit] == E_CALL {
        atom(left[limit], DX);
        load(DX, DX, 0);
    } else {
        atom(limit, DX);
    }
    if val[left[n]] == T_LE {
        immediate_op(0, DX, 1);
    }
    atom(delta, CX);
    atom(value, 8);
    byte(0xe8);
    if storage_width(ty[base]) == 8 {
        runtime_ref(RT_STRIDE_WORDS);
    } else if storage_width(ty[base]) == 4 {
        runtime_ref(RT_STRIDE_DWORDS);
    } else if packed_flags(binding[base]) {
        runtime_ref(RT_FLAG_STRIDE);
    } else {
        runtime_ref(RT_STRIDE_BYTES);
    }
    restore_volatile();
    save_value(index, SI);
    strided_fills = strided_fills + 1;
}
