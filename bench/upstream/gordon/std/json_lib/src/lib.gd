// Pure-Gordon RFC 8259 Flat-Tape JSON Parser (Application Port)
// Classification: Pure-Gordon application port (Gordon `std` does not provide a JSON parser).
// Reuses Gordon `std` functions: `ascii_hex_value`, `str_match_at`, `utf8_decode`, `utf8_encode`, `I64_MIN`.
// Design:
//   - Iterative explicit-stack RFC 8259 parser (max nesting depth 512) producing a complete
//     flat-tape DOM (`tags`, `a`, `b`) over the full input with zero schema shortcuts.
//   - Validates whitespace (0x20, 0x09, 0x0A, 0x0D only), literals (`true`/`false`/`null`),
//     strict RFC 8259 number grammar (no leading `+`, no leading zeros, mandatory fraction/exponent
//     digits), strict strings (no unescaped bytes < 0x20, valid escape sequences & `\uXXXX` hex,
//     strict Unicode scalar policy rejecting unpaired UTF-16 surrogates while preserving valid
//     surrogate pairs, valid UTF-8 via `std::utf8_decode`), container syntax (no trailing commas),
//     and EOF.
//   - Records root-array direct child tape offsets in `root_elems` for O(1) indexed access
//     matching Ichor's `doc.at_get_i64(i, key, fallback)` contract.

const json::TAG_NULL: i64 = 0;
const json::TAG_FALSE: i64 = 1;
const json::TAG_TRUE: i64 = 2;
const json::TAG_INT: i64 = 3;
const json::TAG_FLOAT: i64 = 4;
const json::TAG_STR: i64 = 5;
const json::TAG_ARR_START: i64 = 6;
const json::TAG_ARR_END: i64 = 7;
const json::TAG_OBJ_START: i64 = 8;
const json::TAG_OBJ_END: i64 = 9;

const json::MAX_DEPTH: i64 = 512;

const json::_STATE_VALUE: i64 = 0;
const json::_STATE_KEY: i64 = 1;
const json::_STATE_AFTER: i64 = 2;

struct json::Doc {
    ok: bool,
    raw: str,
    tags: buf,
    a: vec,
    b: vec,
    count: i64,
    root_elems: vec,
    root_len: i64
}

fn json::_invalid() -> json::Doc {
    return json::Doc(false, "", buf(0), vec(0), vec(0), 0, vec(0), 0);
}

fn json::_grow_buf(src: buf, used: i64, new_cap: i64) -> buf {
    let dst = buf(new_cap);
    for i in 0..used {
        dst[i] = src[i];
    }
    return dst;
}

fn json::_grow_vec(src: vec, used: i64, new_cap: i64) -> vec {
    let dst = vec(new_cap);
    for i in 0..used {
        dst[i] = src[i];
    }
    return dst;
}

fn json::_skip_ws(raw: str, start: i64) -> i64 {
    let n = len(raw);
    var p = start;
    while p < n {
        let c = raw[p];
        if c == ' ' || c == '\t' || c == '\n' || c == '\r' {
            p = p + 1;
        } else {
            break;
        }
    }
    return p;
}

