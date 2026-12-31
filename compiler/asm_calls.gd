// Keep the outgoing layout intact. Calls may replace globals but cannot
// rebind caller locals. Tail rebinding still stages every argument before
// touching any parameter, including cycles of register-resident locals.
fn asm_stage(first: i64, bytes_needed: i64, regs: i64) {
    asm_stack(-bytes_needed);
    var a = first;
    var i = 0;
    while a != 0 {
        if i >= regs || !asm_deferred(a) {
            let reg = if scalar_only { 0 } else { local_register(a) };
            if reg == 0 {
                asm_eval(a);
            }
            asm_store(reg, ASM_SP, i * 8);
        }
        i = i + 1;
        a = link[a];
    }
}

fn asm_limit(f: i64, r: i64) {
    let previous = previous_measure(f);
    if previous != 0 {
        asm_read(previous, r);
    } else {
        asm_imm(r, -1);
    }
}

fn asm_args(first: i64, f: i64) -> i64 {
    let count = list_size(first);
    let measured = f != 0 && measure_rule(f) != 0;
    let total = count + bit(measured);
    // Runtime bridges accept all builtin arguments in logical registers.
    let limit = if f == 0 { 3 } else { asm_arg_regs };
    // Later arguments must preserve all earlier argument registers.
    var a = link[first];
    while a != 0 && asm_simple(a) {
        a = link[a];
    }
    if total <= limit && (a == 0 || count == 2) {
        if count == 2 {
            asm_pair(first, link[first], 0);
        } else if first != 0 {
            asm_eval(first);
            a = link[first];
            var reg = 1;
            while a != 0 {
                asm_simple_value(a, reg);
                reg = reg + 1;
                a = link[a];
            }
        }
        if measured {
            asm_limit(f, count);
        }
        return 0;
    }
    let size = asm_aligned(8 * total);
    let deferred = if scalar_only { 0 } else { limit };
    asm_stage(first, size, deferred);
    if measured {
        asm_limit(f, 0);
        asm_store(0, ASM_SP, 8 * count);
    }
    var i = 0;
    a = first;
    while i < total && i < limit {
        if i < deferred && a != 0 && asm_deferred(a) {
            asm_atom(a, i);
        } else {
            asm_load(i, ASM_SP, 8 * i);
        }
        a = link[a];
        i = i + 1;
    }
    // Discard alignment padding only if no stack arguments remain. With
    // five argument registers on s390x, rounding up would skip argument six.
    let popped = if i == total { size } else { i * 8 };
    asm_stack(popped);
    return size - popped;
}

fn asm_call_user(f: i64, first: i64) {
    if !asm_direct && tag[f] == D_EXTERN {
        asm_extern(f, first);
        return;
    }
    let stacked = asm_args(first, f);
    asm_invoke(f, true);
    asm_stack(stacked);
}

fn asm_construct(n: i64) {
    let d = binding[n];
    let width = constructor_width(n);
    let header = bit(tag[d] == D_VARIANT);
    let size = asm_aligned((width - header) * 8);
    asm_stage(left[n], size, 0);
    asm_imm(0, width);
    asm_runtime("record");
    if header != 0 {
        asm_imm(1, slot[d]);
        asm_store(1, 0, 0);
    }
    var i = header;
    while i < width {
        asm_load(1, ASM_SP, (i - header) * 8);
        asm_store(1, 0, i * 8);
        i = i + 1;
    }
    asm_stack(size);
}

fn asm_print(id: i64, t: i64) {
    if t == F64 || t == U64 {
        asm_imm(1, id - B_PRINT);
        asm_invoke(items[number_print_entry(t)], false);
        return;
    }
    asm_imm(1, 1 + bit(id >= B_EPRINT));
    asm_imm(2, id & 1);
    if t == I64 {
        asm_runtime("print_int");
    } else if t == BOOL {
        asm_runtime("print_bool");
    } else {
        asm_runtime("print_str");
    }
}

fn asm_call(n: i64) {
    let id = val[n];
    let a = left[n];
    if word_type(id) {
        asm_eval(a);
    } else if id == B_OLD {
        asm_read(binding[n], 0);
    } else if is_constructor(n) {
        asm_construct(n);
    } else if id >= USER_NAME {
        asm_call_user(binding[n], a);
    } else if id == B_ASSERT {
        asm_require(a, 5);
    } else {
        asm_args(a, 0);
        if id >= B_PRINT && id <= B_EPRINTLN {
            asm_print(id, ty[a]);
        } else if array_type(id) {
            asm_imm(1, element_size(id));
            asm_runtime("array");
        } else if id == B_LEN {
            asm_load(0, 0, 0);
        } else if number_io(id) {
            asm_invoke(items[number_io_entry(id)], false);
        } else if float_intrinsic(id) {
            asm_float_intrinsic(id);
        } else if bit_intrinsic(id) {
            asm_bitop(id);
        } else if integer_intrinsic(id) {
            asm_checked(id, ty[a] == U64);
        } else {
            asm_runtime(spelling(id));
        }
    }
}
