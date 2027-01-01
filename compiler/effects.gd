// A writable argument owns either one array or the direct array fields of
// a flat record. Nested references stay outside the verified ownership model.
fn effect_type(t: i64) -> bool {
    if array_type(t) {
        return true;
    }
    if t < USER_NAME || tag[items[t]] != D_STRUCT {
        return false;
    }
    var field = left[items[t]];
    var found = false;
    while field != 0 {
        if ty[field] >= USER_NAME {
            return false;
        }
        found = found || array_type(ty[field]);
        field = link[field];
    }
    return found;
}

// A single comma-separated clause produces consecutive rules. Bind every
// name first so an ensures clause may use old before the modifies clause.
fn next_effect(rule: i64) -> i64 {
    let next = link[rule];
    return if tag[next] == S_MODIFIES { next } else { 0 };
}

fn modified_parameter(p: i64) -> bool {
    return tag[p] == D_PARAM && right[p] != 0;
}

fn bind_modifiers(f: i64) {
    var rule = find_rule(f, S_MODIFIES);
    while rule != 0 {
        let a = left[rule];
        let p = if tag[a] == E_NAME { locals[val[a]] } else { 0 };
        if tag[p] != D_PARAM || !effect_type(ty[p]) {
            bad(
                a,
                "modifies requires a buf, vec32, vec or vecf parameter or a flat record containing arrays"
            );
        }
        if modified_parameter(p) {
            named_error(a, "duplicate modifies parameter: ", val[a]);
        }
        right[p] = rule;
        rule = next_effect(rule);
    }
}

fn check_old(n: i64, concrete: bool) -> i64 {
    if concrete && contract_kind != S_ENSURES && contract_kind != S_INVARIANT {
        bad(n, "old is only valid in ensures or invariant");
    }
    let a = left[n];
    if a == 0 || link[a] != 0 {
        arity_error(n);
    }
    if !concrete {
        return 0;
    }
    if tag[a] != E_NAME || !modified_parameter(locals[val[a]]) {
        bad(n, "old expects a parameter declared by modifies");
    }
    let t = check_expr(a, 0);
    let effect = right[binding[a]];
    if !proof_clause && slot[effect] == 0 {
        reserve(effect);
        if t >= USER_NAME {
            // Record fields live below the snapshot pointer in this frame.
            frame = frame + list_size(left[items[t]]);
        }
    }
    binding[n] = effect;
    return t;
}

fn next_array_field(start: i64) -> i64 {
    var field = start;
    while field != 0 && !array_type(ty[field]) {
        field = link[field];
    }
    return field;
}

fn first_part(p: i64) -> i64 {
    let t = ty[p];
    if array_type(t) {
        return p;
    }
    if t >= USER_NAME && tag[items[t]] == D_STRUCT {
        return next_array_field(left[items[t]]);
    }
    return 0;
}

fn next_part(p: i64, part: i64) -> i64 {
    if p == part {
        return 0;
    }
    return next_array_field(link[part]);
}

fn read_part(p: i64, part: i64, reg: i64) {
    read_value(p, reg);
    if p != part {
        load(reg, reg, slot[part] * 8);
    }
}

fn x86_distinct(group: vec32, count: i64, limit: i64) {
    // All incoming arguments are in frame slots or the binding register
    // bank. SI, DI, AX, CX and DX remain free across this leaf check.
    immediate_op(5, SP, 8 * count);
    var i = 0;
    while i < count {
        read_part(group[2 * i + 1], group[2 * i + 2], AX);
        store(AX, SP, 8 * i);
        i = i + 1;
    }
    mov(SI, SP);
    memory(0x8d, DX, SP, 8 * count);
    memory(0x8d, CX, SP, 8 * limit);
    let outer = offset;
    load(AX, SI, 0);
    immediate_op(0, SI, 8);
    mov(DI, SI);
    let inner = offset;
    memory(0x3b, AX, DI, 0);
    trap_if(CC_EQ, RT_REQUIRE);
    immediate_op(0, DI, 8);
    pair(0x39, DI, DX);
    resolve(branch(CC_NE, 0), inner);
    pair(0x39, SI, CX);
    resolve(branch(CC_NE, 0), outer);
    immediate_op(0, SP, 8 * count);
}

fn x86_effect(effect: i64) {
    let writable = binding[left[effect]];
    let t = ty[writable];
    if array_type(t) {
        read_value(writable, DI);
        imm(SI, element_size(t));
        runtime_call(RT_SNAPSHOT);
    } else {
        var field = left[items[t]];
        let base = -8 * (slot[effect] + list_size(field));
        while field != 0 {
            read_part(writable, field, DI);
            if array_type(ty[field]) {
                imm(SI, element_size(ty[field]));
                runtime_call(RT_SNAPSHOT);
            } else {
                mov(AX, DI);
            }
            store(AX, BP, base + slot[field] * 8);
            field = link[field];
        }
        memory(0x8d, AX, BP, base);
    }
    save_value(effect, AX);
}

fn x86_drop(effect: i64) {
    let writable = binding[left[effect]];
    var part = first_part(writable);
    while part != 0 {
        read_value(effect, DI);
        if part != writable {
            load(DI, DI, slot[part] * 8);
        }
        imm(SI, element_size(ty[part]));
        runtime_call(RT_RELEASE_SNAPSHOT);
        part = next_part(writable, part);
    }
}

// Check the entire writable set once, before allocating any snapshots.
// Only executable old expressions need storage, shared by all their uses.
fn enter_effects(f: i64, first: i64, backend: i64) {
    distinct(f, backend);
    var rule = first;
    while rule != 0 {
        if slot[rule] != 0 {
            if backend == BACKEND_ELF {
                x86_effect(rule);
            } else if backend == BACKEND_LLVM {
                ll_effect(rule);
            } else if backend == BACKEND_C {
                c_effect(rule);
            } else if backend == BACKEND_WASM {
                wm_effect(rule);
            } else {
                asm_effect(rule);
            }
        }
        rule = next_effect(rule);
    }
}

fn leave_effects(first: i64, backend: i64) {
    var rule = first;
    while rule != 0 {
        if slot[rule] != 0 {
            if backend == BACKEND_ELF {
                x86_drop(rule);
            } else if backend == BACKEND_LLVM {
                ll_drop(rule);
            } else if backend == BACKEND_C {
                c_drop(rule);
            } else if backend == BACKEND_WASM {
                wm_drop(rule);
            } else {
                asm_drop(rule);
            }
        }
        rule = next_effect(rule);
    }
}
