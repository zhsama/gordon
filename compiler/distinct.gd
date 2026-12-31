// A modifies clause owns the writable arrays, including the direct array
// fields of a flat record. Only arrays of the same type can alias. Group
// them once so a wide record need not emit one branch per pair of fields.
const DISTINCT_ASM: i64 = -1;

fn alias_group(f: i64, t: i64) -> vec32 {
    var writes = 0;
    var total = 0;
    var p = left[f];
    while p != 0 {
        var part = first_part(p);
        while part != 0 {
            if ty[part] == t {
                total = total + 1;
                writes = writes + bit(modified_parameter(p));
            }
            part = next_part(p, part);
        }
        p = link[p];
    }
    if writes == 0 || total < 2 {
        return vec32(0);
    }
    // The writable prefix is followed by the read-only suffix. The last
    // element has no successor, so it never starts a comparison.
    let group = vec32(1 + 2 * total);
    group[0] = writes - bit(writes == total);
    var write_pos = 1;
    var read_pos = 1 + 2 * writes;
    p = left[f];
    while p != 0 {
        var part = first_part(p);
        while part != 0 {
            if ty[part] == t {
                var pos = read_pos;
                if modified_parameter(p) {
                    pos = write_pos;
                    write_pos = write_pos + 2;
                } else {
                    read_pos = read_pos + 2;
                }
                group[pos] = p;
                group[pos + 1] = part;
            }
            part = next_part(p, part);
        }
        p = link[p];
    }
    return group;
}

fn distinct_inline(group: vec32, backend: i64) {
    var i = 1;
    while i <= 2 * group[0] {
        let p = group[i];
        let field = group[i + 1];
        var word = 0;
        if backend == BACKEND_ELF {
            read_part(p, field, AX);
        } else if backend == BACKEND_LLVM {
            word = ll_load(ll_part(p, p, field), 8);
        }
        var j = i + 2;
        while j < len(group) {
            let q = group[j];
            let other = group[j + 1];
            if backend == BACKEND_ELF {
                read_part(q, other, CX);
                pair(0x39, AX, CX);
                trap_if(CC_EQ, RT_REQUIRE);
            } else if backend == BACKEND_LLVM {
                let b = ll_load(ll_part(q, q, other), 8);
                ll_guard(ll_pair("icmp ne i64 ", word, b), 6);
            } else if backend == BACKEND_WASM {
                wm_part(p, p, field);
                wm_part(q, q, other);
                byte(0x52);
                wm_guard(6);
            } else if backend == BACKEND_C {
                append("if (");
                c_part(p, p, field);
                append("==");
                c_part(q, q, other);
                append(") g_fail(\"precondition failed\");\n");
            } else {
                asm_part(p, field, 0);
                asm_part(q, other, 1);
                asm_guard(T_NE, 0, 1, 6);
            }
            j = j + 2;
        }
        i = i + 2;
    }
}

fn distinct(f: i64, backend: i64) {
    var t = BUF;
    while t <= VECF {
        let group = alias_group(f, t);
        let count = len(group) / 2;
        if count != 0 {
            let limit = group[0];
            let pairs = limit * (2 * count - limit - 1) / 2;
            if pairs <= 32 || limit == 1 {
                distinct_inline(group, backend);
            } else if backend == BACKEND_ELF {
                x86_distinct(group, count, limit);
            } else if backend == BACKEND_LLVM {
                ll_distinct(group, count, limit);
            } else if backend == BACKEND_WASM {
                wm_distinct(group, count, limit);
            } else if backend == BACKEND_C {
                c_distinct(group, count, limit);
            } else {
                asm_distinct(group, count, limit);
            }
        }
        t = t + 1;
    }
}
