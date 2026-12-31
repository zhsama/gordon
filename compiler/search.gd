// A search can skip only a prefix whose comparisons are known to be false.
// Runtime guards cover every byte loaded, including after an early match.
// If a guard fails the original loop still observes the first trap or exit.
fn byte_bias(access: i64, item: i64) -> i64 {
    if tag[access] != E_INDEX {
        return -1;
    }
    let base = left[access];
    if tag[base] != E_NAME || !byte_sequence(ty[base]) || packed_flags(binding[base]) {
        return -1;
    }
    let index = right[access];
    if refers(index, item) {
        return 0;
    }
    if tag[index] != E_BINARY || val[index] != '+' {
        return -1;
    }
    var bias = right[index];
    if !refers(left[index], item) {
        if !refers(bias, item) {
            return -1;
        }
        bias = left[index];
    }
    if tag[bias] == E_INT || (tag[bias] == E_NAME && binding[bias] != item) {
        return bias;
    }
    return -1;
}

// Adjust a stream base and clamp DX to the remaining legal index span.
// When have_len is true, AX already holds the stream's length. When alias_di
// is true, base is CX and shares DI's unmodified sequence pointer.
fn adjust_bytes(base: i64, bias: i64, head: i64, have_len: bool, alias_di: bool) -> i64 {
    if bias == 0 && base == DI {
        return head;
    }
    var skip = head;
    if bias == 0 {
        if alias_di {
            mov(CX, DI);
            return head;
        }
        load(AX, base, 0);
    } else {
        let reg = local_register(bias);
        if reg != 0 {
            if !have_len {
                load(AX, base, 0);
            }
            // Unsigned reg >= len rejects both negative offsets and offsets past end.
            pair(0x39, reg, AX);
            skip = branch(3, skip);
            pair(0x29, AX, reg);
            if alias_di {
                add_regs(CX, DI, reg, 0);
            } else {
                pair(0x01, base, reg);
            }
        } else if tag[bias] == E_INT && val[bias] >= 0 && fits32(val[bias]) {
            if !have_len {
                load(AX, base, 0);
            }
            immediate_op(7, AX, val[bias]);
            skip = branch(6, skip);
            immediate_op(5, AX, val[bias]);
            if alias_di {
                memory(0x8d, CX, DI, val[bias]);
            } else {
                immediate_op(0, base, val[bias]);
            }
        } else {
            if alias_di {
                mov(CX, DI);
            }
            // Keep negative offsets and offsets at or above len scalar.
            atom(bias, AX);
            memory(0x2b, AX, base, 0);
            skip = branch(3, skip);
            // base + len + (bias - len) addresses the biased stream.
            memory(0x03, base, base, 0);
            pair(0x01, base, AX);
            append("\x48\xf7\xd8");  // neg rax: len - bias
        }
    }
    // A shorter stream must leave the rest to scalar short-circuit evaluation.
    pair(0x39, DX, AX);
    cmov(DX, AX, 7);
    return skip;
}

fn byte_access(pred: i64, item: i64) -> i64 {
    if tag[pred] != E_BINARY || (val[pred] != T_EQ && val[pred] != T_NE) {
        return 0;
    }
    var access = left[pred];
    if tag[access] != E_INDEX {
        access = right[pred];
    }
    if byte_bias(access, item) < 0 {
        return 0;
    }
    let key = other_operand(pred, access);
    if tag[key] == E_INT {
        if val[key] < 0 || val[key] > 255 {
            return 0;
        }
    } else if tag[key] != E_NAME || binding[key] == item {
        if byte_bias(key, item) < 0 {
            return 0;
        }
    }
    return access;
}

// A pair of equalities can reject a candidate with one combined mask.
// The first comparison was already checked against a loop-invariant key.
fn paired_byte(pred: i64, second: i64, item: i64) -> i64 {
    if val[pred] == T_EQ && val[second] == T_EQ {
        let access = byte_access(second, item);
        if access != 0 && tag[other_operand(second, access)] != E_INDEX {
            return access;
        }
    }
    return 0;
}

// Reuse the bounds pass's upper bound to omit redundant 0..255 runtime guards.
fn byte_value(key: i64) -> bool {
    let upper = index_max(key, 8);
    return upper >= 0 && upper <= 255;
}

fn check_byte_key(key: i64, head: i64) -> i64 {
    if byte_value(key) {
        return head;
    }
    var src = local_register(key);
    if src == 0 {
        atom(key, AX);
        src = AX;
    }
    immediate_op(7, src, 255);
    return branch(7, head);
}

