// Explicit type arguments share the normal name table. The pretty name is
// also a collision-free key: source identifiers cannot contain [, ] or ,.
const TYPE_ITEM: i64 = 43;
const TEMPLATE: i64 = 36;
const REQUEST: i64 = 37;
var type_params: i64 = 0;
var templates: i64 = 0;
var requests: i64 = 0;
var family: vec32 = vec32(0);
var supplied: vec32 = vec32(0);
var instantiated: buf = buf(0);
var template_of: vec32 = vec32(0);

// Stage inferred or substituted argument ids off the AST arena so cache
// hits allocate no throwaway TYPE_ITEM nodes.
var arg_scratch: vec32 = vec32(0);
var arg_scratch_top: i64 = 0;

fn push_arg_slots(count: i64) -> i64 {
    let start = arg_scratch_top;
    let end = start + count;
    if end > len(arg_scratch) {
        var cap = len(arg_scratch) * 2 + 32;
        while cap < end {
            cap = cap * 2;
        }
        arg_scratch = resize_ids(arg_scratch, start, cap);
    }
    var i = start;
    while i < end {
        arg_scratch[i] = 0;
        i = i + 1;
    }
    arg_scratch_top = end;
    return start;
}

// Appending an argument's spelling advances the rolling hash by its byte
// length. Use its existing hash without copying a potentially large name.
fn append_type_hash(prefix: i64, id: i64) -> i64 {
    var n = sizes[id];
    var hash = prefix;
    var radix = NAME_RADIX;
    while n != 0 {
        if (n & 1) != 0 {
            hash = hash * radix;
        }
        n = n >> 1;
        radix = radix * radix;
    }
    return hash + hashes[id];
}

fn same_application(id: i64, base: i64, start: i64, count: i64) -> bool {
    if base_name(id) != base {
        return false;
    }
    var arg = supplied[id];
    var i = 0;
    while arg != 0 {
        if i >= count || val[arg] != arg_scratch[start + i] {
            return false;
        }
        i = i + 1;
        arg = link[arg];
    }
    return i == count;
}

fn applied_name_slice(base: i64, start: i64, count: i64, at: i64) -> i64 {
    var size = sizes[base] + 1;
    var key = hashes[base] * NAME_RADIX + '[';
    var i = 0;
    while i < count {
        let arg = arg_scratch[start + i];
        size = size + sizes[arg] + 1;
        key = append_type_hash(key, arg) * NAME_RADIX + ',';
        i = i + 1;
    }
    if size > 65535 {
        fail(at, "specialized type or function name too long");
    }
    // The final separator is a closing bracket, just as in the spelling below.
    key = key - ',' + ']';
    var prev = buckets[key & (len(buckets) - 1)];
    while prev != 0 {
        if hashes[prev] == key && same_application(prev, base, start, count) {
            return prev;
        }
        prev = chains[prev];
    }
    // A raw name such as --entry may already occupy this spelling without a family.
    reserve_spelling(size);
    let out = bytes;
    var end = copy_spelling(out, used_bytes, base);
    out[end] = '[';
    i = 0;
    while i < count {
        end = copy_spelling(out, end + 1, arg_scratch[start + i]);
        out[end] = ',';
        i = i + 1;
    }
    out[end] = ']';
    let id = intern_spelling(size);
    if id >= len(family) {
        let cap = len(sizes);
        family = resize_ids(family, len(family), cap);
        supplied = resize_ids(supplied, len(supplied), cap);
        instantiated = resize_buf(instantiated, cap);
    }
    if family[id] == 0 {
        var first = 0;
        var last = 0;
        i = 0;
        while i < count {
            let item = basic_node(TYPE_ITEM, at, arg_scratch[start + i], 0, 0);
            if last == 0 {
                first = item;
            } else {
                link[last] = item;
            }
            last = item;
            i = i + 1;
        }
        family[id] = base;
        supplied[id] = first;
    }
    return id;
}

fn base_name(id: i64) -> i64 {
    if id < len(family) {
        return family[id];
    }
    return 0;
}

fn is_template(id: i64) -> bool {
    return id < len(template_of) && template_of[id] != 0;
}

