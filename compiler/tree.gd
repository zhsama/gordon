// A node id is stable across arena growth. Zero denotes an absent child or list end.
const E_INT: i64 = 1;
const E_BOOL: i64 = 2;
const E_STR: i64 = 3;
const E_FLOAT: i64 = 4;
const E_NAME: i64 = 5;
const E_UNARY: i64 = 6;
const E_BINARY: i64 = 7;
const E_CALL: i64 = 8;
const E_INDEX: i64 = 9;
const E_FIELD: i64 = 10;
const S_LET: i64 = 11;
const S_VAR: i64 = 12;
const S_SET: i64 = 13;
const S_EXPR: i64 = 14;
const S_IF: i64 = 15;
const S_WHILE: i64 = 16;
const S_ARENA: i64 = 17;
const S_RETURN: i64 = 18;
const S_BREAK: i64 = 19;
const S_CONTINUE: i64 = 20;
const S_REQUIRES: i64 = 21;
const S_ENSURES: i64 = 22;
const S_INVARIANT: i64 = 23;
const S_DECREASES: i64 = 24;
const D_FN: i64 = 25;
const D_STRUCT: i64 = 26;
const D_CONST: i64 = 27;
const D_GLOBAL: i64 = 28;
const D_PARAM: i64 = 29;
const D_ENUM: i64 = 30;
const D_VARIANT: i64 = 31;
const S_MATCH: i64 = 32;
const S_CASE: i64 = 33;
const E_QUANTIFIER: i64 = 34;
const S_MODIFIES: i64 = 35;
const D_EXTERN: i64 = 38;
const D_USE: i64 = 39;
const E_MATCH: i64 = 40;
const S_GHOST_LET: i64 = 41;
const S_GHOST_ASSERT: i64 = 42;

var nodes: i64 = 0;
var first_decl: i64 = 0;
var last_decl: i64 = 0;
var tag: buf = buf(0);

// Common locations fit in 8 bits of argv index, 16 of line and 8 of column.
// For larger coordinates store both halves of the original location. Its
// unused sign bit distinguishes a wide location even in compiler-owned file 0.
const SHORT_LOCATION: i64 = (255 << 48) | (65535 << 24) | 255;
var loc: vec32 = vec32(0);
var wide_loc: vec32 = vec32(0);
var val: vec = vec(0);
var left: vec32 = vec32(0);
var right: vec32 = vec32(0);
var extra: vec32 = vec32(0);
var link: vec32 = vec32(0);
var ty: vec32 = vec32(0);
var binding: vec32 = vec32(0);
var slot: vec32 = vec32(0);

fn resize(v: vec, count: i64, capacity: i64) -> vec {
    let w = vec(capacity);
    var i = 0;
    while i < count {
        w[i] = v[i];
        i = i + 1;
    }
    return w;
}

// Node references and slot numbers fit in 32 bits. Literal values stay wide.
fn resize_ids(v: vec32, count: i64, capacity: i64) -> vec32 {
    let w = vec32(capacity);
    var i = 0;
    while i < count {
        w[i] = v[i];
        i = i + 1;
    }
    return w;
}

// Arena growth retains every old buffer. Skip intermediate copies when
// a nonempty buffer needs several doublings to cover a known span.
fn grow_to(b: buf, need: i64) -> buf {
    var capacity = len(b) * 2;
    while capacity > 0 && capacity < need {
        capacity = capacity * 2;
    }
    return resize_buf(b, capacity);
}

fn expand(b: buf) -> buf {
    return resize_buf(b, len(b) * 2);
}

fn resize_buf(b: buf, capacity: i64) -> buf {
    let w = buf(capacity);
    var i = 0;
    while i < len(b) {
        w[i] = b[i];
        i = i + 1;
    }
    return w;
}