fn broadcast_xmm_key(key: i64, reg: i64) {
    if tag[key] == E_INT {
        splat(reg, val[key]);
        return;
    }
    var src = local_register(key);
    if src == 0 {
        atom(key, AX);
        src = AX;
    }
    times_const(AX, src, 0x01010101);
    packed(0x6e, reg, AX);
    packed(0x70, reg, reg);
    byte(0);
}

fn search_xmm_indexed(compare_data: bool, paired: bool) {
    append("\xf3\x0f\x6f\x4c\x37\x08");
    if compare_data {
        append("\xf3\x0f\x6f\x44\x31\x08");
    }
    packed(0x74, 1, 0);
    if paired {
        append("\xf3\x0f\x6f\x5c\x31\x08");
        packed(0x74, 3, 2);
        packed(0xdb, 1, 3);
    }
}

fn search_xmm_block(compare_data: bool, paired: bool, dst: i64, disp: i64) {
    append("\xf3\x0f\x6f");
    byte(0x46 | (dst << 3));
    byte(disp);
    if compare_data {
        append("\xf3\x0f\x6f");
        index_address(0, CX, SI, 1, disp);
    }
    packed(0x74, dst, 0);
    if paired {
        append("\xf3\x0f\x6f");
        index_address(3, CX, SI, 1, disp);
        packed(0x74, 3, 2);
        packed(0xdb, dst, 3);
    }
}

fn test_xmm_mask(equal: bool) {
    if equal {
        append("\x85\xc0");  // test eax, eax
    } else {
        append("\x35\xff\xff\x00\x00");  // xor eax, 0xffff
    }
}

fn emit_sse_indexed_step(compare_data: bool, paired: bool, equal: bool) {
    search_xmm_indexed(compare_data, paired);
    packed(0xd7, AX, 1);
    test_xmm_mask(equal);
    wide_idx_hit = branch(CC_NE, wide_idx_hit);
}

fn emit_sse_indexed_tail(compare_data: bool, paired: bool, equal: bool) {
    immediate_op(5, DX, 16);
    let sse_tail = offset;
    pair(0x39, SI, DX);
    cmov(SI, DX, 7);
    let sse_body = offset;
    emit_sse_indexed_step(compare_data, paired, equal);
    immediate_op(0, SI, 16);
    pair(0x39, SI, DX);
    search_back(6, sse_body);
    memory(0x8d, AX, DX, 16);
    pair(0x39, SI, AX);
    search_back(2, sse_tail);
    wide_done = branch(ALWAYS, wide_done);
}

const MAX_SPAN_OFF: i64 = 0x40000000;

fn small_int(n: i64) -> bool {
    return tag[n] == E_INT && val[n] >= -MAX_SPAN_OFF && val[n] <= MAX_SPAN_OFF;
}

// Split an affine endpoint into (base, offset); base == 0 denotes a constant.
var span_base: i64 = 0;
var span_off: i64 = 0;

fn split_span_endpoint(n: i64) {
    if small_int(n) {
        span_base = 0;
        span_off = val[n];
        return;
    }
    if tag[n] == E_BINARY {
        let op = val[n];
        if op == '+' && small_int(right[n]) {
            span_base = left[n];
            span_off = val[right[n]];
            return;
        }
        if op == '+' && small_int(left[n]) {
            span_base = right[n];
            span_off = val[left[n]];
            return;
        }
        if op == '-' && small_int(right[n]) {
            span_base = left[n];
            span_off = -val[right[n]];
            return;
        }
    }
    span_base = n;
    span_off = 0;
}

fn same_span_base(a: i64, b: i64) -> bool {
    if tag[a] == E_NAME && tag[b] == E_NAME && binding[a] == binding[b] {
        return true;
    }
    return same_local_value(a, b);
}

