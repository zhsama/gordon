// Parse each file once. Bind names only after collecting the entire package.
var nesting: i64 = 0;

fn descend() {
    nesting = nesting + 1;
    if nesting > 512 {
        fail(position, "nesting limit exceeded");
    }
}

fn type_name() -> i64 {
    let at = position;
    let id = if has_aliases { source_name(token) } else { token };
    if id == F64 || id == VECF {
        uses_float = true;
    } else if id == U64 {
        uses_uint = true;
    } else if id == VEC {
        uses_vec = true;
    }
    if id < USER_NAME && (id < I64 || id > VECF) {
        fail(position, "expected a type");
    }
    advance();
    if id >= USER_NAME && token == '[' {
        return parse_application(id, at);
    }
    return id;
}

var precedence: buf = buf(256);

fn init_precedence() {
    precedence[T_OR] = 1;
    precedence[T_AND] = 2;
    precedence['|'] = 3;
    precedence['^'] = 4;
    precedence['&'] = 5;
    precedence[T_EQ] = 6;
    precedence[T_NE] = 6;
    precedence['<'] = 7;
    precedence['>'] = 7;
    precedence[T_LE] = 7;
    precedence[T_GE] = 7;
    precedence[T_SHL] = 8;
    precedence[T_SHR] = 8;
    precedence['+'] = 9;
    precedence['-'] = 9;
    precedence['*'] = 10;
    precedence['/'] = 10;
    precedence['%'] = 10;
}

