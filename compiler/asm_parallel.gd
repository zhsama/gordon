// Share one frame layout with runtime/schedule.h. The length mask only
// marks captured sequences. The scheduler joins before the frame is freed.
fn asm_schedule(n: i64) {
    let first = parallel_first[n];
    let size = asm_aligned(8 * (5 + parallel_limit[n] - first));
    asm_stack(-size);
    asm_read(binding[left[left[n]]], 0);
    asm_store(0, ASM_SP, 0);
    asm_read(binding[right[left[n]]], 0);
    asm_store(0, ASM_SP, 8);
    // Bits above the worker count were zero in older assembly units.
    asm_imm(0, parallel_workers | (parallel_op[n] << 8));
    asm_store(0, ASM_SP, 16);
    asm_imm(0, parallel_grain[n]);
    asm_store(0, ASM_SP, 24);
    var mask = 0;
    var j = first;
    while j < parallel_limit[n] {
        let d = parallel_capture[j];
        if parallel_sequence(d) {
            mask = mask | (1 << (j - first));
        }
        asm_read(d, 0);
        asm_store(0, ASM_SP, 40 + 8 * (j - first));
        j = j + 1;
    }
    asm_imm(0, mask);
    asm_store(0, ASM_SP, 32);
    asm_address(1, 'f', n);
    asm_move(0, ASM_SP);
    asm_runtime("schedule");
    asm_stack(size);
    let dest = parallel_dest[n];
    if dest != 0 {
        asm_read(dest, 1);
        asm_binary(parallel_op[n], ty[dest]);
        asm_write(dest, 0);
    }
}

// A job is a pointer passed as a language word. The worker never needs
// its parent's stack pointer, argument area or active arena marks.
fn asm_worker(n: i64) {
    asm_begin(n);
    asm_open_frame(asm_frame);
    if asm_arch == ASM_X64 {
        asm_move(0, AMD64_ARG0);
    } else if asm_arch == ASM_X32 {
        asm_load(0, ASM_FP, 8);
    }
    asm_load(1, 0, 0);
    asm_write(binding[left[left[n]]], 1);
    asm_load(1, 0, 8);
    asm_write(binding[right[left[n]]], 1);
    asm_load(0, 0, 16);
    var j = parallel_first[n];
    while j < parallel_limit[n] {
        asm_load(1, 0, 8 * (j - parallel_first[n]));
        asm_write(parallel_capture[j], 1);
        j = j + 1;
    }
    let dest = parallel_dest[n];
    if dest != 0 {
        asm_imm(0, parallel_identity(n));
        asm_write(dest, 0);
    }
    parallel_worker = true;
    asm_range(n);
    parallel_worker = false;
    if dest != 0 {
        asm_read(dest, 0);
    } else {
        asm_imm(0, 0);
    }
    asm_epilogue();
}