// Return a proven upper bound on DX - SI whenever checked_span passes, or -1.
// Range and quantifier endpoints are evaluated once back-to-back, and
// checked_span guarantees 0 <= SI < DX <= I64_MAX; for 0 <= d < 2^63,
// wrap64(base + B) - wrap64(base + A) == d in exact integers whenever lo < hi.
fn span_bound(item: i64, cursor: i64, limit: i64) -> i64 {
    var lo = 0;
    var hi = 0;
    if tag[limit] == E_QUANTIFIER {
        lo = left[limit];
        hi = right[limit];
    } else if tag[item] == S_LET && extra[item] != 0 && tag[extra[item]] == S_WHILE && val[
        extra[item]
    ] == item && tag[cursor] == S_VAR && tag[limit] == S_LET {
        lo = left[cursor];
        hi = left[limit];
    } else if block_let(limit) {
        hi = left[limit];
    } else {
        return -1;
    }
    var best = index_max(hi, 8);
    if lo != 0 {
        split_span_endpoint(lo);
        let lo_base = span_base;
        let lo_off = span_off;
        split_span_endpoint(hi);
        let hi_base = span_base;
        let hi_off = span_off;
        if lo_base == 0 && hi_base == 0 {
            var diff = 0;
            if hi_off > lo_off && hi_off > 0 {
                diff = if lo_off >= 0 { hi_off - lo_off } else { hi_off };
            }
            if best < 0 || diff < best {
                best = diff;
            }
        } else if lo_base != 0 && hi_base != 0 && same_span_base(lo_base, hi_base) && hi_off >= lo_off {
            let diff = hi_off - lo_off;
            if best < 0 || diff < best {
                best = diff;
            }
        }
    }
    return best;
}

