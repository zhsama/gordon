// A mask is 16 bytes, each zero or 0xff. Persistent registers grow up
// from XMM5. Expression temporaries grow down from XMM15. XMM0 is the
// input block, XMM1..3 are splats of 0, 1 and 255, XMM4 holds the carry.
var mask_slots: vec = vec(16);
var mask_top: i64 = 0;
var mask_floor: i64 = 0;
var mask_item: i64 = 0;
var mask_byte: i64 = 0;
var mask_parameter: i64 = 0;
var mask_data: i64 = 0;
var mask_reads: i64 = 0;
var mask_previous: i64 = 0;
var mask_next: i64 = 0;
var mask_code: buf = buf(512);
var mask_loops: i64 = 0;

// SSE2 register-register instructions with the 66 0F prefix.
fn packed(op: i64, dst: i64, src: i64) {
    if wide_masks {
        var a = dst;
        if op == 0x6f {
            a = 0;
        }
        vex(1, op, dst, a, src);
        return;
    }
    sse_pair(op, dst, src);
}

fn splat(dst: i64, value: i64) {
    imm(AX, value * 0x01010101);
    packed(0x6e, dst, AX);
    packed(0x70, dst, dst);
    byte(0);
}

// Slot keys are declarations, counter updates or complemented bytes.
fn mask_slot(key: i64) -> i64 {
    var i = 5;
    while i < mask_top {
        if mask_slots[i] == key {
            return i;
        }
        i = i + 1;
    }
    return 0;
}

fn reserve_mask(key: i64) -> i64 {
    // A later counter or constant is live across the whole loop, including
    // the deepest expression emitted before this slot was requested.
    if mask_top >= mask_floor {
        return 0;
    }
    mask_slots[mask_top] = key;
    mask_top = mask_top + 1;
    return mask_top - 1;
}

fn mask_constant(value: i64) -> i64 {
    if value < 0 || value > 255 {
        return 0;
    }
    if value <= 1 {
        return value + 1;
    }
    if value == 255 {
        return 3;
    }
    let existing = mask_slot(~value);
    if existing != 0 {
        return existing;
    }
    return reserve_mask(~value);
}

fn same_byte(n: i64) -> bool {
    if mask_parameter != 0 {
        return refers(n, mask_parameter);
    }
    if mask_byte != 0 && refers(n, mask_byte) {
        return true;
    }
    if tag[n] != E_INDEX || !byte_sequence(ty[left[n]]) || !refers(right[n], mask_item) {
        return false;
    }
    let base = left[n];
    if tag[base] != E_NAME || packed_flags(binding[base]) {
        return false;
    }
    if mask_data == 0 {
        mask_data = binding[base];
    }
    mask_reads = mask_reads + 1;
    return mask_data == binding[base];
}

fn byte_bound(n: i64) -> i64 {
    return val[right[n]] + bit(val[n] == '>') - bit(val[n] == '<');
}

fn lower_bound_test(n: i64) -> i64 {
    var lower = left[n];
    var upper = right[n];
    if tag[lower] != E_BINARY || tag[upper] != E_BINARY {
        return 0;
    }
    if val[lower] == '<' || val[lower] == T_LE {
        lower = right[n];
        upper = left[n];
    }
    if (val[lower] != '>' && val[lower] != T_GE) || (val[upper] != '<' && val[upper] != T_LE) {
        return 0;
    }
    return lower;
}

fn packed_input(op: i64, dst: i64, k: i64) {
    if wide_masks {
        vex(1, op, dst, 0, k);
    } else {
        packed(0x6f, dst, 0);
        packed(op, dst, k);
    }
}

