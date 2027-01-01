// A private buf used only for monotone flags carries one bit per logical
// byte. Account for every reference, so calls, aliases and text snapshots
// always keep the normal representation. Saturated counts are ineligible.
var may_have_flags: bool = false;
var flag_state: buf = buf(0);
var flag_arrays: i64 = 0;
const MARKING: i64 = 1;
const OTHER_STORES: i64 = 2;
const PACKED_FLAGS: i64 = 3;

fn classify_flags() {
    if scalar_only || !may_have_flags {
        return;
    }
    flag_state = buf(nodes + 1);
    let direct = buf(nodes + 1);
    var n = 1;
    while n <= nodes {
        let k = tag[n];
        let a = left[n];
        if k == E_INDEX || (k == E_CALL && val[n] == B_LEN) {
            if tag[a] == E_NAME && ty[a] == BUF && slot[a] == 0 && direct[binding[a]] < 255 {
                direct[binding[a]] = direct[binding[a]] + 1;
            }
        } else if k == S_SET && tag[a] == E_INDEX && !one_literal(right[n]) {
            flag_state[binding[left[a]]] = OTHER_STORES;
        } else if k == S_WHILE {
            let d = binding[stride_base(n)];
            if d != 0 && flag_state[d] == 0 {
                flag_state[d] = MARKING;
            }
        }
        n = n + 1;
    }
    n = 1;
    while n <= nodes {
        if flag_state[n] == MARKING && tag[n] == S_LET && ty[n] == BUF {
            let init = left[n];
            if tag[init] == E_CALL && val[init] == BUF && direct[n] < 255 && direct[n] == payload_uses[
                n
            ] {
                flag_state[n] = PACKED_FLAGS;
                flag_arrays = flag_arrays + 1;
            }
        }
        n = n + 1;
    }
}

fn packed_flags(d: i64) -> bool {
    return flag_arrays != 0 && flag_state[d] == PACKED_FLAGS;
}

fn allocate_flags(d: i64) {
    generate(left[left[d]]);
    mov(DI, AX);
    runtime_call(RT_FLAGS);
    save_value(d, AX);
}

// BT and BTS address the logical bit by the same checked index. Qword
// rounding in rt_flags keeps even the final partial word inside the object.
fn flag_access(base: i64, index: i64, writing: bool) {
    if !writing {
        // A pending stride cannot affect indices below its first deferred bit.
        memory(0x3b, index, base, -8);
        let ready = branch(2, 0);
        push(DI);
        mov(DI, base);
        byte(0xe8);
        runtime_ref(RT_FLUSH_FLAGS);
        pop(DI);
        resolve(ready, offset);
    }
    rex(index, 0, base);
    byte(0x0f);
    byte(0xa3 + 8 * bit(writing));
    byte(0x40 | ((index & 7) << 3) | (base & 7));
    if (base & 7) == 4 {
        byte(0x24);
    }
    byte(8);
    if !writing {
        setcc(2);
    }
}

// All vec aliases, including arguments and record fields, use one layout.
// Initially every element is zero. Inductively, reads fit in a dword if
// every store preserves the invariant. One unknown store rejects the layout.
var compact_vec: bool = false;

fn fits_dword(n: i64, previous: i64, depth: i64) -> bool {
    if depth == 0 {
        return false;
    }
    if tag[n] == E_INT {
        return val[n] >= 0 && val[n] <= 0xffffffff;
    }
    if tag[n] == E_INDEX {
        return true;
    }
    if tag[n] == E_NAME {
        let d = binding[n];
        // A let captures its initializer before any later reassignment.
        if tag[d] == S_LET && ty[left[d]] == I64 {
            return fits_dword(left[d], 0, depth - 1);
        }
        if tag[d] == S_VAR && previous != 0 && refers(left[previous], d) {
            return fits_dword(right[previous], 0, depth - 1);
        }
    }
    if tag[n] == E_BINARY {
        if val[n] == '%' {
            let upper = index_max(n, depth);
            return upper >= 0 && upper <= 0xffffffff;
        }
        if val[n] == '&' {
            return fits_dword(right[n], previous, depth - 1) || fits_dword(
                left[n],
                previous,
                depth - 1
            );
        }
        if val[n] == T_SHR {
            return fits_dword(left[n], previous, depth - 1);
        }
    }
    return false;
}

// Keep the allocation and old() snapshot sizes unchanged. Only element
// addressing, transfers and reductions use the compact payload stride.
fn storage_width(t: i64) -> i64 {
    if t == VEC && compact_vec {
        return 4;
    }
    return element_size(t);
}
