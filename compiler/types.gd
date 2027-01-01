var items: vec32 = vec32(0);
var locals: vec32 = vec32(0);
var current_fn: i64 = 0;
var in_pure_fn: bool = false;
var contract_kind: i64 = 0;
var proof_clause: bool = false;
var expr_depth: i64 = 0;

fn array_type(t: i64) -> bool {
    return t >= BUF && t <= VECF;
}

fn scalar_type(t: i64) -> bool {
    return t >= I64 && t < VOID;
}

fn byte_sequence(t: i64) -> bool {
    return t == BUF || t == STR;
}

fn element_size(t: i64) -> i64 {
    if t == VEC || t == VECF {
        return 8;
    }
    if t == VEC32 {
        return 4;
    }
    return 1;
}

fn type_mismatch(n: i64, expected: i64) {
    let prefix = concat("expected ", spelling(expected));
    bad(n, concat(prefix, concat(", got ", spelling(ty[n]))));
}

fn require_type(n: i64, expected: i64) {
    if ty[n] != expected {
        type_mismatch(n, expected);
    }
}

fn valid_type(n: i64, t: i64) {
    if t == VOID {
        bad(n, "void has no values");
    }
    if t >= USER_NAME && tag[items[t]] != D_STRUCT && tag[items[t]] != D_ENUM {
        if is_template(t) {
            named_error(n, "missing type arguments for ", t);
        }
        named_error(n, "unknown type: ", t);
    }
}

fn arity_error(n: i64) {
    named_error(n, "wrong number of arguments to ", val[n]);
}

fn argument_type(a: i64, expected: i64) -> i64 {
    // Inference may have already checked the argument. Double counting its
    // captures or call edges can change allocation and lifetime decisions.
    if ty[a] != 0 {
        return ty[a];
    }
    return check_expr(a, expected);
}

fn check_argument(a: i64, expected: i64) {
    if argument_type(a, expected) != expected {
        type_mismatch(a, expected);
    }
}

fn builtin_type(n: i64, concrete: bool, a: i64, b: i64, c: i64, ret: i64) -> i64 {
    let x = left[n];
    let y = link[x];
    let z = link[y];
    if (x == 0) != (a == 0) || (y == 0) != (b == 0) || (z == 0) != (c == 0) || link[z] != 0 {
        arity_error(n);
    }
    if !concrete {
        return ret;
    }
    if a != 0 {
        check_argument(x, a);
    }
    if b != 0 {
        check_argument(y, b);
    }
    if c != 0 {
        check_argument(z, c);
    }
    return ret;
}

// Saturated counts stay ineligible. Only string reads can be discounted
// after proof, since the buffer analysis also visits stores and aliases.
var payload_uses: buf = buf(0);
var contract_reads: buf = buf(0);

fn count_payload_use(d: i64, delta: i64) {
    if scalar_only || proof_clause || (tag[d] != S_LET && (tag[d] != D_PARAM || ty[d] != STR)) {
        return;
    }
    if payload_uses[d] == 255 {
        return;
    }
    payload_uses[d] = payload_uses[d] + delta;
    if contract_kind != 0 && ty[d] == STR {
        if len(contract_reads) == 0 {
            contract_reads = buf(len(payload_uses));
        }
        contract_reads[d] = contract_reads[d] + delta;
    }
}