// Scan an RFC 8259 string starting at raw[pos] == '"'.
// Returns -1 on error, else (next_pos << 1) | has_escape.
fn json::_scan_string(raw: str, pos: i64) -> i64 {
    let n = len(raw);
    if pos >= n || raw[pos] != '"' {
        return -1;
    }
    var p = pos + 1;
    var has_escape = 0;
    while p < n {
        let c = raw[p];
        if c == '"' {
            return ((p + 1) << 1) | has_escape;
        }
        if c == '\\' {
            has_escape = 1;
            p = p + 1;
            if p >= n {
                return -1;
            }
            let e = raw[p];
            if e == '"' || e == '\\' || e == '/' || e == 'b' || e == 'f' || e == 'n' || e == 'r' || e == 't' {
                p = p + 1;
            } else if e == 'u' {
                if p + 4 >= n {
                    return -1;
                }
                let h0 = ascii_hex_value(raw[p + 1]);
                let h1 = ascii_hex_value(raw[p + 2]);
                let h2 = ascii_hex_value(raw[p + 3]);
                let h3 = ascii_hex_value(raw[p + 4]);
                if h0 < 0 || h1 < 0 || h2 < 0 || h3 < 0 {
                    return -1;
                }
                let u1 = (h0 << 12) | (h1 << 8) | (h2 << 4) | h3;
                if u1 >= 0xdc00 && u1 <= 0xdfff {
                    return -1;
                }
                if u1 >= 0xd800 && u1 <= 0xdbff {
                    if p + 10 >= n || raw[p + 5] != '\\' || raw[p + 6] != 'u' {
                        return -1;
                    }
                    let l0 = ascii_hex_value(raw[p + 7]);
                    let l1 = ascii_hex_value(raw[p + 8]);
                    let l2 = ascii_hex_value(raw[p + 9]);
                    let l3 = ascii_hex_value(raw[p + 10]);
                    if l0 < 0 || l1 < 0 || l2 < 0 || l3 < 0 {
                        return -1;
                    }
                    let u2 = (l0 << 12) | (l1 << 8) | (l2 << 4) | l3;
                    if u2 < 0xdc00 || u2 > 0xdfff {
                        return -1;
                    }
                    p = p + 11;
                } else {
                    p = p + 5;
                }
            } else {
                return -1;
            }
        } else if c < 0x20 {
            return -1;
        } else if c < 0x80 {
            p = p + 1;
        } else {
            var width = 0;
            arena {
                let u = utf8_decode(raw, p);
                if u.ok {
                    width = u.width;
                }
            }
            if width <= 0 {
                return -1;
            }
            p = p + width;
        }
    }
    return -1;
}

// Scan an RFC 8259 number starting at raw[pos].
// Returns -1 on error, else (next_pos << 1) | is_int.
// When is_int == 1, writes the exact i64 value to out_val[0].
fn json::_scan_number(raw: str, pos: i64, out_val: vec) -> i64 {
    let n = len(raw);
    var p = pos;
    if p >= n {
        return -1;
    }
    var neg = false;
    if raw[p] == '-' {
        neg = true;
        p = p + 1;
        if p >= n {
            return -1;
        }
    }
    var is_int = 1;
    var val = 0;
    let first = raw[p];
    if first == '0' {
        p = p + 1;
        if p < n && raw[p] >= '0' && raw[p] <= '9' {
            return -1;
        }
    } else if first >= '1' && first <= '9' {
        let cutoff = I64_MIN / 10;
        let last_max = if neg { 8 } else { 7 };
        while p < n {
            let c = raw[p];
            if c < '0' || c > '9' {
                break;
            }
            if is_int != 0 {
                let d = c - '0';
                if val < cutoff || (val == cutoff && d > last_max) {
                    is_int = 0;
                } else {
                    val = val * 10 - d;
                }
            }
            p = p + 1;
        }
    } else {
        return -1;
    }

    if p < n && raw[p] == '.' {
        is_int = 0;
        p = p + 1;
        if p >= n || raw[p] < '0' || raw[p] > '9' {
            return -1;
        }
        while p < n && raw[p] >= '0' && raw[p] <= '9' {
            p = p + 1;
        }
    }

    if p < n && (raw[p] == 'e' || raw[p] == 'E') {
        is_int = 0;
        p = p + 1;
        if p < n && (raw[p] == '+' || raw[p] == '-') {
            p = p + 1;
        }
        if p >= n || raw[p] < '0' || raw[p] > '9' {
            return -1;
        }
        while p < n && raw[p] >= '0' && raw[p] <= '9' {
            p = p + 1;
        }
    }

    if is_int != 0 {
        if !neg {
            val = -val;
        }
        out_val[0] = val;
    }
    return (p << 1) | is_int;
}

