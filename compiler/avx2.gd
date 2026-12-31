// VEX.256.66.W0 register form. Extension bits and the first source are
// one's complements of the hardware register numbers.
var sse2_only: bool = false;
var wide_masks: bool = false;

fn vex(map: i64, op: i64, dst: i64, a: i64, b: i64) {
    byte(0xc4);
    byte((0xe0 | map) ^ ((dst & 8) << 4) ^ ((b & 8) << 2));
    byte(0x7d ^ (a << 3));
    byte(op);
    byte(0xc0 | ((dst & 7) << 3) | (b & 7));
}

fn preceding_bytes(current: i64) {
    // PALIGNR works in separate 128-bit lanes. Pair each half with
    // its predecessor before shifting, including at byte 16.
    vex(3, 0x46, 15, 4, current);
    byte(0x21);
    vex(3, 0x0f, 4, current, 15);
    byte(15);
}

fn widen_inputs() {
    var i = 1;
    while i < mask_top {
        if i < 4 || (i == 4 && mask_previous != 0) || (
            i >= 5 && (mask_slots[i] < 0 || tag[mask_slots[i]] != S_LET)
        ) {
            vex(2, 0x78, i, 0, i);
        }
        i = i + 1;
    }
}

fn finish_wide_masks() {
    if mask_previous != 0 {
        vex(3, 0x39, 4, 0, 4);
        byte(1);
    }
    append("\xc5\xf8\x77");
    if mask_previous != 0 {
        packed(0x73, 3, 4);
        byte(15);
    }
}

fn wide_prefix(loop: i64) -> i64 {
    if sse2_only {
        return 0;
    }
    memory(0x8d, AX, SI, 128);
    pair(0x39, AX, DX);
    var narrow = branch(7, 0);
    byte(0xe8);
    runtime_ref(RT_AVX2);
    narrow = branch(CC_NE, narrow);
    pair(0x29, DX, SI);
    immediate_op(4, DX, -32);
    pair(0x01, DX, SI);
    widen_inputs();
    let table = buf(16);
    var lookup = 0;
    var address = 0;
    // The trial reserved [5, mask_top) for persistent values and
    // [mask_floor, 16) for temporaries. Only a gap can hold the table.
    if mask_top < mask_floor && carry_table(table) {
        lookup = mask_top;
        // VBROADCASTI128 copies the table into both shuffle lanes.
        byte(0xc4);
        byte(0xe2 ^ ((lookup & 8) << 4));
        append("\x7d\x5a");
        byte(0x05 | ((lookup & 7) << 3));
        address = offset;
        emit32(0);
    }
    let body = mask_start();
    append("\xc5\xfe\x6f\x44\x37\x08");
    // The SSE2 trial already checked every predicate and register.
    wide_masks = true;
    assert(mask_body(link[link[right[loop]]], lookup));
    batch_counts(body);
    wide_masks = false;
    finish_wide_masks();
    let done = branch(ALWAYS, 0);
    if lookup != 0 {
        resolve(address, offset);
        append(text(table, 16));
    }
    resolve(narrow, offset);
    return done;
}
