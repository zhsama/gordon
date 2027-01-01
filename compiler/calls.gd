fn builtin_address(n: i64) -> i64 {
    let id = val[n];
    if id >= B_PRINT && id <= B_EPRINTLN {
        let t = ty[left[n]];
        if t == I64 {
            return RT_PRINT_INT;
        }
        if t == BOOL {
            return RT_PRINT_BOOL;
        }
        return RT_PRINT_STR;
    }
    if id == B_EXIT {
        return RT_EXIT;
    }
    if id == B_PANIC {
        return RT_PANIC;
    }
    if id == B_MONOTONIC {
        return RT_MONOTONIC_NS;
    }
    if id == B_ARG {
        return RT_ARG;
    }
    if id == B_READ {
        return RT_READ_FILE;
    }
    if id == B_STDIN {
        return RT_READ_STDIN;
    }
    if id == B_WRITE {
        return RT_WRITE_FILE;
    }
    if id == B_EXE {
        return RT_WRITE_EXE;
    }
    if id == BUF {
        return RT_BUF;
    }
    if id == VEC32 {
        return RT_VEC32;
    }
    if id == VEC || id == VECF {
        return RT_VEC;
    }
    if id == B_TEXT {
        return RT_TEXT;
    }
    if id == B_SLICE {
        return RT_SLICE;
    }
    if id == B_CONCAT {
        return RT_CONCAT;
    }
    if id == B_STR_INT {
        return RT_STR_INT;
    }
    if id == B_PARSE {
        return RT_PARSE_INT;
    }
    if id == B_SAME_FILE {
        return RT_SAME_FILE;
    }
    panic("internal error: unknown builtin");
}

fn push_args(first: i64) -> i64 {
    var n = first;
    var count = 0;
    while n != 0 {
        let reg = local_register(n);
        if reg != 0 {
            push(reg);
        } else if (tag[n] == E_INT || tag[n] == E_BOOL) && fits32(val[n]) {
            // Both PUSH immediate forms sign-extend to a full stack word.
            if fits8(val[n]) {
                byte(0x6a);
                byte(val[n]);
            } else {
                byte(0x68);
                emit32(val[n]);
            }
        } else if tag[n] == E_NAME {
            memory_value(0xff, 6, binding[n]);
        } else {
            generate(n);
            push(AX);
        }
        count = count + 1;
        n = link[n];
    }
    return count;
}

fn construct(n: i64, d: i64, output_slot: i64) {
    let first = left[n];
    let header = bit(tag[d] == D_VARIANT) * 8;
    if slot[n] != 0 {
        stack_values = stack_values + 1;
        let base = slot_offset(slot[n]);
        var offset = base + header;
        var a = first;
        while a != 0 {
            let reg = local_register(a);
            if reg != 0 {
                store(reg, BP, offset);
            } else {
                generate(a);
                store(AX, BP, offset);
            }
            offset = offset + 8;
            a = link[a];
        }
        if header != 0 {
            imm(AX, slot[d]);
            store(AX, BP, base);
        }
        memory(0x8d, AX, BP, base);
        return;
    }
    var size = push_args(first) * 8 + header;
    var ready = 0;
    if output_slot != 0 {
        load(AX, BP, slot_offset(output_slot));
        pair(0x85, AX, AX);
        ready = branch(CC_NE, 0);
    }
    let aligned = if size == 0 { 16 } else { (size + 15) & -16 };
    if !scalar_only && aligned <= 128 {
        // Inline arena bump-pointer fast path; cold path falls back to rt_alloc.
        load(AX, STATE, 16);
        memory(0x8d, CX, AX, aligned);
        memory(0x3b, CX, STATE, 24);
        let slow = branch(7, 0);
        store(CX, STATE, 16);
        let fast_done = branch(ALWAYS, 0);
        resolve(slow, offset);
        imm(DI, size);
        runtime_call(RT_ALLOC);
        resolve(fast_done, offset);
    } else {
        imm(DI, size);
        runtime_call(RT_ALLOC);
    }
    resolve(ready, offset);
    if header != 0 {
        imm(CX, slot[d]);
        store(CX, AX, 0);
    }
    while size != header {
        pop(CX);
        size = size - 8;
        store(CX, AX, size);
    }
}

