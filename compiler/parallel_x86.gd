// Keep the parent's register and spill assignments inside the worker.
// Its private frame also includes space above RBP for stack arguments.
fn parallel_x86(n: i64) {
    let lanes = x86_lanes(n);
    let dest = parallel_dest[n];
    let op = parallel_op[n];
    let cursor = binding[left[left[n]]];
    let limit = binding[right[left[n]]];
    read_value(cursor, DI);
    read_value(limit, SI);
    pair(0x39, DI, SI);
    var done = branch(CC_GE, 0);
    save_volatile();
    let start = parallel_first[n];
    var j = parallel_limit[n];
    while j > start {
        j = j - 1;
        read_value(parallel_capture[j], AX);
        push(AX);
    }
    mov(DX, SP);
    pair(0x85, DI, DI);
    var serial = branch(CC_LT, 0);
    while j < parallel_limit[n] {
        if parallel_sequence(parallel_capture[j]) {
            load(AX, DX, (j - start) * 8);
            memory(0x3b, SI, AX, 0);
            serial = branch(7, serial);
        }
        j = j + 1;
    }
    if lanes != 0 || op == '+' {
        // Populate the CPU capability cache on the parent before clone.
        // Each child can then use the normal read-only dispatch path.
        byte(0xe8);
        runtime_ref(RT_AVX2);
    }
    append("\x48\x8d\x0d");
    let address = offset;
    emit32(0);
    imm(8, parallel_workers);
    imm(9, parallel_grain[n]);
    imm(10, op);
    byte(0xe8);
    runtime_ref(RT_PARALLEL);
    let joined = branch(ALWAYS, 0);
    // An out-of-range endpoint need not imply a trap. Conditional accesses
    // still execute in the original order on this path.
    resolve(serial, offset);
    byte(0xe8);
    let call = offset;
    emit32(0);
    resolve(joined, offset);
    immediate_op(0, SP, (parallel_limit[n] - start) * 8);
    restore_volatile();
    if dest != 0 {
        // The initial value belongs to the caller, even on a serial fallback.
        read_value(dest, CX);
        if op == '*' {
            multiply(CX);
        } else {
            pair(arithmetic_group(op) * 8 + 1, AX, CX);
        }
        save_value(dest, AX);
    }
    done = branch(ALWAYS, done);
    patch32(address, offset - address - 4);
    patch32(call, offset - call - 4);

    push(BP);
    push(BX);
    push(12);
    push(13);
    push(14);
    let size = (slot[current_fn] + stack_params + 2) * 8;
    immediate_op(5, SP, size);
    memory(0x8d, BP, SP, slot[current_fn] * 8);
    save_value(cursor, DI);
    save_value(limit, SI);
    j = start;
    while j < parallel_limit[n] {
        load(AX, DX, (j - start) * 8);
        save_value(parallel_capture[j], AX);
        j = j + 1;
    }
    parallel_worker = true;
    if dest != 0 {
        imm(AX, parallel_identity(n));
        save_value(dest, AX);
    }
    let prefix = offset;
    if op == '+' {
        vector_prefix(n, false);
    }
    if offset != prefix || lane_prefix(n, lanes) || !version_range(n) {
        emit_loop(n, false);
    }
    parallel_worker = false;
    if dest != 0 {
        read_value(dest, AX);
    }
    immediate_op(0, SP, size);
    pop(14);
    pop(13);
    pop(12);
    pop(BX);
    pop(BP);
    byte(0xc3);
    resolve(done, offset);
}