fn arguments() -> i64 {
    var first = 0;
    var last = 0;
    while token != ')' {
        let n = expression(1);
        if last == 0 {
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

fn builtin_usage(t: i64) {
    if t == VECF || (t >= B_TO_F64 && t <= B_PARSE_FLOAT) {
        uses_float = true;
        if t == B_STR_FLOAT || t == B_PARSE_FLOAT {
            needs_float_io = true;
        }
    }
    if t == U64 || t == B_PARSE_UINT || t == B_STR_UINT {
        uses_uint = true;
        if t != U64 {
            needs_uint_io = true;
        }
    }
    if t >= B_PRINT && t <= B_EPRINTLN {
        uses_print = true;
    }
}

fn value_arm() -> i64 {
    expect('{');
    let e = expression(1);
    expect('}');
    return e;
}

// Represent the three operands as an argument list so generic instantiation,
// scope walks and IR serialization preserve their order and source locations.
fn if_value() -> i64 {
    let at = position;
    advance();
    let test = expression(1);
    let yes = value_arm();
    if !take(K_ELSE) {
        fail(position, "if expression requires an else branch");
    }
    var no = 0;
    if token == K_IF {
        descend();
        no = if_value();
        nesting = nesting - 1;
    } else {
        no = value_arm();
    }
    link[test] = yes;
    link[yes] = no;
    return basic_node(E_CALL, at, K_IF, test, 0);
}

fn primary() -> i64 {
    let at = position;
    let t = token;
    let v = literal;
    if t == '(' {
        advance();
        let e = expression(1);
        expect(')');
        return e;
    }
    if t == T_NUMBER {
        advance();
        return basic_node(E_INT, at, v, 0, 0);
    }
    if t == T_UINT {
        uses_uint = true;
        advance();
        let n = basic_node(E_INT, at, v, 0, 0);
        ty[n] = U64;
        return n;
    }
    if t == T_FLOAT {
        uses_float = true;
        advance();
        return basic_node(E_FLOAT, at, v, 0, 0);
    }
    if t >= RESULT_ID || (t >= B_PRINT && t <= B_CHECKED_MUL) || bit_intrinsic(t) || array_type(t) || word_type(
        t
    ) || t == B_STR_UINT || t == B_PARSE_UINT {
        if t < RESULT_ID {
            builtin_usage(t);
        }
        advance();
        let canonical = if has_aliases { source_name(t) } else { t };
        var id = canonical;
        if token == '(' {
            advance();
        } else if token == '[' && t >= USER_NAME && type_call_ahead() {
            id = parse_application(canonical, at);
            expect('(');
        } else {
            return basic_node(E_NAME, at, canonical, 0, 0);
        }
        let args = arguments();
        return basic_node(E_CALL, at, id, args, 0);
    }
    if t == T_STRING {
        advance();
        return basic_node(E_STR, at, v, 0, 0);
    }
    if t == K_TRUE {
        advance();
        return basic_node(E_BOOL, at, 1, 0, 0);
    }
    if t == K_FALSE {
        advance();
        return basic_node(E_BOOL, at, 0, 0, 0);
    }
    if t == '-' || t == '!' || t == '~' {
        advance();
        if t == '-' && take(T_MIN_MAG) {
            return basic_node(E_INT, at, 0x8000000000000000, 0, 0);
        }
        return basic_node(E_UNARY, at, t, expression(11), 0);
    }
    if t == K_IF {
        return if_value();
    }
    if t == K_MATCH {
        advance();
        return parse_match(at, E_MATCH);
    }
    if t == T_MIN_MAG {
        fail(at, "positive integer literal exceeds i64 range");
    }
    if t == K_FORALL || t == K_EXISTS || t == K_COUNT_IF || t == K_FOLD_LEFT {
        advance();
        return parse_quantifier(at, t);
    }
    fail(at, "expected an expression");
    return 0;
}

fn expression(min_prec: i64) -> i64 {
    descend();
    var e = primary();
    var depth = 0;
    while true {
        let at = position;
        let op = token;
        if op == '[' {
            advance();
            let index = expression(1);
            expect(']');
            e = basic_node(E_INDEX, at, 0, e, index);
        } else if op == '.' {
            advance();
            e = basic_node(E_FIELD, at, unqualified_name(), e, 0);
        } else {
            if op >= USER_NAME {
                break;
            }
            let prec = precedence[op];
            if prec < min_prec {
                break;
            }
            advance();
            let rhs = expression(prec + 1);
            e = basic_node(E_BINARY, at, op, e, rhs);
        }
        depth = depth + 1;
        if depth > 512 {
            fail(at, "expression chain too long");
        }
    }
    nesting = nesting - 1;
    return e;
}

fn contracts(for_loop: bool) -> i64 {
    if token == '{' {
        return 0;
    }
    var first = 0;
    var last = 0;
    var has_measure = false;
    var has_modifier = false;
    while true {
        let at = position;
        let proof_only = take(K_GHOST);
        if proof_only {
            has_ghost_rules = true;
        }
        var k = 0;
        if !for_loop && take(K_REQUIRES) {
            k = S_REQUIRES;
        } else if !for_loop && take(K_ENSURES) {
            k = S_ENSURES;
        } else if !for_loop && take(K_MODIFIES) {
            if has_modifier {
                fail(at, "duplicate modifies clause");
            }
            has_modifier = true;
            k = S_MODIFIES;
        } else if for_loop && take(K_INVARIANT) {
            k = S_INVARIANT;
        } else if take(K_DECREASES) {
            if has_measure {
                fail(at, "duplicate decreases clause");
            }
            has_measure = true;
            k = S_DECREASES;
        } else if !proof_only {
            break;
        }
        if proof_only && k != S_REQUIRES && k != S_ENSURES && k != S_INVARIANT {
            fail(at, "ghost requires a precondition, postcondition or loop invariant");
        }
        var here = at;
        while true {
            let n = basic_node(k, here, bit(proof_only), expression(1), 0);
            if first == 0 {
                first = n;
            } else {
                link[last] = n;
            }
            last = n;
            if k != S_MODIFIES || !take(',') {
                break;
            }
            here = position;
        }
        expect(';');
    }
    return first;
}

fn parameters(close: i64) -> i64 {
    var first = 0;
    var last = 0;
    while token != close {
        let at = position;
        let id = if close == '}' { unqualified_name() } else { local_name() };
        expect(':');
        let p = basic_node(D_PARAM, at, id, 0, 0);
        let field_type = type_name();
        ty[p] = field_type;
        if first == 0 {
            first = p;
        } else {
            link[last] = p;
        }
        last = p;
        if !take(',') {
            break;
        }
    }
    expect(close);
    return first;
}

fn item_decl() -> i64 {
    if token == K_CONST {
        advance();
        return declaration(D_CONST);
    }
    if token == K_VAR {
        advance();
        return declaration(D_GLOBAL);
    }
    if token == K_ENUM {
        advance();
        return enum_decl();
    }
    if token == K_STRUCT {
        advance();
        let at = position;
        let id = identifier();
        parse_formals();
        expect('{');
        return basic_node(D_STRUCT, at, id, parameters('}'), 0);
    }
    let foreign = take(K_EXTERN);
    if foreign {
        if token != T_STRING || sizes[literal] != 1 || bytes[start_at[literal]] != 'C' {
            fail(position, "expected C ABI string after extern");
        }
        advance();
    }
    let restricted = !foreign && take(K_PURE);
    if token != K_FN {
        if restricted {
            fail(position, "expected fn after pure");
        }
        fail(position, "expected fn, struct, enum, const or var");
    }
    advance();
    let at = position;
    if foreign && qualified {
        fail(at, "extern fn requires an unqualified C symbol");
    }
    let id = identifier();
    if foreign && token == '[' {
        fail(position, "extern fn cannot have type parameters");
    }
    parse_formals();
    expect('(');
    let params = parameters(')');
    var ret = VOID;
    if take(T_ARROW) {
        ret = type_name();
    }
    if foreign {
        expect(';');
        let decl = basic_node(D_EXTERN, at, id, params, 0);
        ty[decl] = ret;
        return decl;
    }
    let rules = contracts(false);
    let stmts = block();
    let f = make(D_FN, at, id, params, stmts, rules);
    if restricted {
        if rules != 0 {
            bad(rules, "pure fn cannot declare contracts");
        }
        let body = right[f];
        if tag[body] != S_RETURN || left[body] == 0 || link[body] != 0 {
            bad(f, "pure fn needs exactly one return expression");
        }
        binding[f] = 1;
    }
    ty[f] = ret;
    return f;
}
