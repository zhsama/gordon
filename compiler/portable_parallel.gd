fn c_parallel(n: i64) {
    append("{\nconst G lo=");
    c_id('v', binding[left[left[n]]]);
    append(",hi=");
    c_id('v', binding[right[left[n]]]);
    append(";\n");
    var j = parallel_first[n];
    if j == parallel_limit[n] {
        append("const G *context=NULL;\n");
    } else {
        // The runtime joins all workers before this stack array goes out of scope.
        append("const G context[]={\n");
        while j < parallel_limit[n] {
            c_id('v', parallel_capture[j]);
            append(",\n");
            j = j + 1;
        }
        append("};\n");
    }
    // Combine the caller's seed exactly once, including on the serial path.
    let dest = parallel_dest[n];
    if dest != 0 {
        c_id('v', dest);
        byte(parallel_op[n]);
        byte('=');
    }
    append("(gi(lo)>=0 && gi(hi)>gi(lo)");
    j = parallel_first[n];
    while j < parallel_limit[n] {
        let d = parallel_capture[j];
        if parallel_sequence(d) {
            append("\n && hi<=g_len(");
            c_id('v', d);
            byte(')');
        }
        j = j + 1;
    }
    append(")\n ? gd_reduce(lo,hi,context,g_worker");
    json_integer(n);
    byte(',');
    json_integer(parallel_workers);
    byte(',');
    json_integer(parallel_grain[n]);
    byte(',');
    json_integer(parallel_op[n]);
    // An unproven range must retain signed iteration order and checked accesses.
    append(")\n : g_worker");
    json_integer(n);
    append("(lo,hi,context);\n}\n");
}

fn c_workers(header: bool) {
    var i = 0;
    while i < parallel_loops {
        let n = parallel_queue[i];
        // Name the slice parameters after the original private cursor and bound
        // so the normal loop emitter can use the checked tree unchanged.
        append("static G g_worker");
        json_integer(n);
        append("(G ");
        c_id('v', binding[left[left[n]]]);
        append(",G ");
        c_id('v', binding[right[left[n]]]);
        append(",const G *context)");
        if header {
            append(";\n");
        } else {
            append(" {\n");
            var j = parallel_first[n];
            if j == parallel_limit[n] {
                append("(void)context;\n");
            }
            while j < parallel_limit[n] {
                append("const G ");
                c_id('v', parallel_capture[j]);
                append("=context[");
                json_integer(j - parallel_first[n]);
                append("];\n");
                j = j + 1;
            }
            let dest = parallel_dest[n];
            if dest != 0 {
                append("G ");
                c_id('v', dest);
                byte('=');
                c_bits(parallel_identity(n));
                append(";\n");
            }
            parallel_worker = true;
            c_loop(n);
            parallel_worker = false;
            append("return ");
            if dest != 0 {
                c_id('v', dest);
            } else {
                byte('0');
            }
            append(";\n}\n");
        }
        i = i + 1;
    }
}