fn tail_call(n: i64) {
    // Fast path when no arena rewind is needed and at most one parameter changes.
    if !scalar_only && tail_mark == 0 {
        var p = left[current_fn];
        var a = left[n];
        var changed_p = 0;
        var changed_a = 0;
        var changes = 0;
        while p != 0 {
            if !refers(a, p) {
                changed_p = p;
                changed_a = a;
                changes = changes + 1;
            }
            p = link[p];
            a = link[a];
        }
        if changes <= 1 {
            if changes == 1 {
                assign_value(changed_p, changed_a);
            }
            resolve(branch(ALWAYS, 0), tail_entry);
            return;
        }
    }
    // Evaluate against the old frame before rebinding any parameters.
    let size = push_args(left[n]) * 8;
    if tail_mark != 0 {
        // Scalar arguments can still read from this activation's storage.
        // Rewind only after every argument has been evaluated.
        load(DI, BP, slot_offset(tail_mark));
        runtime_call(RT_RESET);
    }
    var p = left[current_fn];
    var at = size;
    while p != 0 {
        at = at - 8;
        let dest = registers[p];
        load(dest, SP, at);
        save_value(p, dest);
        p = link[p];
    }
    if size != 0 {
        immediate_op(0, SP, size);
    }
    resolve(branch(ALWAYS, 0), tail_entry);
}

fn emit_argument(n: i64, reg: i64) {
    if tag[n] > E_NAME {
        generate(n);
        mov(reg, AX);
    } else {
        atom(n, reg);
    }
}

fn pass_args(first: i64) -> i64 {
    var n = first;
    var i = 0;
    while n != 0 {
        // Only the first expression can use scratch registers freely.
        // The fifth argument may overwrite R8 before the sixth reads it.
        if i >= len(ARG_REG) || (i != 0 && tag[n] > E_NAME) || (i == 5 && local_register(n) == 8) {
            var count = push_args(first);
            if count > len(ARG_REG) {
                return count;
            }
            while count != 0 {
                count = count - 1;
                pop(ARG_REG[count]);
            }
            return 0;
        }
        i = i + 1;
        n = link[n];
    }
    i = 0;
    n = first;
    while n != 0 {
        emit_argument(n, ARG_REG[i]);
        i = i + 1;
        n = link[n];
    }
    return 0;
}

fn frame_array(n: i64) {
    stack_arrays = stack_arrays + 1;
    let base = slot_offset(slot[n]);
    let length = val[left[n]];
    let words = (length * element_size(val[n]) + 7) / 8;
    // Re-entering a loop must produce fresh zeroed contents, even after
    // a short write, a continue or a call that modified the last element.
    if words > 3 {
        memory(0x8d, DI, BP, base + 8);
        imm(CX, words);
        imm(AX, 0);
        append("\xf3\x48\xab");
    } else if words > 0 {
        imm(AX, 0);
        var i = 1;
        while i <= words {
            store(AX, BP, base + i * 8);
            i = i + 1;
        }
    }
    imm(AX, length);
    store(AX, BP, base);
    memory(0x8d, AX, BP, base);
}

fn choice_register(test: i64, arm: i64) -> i64 {
    let reg = local_register(arm);
    if reg != 0 {
        return reg;
    }
    return comparison_register(test, arm);
}

fn generate_choice(test: i64) {
    if tag[test] == E_BOOL {
        generate(selected_arm(test));
        return;
    }
    let yes = link[test];
    let no = link[yes];
    if !scalar_only && tag[test] == E_BINARY && compare_code(val[test]) != 0 {
        let a = choice_register(test, yes);
        let b = choice_register(test, no);
        if a >= 0 && b >= 0 {
            let cc = compare(test);
            if a == AX {
                cmov(AX, b, cc ^ 1);
            } else {
                mov(AX, b);
                cmov(AX, a, cc);
            }
            return;
        }
    }
    let negative = condition(test, false, 0);
    generate(yes);
    let finished = branch(ALWAYS, 0);
    resolve(negative, offset);
    generate(no);
    resolve(finished, offset);
}

