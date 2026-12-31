// Compare integer arrays over a complete, checked prefix. If a vector
// contains a candidate, resume at its first lane and let the scalar loop
// evaluate the original exit expression. No skipped iteration can call out.
const NOT_A_LANE: i64 = 128;

fn lane_delta(access: i64, item: i64) -> i64 {
    let base = left[access];
    if tag[access] != E_INDEX || tag[base] != E_NAME || (ty[base] != VEC && ty[base] != VEC32) {
        return NOT_A_LANE;
    }
    let index = right[access];
    if refers(index, item) {
        return 0;
    }
    if tag[index] != E_BINARY || !refers(left[index], item) || tag[right[index]] != E_INT {
        return NOT_A_LANE;
    }
    var delta = val[right[index]];
    if val[index] == '-' {
        delta = -delta;
    } else if val[index] != '+' {
        return NOT_A_LANE;
    }
    // Check the unscaled value first so multiplication cannot wrap into disp8.
    if fits8(delta) && fits8(8 + delta * storage_width(ty[base])) {
        return delta;
    }
    return NOT_A_LANE;
}

fn word_pair(test: i64, item: i64) -> bool {
    if scalar_only || sse2_only || tag[test] != E_BINARY || compare_code(val[test]) == 0 {
        return false;
    }
    let a = left[test];
    let b = right[test];
    return lane_delta(a, item) != NOT_A_LANE && lane_delta(b, item) != NOT_A_LANE && storage_width(
        ty[left[a]]
    ) == storage_width(ty[left[b]]);
}

fn lane_guard(base: i64, delta: i64, head: i64) -> i64 {
    var skip = head;
    if delta < 0 {
        immediate_op(7, SI, -delta);
        skip = branch(2, skip);
    }
    // packed_span already checked the unshifted upper bound for DI.
    if base != DI || delta > 0 {
        memory(0x8d, AX, DX, delta);
        memory(0x3b, AX, base, 0);
        skip = branch(7, skip);
    }
    return skip;
}

fn scan_words(test: i64, item: i64, cursor: i64, limit: i64, witness: bool) {
    let op = val[test];
    let equal = op == T_EQ || op == T_NE;
    var match_set = witness != (op == T_NE || op == T_LE || op == T_GE);
    var a = left[test];
    var b = right[test];
    if op == '<' || op == T_GE {
        a = right[test];
        b = left[test];
    }
    let width = storage_width(ty[left[a]]);
    let da = lane_delta(a, item);
    let db = lane_delta(b, item);
    var skip = packed_span(binding[left[a]], cursor, limit);
    read_value(binding[left[b]], CX);
    skip = lane_guard(DI, da, skip);
    skip = lane_guard(CX, db, skip);
    byte(0xe8);
    runtime_ref(RT_AVX2);
    skip = branch(CC_NE, skip);
    let body = offset;
    // VMOVDQU from [RDI+RSI*width+disp8] and [RCX+RSI*width+disp8].
    let scale = 0x80 + 0x40 * bit(width == 8);
    append("\xc5\xfe\x6f\x44");
    byte(scale + 0x37);
    byte(8 + da * width);
    append("\xc5\xfe\x6f\x4c");
    byte(scale + 0x31);
    byte(8 + db * width);
    if width == 8 {
        if equal {
            vex(2, 0x29, 0, 0, 1);
        } else {
            vex(2, 0x37, 0, 0, 1);
        }
        append("\xc5\xfd\x50\xc0");
    } else {
        if !equal {
            // A vec32 (or compact vec) load zero-extends to i64.
            // min_unsigned(a,b) == a is the complement of a > b.
            vex(2, 0x3b, 1, 0, 1);
            match_set = !match_set;
        }
        vex(1, 0x76, 0, 0, 1);
        append("\xc5\xfc\x50\xc0");
    }
    let lanes = 32 / width;
    if match_set {
        pair(0x85, AX, AX);
    } else {
        immediate_op(7, AX, (1 << lanes) - 1);
    }
    let hit = branch(CC_NE, 0);
    immediate_op(0, SI, lanes);
    pair(0x39, SI, DX);
    resolve(branch(2, 0), body);
    resolve(hit, offset);
    append("\xc5\xf8\x77");
    save_value(cursor, SI);
    resolve(skip, offset);
    vector_loops = vector_loops + 1;
}
