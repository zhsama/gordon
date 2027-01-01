var source: str = "";
var file_arg: i64 = 0;
var cursor: i64 = 0;
var row: i64 = 1;

// Precompute the encoded line base minus its starting byte offset so each
// token only checks line_limit and adds its index.
var line_limit: i64 = 0;
var line_bias: i64 = 0;
var position: i64 = 0;
var token: i64 = 0;
var literal: i64 = 0;
var qualified: bool = false;
const SYMBOL: i64 = 1;
const PREFIX: i64 = 2;

// Kinds at or above LETTER can continue an identifier.
const LETTER: i64 = 3;
const DIGIT: i64 = 4;

// With no leading zero and no overflow, a short identifier's full hash
// uniquely encodes its bytes and length. Keep raw argv and compiler-private
// spellings out of this cache. Zero marks an empty entry.
const WORD_CACHE_SIZE: i64 = 1024;
var recent_hash: vec = vec(WORD_CACHE_SIZE);
var recent_id: vec32 = vec32(WORD_CACHE_SIZE);

var char_kind: buf = buf(256);
var digit_value: buf = buf(256);
var paired: buf = buf(32768);

fn pair_token(first: i64, second: i64, kind: i64) {
    char_kind[first] = PREFIX;
    paired[(first << 8) | second] = kind;
}

fn init_scanner() {
    let single = "(){}[],:;+*%~^";
    var i = 0;
    while i < len(single) {
        char_kind[single[i]] = SYMBOL;
        i = i + 1;
    }
    i = 'a';
    while i <= 'z' {
        char_kind[i] = LETTER;
        char_kind[i - 32] = LETTER;
        i = i + 1;
    }
    char_kind['_'] = LETTER;
    i = 0;
    while i < len(digit_value) {
        digit_value[i] = 255;
        i = i + 1;
    }
    i = 'a';
    while i <= 'f' {
        digit_value[i] = i - 'a' + 10;
        digit_value[i - 32] = digit_value[i];
        i = i + 1;
    }
    i = '0';
    while i <= '9' {
        digit_value[i] = i - '0';
        char_kind[i] = DIGIT;
        i = i + 1;
    }
    pair_token('=', '=', T_EQ);
    pair_token('=', '>', T_FAT_ARROW);
    pair_token('.', '.', T_RANGE);
    pair_token('!', '=', T_NE);
    pair_token('<', '=', T_LE);
    pair_token('>', '=', T_GE);
    pair_token('<', '<', T_SHL);
    pair_token('>', '>', T_SHR);
    pair_token('&', '&', T_AND);
    pair_token('|', '|', T_OR);
    pair_token('-', '>', T_ARROW);
}

fn scan_float(s: str, lo: i64, at: i64) {
    var i = at;
    if s[i] == '.' {
        i = i + 1;
        while i < len(s) && (char_kind[s[i]] == DIGIT || s[i] == '_') {
            i = i + 1;
        }
    }
    if i < len(s) && (s[i] == 'e' || s[i] == 'E') {
        i = i + 1;
        if i < len(s) && (s[i] == '+' || s[i] == '-') {
            i = i + 1;
        }
        while i < len(s) && (char_kind[s[i]] == DIGIT || s[i] == '_') {
            i = i + 1;
        }
    }
    arena {
        literal = decimal_bits(s, lo, i);
    }
    if literal < 0 || (i < len(s) && char_kind[s[i]] == LETTER) {
        fail(position, "invalid floating-point literal");
    }
    if literal == 0x7ff0000000000000 {
        fail(position, "decimal literal exceeds f64 range");
    }
    cursor = i;
    token = T_FLOAT;
}