fn byte_predicate(n: i64, dst: i64) -> bool {
    let a = left[n];
    let b = right[n];
    let op = val[n];
    if tag[b] != E_INT || compare_code(op) == 0 || !same_byte(a) {
        return false;
    }
    let k = mask_constant(byte_bound(n));
    if k == 0 {
        return false;
    }
    if op == T_EQ || op == T_NE {
        packed_input(0x74, dst, k);
        if op == T_NE {
            packed(0xef, dst, 3);
        }
    } else {
        // min(x,k) == x iff x <= k. MAX gives the unsigned lower bound.
        packed_input(0xda + bit(op == T_GE || op == '>') * 4, dst, k);
        packed(0x74, dst, 0);
    }
    return true;
}

fn named_mask(n: i64) -> i64 {
    if tag[n] != E_NAME {
        return 0;
    }
    if mask_previous != 0 && binding[n] == mask_previous && mask_slot(mask_next) != 0 {
        return 4;
    }
    return mask_slot(binding[n]);
}

// PANDN can consume two available masks without an extra register for !a.
fn and_not_mask(negated: i64, other: i64, dst: i64) -> bool {
    if tag[negated] != E_UNARY || val[negated] != '!' {
        return false;
    }
    let a = named_mask(left[negated]);
    let b = named_mask(other);
    if a == 0 || b == 0 {
        return false;
    }
    if wide_masks {
        vex(1, 0xdf, dst, a, b);
    } else {
        packed(0x6f, dst, a);
        packed(0xdf, dst, b);
    }
    return true;
}

fn mask_expr(n: i64, dst: i64) -> bool {
    if dst < mask_top {
        return false;
    }
    if dst < mask_floor {
        mask_floor = dst;
    }
    if tag[n] == E_CALL {
        let f = binding[n];
        let p = left[f];
        let body = right[f];
        // Only a single, contract-free return can be inspected as a
        // predicate. The argument is a checked byte, evaluated just once.
        if mask_parameter != 0 || tag[f] != D_FN || extra[f] != 0 || ty[p] != I64 || link[p] != 0 {
            return false;
        }
        if tag[body] != S_RETURN || link[body] != 0 || !same_byte(left[n]) {
            return false;
        }
        mask_parameter = p;
        let accepted = mask_expr(left[body], dst);
        mask_parameter = 0;
        return accepted;
    }
    if tag[n] == E_NAME {
        let src = named_mask(n);
        if src == 0 {
            return false;
        }
        packed(0x6f, dst, src);
        return true;
    }
    if tag[n] == E_UNARY && val[n] == '!' {
        if !mask_expr(left[n], dst) {
            return false;
        }
        packed(0xef, dst, 3);
        return true;
    }
    if tag[n] != E_BINARY {
        return false;
    }
    if val[n] != T_AND && val[n] != T_OR {
        return byte_predicate(n, dst);
    }
    if val[n] == T_AND && (
        and_not_mask(left[n], right[n], dst) || and_not_mask(right[n], left[n], dst)
    ) {
        return true;
    }
    let start = offset;
    if !mask_expr(left[n], dst) || !mask_expr(right[n], dst - 1) {
        return false;
    }
    if val[n] == T_AND {
        let lower = lower_bound_test(n);
        if lower != 0 {
            // Both bounds have already passed the same-byte and slot checks.
            // A byte is in the interval exactly when clamping leaves it unchanged.
            let lo = byte_bound(lower);
            let hi = byte_bound(other_operand(n, lower));
            offset = start;
            if lo > hi {
                packed(0xef, dst, dst);
            } else {
                packed_input(0xde, dst, mask_constant(lo));
                packed(0xda, dst, mask_constant(hi));
                packed(0x74, dst, 0);
            }
            return true;
        }
        packed(0xdb, dst, dst - 1);
    } else {
        packed(0xeb, dst, dst - 1);
    }
    return true;
}

