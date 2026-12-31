// Reserve registers for the hottest bindings in each function. Reads in
// nested loops receive a larger weight during binding. The four volatile slots
// are preserved by callers while in scope. Zero denotes a spill and is also
// AX, so a load into registers[d] can use AX before saving a spilled value.
var registers: buf = buf(0);

// Each function owns a contiguous run of locals preceded by a zero sentinel.
// Each local declaration stores its run index in binding. One sentinel per
// function plus one entry per local can never exceed the node count.
var local_ids: vec32 = vec32(0);
var local_cursor: i64 = 0;
var last_local: vec32 = vec32(0);
var frequency: vec = vec(0);
var scope_end: vec32 = vec32(0);

// Frame sizes stay dense by function name until code generation.
var frame_sizes: vec32 = vec32(0);

var saved_count: i64 = 0;
var register_count: i64 = 0;
var frame_pointer: bool = false;
var live_registers: i64 = 0;
const BANK: str = "\x03\x0c\x0d\x0e\x0a\x0b\x08\x09";
const ARG_REG: str = "\x07\x06\x02\x01\x08\x09";

fn allocate_scalar(first: i64, end: i64) -> i64 {
    var count = 0;
    while count < len(BANK) {
        var i = end;
        var best = 0;
        while i >= first {
            if frequency[i] > frequency[best] && registers[local_ids[i]] == 0 {
                best = i;
            }
            i = i - 1;
        }
        if best == 0 {
            break;
        }
        registers[local_ids[best]] = BANK[count];
        count = count + 1;
    }
    saved_count = if count > 4 { 4 } else { count };
    register_count = if count > 4 { count - 4 } else { 0 };
    live_registers = -1;
    frame_compacted = false;
    return count;
}

fn choose_registers(f: i64, param_count: i64, stacked: bool) -> i64 {
    saved_count = 0;
    register_count = 0;
    frame_compacted = false;
    let end = last_local[val[f]];
    var first = end;
    var active_count = 0;
    var alias_count = 0;
    while local_ids[first] != 0 {
        let d = local_ids[first];
        if !scalar_only && coalesced_alias(d) {
            let cursor = binding[left[d]];
            let index = binding[cursor];
            frequency[index] = frequency[index] + frequency[first];
            frequency[first] = 0;
            alias_count = alias_count + 1;
        }
        first = first - 1;
    }
    first = first + 1;
    param_base = if stacked { first } else { 0 };
    if scalar_only {
        return allocate_scalar(first, end);
    }
    live_registers = 0;
    let count = end - first + 1;
    if count <= 0 {
        return 0;
    }
    var i = first;
    while i <= end {
        if frequency[i] != 0 {
            active_count = active_count + 1;
        }
        i = i + 1;
    }
    // Fast path for small functions where every used binding fits in BANK[0..3].
    if active_count <= 4 && count <= 8 {
        var idx = 0;
        while idx < count {
            let d = local_ids[first + idx];
            if slot[d] == 0 {
                slot[d] = idx + 1;
            }
            if !coalesced_alias(d) && frequency[first + idx] != 0 {
                registers[d] = BANK[saved_count];
                saved_count = saved_count + 1;
                if scope_end[first + idx] == 0 {
                    keep_register(d);
                }
            }
            idx = idx + 1;
        }
        if slot[f] == active_count + alias_count {
            slot[f] = 0;
        } else {
            scoped_count = 0;
            compact_frame(f, first, count, param_count, stacked);
        }
        coalesce_aliases(first, count);
        return 0;
    }

    ensure_local_scratch(count);
    scan_function(f, first, end);
    assign_register_groups(f, active_count, alias_count, param_count, stacked);
    compact_frame(f, first, count, param_count, stacked);
    coalesce_aliases(first, count);
    return 0;
}

// Each statement block restores its incoming mask when leaving scope.
// Only BANK[4:] is saved, so the zero sentinel never denotes a live RAX.
fn keep_register(d: i64) {
    live_registers = live_registers | (1 << registers[d]);
}

fn save_volatile() {
    var i = 0;
    while i < register_count {
        if (live_registers & (1 << BANK[4 + i])) != 0 {
            push(BANK[4 + i]);
        }
        i = i + 1;
    }
}

fn restore_volatile() {
    var i = register_count;
    while i != 0 {
        i = i - 1;
        if (live_registers & (1 << BANK[4 + i])) != 0 {
            pop(BANK[4 + i]);
        }
    }
}

fn runtime_call(handler: i64) {
    save_volatile();
    byte(0xe8);
    runtime_ref(handler);
    restore_volatile();
}

// The first frame slots belong to parameters. For stack calls, argument
// copies already form private slots above RBP in reverse order. Direct tail
// calls rebind them only after all new arguments have been evaluated.
var stack_params: i64 = 0;
var param_base: i64 = 0;

