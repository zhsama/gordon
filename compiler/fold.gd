fn bit(ok: bool) -> i64 {
    if ok {
        return 1;
    }
    return 0;
}

fn binary_value(op: i64, x: i64, y: i64) -> i64 {
    if op == '+' {
        return x + y;
    }
    if op == '-' {
        return x - y;
    }
    if op == '*' {
        return x * y;
    }
    if op == '/' {
        return x / y;
    }
    if op == '%' {
        return x % y;
    }
    if op == '&' || op == T_AND {
        return x & y;
    }
    if op == '|' || op == T_OR {
        return x | y;
    }
    if op == '^' {
        return x ^ y;
    }
    if op == T_SHL {
        return x << y;
    }
    if op == T_SHR {
        return x >> y;
    }
    if op == '<' {
        return bit(x < y);
    }
    if op == '>' {
        return bit(x > y);
    }
    if op == T_LE {
        return bit(x <= y);
    }
    if op == T_GE {
        return bit(x >= y);
    }
    if op == T_EQ {
        return bit(x == y);
    }
    if op == T_NE {
        return bit(x != y);
    }
    panic("internal error: unexpected operator");
}

fn set_literal(n: i64, v: i64) {
    val[n] = v;
    tag[n] = E_INT;
    if ty[n] == F64 {
        tag[n] = E_FLOAT;
    }
    if ty[n] == BOOL {
        tag[n] = E_BOOL;
    }
    if ty[n] == STR {
        tag[n] = E_STR;
    }
    left[n] = 0;
    right[n] = 0;
}

fn is_literal(n: i64) -> bool {
    let k = tag[n];
    return k >= E_INT && k <= E_FLOAT;
}

fn selected_arm(test: i64) -> i64 {
    if val[test] != 0 {
        return link[test];
    }
    return link[link[test]];
}

// Enter the allocation scope for string comparisons only after finding
// a literal first operand.
// A potentially trapping expression stays at its original control-flow point.
fn fold_literal(n: i64, k: i64, a: i64) {
    let op = val[n];
    if k == E_UNARY {
        if ty[a] == F64 {
            set_literal(n, val[a] ^ 0x8000000000000000);
            return;
        }
        if op == '-' {
            set_literal(n, -val[a]);
        }
        if op == '~' {
            set_literal(n, ~val[a]);
        }
        if op == '!' {
            set_literal(n, 1 - val[a]);
        }
    } else if k == E_BINARY {
        let b = right[n];
        if (op == T_AND && val[a] == 0) || (op == T_OR && val[a] == 1) {
            set_literal(n, val[a]);
            return;
        }
        if !is_literal(b) {
            return;
        }
        if ty[a] == F64 {
            set_literal(n, float_value(op, val[a], val[b]));
            return;
        }
        if (op == '/' || op == '%') && val[b] == 0 {
            return;
        }
        if ty[a] == U64 {
            set_literal(n, unsigned_value(op, val[a], val[b]));
        } else if ty[a] == STR {
            let equal = same_spelling(val[a], val[b]);
            set_literal(n, bit(equal == (op == T_EQ)));
        } else {
            set_literal(n, binary_value(op, val[a], val[b]));
        }
    } else if k == E_CALL && word_type(op) {
        set_literal(n, val[a]);
    } else if k == E_CALL && op == K_IF {
        let chosen = selected_arm(a);
        if is_literal(chosen) {
            set_literal(n, val[chosen]);
        }
    } else if k == E_CALL && bit_intrinsic(op) {
        if !rotation(op) || is_literal(link[a]) {
            set_literal(n, bit_value(op, val[a], val[link[a]]));
        }
    } else if k == E_CALL && integer_intrinsic(op) {
        fold_checked(n);
    } else if k == E_CALL && float_intrinsic(op) {
        fold_float_intrinsic(n, op, val[a]);
    } else if k == E_CALL && op == B_LEN && tag[a] == E_STR {
        set_literal(n, sizes[val[a]]);
    }
}

// Return the next operand to fold, or zero when this node is a literal.
// Both arms are type checked, but only the selected one is evaluated.
fn constant_operand(n: i64, depth: i64) -> i64 {
    let k = tag[n];
    let op = val[n];
    if k == E_UNARY || k == E_BINARY || (
        k == E_CALL && (
            integer_intrinsic(op) || float_intrinsic(op) || bit_intrinsic(op) || word_type(op) || op == B_LEN || op == K_IF
        )
    ) {
        let a = left[n];
        if depth >= 512 {
            bad(a, "constant expression too deep");
        }
        // Zero marks an absent operand. The next four tags are literals.
        if tag[a] > E_FLOAT {
            return a;
        }
        var b = 0;
        if k == E_BINARY {
            let skip = (op == T_AND && val[a] == 0) || (op == T_OR && val[a] == 1);
            if !skip {
                b = right[n];
            }
        } else if k == E_CALL && op == K_IF {
            b = selected_arm(a);
        } else if k == E_CALL && (integer_intrinsic(op) || rotation(op)) {
            b = link[a];
        }
        if tag[b] > E_FLOAT {
            return b;
        }
        fold_literal(n, k, a);
    }
    if tag[n] > E_FLOAT {
        if k == E_CALL && integer_intrinsic(op) {
            if ty[n] == U64 {
                bad(n, "unsigned integer overflow in constant initializer");
            }
            bad(n, "signed integer overflow in constant initializer");
        }
        bad(n, "expected a constant initializer");
    }
    return 0;
}

fn initializer_value(d: i64) -> i64 {
    let e = left[d];
    check_expr(e, ty[d]);
    require_type(e, ty[d]);
    return e;
}