fn mask_body(first: i64, lookup: i64) -> bool {
    mask_top = 5;
    mask_floor = 15;
    mask_previous = 0;
    mask_next = 0;
    mask_data = 0;
    mask_reads = 0;
    mask_byte = 0;
    var n = first;
    if tag[n] == S_LET && ty[n] == I64 {
        if !same_byte(left[n]) {
            return false;
        }
        mask_byte = n;
        n = link[n];
    }
    var end = n;
    while link[end] != 0 {
        end = link[end];
    }
    if tag[end] == S_SET && tag[left[end]] == E_NAME && ty[left[end]] == BOOL && tag[right[end]] == E_NAME {
        mask_previous = binding[left[end]];
        mask_next = binding[right[end]];
        if tag[mask_previous] != S_VAR {
            return false;
        }
    }
    var reduced = false;
    while n != 0 && !(n == end && mask_previous != 0) {
        if tag[n] == S_SET {
            // PSADBW against zero widens each eight-byte group directly.
            // Each update owns its lanes, even if another targets the same sum.
            if tag[binding[left[n]]] != S_VAR || !same_byte(addend(n)) {
                return false;
            }
            let sum = reserve_mask(n);
            if sum == 0 {
                return false;
            }
            packed_input(0xf6, 15, 1);
            packed(0xd4, sum, 15);
            reduced = true;
            n = link[n];
            continue;
        }
        let local = tag[n] == S_LET && ty[n] == BOOL;
        let then = right[n];
        if !local {
            if tag[n] != S_IF || extra[n] != 0 || link[then] != 0 {
                return false;
            }
            let counter = binding[left[then]];
            if tag[counter] != S_VAR || !increments(then, counter) {
                return false;
            }
        }
        let start = offset;
        if !mask_expr(left[n], 15) {
            return false;
        }
        let slot_id = reserve_mask(n);
        if slot_id == 0 {
            return false;
        }
        if local {
            if lookup != 0 && n == mask_next {
                // Replay the verified expression to preserve its slot assignments,
                // replacing only the register instructions for this predicate.
                offset = start;
                vex(2, 0, slot_id, lookup, 0);
                vex(1, 0x74, slot_id, slot_id, 0);
            } else {
                packed(0x6f, slot_id, 15);
            }
            if n == mask_next {
                // Lane zero sees the incoming state. Other lanes see the
                // predicate of the preceding byte within this block.
                if wide_masks {
                    preceding_bytes(slot_id);
                } else {
                    packed(0x73, 7, 15);
                    byte(1);
                    packed(0xeb, 4, 15);
                }
            }
        } else {
            // True is 0xff, so byte subtraction increments just the matches.
            packed(0xf8, slot_id, 15);
            reduced = true;
        }
        n = link[n];
    }
    if mask_previous != 0 {
        let next_slot = mask_slot(mask_next);
        if next_slot == 0 {
            return false;
        }
        packed(0x6f, 4, next_slot);
        if !wide_masks {
            packed(0x73, 3, 4);
            byte(15);
        }
    }
    return mask_data != 0 && reduced;
}

fn init_masks() {
    packed(0xef, 1, 1);
    splat(2, 1);
    packed(0x74, 3, 3);
    if mask_previous != 0 {
        read_value(mask_previous, AX);
        byte(0xf6);
        byte(0xd8);
        packed(0x6e, 4, AX);
    }
    var i = 5;
    while i < mask_top {
        let key = mask_slots[i];
        if key < 0 {
            splat(i, ~key);
        } else if tag[key] != S_LET {
            packed(0xef, i, i);
        }
        i = i + 1;
    }
}

// Count up from the negative prefix length so the final vector also
// ends a batch. Flush every 128 vectors before a byte count can wrap.
// RDX retains the absolute start of the scalar tail for unaligned ranges.
fn mask_start() -> i64 {
    pair(0x29, SI, DX);
    pair(0x01, DI, DX);
    return offset;
}

