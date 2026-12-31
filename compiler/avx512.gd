// The checked mask plan already identifies all scalar effects. AVX-512BW
// maps each byte predicate to one bit, so POPCNT reduces a whole cache line.
var avx2_limit: bool = false;
var predicate_regs: buf = buf(16);

fn broadcast_byte(dst: i64, value: i64) {
    imm(AX, value);
    byte(0x62);
    byte(0xf2 ^ ((dst & 8) << 4));
    append("\x7d\x48\x7a");
    byte(0xc0 | ((dst & 7) << 3));
}

fn predicate_compare(n: i64, dst: i64, guard: i64) {
    let op = val[n];
    let src = mask_constant(byte_bound(n));
    var mode = 0;
    if op == T_NE {
        mode = 4;
    } else if op == T_GE || op == '>' {
        mode = 5;
    } else if op == T_LE || op == '<' {
        mode = 2;
    }
    byte(0x62);
    byte(0xf3 ^ ((src & 8) << 2));
    byte(0x7d);
    byte(0x48 | guard);
    byte(0x3e);
    byte(0xc0 | (dst << 3) | (src & 7));
    byte(mode);
}

// Locals occupy k6 downwards. Temporaries use lower registers, and k7
// materializes the preceding-byte mask for nested expressions.
fn predicate_bits(n: i64, dst: i64) -> i64 {
    if tag[n] == E_CALL {
        return predicate_bits(left[right[binding[n]]], dst);
    }
    if tag[n] == E_NAME {
        if binding[n] == mask_previous {
            append("\xc4\xe1\xfb\x92\xf9");
            return 7;
        }
        return predicate_regs[mask_slot(binding[n])];
    }
    if tag[n] == E_UNARY {
        let src = predicate_bits(left[n], dst);
        append("\xc4\xe1\xf8\x44");
        byte(0xc0 | (dst << 3) | src);
        return dst;
    }
    let op = val[n];
    if op == T_AND || op == T_OR {
        var first = left[n];
        var second = right[n];
        var opcode = 0x41 + 4 * bit(op == T_OR);
        if op == T_AND && tag[first] == E_UNARY {
            first = left[first];
            opcode = 0x42;
        } else if op == T_AND && tag[second] == E_UNARY {
            second = left[second];
            opcode = 0x42;
        }
        let a = predicate_bits(first, dst);
        // A masked comparison can consume a conjunction directly. EVEX
        // reserves k0 in the guard field to mean an unmasked operation.
        if opcode == 0x41 && a != 0 && tag[second] == E_BINARY && val[second] != T_AND && val[
            second
        ] != T_OR {
            predicate_compare(second, dst, a);
            return dst;
        }
        let b = predicate_bits(second, dst - 1);
        append("\xc4\xe1");
        if second != right[n] {
            byte(0xfc ^ (b << 3));
            byte(opcode);
            byte(0xc0 | (dst << 3) | a);
        } else {
            byte(0xfc ^ (a << 3));
            byte(opcode);
            byte(0xc0 | (dst << 3) | b);
        }
    } else {
        predicate_compare(n, dst, 0);
    }
    return dst;
}

// Collect a union of equality tests and inclusive or exclusive ranges.
// Only the mask planner's verified byte comparisons can reach this point.
fn collect_class(n: i64, table: buf) -> bool {
    if tag[n] == E_CALL {
        return collect_class(left[right[binding[n]]], table);
    }
    if tag[n] != E_BINARY {
        return false;
    }
    if val[n] == T_OR {
        return collect_class(left[n], table) && collect_class(right[n], table);
    }
    var lo = val[right[n]];
    var hi = lo;
    if val[n] == T_AND {
        let lower = lower_bound_test(n);
        if lower == 0 {
            return false;
        }
        lo = byte_bound(lower);
        hi = byte_bound(other_operand(n, lower));
    } else if val[n] != T_EQ {
        return false;
    }
    // VPSHUFB zeroes high-bit inputs. Each low nibble must select at most
    // one candidate, which a full byte comparison will then verify.
    if lo < 0 || hi >= 128 || hi - lo >= 16 {
        return false;
    }
    var value = lo;
    while value <= hi {
        let slot_id = value & 15;
        if table[slot_id] != 255 && table[slot_id] != value {
            return false;
        }
        table[slot_id] = value;
        value = value + 1;
    }
    return true;
}

fn carry_table(table: buf) -> bool {
    if mask_previous == 0 {
        return false;
    }
    var n = left[mask_next];
    if tag[n] == E_CALL {
        n = left[right[binding[n]]];
    }
    if tag[n] != E_BINARY || val[n] != T_OR {
        return false;
    }
    var i = 0;
    while i < 16 {
        table[i] = 255;
        i = i + 1;
    }
    return collect_class(n, table);
}

// SHRD makes both masks available to integer operations before POPCNT.
fn carry_register(n: i64) -> i64 {
    if refers(n, mask_previous) {
        return CX;
    }
    if refers(n, mask_next) {
        return DX;
    }
    return 0;
}

// Accumulate the condition in RAX while one operand is already available.
// Leave the rest of the expression to the usual opmask lowering.
fn count_bits(n: i64, reg: i64, lookup: bool) {
    if mask_previous != 0 {
        let ready = carry_register(n);
        if ready != 0 {
            mov(AX, ready);
            return;
        }
        if tag[n] == E_UNARY {
            count_bits(left[n], reg, lookup);
            append("\x48\xf7\xd0");
            return;
        }
        let op = val[n];
        if tag[n] == E_BINARY && (op == T_AND || op == T_OR) {
            var src = carry_register(left[n]);
            var other = right[n];
            if src == 0 {
                src = carry_register(other);
                other = left[n];
            }
            if src != 0 {
                if lookup && op == T_AND && tag[other] == E_UNARY {
                    let inv = carry_register(left[other]);
                    if inv != 0 {
                        append("\xc4\xe2");
                        byte(0xf8 ^ (inv << 3));
                        byte(0xf2);
                        byte(0xc0 | src);
                        return;
                    }
                }
                count_bits(other, reg, lookup);
                if op == T_AND {
                    pair(0x21, AX, src);
                } else {
                    pair(0x09, AX, src);
                }
                return;
            }
        }
    }
    let src = predicate_bits(n, reg);
    append("\xc4\xe1\xfb\x93");
    byte(0xc0 | src);
}