fn scan_number(s: str, start: i64, first: i64) {
    var i = start;
    var value = first - '0';
    var radix = 10;
    var overflow = false;
    let digits = digit_value;
    if value == 0 && i < len(s) && s[i] == 'x' {
        radix = 16;
        i = i + 1;
        if i == len(s) || digits[s[i]] >= radix {
            fail(position, "invalid integer literal");
        }
    }
    while i < len(s) {
        let c = s[i];
        let d = digits[c];
        if d >= radix {
            if c != '.' && char_kind[c] != LETTER {
                break;
            }
            if c == '_' && i + 1 < len(s) && digits[s[i + 1]] < radix {
                i = i + 1;
                continue;
            }
            if radix == 10 && (
                c == 'e' || c == 'E' || (c == '.' && i + 1 < len(s) && digits[s[i + 1]] < 10)
            ) {
                scan_float(s, start - 1, i);
                return;
            }
            if c == 'u' && i + 3 <= len(s) && s[i + 1] == '6' && s[i + 2] == '4' && (
                i + 3 == len(s) || char_kind[s[i + 3]] < LETTER
            ) {
                if overflow {
                    fail(position, "decimal literal exceeds u64 range");
                }
                cursor = i + 3;
                token = T_UINT;
                literal = value;
                return;
            }
            if c != '.' {
                fail(position, "invalid integer literal");
            }
            break;
        }
        // Keep all 64 bits until the suffix is known. Even an overflowing
        // integer part may still turn out to be a valid floating literal.
        if (value >> 60) != 0 {
            if radix == 16 {
                fail(position, "hexadecimal literal exceeds 64 bits");
            }
            if value < 0 || value > 1844674407370955161 || (value == 1844674407370955161 && d > 5) {
                overflow = true;
            }
        }
        value = value * radix + d;
        i = i + 1;
    }
    cursor = i;
    token = T_NUMBER;
    if radix == 10 && (value < 0 || overflow) {
        if overflow || value != 0x8000000000000000 {
            fail(position, "decimal literal exceeds i64 range");
        }
        token = T_MIN_MAG;
    }
    literal = value;
}

fn escape_byte(c: i64) -> i64 {
    if c == 'n' {
        return '\n';
    }
    if c == 'r' {
        return '\r';
    }
    if c == 't' {
        return '\t';
    }
    if c == '0' {
        return 0;
    }
    if c == '\\' || c == '"' || c == '\'' {
        return c;
    }
    fail(position, "invalid escape sequence");
    return 0;
}

fn scan_literal(quote: i64) {
    let s = source;
    var i = cursor;
    var end = used_bytes;
    let digits = digit_value;
    var out = bytes;
    while i < len(s) {
        var c = s[i];
        if c == quote || c == '\n' || c == '\r' {
            break;
        }
        i = i + 1;
        if c == '\\' {
            if i == len(s) {
                fail(position, "invalid escape sequence");
            }
            c = s[i];
            i = i + 1;
            if c == 'x' {
                if i + 2 > len(s) {
                    fail(position, "invalid escape sequence");
                }
                let a = digits[s[i]];
                let b = digits[s[i + 1]];
                if (a | b) >= 16 {
                    fail(position, "invalid escape sequence");
                }
                c = a * 16 + b;
                i = i + 2;
            } else {
                c = escape_byte(c);
            }
        }
        if end == len(out) {
            if end >= 0xffffffff {
                fail(position, "name pool too large");
            }
            // Allow one decoded byte per remaining source byte, including
            // the current byte. Bound the hint by the column limit.
            var remaining = len(s) - i + 1;
            if remaining > 0xffffff {
                remaining = 0xffffff;
            }
            if end + remaining > 0xffffffff {
                remaining = 0xffffffff - end;
            }
            reserve_spelling(end - used_bytes + remaining);
            out = bytes;
        }
        out[end] = c;
        end = end + 1;
    }
    if i == len(s) || s[i] != quote {
        fail(position, "unterminated literal");
    }
    cursor = i + 1;
    if quote == '\'' {
        if end != used_bytes + 1 {
            fail(position, "character literal must contain one byte");
        }
        token = T_NUMBER;
        literal = bytes[used_bytes];
    } else {
        token = T_STRING;
        literal = new_name(used_bytes, end - used_bytes);
        used_bytes = end;
    }
}

fn comment_end(s: str, start: i64) -> i64 {
    var i = start;
    while i < len(s) {
        let c = s[i];
        if c == '\n' || c == '\r' {
            break;
        }
        i = i + 1;
    }
    return i;
}