/// Parse an entire RFC 8259 JSON document into a flat-tape DOM.
fn json::parse(raw: str) -> json::Doc {
    let n = len(raw);
    var pos = json::_skip_ws(raw, 0);
    if pos >= n {
        return json::_invalid();
    }

    var cap = n / 4 + 32;
    if cap < 64 {
        cap = 64;
    }
    var tags = buf(cap);
    var a = vec(cap);
    var b = vec(cap);
    var count = 0;

    var root_cap = 0;
    var root_elems = vec(0);
    var root_len = 0;

    let st_kind = buf(json::MAX_DEPTH);
    let st_start = vec(json::MAX_DEPTH);
    let st_count = vec(json::MAX_DEPTH);
    var depth = 0;

    let num_out = vec(1);
    var state = json::_STATE_VALUE;

    while true {
        if count + 2 > cap {
            let new_cap = cap * 2;
            tags = json::_grow_buf(tags, count, new_cap);
            a = json::_grow_vec(a, count, new_cap);
            b = json::_grow_vec(b, count, new_cap);
            cap = new_cap;
        }

        if state == json::_STATE_KEY {
            pos = json::_skip_ws(raw, pos);
            let sres = json::_scan_string(raw, pos);
            if sres < 0 {
                return json::_invalid();
            }
            let next_pos = sres >> 1;
            let has_esc = sres & 1;
            let str_start = pos + 1;
            let str_len = (next_pos - 1) - str_start;
            tags[count] = json::TAG_STR;
            a[count] = str_start;
            b[count] = (str_len << 1) | has_esc;
            count = count + 1;
            st_count[depth - 1] = st_count[depth - 1] + 1;

            pos = json::_skip_ws(raw, next_pos);
            if pos >= n || raw[pos] != ':' {
                return json::_invalid();
            }
            pos = json::_skip_ws(raw, pos + 1);
            state = json::_STATE_VALUE;
            continue;
        }

        if state == json::_STATE_AFTER {
            if depth == 0 {
                pos = json::_skip_ws(raw, pos);
                if pos != n {
                    return json::_invalid();
                }
                return json::Doc(true, raw, tags, a, b, count, root_elems, root_len);
            }
            pos = json::_skip_ws(raw, pos);
            if pos >= n {
                return json::_invalid();
            }
            let c = raw[pos];
            let kind = st_kind[depth - 1];
            if kind == 0 {
                if c == ',' {
                    pos = json::_skip_ws(raw, pos + 1);
                    state = json::_STATE_VALUE;
                    continue;
                }
                if c == ']' {
                    pos = pos + 1;
                    depth = depth - 1;
                    let start_idx = st_start[depth];
                    let elem_cnt = st_count[depth];
                    tags[count] = json::TAG_ARR_END;
                    a[count] = start_idx;
                    b[count] = elem_cnt;
                    a[start_idx] = count;
                    b[start_idx] = elem_cnt;
                    count = count + 1;
                    continue;
                }
                return json::_invalid();
            } else {
                if c == ',' {
                    pos = pos + 1;
                    state = json::_STATE_KEY;
                    continue;
                }
                if c == '}' {
                    pos = pos + 1;
                    depth = depth - 1;
                    let start_idx = st_start[depth];
                    let field_cnt = st_count[depth];
                    tags[count] = json::TAG_OBJ_END;
                    a[count] = start_idx;
                    b[count] = field_cnt;
                    a[start_idx] = count;
                    b[start_idx] = field_cnt;
                    count = count + 1;
                    continue;
                }
                return json::_invalid();
            }
        }

        // state == json::_STATE_VALUE
        if pos >= n {
            return json::_invalid();
        }
        if depth > 0 && st_kind[depth - 1] == 0 {
            st_count[depth - 1] = st_count[depth - 1] + 1;
            if depth == 1 {
                if root_len >= root_cap {
                    var next_rcap = root_cap * 2;
                    if root_cap == 0 {
                        let est = n / 64;
                        next_rcap = if est > 64 { est } else { 64 };
                    }
                    root_elems = json::_grow_vec(root_elems, root_len, next_rcap);
                    root_cap = next_rcap;
                }
                root_elems[root_len] = count;
                root_len = root_len + 1;
            }
        }

        let ch = raw[pos];
        if ch == '{' {
            if depth >= json::MAX_DEPTH {
                return json::_invalid();
            }
            let start_idx = count;
            tags[count] = json::TAG_OBJ_START;
            count = count + 1;
            pos = json::_skip_ws(raw, pos + 1);
            if pos < n && raw[pos] == '}' {
                pos = pos + 1;
                tags[count] = json::TAG_OBJ_END;
                a[count] = start_idx;
                b[count] = 0;
                a[start_idx] = count;
                b[start_idx] = 0;
                count = count + 1;
                state = json::_STATE_AFTER;
            } else {
                st_kind[depth] = 1;
                st_start[depth] = start_idx;
                st_count[depth] = 0;
                depth = depth + 1;
                state = json::_STATE_KEY;
            }
        } else if ch == '[' {
            if depth >= json::MAX_DEPTH {
                return json::_invalid();
            }
            let start_idx = count;
            tags[count] = json::TAG_ARR_START;
            count = count + 1;
            pos = json::_skip_ws(raw, pos + 1);
            if pos < n && raw[pos] == ']' {
                pos = pos + 1;
                tags[count] = json::TAG_ARR_END;
                a[count] = start_idx;
                b[count] = 0;
                a[start_idx] = count;
                b[start_idx] = 0;
                count = count + 1;
                state = json::_STATE_AFTER;
            } else {
                st_kind[depth] = 0;
                st_start[depth] = start_idx;
                st_count[depth] = 0;
                depth = depth + 1;
                state = json::_STATE_VALUE;
            }
        } else if ch == '"' {
            let sres = json::_scan_string(raw, pos);
            if sres < 0 {
                return json::_invalid();
            }
            let next_pos = sres >> 1;
            let has_esc = sres & 1;
            let str_start = pos + 1;
            let str_len = (next_pos - 1) - str_start;
            tags[count] = json::TAG_STR;
            a[count] = str_start;
            b[count] = (str_len << 1) | has_esc;
            count = count + 1;
            pos = next_pos;
            state = json::_STATE_AFTER;
        } else if ch == 't' {
            if pos + 4 <= n && raw[pos + 1] == 'r' && raw[pos + 2] == 'u' && raw[pos + 3] == 'e' {
                tags[count] = json::TAG_TRUE;
                a[count] = 1;
                b[count] = 0;
                count = count + 1;
                pos = pos + 4;
                state = json::_STATE_AFTER;
            } else {
                return json::_invalid();
            }
        } else if ch == 'f' {
            if pos + 5 <= n && raw[pos + 1] == 'a' && raw[pos + 2] == 'l' && raw[pos + 3] == 's' && raw[
                pos + 4
            ] == 'e' {
                tags[count] = json::TAG_FALSE;
                a[count] = 0;
                b[count] = 0;
                count = count + 1;
                pos = pos + 5;
                state = json::_STATE_AFTER;
            } else {
                return json::_invalid();
            }
        } else if ch == 'n' {
            if pos + 4 <= n && raw[pos + 1] == 'u' && raw[pos + 2] == 'l' && raw[pos + 3] == 'l' {
                tags[count] = json::TAG_NULL;
                a[count] = 0;
                b[count] = 0;
                count = count + 1;
                pos = pos + 4;
                state = json::_STATE_AFTER;
            } else {
                return json::_invalid();
            }
        } else if ch == '-' || (ch >= '0' && ch <= '9') {
            let nres = json::_scan_number(raw, pos, num_out);
            if nres < 0 {
                return json::_invalid();
            }
            let next_pos = nres >> 1;
            let is_int = nres & 1;
            if is_int != 0 {
                tags[count] = json::TAG_INT;
                a[count] = num_out[0];
                b[count] = 0;
            } else {
                tags[count] = json::TAG_FLOAT;
                a[count] = pos;
                b[count] = next_pos - pos;
            }
            count = count + 1;
            pos = next_pos;
            state = json::_STATE_AFTER;
        } else {
            return json::_invalid();
        }
    }
    return json::_invalid();
}