fn emit_predicate(key: i64, reg: i64, lookup: bool) {
    if tag[key] == S_LET {
        var src = reg;
        if lookup && key == mask_next {
            append("\x62\xf2\x7d\x40\x00\xe0\x62\xf1\x5d\x48\x74");
            byte(0xc0 | (reg << 3));
        } else {
            src = predicate_bits(left[key], reg);
        }
        if src != reg {
            append("\xc4\xe1\xf8\x90");
            byte(0xc0 | (reg << 3) | src);
        }
        if key == mask_next {
            // SHRD forms the preceding-byte mask in RCX from the high
            // bit of the prior block and the low 63 bits of RDX.
            append("\xc4\xe1\xfb\x93");
            byte(0xd0 | reg);
            append("\x48\x0f\xac\xd1\x3f");
        }
        return;
    }
    count_bits(left[key], reg, lookup);
    append("\xf3\x48\x0f\xb8\xc0");
    let counter = binding[left[right[key]]];
    if registers[counter] != 0 {
        pair(0x01, registers[counter], AX);
    } else {
        memory(0x01, AX, BP, frame_offset(counter));
    }
}

fn zmm_prefix(cursor_decl: i64) -> i64 {
    if sse2_only || avx2_limit {
        return 0;
    }
    var count = 0;
    var i = 5;
    while i < mask_top {
        let key = mask_slots[i];
        if key > 0 {
            // Qword sums use the packed accumulators in the AVX2/SSE2 paths.
            if tag[key] == S_SET {
                return 0;
            }
            predicate_regs[i] = 6 - count;
            if tag[key] == S_LET {
                count = count + 1;
            }
        }
        i = i + 1;
    }
    if count + (16 - mask_floor) > 7 {
        return 0;
    }
    memory(0x8d, AX, SI, 256);
    pair(0x39, AX, DX);
    var narrow = branch(7, 0);
    byte(0xe8);
    runtime_ref(RT_AVX2);
    append("\x41\x80\x7f\x31\x01");
    narrow = branch(CC_NE, narrow);
    let table = buf(16);
    let lookup = carry_table(table);
    if lookup {
        // ANDN requires BMI1 independently of the existing AVX-512 probe.
        append("\x41\x80\x7f\x33\x01");
        narrow = branch(CC_NE, narrow);
    }
    pair(0x29, DX, SI);
    immediate_op(4, DX, -64);
    pair(0x01, DX, SI);
    // No predicate reads the private cursor. Save its tail value now
    // and count up to zero from -length, freeing RDX for the current mask.
    save_value(cursor_decl, DX);
    pair(0x29, SI, DX);
    add_regs(DI, DI, DX, 8);
    broadcast_byte(1, 0);
    broadcast_byte(2, 1);
    broadcast_byte(3, 255);
    i = 5;
    while i < mask_top {
        if mask_slots[i] < 0 {
            broadcast_byte(i, ~mask_slots[i]);
        }
        i = i + 1;
    }
    if mask_previous != 0 {
        read_value(mask_previous, CX);
        append("\x48\xc1\xe1\x3f");
    }
    var address = 0;
    var blocks = 1;
    let entry = vec(4);
    var lane = 1;
    if lookup {
        append("\x62\xe2\x7d\x48\x5a\x05");
        address = offset;
        emit32(0);
        blocks = 4;
        // Enter a partial first group at its first complete cache line.
        // RSI is a negative offset from the end of the checked prefix.
        mov(AX, SI);
        immediate_op(4, AX, 192);
        immediate_op(4, SI, -256);
        while lane < blocks {
            immediate_op(7, AX, lane * 64);
            entry[lane] = branch(CC_EQ, 0);
            lane = lane + 1;
        }
    }
    let body = offset;
    if mask_previous != 0 {
        let ahead = 512;
        immediate_op(7, SI, -(ahead + 64 * (blocks - 1)));
        let near_end = branch(CC_GE, 0);
        lane = 0;
        while lane < blocks {
            append("\x0f\x18\x8c\x37");
            emit32(ahead + lane * 64);
            lane = lane + 1;
        }
        resolve(near_end, offset);
    }
    lane = 0;
    while lane < blocks {
        resolve(entry[lane], offset);
        if lane == 0 {
            append("\x62\xf1\x7f\x48\x6f\x04\x37");
        } else {
            append("\x62\xf1\x7f\x48\x6f\x44\x37");
            byte(lane);
        }
        i = 5;
        while i < mask_top {
            if mask_slots[i] > 0 {
                emit_predicate(mask_slots[i], predicate_regs[i], lookup);
            }
            i = i + 1;
        }
        if mask_previous != 0 {
            mov(CX, DX);
        }
        lane = lane + 1;
    }
    immediate_op(0, SI, blocks * 64);
    resolve(branch(CC_NE, 0), body);
    append("\xc5\xf8\x77");
    if mask_previous != 0 {
        append("\x48\xc1\xe9\x3f");
        save_value(mask_previous, CX);
    }
    let done = branch(ALWAYS, 0);
    if lookup {
        resolve(address, offset);
        append(text(table, 16));
    }
    resolve(narrow, offset);
    return done;
}
