// Templates are contiguous runs of unbound syntax nodes. Each requested
// instance gets its own run before its signature and body are checked.
var instance_depth: i64 = 0;
var template_items: vec32 = vec32(0);

fn index_templates() {
    items = vec32(next_name);
    template_of = vec32(next_name);
    var d = first_decl;
    while d != 0 {
        declare_top(d);
        if tag[d] == D_ENUM {
            var v = left[d];
            while v != 0 {
                declare_top(v);
                v = link[v];
            }
        }
        d = link[d];
    }
    var t = templates;
    while t != 0 {
        declare_top(t);
        template_of[val[t]] = t;
        if tag[right[t]] == D_ENUM {
            var v = left[right[t]];
            while v != 0 {
                declare_top(v);
                template_of[val[v]] = t;
                v = link[v];
            }
        }
        t = link[t];
    }
    // Inference still needs the original variant declarations after the
    // checker replaces items with its concrete namespace.
    template_items = items;
}

fn check_template_call(n: i64) {
    let id = val[n];
    if is_template(id) {
        infer_arguments(n, template_of[id], false, 0);
        return;
    }
    var decl = items[id];
    if base_name(id) != 0 {
        let target = template_for(id, location(n));
        decl = template_declaration(n, target);
    } else if !callable(decl) {
        named_error(n, "unknown function or constructor: ", id);
    }
    if list_size(left[decl]) != list_size(left[n]) {
        arity_error(n);
    }
}

// Check names even in signatures for which the package needs no code.
// Operations on a type parameter are checked at each concrete instantiation.
fn check_template(t: i64) {
    // Formal parameters are consecutive and precede every type use and call.
    let params = left[t];
    var n = params + list_size(params);
    while n < t {
        // An interned application keeps the first occurrence's argument list.
        // Check each source argument in its own scope, including nested types.
        if tag[n] == TYPE_ITEM {
            check_type_arg(val[n], params, location(n));
        } else if ty[n] != 0 && tag[n] != D_VARIANT {
            if ty[n] == VOID && tag[n] != D_FN {
                bad(n, "void has no values");
            }
            check_type_arg(ty[n], params, location(n));
        }
        if tag[n] == E_CALL && val[n] != K_IF {
            if val[n] >= USER_NAME {
                check_template_call(n);
            } else {
                check_builtin(n, 0, false);
            }
        }
        n = n + 1;
    }
}

fn specialize_type(id: i64, params: i64, args: i64, at: i64) -> i64 {
    if id < USER_NAME {
        return id;
    }
    let formal = type_parameter(params, id);
    if formal != 0 {
        return arg_scratch[args + (formal - params)];
    }
    let base = base_name(id);
    if base == 0 {
        return id;
    }
    var child = supplied[id];
    let count = list_size(child);
    let start = push_arg_slots(count);
    var idx = start;
    while child != 0 {
        let actual = specialize_type(val[child], params, args, at);
        arg_scratch[idx] = actual;
        idx = idx + 1;
        child = link[child];
    }
    let out = applied_name_slice(base, start, count, at);
    arg_scratch_top = start;
    return out;
}

fn relocate_node(n: i64, delta: i64) -> i64 {
    if n == 0 {
        return 0;
    }
    return n + delta;
}

fn copy_template(t: i64, delta: i64) {
    var src = extra[t];
    while src < t {
        let a = relocate_node(left[src], delta);
        let b = relocate_node(right[src], delta);
        let c = relocate_node(extra[src], delta);
        var value = val[src];
        if tag[src] == S_WHILE && value != 0 {
            // A lowered range stores the loop variable node here.
            value = value + delta;
        }
        let dest = make(tag[src], location(src), value, a, b, c);
        link[dest] = relocate_node(link[src], delta);
        if tag[src] == D_FN {
            binding[dest] = binding[src];
        }
        slot[dest] = slot[src];
        ty[dest] = ty[src];
        src = src + 1;
    }
}

fn instantiate(id: i64, at: i64) {
    let t = template_for(id, at);
    let args = supplied[id];
    var owner = id;
    if base_name(id) != val[t] {
        // A variant request instantiates the whole enum, including siblings.
        owner = applied_name(val[t], args, at);
    }
    if instantiated[owner] != 0 {
        return;
    }
    if instance_depth >= 64 {
        fail(at, concat("generic expansion too deep for ", spelling(val[t])));
    }
    // Register before descending so a recursive reference reuses this instance.
    // Calls inferred later while checking the body need the same depth.
    instantiated[owner] = instance_depth + 1;
    slot[t] = slot[t] + 1;
    // Parsed arguments may contain intervening nodes for nested types.
    // Stage their ids once so every use can index them by formal position.
    let start = push_arg_slots(list_size(args));
    var idx = start;
    var arg_node = args;
    while arg_node != 0 {
        arg_scratch[idx] = val[arg_node];
        idx = idx + 1;
        if base_name(val[arg_node]) != 0 {
            instantiate(val[arg_node], at);
        }
        arg_node = link[arg_node];
    }
    // Nested arguments belong to the original request. Only dependencies
    // introduced by the template itself add a level of expansion.
    instance_depth = instance_depth + 1;
    let delta = nodes + 1 - extra[t];
    copy_template(t, delta);
    let decl = right[t] + delta;
    val[decl] = owner;
    append_decl(decl);
    var n = extra[t] + delta;
    let end = t + delta;
    while n < end {
        // Recursive specialization can grow every node table. Bind only
        // after the call finishes so the store uses the current table.
        if tag[n] == D_VARIANT {
            let variant = applied_name(val[n], args, location(n));
            val[n] = variant;
            ty[n] = owner;
        } else if ty[n] >= USER_NAME {
            let concrete = specialize_type(ty[n], left[t], start, location(n));
            ty[n] = concrete;
            if base_name(concrete) != 0 {
                instantiate(concrete, location(n));
            }
        } else if tag[n] == E_CALL && base_name(val[n]) != 0 {
            let call = specialize_type(val[n], left[t], start, location(n));
            val[n] = call;
            instantiate(call, location(n));
        }
        n = n + 1;
    }
    arg_scratch_top = start;
    instance_depth = instance_depth - 1;
}

fn specialize_program() {
    if templates == 0 && requests == 0 {
        return;
    }
    index_templates();
    var t = templates;
    while t != 0 {
        check_template(t);
        t = link[t];
    }
    // Nested requests have their own source positions. Check all of them
    // before an outer specialization can instantiate its arguments.
    var use = requests;
    while use != 0 {
        var a = left[use];
        while a != 0 {
            check_type_arg(val[a], 0, location(a));
            a = link[a];
        }
        use = link[use];
    }
    use = requests;
    while use != 0 {
        instantiate(val[use], location(use));
        use = link[use];
    }
}

// Inferred calls may still copy an unbound template during type checking.
// Whole-tree optimizations must visit only concrete expressions.
fn hide_templates() {
    var t = templates;
    while t != 0 {
        var n = extra[t];
        while n < t {
            tag[n] = 0;
            n = n + 1;
        }
        t = link[t];
    }
}
