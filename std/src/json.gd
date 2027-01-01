/// A validated JSON document. Offsets refer to the original, immutable
/// string. Treat root_elems as read-only and construct documents with json_parse.
struct JsonDoc { raw: str, root_elems: vec32, ok: bool, root_len: i64 }

fn _json_ws(s: str, start: i64) -> i64
    requires 0 <= start && start <= len(s);
    ensures start <= result && result <= len(s);
{
    var p = start;
    while p < len(s)
        ghost invariant start <= p && p <= len(s);
        decreases len(s) - p;
    {
        let c = s[p];
        if c != ' ' && c != '\r' && c != '\n' && c != '\t' {
            break;
        }
        p = p + 1;
    }
    return p;
}

fn _json_hex(s: str, p: i64) -> i64
    requires p >= 0 && p <= len(s) - 4;
    ensures -1 <= result && result <= 65535;
{
    let a = ascii_hex_value(s[p]);
    let b = ascii_hex_value(s[p + 1]);
    let c = ascii_hex_value(s[p + 2]);
    let d = ascii_hex_value(s[p + 3]);
    if (a | b | c | d) < 0 {
        return -1;
    }
    return (a << 12) | (b << 8) | (c << 4) | d;
}

// p points just past the backslash. Non-BMP escapes always consume a pair.
fn _json_escape(s: str, p: i64) -> i64
    requires p >= 0 && p < len(s);
{
    let c = s[p];
    if c == '"' || c == '\\' || c == '/' {
        return c;
    }
    if c == 'b' {
        return 8;
    }
    if c == 'f' {
        return 12;
    }
    if c == 'n' {
        return 10;
    }
    if c == 'r' {
        return 13;
    }
    if c == 't' {
        return 9;
    }
    if c != 'u' || len(s) - p < 5 {
        return -1;
    }
    let hi = _json_hex(s, p + 1);
    if hi < 0xd800 || hi > 0xdfff {
        return hi;
    }
    if hi > 0xdbff || len(s) - p < 11 || s[p + 5] != '\\' || s[p + 6] != 'u' {
        return -1;
    }
    let lo = _json_hex(s, p + 7);
    if lo < 0xdc00 || lo > 0xdfff {
        return -1;
    }
    return 0x10000 + ((hi - 0xd800) << 10) + (lo - 0xdc00);
}

// Return the end offset, negated for a key mismatch. Zero denotes bad syntax.
// Compare escapes as Unicode scalars without allocating decoded key strings.
fn _json_string(s: str, start: i64, key: str, compare: bool) -> i64
    requires 0 <= start && start < len(s);
    ensures result == 0 || (start < result && result <= len(s)) || (
        start < -result && -result <= len(s)
    );
{
    if s[start] != '"' {
        return 0;
    }
    var p = start + 1;
    var k = 0;
    var same = compare;
    while p < len(s)
        ghost invariant start < p && p <= len(s);
        ghost invariant k >= 0 && k <= len(key);
        decreases len(s) - p;
    {
        let c = s[p];
        if c == '"' {
            return if !compare || (same && k == len(key)) { p + 1 } else { -(p + 1) };
        }
        if c < 32 {
            return 0;
        }
        if c == '\\' {
            if len(s) - p < 2 {
                return 0;
            }
            let cp = _json_escape(s, p + 1);
            if cp < 0 {
                return 0;
            }
            if same {
                arena {
                    let u = utf8_decode(key, k);
                    same = u.ok && cp == u.value;
                    k = k + u.width;
                }
            }
            let step = if s[p + 1] != 'u' { 2 } else if cp > 65535 { 12 } else { 6 };
            if step > len(s) - p {
                return 0;
            }
            p = p + step;
        } else {
            let step = if c < 128 { 1 } else { _utf8_step(s, p) };
            if step <= 0 {
                return 0;
            }
            if same {
                if step > len(key) - k {
                    same = false;
                } else {
                    for i in 0..step {
                        if s[p + i] != key[k + i] {
                            same = false;
                        }
                    }
                    k = k + step;
                }
            }
            p = p + step;
        }
    }
    return 0;
}