fn advance() {
    let s = source;
    let limit = len(s);
    var i = cursor;
    var c = 0;
    let kinds = char_kind;
    var kind = 0;
    while i < limit {
        c = s[i];
        if c == ' ' {
            i = i + 1;
            continue;
        }
        kind = kinds[c];
        if kind != 0 {
            break;
        }
        if c == '\n' || c == '\r' {
            i = i + 1;
            if c == '\r' && i < limit && s[i] == '\n' {
                i = i + 1;
            }
            row = row + 1;
            if row > 0xffffff {
                fail(position, "source line or column exceeds 16777215");
            }
            line_limit = i + 0xffffff;
            line_bias = ((file_arg << 48) | (row << 24)) + 1 - i;
        } else if c == '\t' {
            i = i + 1;
        } else if c == '/' && i + 1 < limit && s[i + 1] == '/' {
            i = comment_end(s, i + 2);
        } else {
            if c == '/' {
                kind = SYMBOL;
            }
            break;
        }
    }
    if i >= line_limit {
        fail(position, "source line or column exceeds 16777215");
    }
    position = line_bias + i;
    if i == limit {
        cursor = i;
        token = 0;
        return;
    }
    i = i + 1;
    if kind == SYMBOL {
        token = c;
        cursor = i;
    } else if kind == LETTER {
        let lo = i - 1;
        qualified = false;
        var h = c;
        while i < limit {
            let ch = s[i];
            if kinds[ch] < LETTER {
                if ch == ':' && i + 2 < limit && s[i + 1] == ':' && kinds[s[i + 2]] == LETTER {
                    qualified = true;
                    h = (h * NAME_RADIX + ':') * NAME_RADIX + ':';
                    i = i + 2;
                    continue;
                }
                break;
            }
            h = h * NAME_RADIX + ch;
            i = i + 1;
        }
        cursor = i;
        let at = h & (WORD_CACHE_SIZE - 1);
        if i - lo <= HASH_SUFFIX_BYTES && recent_hash[at] == h {
            token = recent_id[at];
        } else {
            token = intern_hash(s, lo, i, h);
            if i - lo <= HASH_SUFFIX_BYTES {
                recent_id[at] = token;
                recent_hash[at] = h;
            }
        }
        if file_arg == 0 && token >= USER_NAME {
            let hidden = concat("$", slice(s, lo, i));
            token = intern(hidden, 0, len(hidden), 0);
        }
    } else if kind == DIGIT {
        scan_number(s, i, c);
    } else if kind == PREFIX {
        token = c;
        if i < limit {
            let both = paired[(c << 8) | s[i]];
            if both != 0 {
                token = both;
                i = i + 1;
            }
        }
        cursor = i;
    } else if c == '"' || c == '\'' {
        cursor = i;
        scan_literal(c);
    } else {
        fail(position, "unexpected character");
    }
}

fn take(t: i64) -> bool {
    if token != t {
        return false;
    }
    advance();
    return true;
}

fn expect(t: i64) {
    if token != t {
        let s = buf(1);
        s[0] = t;
        fail(position, concat("expected '", concat(text(s, 1), "'")));
    }
    advance();
}

fn identifier_token(t: i64) -> bool {
    return t >= RESULT_ID || (t >= B_PRINT && t <= B_CHECKED_MUL) || t == B_STR_UINT || t == B_PARSE_UINT || bit_intrinsic(
        t
    );
}

fn identifier() -> i64 {
    if !identifier_token(token) {
        fail(position, "expected an identifier");
    }
    let id = token;
    advance();
    return id;
}

fn unqualified_name() -> i64 {
    if token >= USER_NAME && qualified {
        fail(position, "only top-level names can be qualified");
    }
    return identifier();
}

fn check_local_name(at: i64, name: i64, namespaced: bool) {
    if name < len(aliases) && aliases[name] != 0 {
        fail(at, concat("local name conflicts with import: ", spelling(name)));
    }
    if name >= USER_NAME && namespaced {
        fail(at, "only top-level names can be qualified");
    }
}

fn local_name() -> i64 {
    check_local_name(position, token, qualified);
    return identifier();
}
