// WebAssembly function parameters, locals and language values are i64.
// Only comparisons, control conditions and linear addresses use i32.
var wm_cells: vec32 = vec32(0);
var wm_marks: vec32 = vec32(0);
var wm_next: i64 = 0;
var wm_params: i64 = 0;
var wm_depth: i64 = 0;
var wm_strings: vec32 = vec32(0);
var wm_order: vec32 = vec32(0);
var wm_literals: i64 = 0;
var wm_end_data: i64 = 0;
var wm_static: i64 = 0;
var wm_user_base: i64 = 0;

fn wm_op(op: i64, x: i64) {
    byte(op);
    emit_uleb(x);
}

fn wm_const(x: i64) {
    byte(0x42);
    emit_sleb(x);
}

fn wm_pointer(x: i64) {
    byte(0x41);
    emit_sleb(x);
}

fn wm_get(index: i64) {
    wm_op(0x20, index);
}

fn wm_set(index: i64) {
    wm_op(0x21, index);
}

fn wm_tee(index: i64) {
    wm_op(0x22, index);
}

fn wm_runtime(name: str) {
    wm_op(0x10, wm_handler(name));
}

fn wm_guard(code: i64) {
    // A trap in the host would lose the language's diagnostic and exit code.
    append("\x45\x04\x40");
    wm_const(code);
    wm_runtime("fail");
    append("\x00\x0b");
}

fn wm_control(op: i64) -> i64 {
    byte(op);
    byte(0x40);
    wm_depth = wm_depth + 1;
    return wm_depth;
}

fn wm_end() {
    byte(0x0b);
    wm_depth = wm_depth - 1;
}

fn wm_branch(op: i64, target: i64) {
    wm_op(op, wm_depth - target);
}

fn wm_fresh() -> i64 {
    wm_next = wm_next + 1;
    return wm_next - 1;
}

fn wm_local(d: i64) -> i64 {
    if wm_cells[d] == 0 {
        wm_cells[d] = wm_fresh() + 1;
    }
    return wm_cells[d] - 1;
}

fn wm_scratch(k: i64) -> i64 {
    return wm_params + k;
}

fn wm_load(width: i64, displacement: i64) {
    if width == 8 {
        append("\x29\x03");
    } else if width == 4 {
        append("\x35\x02");
    } else {
        append("\x31\x00");
    }
    emit_uleb(displacement);
}

fn wm_store(width: i64, displacement: i64) {
    if width == 8 {
        append("\x37\x03");
    } else if width == 4 {
        append("\x3e\x02");
    } else {
        append("\x3c\x00");
    }
    emit_uleb(displacement);
}

fn wm_read(d: i64) {
    if tag[d] == D_GLOBAL {
        wm_pointer(wm_static + 8 * slot[d]);
        wm_load(8, 0);
    } else {
        wm_get(wm_local(d));
    }
}

fn wm_assign(d: i64) {
    if tag[d] == D_GLOBAL {
        wm_set(wm_scratch(0));
        wm_pointer(wm_static + 8 * slot[d]);
        wm_get(wm_scratch(0));
        wm_store(8, 0);
    } else {
        wm_set(wm_local(d));
    }
}

fn wm_literal(id: i64) {
    if wm_strings[id] == 0 {
        wm_strings[id] = wm_end_data;
        wm_order[wm_literals] = id;
        wm_literals = wm_literals + 1;
        wm_end_data = (wm_end_data + sizes[id] + 15) & -8;
        if wm_end_data > 0x7fffffff {
            fail(0, "Wasm static data exceeds 2 GiB");
        }
    }
    wm_const(wm_strings[id]);
}

fn wm_user(f: i64) {
    let name = val[f];
    if addresses[name] == 0 {
        schedule_function(f);
        addresses[name] = wm_user_base + work_end - 1;
    }
    if measure_rule(f) != 0 {
        let previous = previous_measure(f);
        if previous != 0 {
            wm_read(previous);
        } else {
            wm_const(-1);
        }
    }
    let arity = wm_arity(f);
    if arity > WM_MAX_PARAMS {
        wm_materialize(arity, 0, true);
    }
    wm_op(0x10, addresses[name]);
}

fn wm_index(n: i64) {
    // Evaluate both operands before using the scratch locals. The RHS of
    // a store can then run with the checked i32 address still on the stack.
    wm_eval(left[n]);
    wm_eval(right[n]);
    wm_set(wm_scratch(1));
    wm_set(wm_scratch(0));
    if !scalar_only && in_bounds(left[n], right[n]) {
        proven_indices = proven_indices + 1;
    } else {
        wm_get(wm_scratch(1));
        wm_get(wm_scratch(0));
        byte(0xa7);
        wm_load(8, 0);
        byte(0x54);
        wm_guard(1);
    }
    wm_get(wm_scratch(0));
    byte(0xa7);
    wm_get(wm_scratch(1));
    byte(0xa7);
    let width = element_size(ty[left[n]]);
    if width != 1 {
        wm_pointer(2 + bit(width == 8));
        byte(0x74);
    }
    byte(0x6a);
}