fn batch_counts(body: i64) {
    let width = 16 << bit(wide_masks);
    immediate_op(0, SI, width);
    append("\xf7\xc6");
    emit32(127 * width);
    resolve(branch(CC_NE, 0), body);
    var i = 5;
    while i < mask_top {
        let key = mask_slots[i];
        if key > 0 && tag[key] != S_LET {
            var counter = binding[left[key]];
            if tag[key] == S_IF {
                counter = binding[left[right[key]]];
                packed(0xf6, i, 1);
            }
            if wide_masks {
                // Fold the upper 128 bits first, then the two low qwords.
                vex(3, 0x39, i, 0, 0);
                byte(1);
                packed(0xd4, 0, i);
                vex(1, 0x73, 3, 15, 0);
                byte(8);
                packed(0xd4, 0, 15);
                append("\xc4\xe1\xf9\x7e\xc0");
            } else {
                packed(0x6f, 0, i);
                packed(0x73, 3, 0);
                byte(8);
                packed(0xd4, 0, i);
                append("\x66\x48\x0f\x7e\xc0");
            }
            packed(0xef, i, i);
            accumulate(counter, AX);
        }
        i = i + 1;
    }
    pair(0x85, SI, SI);
    resolve(branch(CC_NE, 0), body);
}

// Guard a nonempty, in-bounds range in [RSI, RDX), with RDI holding
// the sequence. Invalid ranges stay scalar so early exits precede traps.
fn checked_span(data: i64, start: i64, end: i64) -> i64 {
    read_value(data, DI);
    read_value(start, SI);
    if tag[end] == E_CALL && val[end] == B_LEN {
        read_value(binding[left[end]], DX);
        load(DX, DX, 0);
    } else {
        read_value(end, DX);
    }
    load(AX, DI, 0);
    pair(0x39, DX, AX);
    let skip = branch(7, 0);
    pair(0x39, SI, DX);
    return branch(3, skip);
}

fn packed_span(data: i64, start: i64, end: i64) -> i64 {
    var skip = checked_span(data, start, end);
    pair(0x29, DX, SI);
    immediate_op(4, DX, -16);
    skip = branch(CC_EQ, skip);
    pair(0x01, DX, SI);
    return skip;
}

fn plan_masks(loop: i64, streaming: bool) -> i64 {
    mask_item = val[loop];
    if scalar_only || mask_item == 0 || extra[loop] != 0 {
        return 0;
    }
    let first = link[link[right[loop]]];
    if tag[first] != S_LET && tag[first] != S_IF && (tag[first] != S_SET || link[first] == 0) {
        return 0;
    }
    // Prefer the dedicated AVX2 kernel for a single byte equality.
    let test = left[first];
    if !streaming && tag[first] == S_IF && link[first] == 0 && tag[test] == E_BINARY && (
        val[test] == T_EQ || val[test] == T_NE
    ) {
        return 0;
    }

    // The trial only emits register instructions. Keep it isolated from
    // the output image until every operation in the loop is accounted for.
    let saved = image;
    let origin = offset;
    image = mask_code;
    offset = 0;
    let accepted = mask_body(first, 0);
    let size = offset;
    mask_code = image;
    image = saved;
    offset = origin;
    if !accepted {
        return 0;
    }
    return size;
}

fn mask_prefix(loop: i64) -> bool {
    let size = plan_masks(loop, false);
    if size == 0 {
        return false;
    }
    let cond = left[loop];
    let cursor_decl = binding[left[cond]];
    let skip = packed_span(mask_data, cursor_decl, binding[right[cond]]);
    let complete = zmm_prefix(cursor_decl);
    init_masks();
    let reduced = wide_prefix(loop);
    let body = mask_start();
    append("\xf3\x0f\x6f\x44\x37\x08");
    append(text(mask_code, size));
    batch_counts(body);
    resolve(reduced, offset);
    save_value(cursor_decl, DX);
    if mask_previous != 0 {
        packed(0x7e, 4, AX);
        immediate_op(4, AX, 1);
        save_value(mask_previous, AX);
    }
    resolve(complete, offset);
    resolve(skip, offset);
    vector_loops = vector_loops + 1;
    mask_loops = mask_loops + 1;
    return true;
}