// The template pass checks only the argument count. Argument types,
// borrowing and code generation flags belong to concrete calls.
fn check_builtin(n: i64, expected: i64, concrete: bool) -> i64 {
    let id = val[n];
    if id == B_OLD {
        return check_old(n, concrete);
    }
    if bit_intrinsic(id) {
        if concrete {
            uses_bits = true;
        }
        if !rotation(id) {
            let x = left[n];
            if x == 0 || link[x] != 0 {
                arity_error(n);
            }
            if !concrete {
                return 0;
            }
            let hint = if !bit_counting(id) && word_type(expected) { expected } else { 0 };
            let t = argument_type(x, hint);
            if !word_type(t) {
                type_mismatch(x, I64);
            }
            return if bit_counting(id) { I64 } else { t };
        }
    }
    if integer_intrinsic(id) || rotation(id) {
        let x = left[n];
        let y = link[x];
        if y == 0 || link[y] != 0 {
            arity_error(n);
        }
        if !concrete {
            return 0;
        }
        let hint = if !fit_test(id) && word_type(expected) { expected } else { 0 };
        let t = check_pair(x, y, hint);
        if !word_type(t) {
            type_mismatch(x, I64);
        }
        return if fit_test(id) { BOOL } else { t };
    }
    if word_type(id) {
        return builtin_type(n, concrete, if id == U64 { I64 } else { U64 }, 0, 0, id);
    }
    if id == B_PERMUTATION {
        if concrete && (!proof_clause || quantifier_depth != 0) {
            bad(n, "permutation requires a ghost clause outside quantifiers");
        }
        let y = link[left[n]];
        if y == 0 || link[y] != 0 {
            arity_error(n);
        }
        if !concrete {
            return BOOL;
        }
        let t = check_expr(left[n], 0);
        if !array_type(t) {
            bad(n, "permutation expects two arrays of the same type");
        }
        check_argument(y, t);
        return BOOL;
    }
    if id == B_LEN || (id >= B_PRINT && id <= B_EPRINTLN) {
        let x = left[n];
        if x == 0 || link[x] != 0 {
            arity_error(n);
        }
        if !concrete {
            return 0;
        }
        let t = check_expr(x, 0);
        if id == B_LEN {
            if t != STR && !array_type(t) {
                bad(x, "len expects str, buf, vec32, vec or vecf");
            }
            // A direct length read never observes a string's payload.
            if t == STR && tag[x] == E_NAME {
                count_payload_use(binding[x], -1);
            } else if array_type(t) {
                borrow_array(x);
            }
            return I64;
        }
        if !scalar_type(t) && t != STR {
            bad(x, "printing expects i64, u64, f64, bool or str");
        }
        return VOID;
    }
    if id == B_EXIT {
        return builtin_type(n, concrete, I64, 0, 0, VOID);
    }
    if id == B_PANIC {
        return builtin_type(n, concrete, STR, 0, 0, VOID);
    }
    if id == B_ASSERT {
        return builtin_type(n, concrete, BOOL, 0, 0, VOID);
    }
    if id == B_ARGC || id == B_MONOTONIC {
        return builtin_type(n, concrete, 0, 0, 0, I64);
    }
    if id == B_ARG {
        return builtin_type(n, concrete, I64, 0, 0, STR);
    }
    if id == B_READ {
        if concrete {
            has_stream_inputs = true;
        }
        return builtin_type(n, concrete, STR, 0, 0, STR);
    }
    if id == B_STDIN {
        if concrete {
            has_stream_inputs = true;
        }
        return builtin_type(n, concrete, 0, 0, 0, STR);
    }
    if id == B_WRITE || id == B_EXE {
        return builtin_type(n, concrete, STR, STR, 0, VOID);
    }
    if array_type(id) {
        if concrete && id == BUF {
            may_have_flags = true;
        } else if concrete && id == VEC {
            uses_vec = true;
        }
        return builtin_type(n, concrete, I64, 0, 0, id);
    }
    if id == B_TEXT {
        builtin_type(n, concrete, BUF, I64, 0, STR);
        if concrete {
            borrow_array(left[n]);
        }
        return STR;
    }
    if id == B_SLICE {
        return builtin_type(n, concrete, STR, I64, I64, STR);
    }
    if id == B_CONCAT {
        return builtin_type(n, concrete, STR, STR, 0, STR);
    }
    if id == B_STR_UINT {
        return builtin_type(n, concrete, U64, 0, 0, STR);
    }
    if id == B_PARSE_UINT {
        return builtin_type(n, concrete, STR, 0, 0, U64);
    }
    if id == B_STR_INT {
        return builtin_type(n, concrete, I64, 0, 0, STR);
    }
    if id == B_PARSE {
        return builtin_type(n, concrete, STR, 0, 0, I64);
    }
    if id == B_TO_F64 || id == B_F64_FROM_BITS {
        return builtin_type(n, concrete, I64, 0, 0, F64);
    }
    if id == B_TO_I64 || id == B_F64_BITS {
        return builtin_type(n, concrete, F64, 0, 0, I64);
    }
    if id == B_SQRT {
        return builtin_type(n, concrete, F64, 0, 0, F64);
    }
    if id == B_STR_FLOAT {
        return builtin_type(n, concrete, F64, 0, 0, STR);
    }
    if id == B_PARSE_FLOAT {
        return builtin_type(n, concrete, STR, 0, 0, F64);
    }
    if id == B_SAME_FILE {
        return builtin_type(n, concrete, STR, STR, 0, BOOL);
    }
    named_error(n, "unknown function: ", id);
    return 0;
}