fn _json_digits(s: str, start: i64) -> i64
    requires 0 <= start && start <= len(s);
    ensures result == -1 || (start < result && result <= len(s));
{
    var p = start;
    while p < len(s) && ascii_digit(s[p])
        ghost invariant start <= p && p <= len(s);
        decreases len(s) - p;
    {
        p = p + 1;
    }
    return if p > start { p } else { -1 };
}

// Leave a leading zero's following digits for the delimiter check to reject.
fn _json_number(s: str, start: i64) -> i64
    requires 0 <= start && start < len(s);
    ensures result == -1 || (start < result && result <= len(s));
{
    var p = start;
    if s[p] == '-' {
        p = p + 1;
    }
    if p == len(s) {
        return -1;
    }
    p = if s[p] == '0' { p + 1 } else { _json_digits(s, p) };
    if p < 0 {
        return -1;
    }
    if p < len(s) && s[p] == '.' {
        p = _json_digits(s, p + 1);
        if p < 0 {
            return -1;
        }
    }
    if p < len(s) && (s[p] == 'e' || s[p] == 'E') {
        p = p + 1;
        if p < len(s) && (s[p] == '+' || s[p] == '-') {
            p = p + 1;
        }
        return _json_digits(s, p);
    }
    return p;
}

fn _json_atom(s: str, start: i64) -> i64
    requires 0 <= start && start < len(s);
    ensures result <= 0 || (start < result && result <= len(s));
{
    let c = s[start];
    if c == '"' {
        return _json_string(s, start, "", false);
    }
    if c == 't' && str_match_at(s, "true", start) {
        return start + 4;
    }
    if c == 'n' && str_match_at(s, "null", start) {
        return start + 4;
    }
    if c == 'f' && str_match_at(s, "false", start) {
        return start + 5;
    }
    return _json_number(s, start);
}

// With indexing enabled, consume the entire input and return the root count.
// Otherwise skip just one value and return the first byte after it.
fn _json_scan(s: str, start: i64, offsets: vec32, index: bool) -> i64
    requires 0 <= start && start <= len(s);
    requires len(s) <= 0xffff_ffff;
    modifies offsets;
    ensures result == -1 || (0 <= result && result <= len(s) && (index || result > start));
{
    let stack = buf(512);
    var depth = 0;
    var p = start;
    var count = 0;
    var after = false;
    while p < len(s)
        ghost invariant start <= p && p <= len(s);
        ghost invariant 0 <= count && count <= p;
        ghost invariant 0 <= depth && depth <= len(stack);
        ghost invariant !after || p > start;
        decreases len(s) - p;
    {
        p = _json_ws(s, p);
        if after {
            if depth == 0 {
                break;
            }
            if p == len(s) {
                return -1;
            }
            if s[p] == stack[depth - 1] {
                depth = depth - 1;
                p = p + 1;
                continue;
            }
            if s[p] != ',' {
                return -1;
            }
            after = false;
            p = p + 1;
            continue;
        }
        if p == len(s) {
            return -1;
        }
        if depth == 1 && index {
            if stack[0] == ']' && count < len(offsets) {
                offsets[count] = p;
            }
            count = count + 1;
        }
        if depth > 0 && stack[depth - 1] == '}' {
            let end = _json_string(s, p, "", false);
            if end <= 0 {
                return -1;
            }
            p = _json_ws(s, end);
            if p == len(s) || s[p] != ':' {
                return -1;
            }
            p = _json_ws(s, p + 1);
            if p == len(s) {
                return -1;
            }
        }
        let c = s[p];
        if c == '[' || c == '{' {
            if depth == len(stack) {
                return -1;
            }
            let close = if c == '[' { ']' } else { '}' };
            p = _json_ws(s, p + 1);
            if p < len(s) && s[p] == close {
                p = p + 1;
                after = true;
                continue;
            }
            stack[depth] = close;
            depth = depth + 1;
            continue;
        }
        p = _json_atom(s, p);
        if p <= 0 {
            return -1;
        }
        after = true;
    }
    if !after || depth != 0 {
        return -1;
    }
    if !index {
        return p;
    }
    return if p == len(s) { count } else { -1 };
}

