// A byte store observes only the low eight bits. Recognize affine writes
// c + a*i + b*(i >> s) modulo 256. Aligned 16-byte blocks have a uniform
// shifted term for s >= 4. All other terms must be non-trapping and pure.
var fill_slope: i64 = 0;
var fill_shift: i64 = 0;
var fill_delta: i64 = 0;

fn affine_byte(n: i64, index: i64, factor: i64) -> bool {
    if tag[n] == E_INT {
        return true;
    }
    if tag[n] == E_NAME {
        if refers(n, index) {
            fill_slope = fill_slope + factor;
        }
        return true;
    }
    if tag[n] == E_UNARY && val[n] == '-' {
        return affine_byte(left[n], index, -factor);
    }
    if tag[n] != E_BINARY {
        return false;
    }
    let op = val[n];
    let a = left[n];
    let b = right[n];
    if op == '+' || op == '-' {
        var scale = factor;
        if op == '-' {
            scale = -scale;
        }
        return affine_byte(a, index, factor) && affine_byte(b, index, scale);
    }
    if op == '*' && tag[a] == E_INT {
        return affine_byte(b, index, factor * val[a]);
    }
    if tag[b] != E_INT {
        return false;
    }
    if op == '*' {
        return affine_byte(a, index, factor * val[b]);
    }
    if op == '&' && (val[b] & 255) == 255 {
        return affine_byte(a, index, factor);
    }
    if op == T_SHL {
        return affine_byte(a, index, factor << val[b]);
    }
    let shift = val[b] & 63;
    if op == T_SHR && refers(a, index) && shift >= 4 && (fill_shift == 0 || fill_shift == shift) {
        fill_shift = shift;
        fill_delta = fill_delta + factor;
        return true;
    }
    return false;
}

fn fill_prefix(n: i64) {
    let item = val[n];
    if scalar_only || item == 0 {
        return;
    }
    let init = binding[left[left[n]]];
    if !zero_literal(left[init]) {
        return;
    }
    let action = link[link[item]];
    if link[action] != 0 || tag[action] != S_SET {
        return;
    }
    let dst = left[action];
    let data = left[dst];
    if tag[dst] != E_INDEX || ty[data] != BUF || tag[data] != E_NAME || !refers(right[dst], item) {
        return;
    }
    if packed_flags(binding[data]) {
        return;
    }
    fill_slope = 0;
    fill_delta = 0;
    fill_shift = 0;
    if !affine_byte(right[action], item, 1) {
        return;
    }
    let period = fill_period(n);
    // Evaluate the intercept once by substituting i=0. The prefix routine
    // validates the captured end before writing, leaving invalid ranges scalar.
    imm(AX, 0);
    save_value(item, AX);
    generate(right[action]);
    save_volatile();
    mov(DX, AX);
    read_value(binding[data], DI);
    read_value(binding[right[left[n]]], SI);
    if period != 0 && uniform_period {
        // A full period needs no stores. Round up the residual prefix
        // only when a complete period fits in the allocation.
        mov(AX, SI);
        immediate_op(4, AX, period - 1);
        immediate_op(0, AX, 15);
        immediate_op(4, AX, -16);
        immediate_op(7, SI, period);
        cmov_ax(SI, CC_GE);
    } else if period != 0 {
        imm(AX, period);
        pair(0x39, SI, AX);
        cmov_ax(SI, CC_GT);
    }
    imm(CX, fill_slope & 255);
    imm(8, fill_shift);
    imm(9, fill_delta & 255);
    byte(0xe8);
    runtime_ref(RT_BYTE_FILL);
    restore_volatile();
    if period != 0 {
        // Below one period the scalar loop still handles the last 0..15 bytes.
        read_value(binding[right[left[n]]], CX);
        immediate_op(7, CX, period);
        let partial = branch(CC_LT, 0);
        mov(AX, CX);
        resolve(partial, offset);
    }
    save_value(init, AX);
    vector_loops = vector_loops + 1;
}