fn callable(d: i64) -> bool {
    return tag[d] == D_FN || tag[d] == D_EXTERN || tag[d] == D_STRUCT || tag[d] == D_VARIANT;
}

fn check_call(n: i64, expected: i64) -> i64 {
    var id = val[n];
    if id == K_IF {
        let test = left[n];
        let yes = link[test];
        let no = link[yes];
        check_expr(test, BOOL);
        require_type(test, BOOL);
        let t = check_pair(yes, no, expected);
        if t == VOID {
            bad(yes, "if expression must produce a value");
        }
        return t;
    }
    var d = items[id];
    if id != B_OLD && (contract_kind != 0 || quantifier_depth != 0 || in_pure_fn) {
        var callee = d;
        if callee == 0 && templates != 0 && is_template(id) {
            callee = right[template_of[id]];
        }
        if id != B_LEN && id != B_PERMUTATION && !float_intrinsic(id) && !integer_intrinsic(id) && !bit_intrinsic(
            id
        ) && !word_type(id) && !pure_function(callee) {
            bad(
                n,
                "only len, numeric intrinsics, pure functions and permitted old expressions can be called inside a contract or quantified expression or pure fn"
            );
        }
    }
    if id < USER_NAME {
        return check_builtin(n, expected, true);
    }
    if d == 0 && templates != 0 && is_template(id) {
        id = infer_call(n, template_of[id], expected);
        val[n] = id;
        d = items[id];
    }
    if !callable(d) {
        named_error(n, "unknown function or constructor: ", id);
    }
    binding[n] = d;
    var a = left[n];
    var p = left[d];
    while a != 0 && p != 0 {
        check_argument(a, ty[p]);
        a = link[a];
        p = link[p];
    }
    if a != 0 || p != 0 {
        arity_error(n);
    }
    if tag[d] == D_STRUCT {
        return id;
    }
    if tag[d] == D_FN && !proof_clause {
        record_call(n, d);
    }
    return ty[d];
}

fn check_binary(n: i64, expected: i64) -> i64 {
    let op = val[n];
    let a = left[n];
    let logical = op == T_AND || op == T_OR;
    let hint = if logical {
        BOOL
    } else if expected == 0 || templates == 0 || comparison_operator(op) {
        0
    } else {
        expected
    };
    let t = check_pair(a, right[n], hint);
    if logical {
        return BOOL;
    }
    if op == T_EQ || op == T_NE {
        if t >= USER_NAME {
            return compare_values(n, t);
        }
        if !scalar_type(t) && t != STR {
            if array_type(t) {
                bad(n, "equality does not support mutable arrays");
            }
            bad(n, "equality expects two values");
        }
        return BOOL;
    }
    if t == F64 {
        if op == '+' || op == '-' || op == '*' || op == '/' {
            return F64;
        }
        if op == '<' || op == '>' || op == T_LE || op == T_GE {
            return BOOL;
        }
        bad(n, "unsupported f64 operator");
    }
    if !word_type(t) {
        type_mismatch(a, I64);
    }
    if op == '<' || op == '>' || op == T_LE || op == T_GE {
        return BOOL;
    }
    return t;
}

