// Internal calls pass each Gordon value as one i64, including raw binary64 bits.
// Reserve b1 for the entry jump before assigning SSA names to worker arguments.
var ll_next: i64 = 1;
var ll_here: i64 = 0;
var ll_cells: vec32 = vec32(0);
var ll_marks: vec32 = vec32(0);
var ll_strings: buf = buf(0);

// An argument expression and an immutable binding both retain their
// original operand. Node zero remains the absent argument sentinel.
var ll_values: vec = vec(0);

fn ll_fresh() -> i64 {
    ll_next = ll_next + 1;
    return ll_next;
}

// Positive operands are SSA temporaries. A negative operand refers to
// a source node so even INT64_MIN and raw binary64 bits stay intact.
fn ll_ref(r: i64) {
    if r > 0 {
        append("%r");
        json_integer(r);
    } else if tag[-r] == D_GLOBAL {
        append("@v");
        json_integer(-r);
    } else if tag[-r] == D_PARAM {
        append("%a");
        json_integer(-r);
    } else {
        assert(is_literal(-r));
        json_integer(val[-r]);
    }
}

fn ll_out(prefix: str) -> i64 {
    let r = ll_fresh();
    append("  ");
    ll_ref(r);
    append(" = ");
    append(prefix);
    return r;
}

fn ll_const(value: i64) -> i64 {
    let r = ll_out("add i64 0, ");
    json_integer(value);
    byte('\n');
    return r;
}

fn ll_pair(op: str, a: i64, b: i64) -> i64 {
    let r = ll_out(op);
    ll_ref(a);
    append(", ");
    ll_ref(b);
    byte('\n');
    return r;
}

fn ll_widen(cond: i64) -> i64 {
    return ll_operand("zext i1 ", cond, " to i64");
}

fn ll_truth(value: i64) -> i64 {
    return ll_operand("icmp ne i64 ", value, ", 0");
}

fn ll_start(label: i64) {
    ll_here = label;
    byte('b');
    json_integer(label);
    append(":\n");
}

fn ll_jump(label: i64) {
    append("  br label %b");
    json_integer(label);
    byte('\n');
}

fn ll_branch(cond: i64, yes: i64, no: i64) {
    append("  br i1 ");
    ll_ref(cond);
    append(", label %b");
    json_integer(yes);
    append(", label %b");
    json_integer(no);
    byte('\n');
}

fn ll_guard(ok: i64, code: i64) {
    let pass = ll_fresh();
    let fail_block = ll_fresh();
    ll_branch(ok, pass, fail_block);
    ll_start(fail_block);
    append("  call void @gd_fail(i64 ");
    json_integer(code);
    append(")\n  unreachable\n");
    ll_start(pass);
}

// Emit a function into a reusable buffer. Its fixed stack slots go directly
// into the entry block, so loops never grow the stack and mem2reg can promote
// local scalars even when their first use is in a nested conditional.
var ll_other: buf = buf(4096);
var ll_offset: i64 = 0;

fn ll_switch() {
    let data = image;
    let count = offset;
    image = ll_other;
    offset = ll_offset;
    ll_other = data;
    ll_offset = count;
}

fn ll_open() {
    append(" {\nentry:\n");
    ll_offset = 0;
    ll_switch();
    ll_start(1);
}

fn ll_close(value: i64) {
    append("  ret i64 ");
    if value == 0 {
        byte('0');
    } else {
        ll_ref(value);
    }
    ll_finish();
}

fn ll_finish() {
    append("\n}\n\n");
    ll_next = 1;
    ll_switch();
    ll_jump(1);
    while offset + ll_offset > len(image) {
        image = expand(image);
    }
    var i = 0;
    while i < ll_offset {
        image[offset + i] = ll_other[i];
        i = i + 1;
    }
    offset = offset + ll_offset;
}

fn ll_stack(count: i64) -> i64 {
    ll_switch();
    let r = ll_out("alloca i64");
    if count != 1 {
        append(", i64 ");
        json_integer(count);
    }
    append(", align 8\n");
    ll_switch();
    return r;
}

fn ll_address(d: i64) -> i64 {
    if tag[d] == D_GLOBAL {
        return -d;
    }
    if ll_cells[d] == 0 {
        ll_cells[d] = ll_stack(1);
    }
    return ll_cells[d];
}

fn ll_pointer(r: i64) -> i64 {
    return ll_operand("inttoptr i64 ", r, " to ptr");
}

fn ll_word(p: i64) -> i64 {
    return ll_operand("ptrtoint ptr ", p, " to i64");
}

fn ll_width(width: i64) {
    byte('i');
    json_integer(width * 8);
}

fn ll_load(ptr: i64, width: i64) -> i64 {
    let r = ll_out("load ");
    ll_width(width);
    append(", ptr ");
    ll_ref(ptr);
    byte('\n');
    if width == 8 {
        return r;
    }
    let out = ll_out("zext ");
    ll_width(width);
    byte(' ');
    ll_ref(r);
    append(" to i64\n");
    return out;
}

fn ll_store(ptr: i64, value: i64, width: i64) {
    var r = value;
    if width != 8 {
        r = ll_out("trunc i64 ");
        ll_ref(value);
        append(" to ");
        ll_width(width);
        byte('\n');
    }
    append("  store ");
    ll_width(width);
    byte(' ');
    ll_ref(r);
    append(", ptr ");
    ll_ref(ptr);
    byte('\n');
}

fn ll_read(d: i64) -> i64 {
    // Quantifier binders are synthetic lets updated on each backedge.
    // A worker also has immutable snapshots of the caller's mutable locals.
    if (immutable_local(d) || parallel_worker) && ll_values[d] != 0 {
        return ll_values[d];
    }
    return ll_load(ll_address(d), 8);
}

fn ll_assign(d: i64, value: i64) {
    ll_store(ll_address(d), value, 8);
}

fn ll_field(record: i64, index: i64) -> i64 {
    return ll_slot(ll_pointer(record), index);
}

fn ll_slot(p: i64, index: i64) -> i64 {
    let field = ll_out("getelementptr i64, ptr ");
    ll_ref(p);
    append(", i64 ");
    json_integer(index);
    byte('\n');
    return field;
}

// An array constructor stores its evaluated count in the immutable header.
// Use that SSA value only for the original let, never re-evaluate the count.
fn ll_length(n: i64, base: i64) -> i64 {
    // A captured array's constructor operand belongs to the caller's function.
    if !parallel_worker && tag[n] == E_NAME && tag[binding[n]] == S_LET {
        let init = left[binding[n]];
        if tag[init] == E_CALL && array_type(val[init]) {
            return ll_values[left[init]];
        }
    }
    return ll_load(base, 8);
}

fn ll_data(base: i64) -> i64 {
    return ll_operand("getelementptr i64, ptr ", base, ", i64 1");
}

fn ll_index(n: i64) -> i64 {
    let base = ll_pointer(ll_eval(left[n]));
    let index = ll_eval(right[n]);
    if !scalar_only && in_bounds(left[n], right[n]) {
        proven_indices = proven_indices + 1;
    } else {
        // A negative signed index is also out of bounds in this unsigned test.
        ll_guard(ll_pair("icmp ult i64 ", index, ll_length(left[n], base)), 1);
    }
    let data = ll_data(base);
    let p = ll_out("getelementptr ");
    ll_width(element_size(ty[left[n]]));
    append(", ptr ");
    ll_ref(data);
    append(", i64 ");
    ll_ref(index);
    byte('\n');
    return p;
}