fn applied_name(base: i64, args: i64, at: i64) -> i64 {
    let first = sizes[base];
    var size = first + 1;
    var arg_node = args;
    while arg_node != 0 {
        size = size + sizes[val[arg_node]] + 1;
        arg_node = link[arg_node];
    }
    if size > 65535 {
        fail(at, "specialized type or function name too long");
    }
    reserve_spelling(size);
    let out = bytes;
    var end = copy_spelling(out, used_bytes, base);
    out[end] = '[';
    arg_node = args;
    while arg_node != 0 {
        end = copy_spelling(out, end + 1, val[arg_node]);
        out[end] = ',';
        arg_node = link[arg_node];
    }
    out[end] = ']';
    let id = intern_spelling(size);
    if id >= len(family) {
        let cap = len(sizes);
        family = resize_ids(family, len(family), cap);
        supplied = resize_ids(supplied, len(supplied), cap);
        instantiated = resize_buf(instantiated, cap);
    }
    if family[id] == 0 {
        family[id] = base;
        supplied[id] = args;
    }
    return id;
}

// Only a bracket list immediately followed by a call can be a type
// application in expression position. Leave ordinary subscripts untouched.
fn type_call_ahead() -> bool {
    let s = source;
    var i = cursor;
    var depth = 1;
    while i < len(s) {
        let c = s[i];
        i = i + 1;
        if c <= ' ' {
            continue;
        }
        if c == '/' && i < len(s) && s[i] == '/' {
            i = comment_end(s, i + 1);
            continue;
        }
        if depth == 0 {
            return c == '(';
        }
        if c == '[' {
            depth = depth + 1;
        } else if c == ']' {
            depth = depth - 1;
        } else if char_kind[c] < LETTER && c != ',' && c != ':' {
            return false;
        }
    }
    return false;
}

fn parse_type_list(formals: bool) -> i64 {
    descend();
    expect('[');
    if token == ']' {
        fail(position, "expected a nonempty type argument list");
    }
    var first = 0;
    var last = 0;
    while token != ']' {
        let at = position;
        var id = 0;
        if formals {
            if token < USER_NAME || qualified {
                fail(at, "expected a type parameter name");
            }
            id = local_name();
        } else {
            id = type_name();
            if id == VOID {
                fail(at, "void is not a type argument");
            }
        }
        let item = basic_node(TYPE_ITEM, at, id, 0, 0);
        if last == 0 {
            first = item;
        } else {
            link[last] = item;
        }
        last = item;
        if !take(',') {
            break;
        }
    }
    expect(']');
    nesting = nesting - 1;
    return first;
}

fn parse_formals() {
    if token == '[' {
        type_params = parse_type_list(true);
        index_parameters(type_params, type_params);
    }
}

fn parse_application(base: i64, at: i64) -> i64 {
    let args = parse_type_list(false);
    let id = applied_name(base, args, at);
    if type_params == 0 {
        let use = make(REQUEST, at, id, args, 0, 0);
        link[use] = requests;
        requests = use;
    }
    return id;
}

fn append_decl(d: i64) {
    if last_decl == 0 {
        first_decl = d;
    } else {
        link[last_decl] = d;
    }
    last_decl = d;
}

fn finish_decl(d: i64, start: i64) {
    if tag[d] == D_STRUCT || tag[d] == D_FN || tag[d] == D_EXTERN {
        index_parameters(d, left[d]);
    }
    if type_params == 0 {
        append_decl(d);
        return;
    }
    let t = make(TEMPLATE, location(d), val[d], type_params, d, start);
    binding[t] = tag[d];
    link[t] = templates;
    templates = t;
    type_params = 0;
}

fn template_for(id: i64, at: i64) -> i64 {
    let base = base_name(id);
    if !is_template(base) {
        fail(at, concat("expected a generic declaration: ", spelling(base)));
    }
    let t = template_of[base];
    if list_size(supplied[id]) != list_size(left[t]) {
        fail(at, concat("wrong number of type arguments for ", spelling(base)));
    }
    return t;
}

fn check_type_arg(id: i64, params: i64, at: i64) {
    if id < USER_NAME || type_parameter(params, id) != 0 {
        return;
    }
    let base = base_name(id);
    if base != 0 {
        let t = template_for(id, at);
        if val[t] != base || tag[right[t]] == D_FN {
            fail(at, concat("expected a generic type: ", spelling(base)));
        }
    } else if is_template(id) {
        fail(at, concat("missing type arguments for ", spelling(id)));
    } else if tag[items[id]] != D_ENUM && tag[items[id]] != D_STRUCT {
        fail(at, concat("unknown type: ", spelling(id)));
    }
}
