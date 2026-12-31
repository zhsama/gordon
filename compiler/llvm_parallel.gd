fn ll_worker_args(lo: i64, hi: i64, context: i64) {
    byte('(');
    ll_arg(lo);
    append(", ");
    ll_arg(hi);
    append(", ptr ");
    ll_ref(context);
}

fn ll_parallel(n: i64) {
    let test = left[n];
    let lo = ll_eval(left[test]);
    let hi = ll_eval(right[test]);
    let first = parallel_first[n];
    let count = parallel_limit[n] - first;
    let context = ll_stack(if count == 0 { 1 } else { count });
    let valid = ll_operand("icmp sge i64 ", lo, ", 0");
    var safe = ll_pair("and i1 ", valid, ll_pair("icmp sgt i64 ", hi, lo));
    var j = first;
    while j < parallel_limit[n] {
        let d = parallel_capture[j];
        let value = ll_read(d);
        ll_store(ll_slot(context, j - first), value, 8);
        if parallel_sequence(d) {
            let size = ll_load(ll_pointer(value), 8);
            safe = ll_pair("and i1 ", safe, ll_pair("icmp ule i64 ", hi, size));
        }
        j = j + 1;
    }

    let run = ll_fresh();
    let slow = ll_fresh();
    let done = ll_fresh();
    ll_branch(safe, run, slow);
    ll_start(run);
    let combined = ll_out("call i64 @gd_reduce");
    ll_worker_args(lo, hi, context);
    append(", ptr @gd_worker");
    json_integer(n);
    append(", i64 ");
    json_integer(parallel_workers);
    append(", i64 ");
    json_integer(parallel_grain[n]);
    append(", i64 ");
    json_integer(parallel_op[n]);
    append(")\n");
    ll_jump(done);

    // A failed guard says nothing about which accesses actually execute.
    // Run the whole signed range in order, with the original checks.
    ll_start(slow);
    let single = ll_out("call i64 @gd_worker");
    json_integer(n);
    ll_worker_args(lo, hi, context);
    append(")\n");
    ll_jump(done);
    ll_start(done);
    let dest = parallel_dest[n];
    if dest != 0 {
        // Both paths start at the identity. Apply the caller's seed exactly once.
        let partial = ll_out("phi i64 ");
        ll_incoming(combined, run);
        append(", ");
        ll_incoming(single, slow);
        byte('\n');
        ll_assign(dest, ll_binary(parallel_op[n], ty[dest], ll_read(dest), partial));
    }
}

fn ll_worker(n: i64) {
    let lo = ll_fresh();
    let hi = ll_fresh();
    let context = ll_fresh();
    append("define internal i64 @gd_worker");
    json_integer(n);
    ll_worker_args(lo, hi, context);
    byte(')');
    ll_open();

    // The range declarations were emitted in the caller. Rebind both to
    // the slice before emitting any instruction that reads the loop header.
    let cursor = binding[left[left[n]]];
    ll_cells[cursor] = ll_stack(1);
    ll_assign(cursor, lo);
    ll_values[binding[right[left[n]]]] = hi;
    let dest = parallel_dest[n];
    if dest != 0 {
        // An earlier worker may have captured this same variable as an SSA value.
        ll_values[dest] = 0;
        ll_cells[dest] = ll_stack(1);
        ll_assign(dest, ll_const(parallel_identity(n)));
    }
    let first = parallel_first[n];
    var j = first;
    while j < parallel_limit[n] {
        ll_values[parallel_capture[j]] = ll_load(ll_slot(context, j - first), 8);
        j = j + 1;
    }
    ll_range(n);
    ll_close(if dest == 0 { 0 } else { ll_read(dest) });
}
