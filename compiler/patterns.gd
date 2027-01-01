// A variant constructor carries its enclosing type id. Its slot is the tag
// word in an immutable object, followed by the positional payload.
fn variant_fields(pattern: bool) -> i64 {
    if !take('(') {
        return 0;
    }
    var first = 0;
    var last = 0;
    while token != ')' {
        let n = make(D_PARAM, position, 0, 0, 0, 0);
        if pattern {
            if token >= USER_NAME && sizes[token] == 1 && spelling(token) == "_" {
                advance();
                // Keep the field slot for the ABI, with no source-visible name.
                let hidden = concat("$discard", str_int(n));
                val[n] = intern(hidden, 0, len(hidden), 0);
            } else {
                val[n] = local_name();
            }
        } else {
            let payload_type = type_name();
            ty[n] = payload_type;
        }
        if first == 0 {
            first = n;
        } else {
            link[last] = n;
        }
        last = n;
        if !take(',') {
            break;
        }
    }
    expect(')');
    return first;
}

fn enum_decl() -> i64 {
    let d = make(D_ENUM, position, 0, 0, 0, 0);
    val[d] = identifier();
    parse_formals();
    expect('{');
    var last = 0;
    var index = 0;
    while token != '}' {
        let v = make(D_VARIANT, position, 0, 0, 0, 0);
        val[v] = identifier();
        ty[v] = val[d];
        slot[v] = index;
        index = index + 1;
        let fields = variant_fields(false);
        left[v] = fields;
        if last == 0 {
            left[d] = v;
        } else {
            link[last] = v;
        }
        last = v;
        if !take(',') {
            break;
        }
    }
    expect('}');
    if last == 0 {
        bad(d, "an enum needs at least one variant");
    }
    slot[d] = index;
    return d;
}

fn binding_pattern(at: i64, name: i64) -> i64 {
    let fields = variant_fields(true);
    let arm = basic_node(S_CASE, at, source_name(name), fields, 0);
    expect('=');
    return basic_node(S_MATCH, at, 0, expression(1), arm);
}

fn pattern_subject() -> i64 {
    let at = position;
    return binding_pattern(at, identifier());
}

fn pattern_fallback(n: i64, at: i64, body: i64) -> i64 {
    let arm = basic_node(S_CASE, at, K_ELSE, 0, body);
    link[right[n]] = arm;
    return n;
}

fn guard_pattern(at: i64, name: i64) -> i64 {
    let n = binding_pattern(at, name);
    val[n] = K_LET;
    let else_at = position;
    if !take(K_ELSE) {
        fail(position, "expected 'else' after the pattern initializer");
    }
    let failure = block();
    expect(';');
    return pattern_fallback(n, else_at, failure);
}

// Keep subject evaluation inside the loop. A failed test can itself
// change program state, which the exit path must observe.
fn pattern_loop(at: i64) -> i64 {
    let n = pattern_subject();
    val[n] = K_WHILE;
    let rules = contracts(true);
    let body = block();
    right[right[n]] = body;
    let stop = basic_node(S_BREAK, at, 0, 0, 0);
    pattern_fallback(n, at, stop);
    let always = basic_node(E_BOOL, at, 1, 0, 0);
    return make(S_WHILE, at, 0, always, n, rules);
}

fn parse_match(at: i64, kind: i64) -> i64 {
    let subject = expression(1);
    expect('{');
    var first = 0;
    var last = 0;
    while token != '}' {
        let arm_at = position;
        var id = K_ELSE;
        var fields = 0;
        if !take(K_ELSE) {
            id = source_name(identifier());
            fields = variant_fields(true);
        } else if token == '(' {
            fail(position, "else pattern cannot bind a payload");
        }
        if !take(T_FAT_ARROW) {
            fail(position, "expected '=>' after the pattern");
        }
        let body = if kind == E_MATCH { value_arm() } else { block() };
        let arm = basic_node(S_CASE, arm_at, id, fields, body);
        if first == 0 {
            first = arm;
        } else {
            link[last] = arm;
        }
        last = arm;
        take(',');
        if id == K_ELSE && token != '}' {
            fail(position, "else must be the last match arm");
        }
    }
    expect('}');
    return basic_node(kind, at, 0, subject, first);
}

fn bind_variant(arm: i64, t: i64, match_id: i64) {
    let id = val[arm];
    let base = base_name(t);
    if base != 0 && is_template(id) && id != base && template_of[id] == template_of[base] {
        val[arm] = concrete_constructor(template_of[id], template_items[id], t);
    }
    let v = items[val[arm]];
    if tag[v] != D_VARIANT || ty[v] != t {
        named_error(arm, "unexpected variant: ", val[arm]);
    }
    // A variant's binding records the last match that named it. The subject
    // is checked before coverage and arm bodies afterwards, so nested matches
    // cannot overwrite these marks during the scan.
    if binding[v] == match_id {
        named_error(arm, "duplicate match arm: ", val[arm]);
    }
    binding[v] = match_id;
    binding[arm] = v;
}

