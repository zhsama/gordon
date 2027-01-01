// Inline small call-free leaves. A leaf cannot call another function,
// so only one set of parameter bindings needs to be saved at a time.
var inline_save: vec = vec(8);
var inlined_calls: i64 = 0;

fn inline_budget(n: i64, remaining: i64, repeated: bool) -> i64 {
    if n == 0 || remaining < 0 {
        return remaining;
    }
    if tag[n] == E_CALL && val[n] == K_IF {
        let test = left[n];
        let yes = link[test];
        let after_test = inline_budget(test, remaining - 1, repeated);
        let after_yes = inline_budget(yes, after_test, repeated);
        return inline_budget(link[yes], after_yes, repeated);
    }
    if tag[n] == E_CALL && bit_intrinsic(val[n]) {
        let id = val[n];
        // Without optional CPU features, these two expand to mask-and-shift sequences.
        let large = id == B_COUNT_ONES || id == B_REVERSE_BITS;
        let cost = if repeated && large { 12 } else { 1 };
        let rest = inline_budget(left[n], remaining - cost, repeated);
        if rotation(id) {
            return inline_budget(link[left[n]], rest, repeated);
        }
        return rest;
    }
    if tag[n] == E_MATCH || tag[n] == E_QUANTIFIER || (
        tag[n] == E_CALL && val[n] != B_LEN && !word_type(val[n])
    ) {
        return -1;
    }
    // String equality uses a runtime call, which clobbers argument registers.
    if tag[n] == E_BINARY && ty[left[n]] == STR {
        return -1;
    }
    // At multiple call sites, account for duplicated bounds checks and
    // the zero and overflow guards on signed division.
    var cost = 1;
    if repeated && tag[n] == E_INDEX {
        cost = 3;
    } else if repeated && tag[n] == E_BINARY && word_type(ty[n]) && (val[n] == '/' || val[n] == '%') {
        cost = 5;
    }
    let budget = inline_budget(left[n], remaining - cost, repeated);
    return inline_budget(right[n], budget, repeated);
}

// Expression-only leaves can keep the incoming argument registers. Move
// just RDX and RCX, which are also used by arithmetic and indexed loads.
const LEAF_REG: str = "\x07\x06\x0a\x0b\x08\x09";

fn emit_leaf(f: i64) -> bool {
    let body = right[f];
    if scalar_only || extra[f] != 0 || tag[body] != S_RETURN || link[body] != 0 {
        return false;
    }
    let e = left[body];
    if e == 0 || list_size(left[f]) > len(LEAF_REG) || inline_budget(e, 64, false) < 0 {
        return false;
    }
    var p = left[f];
    var i = 0;
    register_count = 0;
    while p != 0 {
        registers[p] = LEAF_REG[i];
        mov(LEAF_REG[i], ARG_REG[i]);
        p = link[p];
        i = i + 1;
    }
    dbg_note(body);
    generate(e);
    byte(0xc3);
    return true;
}

// A branch can consume a predicate directly, without materializing a bool.
// Return -1 on failure. Success returns the branch list, or zero for a value.
fn inline_leaf(call: i64, cc: i64, head: i64) -> i64 {
    let f = binding[call];
    let body = right[f];
    if scalar_only || debug_info || tag[f] != D_FN || extra[f] != 0 {
        return -1;
    }
    if tag[body] == S_VAR && cc == 0 && inline_parity(call, f) {
        return 0;
    }
    let repeated = prev_call[incoming[val[f]]] != 0;
    var ret = body;
    var budget = 32;
    // A single-use leaf can capture up to two intermediate words in the
    // same scratch registers normally used for non-register arguments.
    var temps = 0;
    while tag[ret] == S_LET {
        if repeated || temps == 2 || (!word_type(ty[ret]) && ty[ret] != BOOL) {
            return -1;
        }
        budget = inline_budget(left[ret], budget - 1, false);
        temps = temps + 1;
        ret = link[ret];
    }
    let e = left[ret];
    if tag[ret] != S_RETURN || link[ret] != 0 || e == 0 {
        return -1;
    }
    if repeated {
        // A direct branch saves both boolean materialization and a second test.
        budget = if cc == 0 { 6 } else { 12 };
    }
    if inline_budget(e, budget, repeated) < 0 {
        return -1;
    }
    // DI and SI are outside BANK and borrowed only in call-free code.
    // Once DI is live, require the same scratch discipline as emit_leaf.
    var first = 0;
    var second = 0;
    var a = left[call];
    var i = 0;
    while a != 0 {
        if i >= len(ARG_REG) {
            return -1;
        }
        if local_register(a) == 0 {
            if first == 0 {
                first = a;
            } else if second == 0 && inline_budget(a, 32, false) >= 0 {
                second = a;
            } else {
                return -1;
            }
        }
        a = link[a];
        i = i + 1;
    }
    if temps + bit(first != 0) + bit(second != 0) > 2 {
        return -1;
    }
    // Evaluate once in source order, even for unused parameters. Nested
    // calls can reuse inline_save until we start binding the outer leaf.
    if first != 0 {
        emit_argument(first, DI);
    }
    if second != 0 {
        emit_argument(second, SI);
    }
    a = left[call];
    var p = left[f];
    i = 0;
    while a != 0 {
        inline_save[i] = registers[p];
        if a == first {
            registers[p] = DI;
        } else if a == second {
            registers[p] = SI;
        } else {
            registers[p] = local_register(a);
        }
        a = link[a];
        p = link[p];
        i = i + 1;
    }
    var temp = body;
    var reg = if first == 0 { DI } else { SI };
    while temp != ret {
        inline_save[i] = registers[temp];
        emit_argument(left[temp], reg);
        registers[temp] = reg;
        temp = link[temp];
        i = i + 1;
        reg = SI;
    }
    var result_head = 0;
    if cc == 0 {
        generate(e);
    } else {
        result_head = condition(e, cc == CC_NE, head);
    }
    p = left[f];
    i = 0;
    while p != 0 {
        registers[p] = inline_save[i];
        p = link[p];
        i = i + 1;
    }
    temp = body;
    while temp != ret {
        registers[temp] = inline_save[i];
        temp = link[temp];
        i = i + 1;
    }
    inlined_calls = inlined_calls + 1;
    return result_head;
}

// A counted parity leaf has a fixed scratch convention and no frame.
// Avoid duplicating its bounded suffix table across multiple call sites.
fn inline_parity(call: i64, f: i64) -> bool {
    let state = right[f];
    if tag[state] != S_VAR || link[left[f]] != 0 || !refers(left[state], left[f]) || prev_call[
        incoming[val[f]]
    ] != 0 {
        return false;
    }
    let count = link[state];
    let loop = link[count];
    let ret = link[loop];
    if tag[count] != S_VAR || !zero_literal(left[count]) || tag[ret] != S_RETURN || link[ret] != 0 || !refers(
        left[ret],
        count
    ) || parity_counter(loop) != count || !refers(left[left[loop]], state) {
        return false;
    }
    generate(left[call]);
    imm(DX, 0);
    emit_parity(loop);
    mov(AX, DX);
    inlined_calls = inlined_calls + 1;
    return true;
}