fn slot_offset(index: i64) -> i64 {
    if frame_compacted {
        return -frame_slots[index] * 8;
    }
    return -index * 8;
}

fn frame_offset(d: i64) -> i64 {
    if d == current_fn {
        return -slot[d] * 8;
    }
    if stack_params != 0 && tag[d] == D_PARAM {
        let index = binding[d] - param_base;
        if index >= 0 && index < stack_params {
            return (stack_params + 1 - index) * 8;
        }
    }
    return slot_offset(slot[d]);
}

fn memory_value(op: i64, reg: i64, d: i64) {
    if tag[d] == D_GLOBAL {
        memory(op, reg, STATE, GLOBAL_BASE + slot[d] * 8);
    } else {
        memory(op, reg, BP, frame_offset(d));
    }
}

fn read_value(d: i64, dest: i64) {
    if registers[d] != 0 {
        mov(dest, registers[d]);
    } else {
        memory_value(0x8b, dest, d);
    }
}

fn save_value(d: i64, src: i64) {
    if registers[d] != 0 {
        mov(registers[d], src);
    } else {
        memory_value(0x89, src, d);
    }
}

fn local_register(n: i64) -> i64 {
    if tag[n] == E_NAME {
        return registers[binding[n]];
    }
    return 0;
}

fn atom(n: i64, dest: i64) {
    if tag[n] == E_NAME {
        read_value(binding[n], dest);
    } else if tag[n] == E_STR {
        string_address(dest, val[n]);
    } else {
        imm(dest, val[n]);
    }
}

// At the common exit the body locals are dead. Parameters and quantifier
// binders keep their registers throughout the postconditions.
fn reserve_result(f: i64) {
    if extra[f] == 0 || (ty[f] == VOID && !scalar_only) {
        return;
    }
    if !scalar_only {
        var i = 0;
        while i < saved_count {
            let r = BANK[i];
            if (live_registers & (1 << r)) == 0 {
                registers[f] = r;
                return;
            }
            i = i + 1;
        }
        i = 0;
        while i < 2 {
            let r = BANK[4 + i];
            if (live_registers & (1 << r)) == 0 {
                registers[f] = r;
                if i >= register_count {
                    register_count = i + 1;
                }
                return;
            }
            i = i + 1;
        }
        if saved_count < 4 {
            registers[f] = BANK[saved_count];
            saved_count = saved_count + 1;
            return;
        }
        i = 2;
        while i < 4 {
            let r = BANK[4 + i];
            if (live_registers & (1 << r)) == 0 {
                registers[f] = r;
                if i >= register_count {
                    register_count = i + 1;
                }
                return;
            }
            i = i + 1;
        }
    }
    slot[f] = slot[f] + 1;
}

fn prologue(f: i64) {
    let count = list_size(left[f]);
    let stacked = count > len(ARG_REG);
    stack_params = count * bit(stacked);
    let scalar_assigned = choose_registers(f, count, stacked);
    reserve_result(f);
    let frame_words = if scalar_only { slot[f] * bit(slot[f] != scalar_assigned) } else { slot[f] };
    frame_pointer = stacked || frame_words != 0;
    if frame_pointer {
        push(BP);
        mov(BP, SP);
        if frame_words != 0 {
            immediate_op(5, SP, frame_words * 8);
        }
    }
    let measure = measure_rule(f);
    if measure != 0 {
        save_value(measure, AX);
    } else if result_destination(f) != 0 {
        store(AX, BP, slot_offset(result_destination(f)));
    }
    var i = 0;
    while i < saved_count {
        push(BANK[i]);
        i = i + 1;
    }
    // Long calls leave all arguments on the stack in evaluation order.
    // Short calls may need to protect R8/R9 before assigning registers.
    let protect = !stacked && register_count > 2 && count > 4;
    if protect {
        i = count;
        while i > 4 {
            i = i - 1;
            push(ARG_REG[i]);
        }
    }
    i = 0;
    var p = left[f];
    while p != 0 {
        if scalar_only {
            slot[p] = i + 1;
        }
        if stacked {
            if registers[p] != 0 {
                load(registers[p], BP, frame_offset(p));
            }
        } else if protect && i >= 4 {
            let dest = registers[p];
            pop(dest);
            save_value(p, dest);
        } else {
            save_value(p, ARG_REG[i]);
        }
        i = i + 1;
        p = link[p];
    }
}

fn epilogue() {
    var i = saved_count;
    while i != 0 {
        i = i - 1;
        pop(BANK[i]);
    }
    if frame_pointer {
        byte(0xc9);
    }
    byte(0xc3);
}