fn lookup_value(n: i64) -> i64 {
    let id = val[n];
    var d = locals[id];
    if id == RESULT_ID && contract_kind == S_ENSURES {
        if ty[current_fn] == VOID {
            bad(n, "void function has no result");
        }
        d = current_fn;
    } else if d == 0 {
        d = items[id];
        if tag[d] == D_GLOBAL && in_pure_fn {
            named_error(n, "pure fn cannot read mutable global: ", id);
        }
        if tag[d] != D_CONST && tag[d] != D_GLOBAL {
            named_error(n, "unknown variable: ", id);
        }
    } else if !proof_clause {
        if tag[d] == S_GHOST_LET {
            named_error(n, "ghost binding cannot be read by executable code: ", id);
        }
        if emit_code {
            var depth = loops;
            if depth > 4 {
                depth = 4;
            }
            let index = binding[d];
            frequency[index] = frequency[index] + (1 << (depth * 3));
        }
    }
    binding[n] = d;
    // Saturation keeps the no-alias test exact even for long functions.
    let t = ty[d];
    if t >= STR {
        count_payload_use(d, 1);
    }
    return t;
}

fn check_projection_or_unary(n: i64, k: i64, expected: i64) -> i64 {
    let a = left[n];
    if k == E_FIELD && expected != 0 && accepts_context(n) {
        let mark = begin_terms();
        collect_projection(n, shape_term(expected, 0, 0));
        finish_terms(mark);
    }
    let hint = if k != E_UNARY { 0 } else if val[n] == '!' { BOOL } else { expected };
    let t = argument_type(a, hint);
    if k == E_UNARY {
        if val[n] == '!' {
            require_type(a, BOOL);
        } else if t != U64 && (val[n] != '-' || t != F64) {
            require_type(a, I64);
        }
        return t;
    }
    if k == E_INDEX {
        if t != STR && !array_type(t) {
            bad(a, "indexing expects str, buf, vec32, vec or vecf");
        }
        if array_type(t) {
            borrow_array(a);
        }
        if check_expr(right[n], I64) != I64 {
            type_mismatch(right[n], I64);
        }
        if t == VECF {
            return F64;
        }
        return I64;
    }
    if k == E_FIELD {
        if t < USER_NAME || tag[items[t]] != D_STRUCT {
            bad(a, "field access expects a struct");
        }
        consume_fields(current_fn, a);
        // Derived comparisons already know the declaration of each field.
        if binding[n] == 0 {
            binding[n] = struct_field(items[t], n);
        }
        return ty[binding[n]];
    }
    panic("internal error: invalid expression");
}

// A zero hint denotes a position where the expression must determine its own type.
fn check_expr(n: i64, expected: i64) -> i64 {
    if expr_depth >= 768 {
        bad(n, "expression too deep");
    }
    let k = tag[n];
    var t = 0;
    if k == E_INT {
        t = if ty[n] == U64 { U64 } else { I64 };
    } else if k == E_NAME {
        t = lookup_value(n);
    } else if k == E_BOOL {
        t = BOOL;
    } else if k == E_FLOAT {
        t = F64;
    } else if k == E_STR {
        t = STR;
    } else {
        expr_depth = expr_depth + 1;
        if k == E_BINARY {
            t = check_binary(n, expected);
        } else if k == E_CALL {
            t = check_call(n, expected);
            if emit_code && t >= STR && current_fn != 0 && contract_kind == 0 && val[n] != K_IF && tag[
                binding[n]
            ] != D_FN {
                let id = val[current_fn];
                allocations[id] = allocations[id] + 1;
                has_allocations = true;
            }
        } else if k == E_MATCH {
            t = check_match(n, expected);
        } else if k == E_QUANTIFIER {
            t = check_quantifier(n, expected);
        } else {
            t = check_projection_or_unary(n, k, expected);
        }
        expr_depth = expr_depth - 1;
    }
    ty[n] = t;
    return t;
}