fn prepare_match(n: i64) {
    if binding[n] != 0 {
        return;
    }
    if current_fn == 0 {
        bad(n, "match expressions require a function scope");
    }
    let t = check_expr(left[n], 0);
    let d = items[t];
    if tag[d] != D_ENUM {
        bad(n, "match expects an enum value");
    }
    consume_fields(current_fn, left[n]);
    // A single-variant enum cannot reach the implicit fallback.
    if slot[d] == 1 && (val[n] == K_IF || val[n] == K_WHILE) {
        link[right[n]] = 0;
    }
    var remaining = slot[d];
    binding[n] = d;
    var arm = right[n];
    while arm != 0 {
        if val[arm] == K_ELSE {
            if remaining == 0 {
                bad(arm, "unreachable else arm: all variants already matched");
            }
            remaining = 0;
        } else {
            bind_variant(arm, t, n);
            remaining = remaining - 1;
        }
        var p = left[arm];
        var f = left[binding[arm]];
        while p != 0 && f != 0 {
            if contract_kind == S_ENSURES && val[p] == RESULT_ID {
                bad(p, "result cannot be a pattern binding in ensures");
            }
            ty[p] = ty[f];
            if tag[n] == S_MATCH && ty[p] >= STR && emit_code && !scalar_only {
                // A rebind may need this payload's source before scope
                // planning reaches the arm.
                extra[p] = left[n];
            }
            p = link[p];
            f = link[f];
        }
        if p != 0 || f != 0 {
            named_error(arm, "wrong number of bindings for ", val[arm]);
        }
        arm = link[arm];
    }
    var v = left[d];
    while remaining > 0 && v != 0 {
        if binding[v] != n {
            named_error(n, "non-exhaustive match, missing ", val[v]);
        }
        v = link[v];
    }
}

// The equation pass and the value checker see identical local scopes.
// Each pattern still gets at most one frame slot and one register candidate.
fn enter_arm(arm: i64) {
    var p = left[arm];
    while p != 0 {
        if binding[p] != 0 {
            expose_local(p);
        } else {
            introduce(p);
        }
        p = link[p];
    }
}

fn collect_arms(n: i64, term: i64) {
    prepare_match(n);
    var arm = right[n];
    while arm != 0 {
        let mark = active;
        enter_arm(arm);
        collect_expr(right[arm], term);
        leave_scope(mark);
        arm = link[arm];
    }
}

fn check_match(n: i64, expected: i64) -> i64 {
    prepare_match(n);
    var output_type = expected;
    if tag[n] == E_MATCH && expected == 0 {
        var candidate = right[n];
        while candidate != 0 && !accepts_context(right[candidate]) {
            candidate = link[candidate];
        }
        if candidate != 0 {
            output_type = common_type(n, 0);
        }
    }
    var flow = 0;
    var arm = right[n];
    while arm != 0 {
        let mark = active;
        enter_arm(arm);
        let body = right[arm];
        if tag[n] == E_MATCH {
            let arm_type = argument_type(body, output_type);
            if arm_type == VOID {
                bad(body, "match expression must produce a value");
            }
            if output_type == 0 {
                output_type = arm_type;
            } else {
                require_type(body, output_type);
            }
        } else {
            let path = check_block(body);
            if val[n] == K_LET && val[arm] == K_ELSE && (path & FALLS) != 0 {
                bad(arm, "let-else must exit the current path on failure");
            }
            flow = flow | path;
        }
        leave_scope(mark);
        arm = link[arm];
    }
    return if tag[n] == E_MATCH { output_type } else { flow };
}

fn generate_match(n: i64) {
    generate(left[n]);
    load(CX, AX, 0);
    var arm = right[n];
    var done = 0;
    while arm != 0 {
        var skip = 0;
        if link[arm] != 0 {
            immediate_op(7, CX, slot[binding[arm]]);
            skip = branch(CC_NE, 0);
        }
        let saved_live = live_registers;
        var p = left[arm];
        var disp = 8;
        while p != 0 {
            load(DX, AX, disp);
            save_value(p, DX);
            keep_register(p);
            disp = disp + 8;
            p = link[p];
        }
        if tag[n] == E_MATCH {
            generate(right[arm]);
        } else {
            generate_block(right[arm]);
        }
        live_registers = saved_live;
        if link[arm] != 0 {
            done = branch(ALWAYS, done);
            resolve(skip, offset);
        }
        arm = link[arm];
    }
    resolve(done, offset);
}