// Constant expressions leave extra unused. Link each selected operand to
// its parent while folding it, then clear the link before resuming.
fn constant(root: i64) {
    if is_literal(root) {
        return;
    }
    var n = root;
    var depth = 1;
    while n != 0 {
        var child = 0;
        if tag[n] == E_NAME && tag[binding[n]] == D_CONST {
            let d = binding[n];
            if binding[d] == 0 {
                let e = initializer_value(d);
                if is_literal(e) {
                    binding[d] = 2;
                } else {
                    // Save the enclosing depth while this reference is
                    // active. Each initializer has its own syntax budget.
                    binding[d] = depth + 2;
                    depth = 0;
                    child = e;
                }
            } else if binding[d] != 2 {
                named_error(d, "cyclic constant: ", val[d]);
            }
            if child == 0 {
                set_literal(n, val[left[d]]);
            }
        } else {
            child = constant_operand(n, depth);
        }
        if child != 0 {
            extra[child] = n;
            n = child;
            depth = depth + 1;
        } else {
            let parent = extra[n];
            extra[n] = 0;
            if tag[parent] == E_NAME {
                let d = binding[parent];
                depth = binding[d] - 2;
                binding[d] = 2;
            } else {
                depth = depth - 1;
            }
            n = parent;
        }
    }
}

fn check_initializer(d: i64) {
    if binding[d] == 2 {
        return;
    }
    binding[d] = 1;
    let e = initializer_value(d);
    if tag[d] == D_GLOBAL && tag[e] == E_CALL && array_type(val[e]) {
        constant(left[e]);
        if val[left[e]] < 0 {
            bad(e, "negative allocation size");
        }
        // Match rt_alloc: round payload + length to 16 bytes, then add
        // the mapping header and round up to a page without signed overflow.
        let max_bytes = ((9223372036854775807 - 32 - 4095) & -16) - 8;
        let width = element_size(val[e]);
        if val[left[e]] > max_bytes / width {
            bad(e, "global allocation size exceeds the runtime limit");
        }
    } else {
        constant(e);
    }
    binding[d] = 2;
}

// Keep proof nodes in the serialized tree, then unlink them before
// reachability, inlining and loop recognition on every backend.
fn executable_nodes(first: i64, rules: bool) -> i64 {
    var head = first;
    var prev = 0;
    var n = first;
    while n != 0 {
        let skip = if rules {
            val[n] != 0
        } else {
            tag[n] == S_GHOST_LET || tag[n] == S_GHOST_ASSERT
        };
        if !skip {
            prev = n;
        } else if prev == 0 {
            head = link[n];
        } else {
            link[prev] = link[n];
        }
        n = link[n];
    }
    return head;
}

fn erase_ghost_steps() {
    var n = 1;
    while n <= nodes {
        let k = tag[n];
        if k == D_FN || k == S_WHILE || k == S_IF || k == S_CASE {
            right[n] = executable_nodes(right[n], false);
            if k == S_IF {
                extra[n] = executable_nodes(extra[n], false);
            }
        } else if k == S_ARENA {
            left[n] = executable_nodes(left[n], false);
        }
        n = n + 1;
    }
}

// Expressions are allocated in postorder, independently of declaration order.
var has_consts: bool = false;
var has_equality: bool = false;
var has_ghost_rules: bool = false;
var uses_vec: bool = false;
var has_stream_inputs: bool = false;
var has_allocations: bool = false;

fn optimize(portable: bool) {
    if len(equality_workers) != 0 {
        lower_equality();
    }
    if has_ghost_steps {
        erase_ghost_steps();
    }
    var previous = 0;
    var found = false;
    var wide = scalar_only || portable || !uses_vec;
    let tags = tag;
    let lefts = left;
    var n = 1;
    while n <= nodes {
        let k = tags[n];
        if k == E_NAME {
            if has_consts {
                let d = binding[n];
                if tags[d] == D_CONST {
                    set_literal(n, val[lefts[d]]);
                }
            }
        } else if k > E_NAME && k <= E_CALL {
            let a = lefts[n];
            let ak = tags[a];
            if ak >= E_INT && ak <= E_FLOAT {
                fold_literal(n, k, a);
            }
        } else if has_ghost_rules && (k == D_FN || k == S_WHILE) {
            if extra[n] != 0 {
                extra[n] = executable_nodes(extra[n], true);
            }
        } else if !wide && k == S_SET {
            let target = lefts[n];
            if tags[target] == E_INDEX && ty[lefts[target]] == VEC {
                // Only an actual same-block predecessor can define a mutable local.
                if link[previous] != n {
                    previous = 0;
                }
                wide = !fits_dword(right[n], previous, 8);
                found = true;
            }
            previous = n;
        }
        n = n + 1;
    }
    compact_vec = found && !wide;
    if !portable {
        classify_flags();
    }
    if !scalar_only {
        let check_values = !portable && value_count != 0;
        let check_streams = !portable && has_stream_inputs;
        if check_values || check_streams {
            n = first_decl;
            while n != 0 {
                if tag[n] == D_FN {
                    if check_values {
                        place_local_values(n);
                    }
                    if check_streams && ty[left[n]] == STR {
                        plan_stream_parameter(n);
                    }
                }
                n = link[n];
            }
        }
        if has_allocations {
            arena {
                let pending = vec32(2 * next_name);
                var end = 0;
                n = first_decl;
                while n != 0 {
                    if tag[n] == D_FN && ty[n] >= STR && (
                        allocations[val[n]] != 0 || returns_constructor(n)
                    ) {
                        pending[end] = n;
                        end = end + 1;
                    }
                    n = link[n];
                }
                propagate_allocations(pending, end);
            }
        }
    }
}
