// A let-else puts the rest of this block in its successful match arm.
// Count the implicit nesting too, without recursing once per declaration.
fn block() -> i64 {
    let outer = nesting;
    descend();
    expect('{');
    var first = 0;
    var last = 0;
    while token != '}' {
        if token == 0 {
            fail(position, "expected '}' at end of file");
        }
        let n = statement();
        if first == 0 {
            first = n;
        } else if tag[last] == S_MATCH && val[last] == K_LET {
            right[right[last]] = n;
        } else {
            link[last] = n;
        }
        if tag[n] == S_MATCH && val[n] == K_LET {
            descend();
        }
        last = n;
    }
    advance();
    nesting = outer;
    return first;
}

fn conditional() -> i64 {
    descend();
    let at = position;
    advance();
    let pattern = take(K_LET);
    let cond = if pattern { pattern_subject() } else { expression(1) };
    let yes = block();
    var no = 0;
    let else_at = position;
    let fallback = take(K_ELSE);
    if fallback {
        if token == K_IF {
            no = conditional();
        } else {
            no = block();
        }
    }
    nesting = nesting - 1;
    if pattern {
        if !fallback {
            val[cond] = K_IF;
        }
        right[right[cond]] = yes;
        return pattern_fallback(cond, else_at, no);
    }
    return make(S_IF, at, 0, cond, yes, no);
}

fn declaration(k: i64) -> i64 {
    let at = position;
    var name = 0;
    var t = 0;
    if k == D_CONST || k == D_GLOBAL {
        name = identifier();
        expect(':');
        t = type_name();
    } else {
        let namespaced = qualified;
        name = identifier();
        if k == S_LET && token == '(' {
            return guard_pattern(at, name);
        }
        check_local_name(at, name, namespaced);
        if take(':') {
            t = type_name();
        }
    }
    expect('=');
    let n = basic_node(k, at, name, expression(1), 0);
    ty[n] = t;
    expect(';');
    return n;
}

fn statement() -> i64 {
    let at = position;
    if take(K_GHOST) {
        if take(K_LET) {
            return declaration(S_GHOST_LET);
        }
        if !take(B_ASSERT) {
            fail(position, "expected let or assert after ghost in a block");
        }
        expect('(');
        let cond = arguments();
        if cond == 0 || link[cond] != 0 {
            fail(at, "ghost assert expects one condition");
        }
        expect(';');
        return basic_node(S_GHOST_ASSERT, at, 0, cond, 0);
    }
    if token == K_LET {
        advance();
        return declaration(S_LET);
    }
    if token == K_VAR {
        advance();
        return declaration(S_VAR);
    }
    if token == K_IF {
        return conditional();
    }
    if token == K_FOR {
        advance();
        return range_loop(at);
    }
    if token == K_MATCH {
        advance();
        return parse_match(at, S_MATCH);
    }
    if token == K_WHILE {
        advance();
        if take(K_LET) {
            return pattern_loop(at);
        }
        let cond = expression(1);
        let rules = contracts(true);
        return make(S_WHILE, at, 0, cond, block(), rules);
    }
    if token == K_ARENA {
        advance();
        return basic_node(S_ARENA, at, 0, block(), 0);
    }
    if token == K_RETURN {
        advance();
        var e = 0;
        if token != ';' {
            e = expression(1);
        }
        expect(';');
        return basic_node(S_RETURN, at, 0, e, 0);
    }
    if token == K_BREAK {
        advance();
        expect(';');
        return basic_node(S_BREAK, at, 0, 0, 0);
    }
    if token == K_CONTINUE {
        advance();
        expect(';');
        return basic_node(S_CONTINUE, at, 0, 0, 0);
    }
    let e = expression(1);
    var rhs = 0;
    var k = S_EXPR;
    if take('=') {
        rhs = expression(1);
        k = S_SET;
    }
    expect(';');
    return basic_node(k, at, 0, e, rhs);
}