// Quantifiers can jump straight to the answer. An early-exit loop must
// resume at the first candidate to evaluate any remaining condition and
// the return value exactly once.
fn scan_bytes(test: i64, item: i64, cursor: i64, limit: i64, witness: bool, resume: bool) -> i64 {
    if scalar_only {
        return 0;
    }
    var pred = test;
    var second = 0;
    if resume && val[test] == T_AND {
        second = right[test];
        pred = left[test];
    }
    let access = byte_access(pred, item);
    if access == 0 {
        return 0;
    }
    let max_span = span_bound(item, cursor, limit);
    if max_span >= 0 && max_span < 16 {
        return 0;
    }
    let op = val[pred];
    let key = other_operand(pred, access);
    let equal = witness == (op == T_EQ);
    let compare_data = tag[key] == E_INDEX;
    let other = if compare_data { key } else { paired_byte(pred, second, item) };
    let paired = !compare_data && other != 0;
    let key2 = if paired { other_operand(second, other) } else { 0 };
    let bias1 = byte_bias(access, item);
    var skip = checked_span(binding[left[access]], cursor, limit);
    skip = adjust_bytes(DI, bias1, skip, true, false);
    if other != 0 {
        let same_base = bias1 == 0 && binding[left[other]] == binding[left[access]];
        if !same_base {
            read_value(binding[left[other]], CX);
        }
        skip = adjust_bytes(CX, byte_bias(other, item), skip, same_base, same_base);
    }
    memory(0x8d, AX, SI, 16);
    pair(0x39, AX, DX);
    skip = branch(7, skip);
    if !compare_data {
        skip = check_byte_key(key, skip);
    }
    if paired {
        skip = check_byte_key(key2, skip);
    }

    wide_init(-1, false);
    var sse_probed = false;
    var cmp_tail16 = 0;
    if compare_data && resume {
        // Buffer comparisons need no key broadcast: probe 16 bytes with SSE2
        // before CPU dispatch so immediate mismatches and 16..31-byte spans
        // skip dispatch checks and upper YMM/ZMM transitions.
        emit_sse_indexed_step(true, false, equal);
        if max_span == 16 {
            mov(SI, DX);
            wide_done = branch(ALWAYS, wide_done);
        } else {
            immediate_op(0, SI, 16);
            pair(0x39, SI, DX);
            wide_done = branch(CC_EQ, wide_done);
            if !sse2_only && (max_span < 0 || max_span >= 32) {
                memory(0x8d, AX, SI, 16);
                pair(0x39, AX, DX);
                cmp_tail16 = branch(7, 0);
            }
        }
        sse_probed = true;
    }

    let rem_lim = if max_span < 0 { -1 } else if sse_probed { max_span - 16 } else { max_span };
    let need_wide = !sse2_only && (if sse_probed { rem_lim < 0 || rem_lim >= 32 } else { true });
    if need_wide {
        wide_limit = rem_lim;
        wide_probed = sse_probed;
        wide_search(compare_data, paired, equal, key, key2, resume);
    }

    // SSE2 path (--sse2, 32..47-byte buffer comparison, or fallback without AVX2).
    let sse_entry = offset;
    var sse_ptr_hit = 0;
    if sse_probed && max_span == 16 {
        // The 16-byte probe already covered the full span.
    } else if sse_probed && max_span > 16 && max_span < 32 {
        // Remaining span is 1..15 bytes: one overlapping 16-byte block suffices.
        memory(0x8d, SI, DX, -16);
        emit_sse_indexed_step(true, false, equal);
        mov(SI, DX);
        wide_done = branch(ALWAYS, wide_done);
    } else {
        if !compare_data {
            broadcast_xmm_key(key, 0);
        }
        if paired {
            broadcast_xmm_key(key2, 2);
        }
        if !sse_probed && max_span == 16 {
            emit_sse_indexed_step(compare_data, paired, equal);
            mov(SI, DX);
            wide_done = branch(ALWAYS, wide_done);
        } else if max_span > 16 && max_span <= 64 {
            emit_sse_indexed_tail(compare_data, paired, equal);
        } else {
            if !sse_probed {
                emit_sse_indexed_step(compare_data, paired, equal);
                immediate_op(0, SI, 16);
                pair(0x39, SI, DX);
                wide_done = branch(CC_EQ, wide_done);
            }
            if !sse2_only {
                emit_sse_indexed_tail(compare_data, paired, equal);
            } else {
                // Keep 17..47-byte spans index-based without pointer conversion.
                memory(0x8d, AX, SI, 32);
                pair(0x39, AX, DX);
                let sse_short = branch(7, 0);

                if compare_data || paired {
                    pair(0x29, CX, DI);
                }
                immediate_op(0, DI, 8);
                pair(0x01, SI, DI);
                pair(0x01, DX, DI);
                immediate_op(4, SI, -16);
                immediate_op(5, DX, 32);
                align_loop(32);
                let sse32 = offset;
                search_xmm_block(compare_data, paired, 1, 0);
                search_xmm_block(compare_data, paired, 4, 16);
                packed(0x6f, 5, 1);
                packed(if equal { 0xeb } else { 0xdb }, 5, 4);
                packed(0xd7, AX, 5);
                test_xmm_mask(equal);
                var sse32_hit = 0;
                if resume {
                    sse32_hit = branch(CC_NE, 0);
                } else {
                    wide_idx_hit = branch(CC_NE, wide_idx_hit);
                }
                immediate_op(0, SI, 32);
                pair(0x39, SI, DX);
                search_back(6, sse32);
                immediate_op(0, DX, 32);
                pair(0x39, SI, DX);
                var sse_miss = branch(CC_EQ, 0);

                // Pointer-based 16-byte tail for <32-byte remainders after the 32-byte loop.
                immediate_op(5, DX, 16);
                let sse_tail = offset;
                pair(0x39, SI, DX);
                cmov(SI, DX, 7);
                let sse16 = offset;
                search_xmm_block(compare_data, paired, 1, 0);
                packed(0xd7, AX, 1);
                test_xmm_mask(equal);
                if resume {
                    sse_ptr_hit = branch(CC_NE, sse_ptr_hit);
                } else {
                    wide_idx_hit = branch(CC_NE, wide_idx_hit);
                }
                immediate_op(0, SI, 16);
                pair(0x39, SI, DX);
                search_back(6, sse16);
                memory(0x8d, AX, DX, 16);
                pair(0x39, SI, AX);
                search_back(2, sse_tail);
                immediate_op(0, DX, 16);
                sse_miss = branch(ALWAYS, sse_miss);

                if sse32_hit != 0 {
                    resolve(sse32_hit, offset);
                    packed(0xd7, AX, 1);
                    if !equal {
                        append("\x35\xff\xff\x00\x00");
                    }
                    packed(0xd7, DX, 4);
                    if !equal {
                        append("\x81\xf2\xff\xff\x00\x00");
                    }
                    memory(0x8d, CX, SI, 16);
                    append("\x85\xc0");
                    cmov(AX, DX, CC_EQ);
                    cmov(SI, CX, CC_EQ);
                    sse_ptr_hit = branch(ALWAYS, sse_ptr_hit);
                }

                resolve(sse_miss, offset);
                mov(SI, DX);
                pair(0x29, SI, DI);
                wide_done = branch(ALWAYS, wide_done);

                resolve(sse_short, offset);
                emit_sse_indexed_tail(compare_data, paired, equal);
            }
        }
    }

    if cmp_tail16 != 0 {
        // Out-of-line overlapping tail for 17..31-byte buffer comparisons.
        resolve(cmp_tail16, offset);
        memory(0x8d, SI, DX, -16);
        emit_sse_indexed_step(true, false, equal);
        mov(SI, DX);
        wide_done = branch(ALWAYS, wide_done);
    }

    if wide_probe != 0 {
        // Out-of-line cold runtime CPU probe when [r15+48] == 0 so SSE2-only
        // CPUs fall straight into the SSE2 path with no back-to-back jump.
        resolve(wide_probe, offset);
        byte(0xe8);
        runtime_ref(RT_AVX2);
        resolve(branch(CC_EQ, 0), wide_dispatch);
        resolve(branch(ALWAYS, 0), sse_entry);
    }

    // Unified epilogue: emit only reachable exit stubs; quantifier hits return
    // directly on wide_idx_hit without extra jump trampolines.
    if wide_ptr_miss != 0 {
        resolve(wide_ptr_miss, offset);
        mov(SI, DX);
        pair(0x29, SI, DI);
    }
    if wide_ptr_miss != 0 || wide_idx_miss != 0 {
        resolve(wide_idx_miss, offset);
        append("\xc5\xf8\x77");  // vzeroupper
        wide_done = branch(ALWAYS, wide_done);
    }
    if sse_ptr_hit != 0 {
        resolve(sse_ptr_hit, offset);
        pair(0x29, SI, DI);
    }
    if wide_ptr_hit != 0 {
        resolve(wide_ptr_hit, offset);
        pair(0x29, SI, DI);
    }
    if wide_ptr_hit != 0 || wide_vzu_hit != 0 {
        resolve(wide_vzu_hit, offset);
        append("\xc5\xf8\x77");  // vzeroupper
        if !resume {
            wide_idx_hit = branch(ALWAYS, wide_idx_hit);
        }
    }
    var hit = 0;
    if resume {
        resolve(wide_idx_hit, offset);
        append("\x48\x0f\xbc\xc0");  // bsf rax, rax
        pair(0x01, SI, AX);
    } else {
        hit = wide_idx_hit;
    }
    resolve(wide_done, offset);
    save_value(cursor, SI);
    resolve(skip, offset);
    vector_loops = vector_loops + 1;
    return hit;
}