fn generate_call(n: i64) {
    if n == histogram_call {
        histogram_lookup();
        return;
    }
    let id = val[n];
    let a = left[n];
    if id == K_IF {
        generate_choice(a);
        return;
    }
    if extra[n] != 0 && input_call(n) {
        open_stream(n);
        return;
    }
    if bit_intrinsic(id) {
        if rotation(id) && tag[link[a]] == E_INT {
            generate(a);
            shift_by(id, val[link[a]] & 63, true);
        } else {
            if rotation(id) {
                mov(CX, operands(a, link[a]));
            } else {
                generate(a);
            }
            x86_bitop(id);
        }
        return;
    }
    if integer_intrinsic(id) {
        let ok = checked_flags(n);
        if fit_test(id) {
            setcc(ok);
        } else {
            trap_if(ok ^ 1, if ty[a] == U64 { RT_UOVERFLOW } else { RT_OVERFLOW });
        }
        return;
    }
    if word_type(id) {
        generate(a);
        return;
    }
    if float_intrinsic(id) {
        generate(left[n]);
        float_unary(id);
        return;
    }
    if id == B_OLD {
        read_value(binding[n], AX);
        return;
    }
    if id == B_LEN {
        let reg = local_register(a);
        if reg == 0 {
            if !scalar_only && input_call(a) {
                drain_input(a);
            } else {
                generate(a);
            }
            load(AX, AX, 0);
        } else {
            load(AX, reg, 0);
        }
        return;
    }
    if id == B_ARGC {
        load(AX, STATE, 0);
        return;
    }
    if id == B_ASSERT {
        guard(a, RT_ASSERT);
        return;
    }
    if slot[n] != 0 && array_type(id) {
        frame_array(n);
        return;
    }
    if is_constructor(n) {
        construct(n, binding[n], 0);
        return;
    }
    if id >= USER_NAME && inline_leaf(n, 0, 0) >= 0 {
        return;
    }
    if id >= USER_NAME && hm_accel_call(n) {
        return;
    }
    if id >= B_PRINT && id <= B_EPRINTLN && tag[a] == E_CALL && (
        val[a] == B_ARG || val[a] == B_STR_INT
    ) {
        // Printing consumes the string immediately. Avoid allocating a copy.
        save_volatile();
        pass_args(left[a]);
        imm(SI, 1 + bit(id >= B_EPRINT));
        imm(DX, id & 1);
        byte(0xe8);
        if val[a] == B_ARG {
            runtime_ref(RT_PRINT_ARG);
        } else {
            runtime_ref(RT_PRINT_INT);
        }
        restore_volatile();
        return;
    }
    save_volatile();
    let stacked = pass_args(a);
    if id >= USER_NAME {
        let kernel = std_kernel(binding[n]);
        if kernel != 0 {
            byte(0xe8);
            runtime_ref(kernel);
        } else {
            codec_call(n);
        }
    } else if number_io(id) {
        call_fn(items[number_io_entry(id)], 0);
    } else if id >= B_PRINT && id <= B_EPRINTLN && (ty[a] == F64 || ty[a] == U64) {
        imm(SI, id - B_PRINT);
        call_fn(items[number_print_entry(ty[a])], 0);
    } else {
        if id >= B_PRINT && id <= B_EPRINTLN {
            imm(SI, 1 + bit(id >= B_EPRINT));
            imm(DX, id & 1);
        }
        byte(0xe8);
        runtime_ref(builtin_address(n));
    }
    if stacked != 0 {
        immediate_op(0, SP, stacked * 8);
    }
    restore_volatile();
}