/// Return true if the document parsed cleanly as RFC 8259 JSON.
fn json::is_valid(doc: json::Doc) -> bool {
    return doc.ok;
}

/// Return element count of root array or field count of root object, else 0.
fn json::doc_len(doc: json::Doc) -> i64 {
    if !doc.ok || doc.count == 0 {
        return 0;
    }
    let root_tag = doc.tags[0];
    if root_tag == json::TAG_ARR_START || root_tag == json::TAG_OBJ_START {
        return doc.b[0];
    }
    return 0;
}

fn json::_hex4(raw: str, pos: i64) -> i64 {
    return (ascii_hex_value(raw[pos]) << 12) | (ascii_hex_value(raw[pos + 1]) << 8) | (
        ascii_hex_value(raw[pos + 2]) << 4
    ) | ascii_hex_value(raw[pos + 3]);
}

fn json::_key_equals(raw: str, start: i64, length: i64, has_escape: i64, target: str) -> bool {
    if has_escape == 0 {
        return length == len(target) && str_match_at(raw, target, start);
    }
    var eq = false;
    arena {
        let out = buf(length);
        var used = 0;
        var p = start;
        let end = start + length;
        var valid = true;
        while p < end {
            let c = raw[p];
            if c != '\\' {
                out[used] = c;
                used = used + 1;
                p = p + 1;
            } else {
                let e = raw[p + 1];
                if e == '"' || e == '\\' || e == '/' {
                    out[used] = e;
                    used = used + 1;
                    p = p + 2;
                } else if e == 'b' {
                    out[used] = 8;
                    used = used + 1;
                    p = p + 2;
                } else if e == 'f' {
                    out[used] = 12;
                    used = used + 1;
                    p = p + 2;
                } else if e == 'n' {
                    out[used] = 10;
                    used = used + 1;
                    p = p + 2;
                } else if e == 'r' {
                    out[used] = 13;
                    used = used + 1;
                    p = p + 2;
                } else if e == 't' {
                    out[used] = 9;
                    used = used + 1;
                    p = p + 2;
                } else {
                    var cp = json::_hex4(raw, p + 2);
                    p = p + 6;
                    if cp >= 0xd800 && cp <= 0xdbff {
                        if p + 6 <= end && raw[p] == '\\' && raw[p + 1] == 'u' {
                            let lo = json::_hex4(raw, p + 2);
                            if lo >= 0xdc00 && lo <= 0xdfff {
                                cp = 0x10000 + ((cp - 0xd800) << 10) + (lo - 0xdc00);
                                p = p + 6;
                            } else {
                                valid = false;
                                break;
                            }
                        } else {
                            valid = false;
                            break;
                        }
                    } else if cp >= 0xdc00 && cp <= 0xdfff {
                        valid = false;
                        break;
                    }
                    let enc = utf8_encode(cp);
                    if !enc.ok {
                        valid = false;
                        break;
                    }
                    used = buf_append(out, used, enc.value);
                }
            }
        }
        eq = valid && text(out, used) == target;
    }
    return eq;
}

/// For a root JSON array of objects, look up integer field `key` on element `index`,
/// returning `fallback` if out of bounds, non-object, absent, or non-integer.
fn json::at_get_i64(doc: json::Doc, index: i64, key: str, fallback: i64) -> i64 {
    if !doc.ok || index < 0 || index >= doc.root_len {
        return fallback;
    }
    let obj_idx = doc.root_elems[index];
    if doc.tags[obj_idx] != json::TAG_OBJ_START {
        return fallback;
    }
    let end_idx = doc.a[obj_idx];
    var cur = obj_idx + 1;
    while cur < end_idx {
        let k_start = doc.a[cur];
        let k_meta = doc.b[cur];
        let k_len = k_meta >> 1;
        let k_esc = k_meta & 1;
        let val_idx = cur + 1;
        if json::_key_equals(doc.raw, k_start, k_len, k_esc, key) {
            if doc.tags[val_idx] == json::TAG_INT {
                return doc.a[val_idx];
            }
            return fallback;
        }
        let vtag = doc.tags[val_idx];
        if vtag == json::TAG_ARR_START || vtag == json::TAG_OBJ_START {
            cur = doc.a[val_idx] + 1;
        } else {
            cur = val_idx + 1;
        }
    }
    return fallback;
}