fn _json_index(raw: str, count: vec) -> vec32
    requires len(raw) <= 0xffff_ffff && len(count) == 1;
    modifies count;
    ensures -1 <= count[0] && count[0] <= len(raw);
    ensures len(result) == 0 || count[0] <= len(result);
{
    let start = _json_ws(raw, 0);
    let array = start < len(raw) && raw[start] == '[';
    // Reserve one offset per cache line of input, then use the exact
    // count for denser arrays. Scalar and object roots need no offsets.
    let offsets = vec32(if array { len(raw) / 64 + 8 } else { 0 });
    let n = _json_scan(raw, start, offsets, true);
    count[0] = n;
    if n < 0 {
        return vec32(0);
    }
    if array && n > len(offsets) {
        let dense = vec32(n);
        _json_scan(raw, start, dense, true);
        return dense;
    }
    return offsets;
}

/// Validate one complete RFC 8259 value, rejecting malformed UTF-8, unpaired
/// surrogates and nesting beyond 512 containers. Offsets are 32-bit byte indices.
fn json_parse(raw: str) -> JsonDoc
    requires len(raw) <= 0xffff_ffff;
    ensures result.ok || result.root_len == 0;
    ensures 0 <= result.root_len && result.root_len <= len(raw);
    ensures len(result.root_elems) == 0 || result.root_len <= len(result.root_elems);
{
    let count = vec(1);
    // Arguments run left to right. Transfer the fresh index directly
    // into the record before reading its count, without retaining an alias.
    return JsonDoc(
        raw,
        _json_index(raw, count),
        count[0] >= 0,
        if count[0] < 0 { 0 } else { count[0] }
    );
}

/// Return whether parsing succeeded.
fn json_is_valid(doc: JsonDoc) -> bool
    ensures result == doc.ok;
{
    return doc.ok;
}

/// Count direct array elements or object members. Scalars and errors yield zero.
fn json_len(doc: JsonDoc) -> i64
    ensures result == (if doc.ok { doc.root_len } else { 0 });
{
    return if doc.ok { doc.root_len } else { 0 };
}

fn _json_lookup(s: str, start: i64, key: str, fallback: i64) -> i64 {
    if len(s) > 0xffff_ffff || start < 0 || start >= len(s) || s[start] != '{' {
        return fallback;
    }
    var p = start + 1;
    while p < len(s)
        ghost invariant 0 <= p && p <= len(s);
        decreases len(s) - p;
    {
        p = _json_ws(s, p);
        if p == len(s) {
            return fallback;
        }
        let end = _json_string(s, p, key, true);
        if end == 0 {
            return fallback;
        }
        p = _json_ws(s, if end > 0 { end } else { -end });
        if p == len(s) || s[p] != ':' {
            return fallback;
        }
        p = _json_ws(s, p + 1);
        if p == len(s) {
            return fallback;
        }
        if end > 0 {
            let stop = _json_number(s, p);
            if stop < 0 || stop - p > 20 {
                return fallback;
            }
            arena {
                let parsed = int_parse(slice(s, p, stop));
                return if parsed.ok { parsed.value } else { fallback };
            }
        }
        arena {
            let unused = vec32(0);
            p = _json_scan(s, p, unused, false);
        }
        if p < 0 {
            return fallback;
        }
        p = _json_ws(s, p);
        if p == len(s) || s[p] != ',' {
            return fallback;
        }
        p = p + 1;
    }
    return fallback;
}

/// Read the first matching field on a root array element. Missing fields,
/// non-objects, non-integers and out-of-range integers yield fallback.
fn json_at_get_i64(doc: JsonDoc, index: i64, key: str, fallback: i64) -> i64
    ensures (doc.ok && 0 <= index && index < doc.root_len && index < len(doc.root_elems)) || result == fallback;
{
    if !doc.ok || index < 0 || index >= len(doc.root_elems) || index >= doc.root_len {
        return fallback;
    }
    return _json_lookup(doc.raw, doc.root_elems[index], key, fallback);
}
