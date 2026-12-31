// Calls within one recursive component compare the callee's new measure
// with the caller's entry value. No indirect call carries a process-wide
// "last measure": siblings and independent components start afresh.
var measured_functions: i64 = 0;
var recursion_group: vec32 = vec32(0);

fn previous_measure(f: i64) -> i64 {
    if current_fn == 0 {
        return 0;
    }
    if f != current_fn && (
        len(recursion_group) == 0 || recursion_group[val[f]] != recursion_group[val[current_fn]]
    ) {
        return 0;
    }
    return measure_rule(current_fn);
}

// Tarjan's algorithm on the existing reverse call graph. Reversing all
// edges preserves SCCs. Explicit parent links avoid using the host stack
// for long chains. A visited name with no group is on the active stack.
fn classify_recursion() {
    if measured_functions < 2 {
        return;
    }
    recursion_group = vec32(next_name);
    arena {
        let index = vec32(next_name);
        let low = vec32(next_name);
        let parent = vec32(next_name);
        let edge = vec32(next_name);
        let stack = vec32(next_name);
        var top = 0;
        var counter = 0;
        var d = first_decl;
        while d != 0 {
            if tag[d] == D_FN && index[val[d]] == 0 {
                var v = val[d];
                while v != 0 {
                    if index[v] == 0 {
                        counter = counter + 1;
                        index[v] = counter;
                        low[v] = counter;
                        edge[v] = incoming[v];
                        stack[top] = v;
                        top = top + 1;
                    }
                    let e = edge[v];
                    if e != 0 {
                        edge[v] = prev_call[e];
                        // Global initializers have no caller.
                        if caller[e] != 0 {
                            let other = val[caller[e]];
                            if index[other] == 0 {
                                parent[other] = v;
                                v = other;
                            } else if recursion_group[other] == 0 && index[other] < low[v] {
                                low[v] = index[other];
                            }
                        }
                    } else {
                        if low[v] == index[v] {
                            var w = 0;
                            while w != v {
                                top = top - 1;
                                w = stack[top];
                                recursion_group[w] = v;
                            }
                        }
                        let p = parent[v];
                        if p != 0 && low[v] < low[p] {
                            low[p] = low[v];
                        }
                        v = p;
                    }
                }
            }
            d = link[d];
        }
    }
}