fn search_test(loop: i64) -> i64 {
    if scalar_only || extra[loop] != 0 {
        return 0;
    }
    var item = val[loop];
    var first = right[loop];
    if item != 0 {
        first = link[link[item]];
        if link[first] != 0 {
            return 0;
        }
    } else {
        // A while loop exposes its final cursor. Its only effect on a
        // failed comparison must be advancing that exact local by one.
        let guard = left[loop];
        let bound = right[guard];
        item = local_binding(left[guard]);
        if tag[guard] != E_BINARY || val[guard] != '<' || item == 0 {
            return 0;
        }
        if local_binding(bound) == 0 && !(
            tag[bound] == E_CALL && val[bound] == B_LEN && local_binding(left[bound]) != 0
        ) {
            return 0;
        }
        let step = link[first];
        if !increments(step, item) || link[step] != 0 {
            return 0;
        }
    }
    if tag[first] != S_IF || extra[first] != 0 {
        return 0;
    }
    let action = right[first];
    if tag[action] != S_RETURN && tag[action] != S_BREAK {
        return 0;
    }
    // A failed leading comparison short-circuits every later operand.
    // Keep its sibling so two pure byte comparisons can share one mask.
    var test = left[first];
    var pred = test;
    while tag[pred] == E_BINARY && val[pred] == T_AND {
        test = pred;
        pred = left[pred];
    }
    if byte_access(pred, item) == 0 && !word_pair(pred, item) {
        return 0;
    }
    return test;
}

// A complete filter always exits on a hit. The remaining scalar range
// can only shrink, so retrying the vector guards on every byte is wasted.
// A biased first load can make a negative start legal and later reach zero.
fn complete_byte_search(loop: i64, filter: i64) -> bool {
    let item = if val[loop] != 0 { val[loop] } else { binding[left[left[loop]]] };
    let pred = if val[filter] == T_AND { left[filter] } else { filter };
    let access = byte_access(pred, item);
    if access == 0 || !refers(right[access], item) {
        return false;
    }
    if pred == filter {
        return true;
    }
    let first = if val[loop] != 0 { link[link[item]] } else { right[loop] };
    return left[first] == filter && tag[other_operand(pred, access)] != E_INDEX && paired_byte(
        pred,
        right[filter],
        item
    ) != 0;
}

fn search_range(loop: i64, filter: i64) {
    let test = left[loop];
    let cursor = binding[left[test]];
    var item = val[loop];
    if item == 0 {
        item = cursor;
    }
    var limit = binding[right[test]];
    if tag[right[test]] == E_CALL {
        limit = right[test];
    }
    let first = if val[filter] == T_AND { left[filter] } else { filter };
    let before = offset;
    if word_pair(first, item) {
        scan_words(first, item, cursor, limit, true);
    } else {
        scan_bytes(filter, item, cursor, limit, true, true);
    }
    // The prefix may have consumed the entire range.
    if offset != before {
        break_jumps = condition(test, false, break_jumps);
    }
}
