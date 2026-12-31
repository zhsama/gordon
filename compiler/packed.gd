// Recognize a whole word assembled from adjacent bytes, or a run of
// stores disassembling one local. No call or element read can occur in an
// address or a stored value. The emitter may therefore check both ends
// before touching memory, even when the expression lists the bytes in reverse.
var packed_at: vec32 = vec32(8);
var packed_delta: vec = vec(8);
var packed_sequence: i64 = 0;
var packed_origin: i64 = 0;
var packed_low: i64 = 0;
var packed_high: i64 = 0;
var packed_width: i64 = 0;
var packed_big: bool = false;
var packed_value: i64 = 0;
var packed_reads: i64 = 0;
var packed_writes: i64 = 0;

// Each set bit describes one already claimed byte of the *value*.
fn packed_byte(n: i64, lane: i64, used: i64) -> i64 {
    if lane >= 8 || (used & (1 << lane)) != 0 || tag[n] != E_INDEX || registers[n] != 0 {
        return -1;
    }
    let base = left[n];
    if tag[base] != E_NAME || !byte_sequence(ty[base]) || packed_flags(binding[base]) {
        return -1;
    }
    let index = right[n];
    var name = index;
    var delta = 0;
    if tag[index] == E_INT {
        name = 0;
        delta = val[index];
    } else if tag[index] == E_BINARY {
        let op = val[index];
        let a = left[index];
        let b = right[index];
        if op == '+' && tag[a] == E_INT {
            name = b;
            delta = val[a];
        } else if (op == '+' || op == '-') && tag[b] == E_INT {
            name = a;
            delta = if op == '+' { val[b] } else { -val[b] };
        } else {
            return -1;
        }
    }
    if name != 0 && tag[name] != E_NAME {
        return -1;
    }
    if used == 0 {
        packed_sequence = binding[base];
        packed_origin = binding[name];
    } else if packed_sequence != binding[base] || packed_origin != binding[name] {
        return -1;
    }
    packed_at[lane] = n;
    packed_delta[lane] = delta;
    return used | (1 << lane);
}

fn packed_layout(mask: i64) -> bool {
    if mask != 3 && mask != 15 && mask != 255 {
        return false;
    }
    let step = packed_delta[1] - packed_delta[0];
    if step != 1 && step != -1 {
        return false;
    }
    let width = if mask == 3 { 2 } else if mask == 15 { 4 } else { 8 };
    var i = 2;
    while i < width {
        if packed_delta[i] != packed_delta[i - 1] + step {
            return false;
        }
        i = i + 1;
    }
    packed_big = step < 0;
    packed_width = width;
    packed_low = packed_at[if packed_big { width - 1 } else { 0 }];
    packed_high = packed_at[if packed_big { 0 } else { width - 1 }];
    return true;
}

fn unpack_cast(n: i64) -> i64 {
    if tag[n] == E_CALL && word_type(val[n]) {
        return left[n];
    }
    return n;
}

fn packed_terms(expr: i64, shift: i64, used: i64, depth: i64) -> i64 {
    // Retrying each subtree of a long OR chain must take linear total time.
    if depth == 0 {
        return -1;
    }
    let n = unpack_cast(expr);
    if tag[n] == E_BINARY {
        if val[n] == '|' {
            let mask = packed_terms(left[n], shift, used, depth - 1);
            if mask < 0 {
                return -1;
            }
            return packed_terms(right[n], shift, mask, depth - 1);
        }
        if val[n] == T_SHL && tag[right[n]] == E_INT {
            let amount = val[right[n]] & 63;
            if amount % 8 == 0 && shift + amount < 64 {
                return packed_terms(left[n], shift + amount, used, depth - 1);
            }
        }
        return -1;
    }
    return packed_byte(n, shift >> 3, used);
}

fn packed_read(n: i64) -> bool {
    if !packed_layout(packed_terms(n, 0, 0, 16)) {
        return false;
    }
    packed_value = 0;
    packed_reads = packed_reads + 1;
    return true;
}

fn packed_source(expr: i64, used: i64) -> i64 {
    var n = unpack_cast(expr);
    if tag[n] == E_BINARY && val[n] == '&' && tag[right[n]] == E_INT && (val[right[n]] & 255) == 255 {
        n = unpack_cast(left[n]);
    }
    var shift = 0;
    if tag[n] == E_BINARY && val[n] == T_SHR && tag[right[n]] == E_INT {
        shift = val[right[n]] & 63;
        n = unpack_cast(left[n]);
    }
    // The low byte after any byte-aligned shift is independent of
    // whether the high bits were filled with zeros or the sign bit.
    if tag[n] != E_NAME || shift % 8 != 0 {
        return -1;
    }
    if used == 0 {
        packed_value = n;
    } else if binding[packed_value] != binding[n] {
        return -1;
    }
    return shift >> 3;
}

// Return the first statement not consumed. A partial match must leave
// the last complete width and its endpoints intact.
fn packed_store(first: i64) -> i64 {
    if debug_info || tag[link[first]] != S_SET {
        return first;
    }
    var after = first;
    var n = first;
    var used = 0;
    while tag[n] == S_SET && tag[left[n]] == E_INDEX {
        let lane = packed_source(right[n], used);
        if lane < 0 {
            break;
        }
        used = packed_byte(left[n], lane, used);
        if used < 0 {
            break;
        }
        n = link[n];
        if packed_layout(used) {
            after = n;
            if used == 255 {
                break;
            }
        }
    }
    if after != first {
        packed_writes = packed_writes + 1;
    }
    return after;
}

fn x86_packed_swap(width: i64) {
    if width == 2 {
        append("\x66\xc1\xc0\x08");  // rol ax,8
    } else {
        if width == 8 {
            byte(0x48);
        }
        append("\x0f\xc8");  // bswap eax / rax
    }
}

fn x86_packed_memory(base: i64, index: i64, width: i64, writing: bool) {
    if width == 2 && !writing {
        rex(AX, index, base);
        append("\x0f\xb7");  // movzx rax,word ptr [...]
    } else {
        if width == 2 {
            byte(0x66);
        }
        index_opcode(
            if writing { 0x89 } else { 0x8b },
            AX,
            base,
            index,
            if width == 8 { 8 } else { 4 }
        );
    }
    index_address(AX, base, index, 1, 8);
}

fn packed_access() {
    let a = left[packed_low];
    let b = right[packed_low];
    var index = local_register(b);
    if index == 0 {
        generate(b);
        mov(DX, AX);
        index = DX;
    }
    var base = local_register(a);
    if base == 0 {
        atom(a, CX);
        base = CX;
    }
    check_index(packed_low, base, index);
    // The low endpoint is now nonnegative and within a real allocation.
    // No addition of up to seven can carry out of the address word.
    if !in_bounds(a, right[packed_high]) {
        memory(0x8d, AX, index, packed_width - 1);
        memory(0x3b, AX, base, 0);
        trap_if(3, RT_BOUNDS);
    } else {
        proven_indices = proven_indices + 1;
    }
    if packed_value != 0 {
        atom(packed_value, AX);
        if packed_big {
            x86_packed_swap(packed_width);
        }
        x86_packed_memory(base, index, packed_width, true);
    } else {
        x86_packed_memory(base, index, packed_width, false);
        if packed_big {
            x86_packed_swap(packed_width);
        }
    }
}