fn grow_tree(capacity: i64) {
    if capacity > 0x100000000 {
        fail(position, "syntax tree too large");
    }
    let count = if len(tag) == 0 { 0 } else { nodes + 1 };
    tag = resize_buf(tag, capacity);
    loc = resize_ids(loc, count, capacity);
    if len(wide_loc) != 0 {
        wide_loc = resize_ids(wide_loc, count, capacity);
    }
    val = resize(val, count, capacity);
    left = resize_ids(left, count, capacity);
    right = resize_ids(right, count, capacity);
    extra = resize_ids(extra, count, capacity);
    link = resize_ids(link, count, capacity);
    ty = resize_ids(ty, count, capacity);
    binding = resize_ids(binding, count, capacity);
    slot = resize_ids(slot, count, capacity);
}

const SOURCE_BYTES_PER_NODE: i64 = 5;

// The first input may be atypical. Bound both the per-file projection and
// the total speculative reservation (192K nodes occupy just under 8 MiB).
fn reserve_package(count: i64, size: i64) {
    var per_file = size / 4;
    if per_file < 4096 {
        per_file = 4096;
    }
    if per_file > 16384 {
        per_file = 16384;
    }
    reserve_tree(count * per_file - 1, 192 * 1024);
}

fn reserve_tree(hint: i64, limit: i64) {
    var estimate = hint;
    if estimate > limit {
        estimate = limit;
    }
    // Defer initial arena allocation until the first file size is known.
    if len(tag) == 0 {
        var target = estimate + 1;
        if target < 512 {
            target = 512;
        }
        grow_tree(target);
        return;
    }
    // A source with long literals may fill almost no slots. Only copy live
    // columns early when the new file alone could fill the entire table.
    if estimate >= len(tag) {
        let target = nodes + estimate + 1;
        if target > len(tag) * 2 {
            grow_tree(target);
        } else {
            grow_tree(len(tag) * 2);
        }
    }
}

// Complete children before indexing the arena. A recursive parse can grow it.
fn basic_node(k: i64, at: i64, v: i64, a: i64, b: i64) -> i64 {
    let n = nodes + 1;
    if n >= len(tag) {
        grow_tree(if len(tag) == 0 { 512 } else { len(tag) * 2 });
    }
    nodes = n;
    tag[n] = k;
    if (at & ~SHORT_LOCATION) == 0 {
        loc[n] = ((at >> 48) << 24) | ((at >> 16) & 0xffff00) | (at & 255);
    } else {
        if len(wide_loc) == 0 {
            wide_loc = vec32(len(tag));
        }
        loc[n] = at;
        wide_loc[n] = (at >> 32) | 0x80000000;
    }
    val[n] = v;
    left[n] = a;
    right[n] = b;
    return n;
}

// Keep the extra argument off the common path for nodes with at most two children.
// Unwritten entries are zero because arena slots are never reused.
fn make(k: i64, at: i64, v: i64, a: i64, b: i64, c: i64) -> i64 {
    let n = basic_node(k, at, v, a, b);
    if c != 0 {
        extra[n] = c;
    }
    return n;
}

// Source locations encode argv index, one-based line, and one-based byte column.
fn location(n: i64) -> i64 {
    let p = loc[n];
    if len(wide_loc) != 0 && wide_loc[n] != 0 {
        return ((wide_loc[n] & 0x7fffffff) << 32) | p;
    }
    return ((p >> 24) << 48) | (((p >> 8) & 0xffff) << 24) | (p & 255);
}

fn line_of(p: i64) -> i64 {
    return (p >> 24) & 0xffffff;
}

fn column_of(p: i64) -> i64 {
    return p & 0xffffff;
}

fn fail(p: i64, message: str) {
    if p != 0 {
        eprint(arg(p >> 48));
        eprint(":");
        eprint(line_of(p));
        eprint(":");
        eprint(column_of(p));
        eprint(": ");
    }
    eprint("error: ");
    eprintln(message);
    exit(1);
}

fn bad(n: i64, message: str) {
    fail(location(n), message);
}

fn named_error(n: i64, message: str, id: i64) {
    bad(n, concat(message, spelling(id)));
}

fn list_size(n: i64) -> i64 {
    var count = 0;
    var item = n;
    while item != 0 {
        count = count + 1;
        item = link[item];
    }
    return count;
}
