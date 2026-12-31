// Single-byte punctuation uses its ASCII value. The remaining terminals and
// predefined names share an id space so keyword recognition needs just one lookup.
const T_NUMBER: i64 = 128;
const T_MIN_MAG: i64 = 129;
const T_STRING: i64 = 130;
const T_EQ: i64 = 131;
const T_NE: i64 = 132;
const T_LE: i64 = 133;
const T_GE: i64 = 134;
const T_SHL: i64 = 135;
const T_SHR: i64 = 136;
const T_AND: i64 = 137;
const T_OR: i64 = 138;
const T_ARROW: i64 = 139;
const I64: i64 = 140;
const BOOL: i64 = 141;
const F64: i64 = 142;
const U64: i64 = 143;
const VOID: i64 = 144;
const STR: i64 = 145;
const BUF: i64 = 146;
const VEC: i64 = 147;
const VEC32: i64 = 148;
const VECF: i64 = 149;
const K_FN: i64 = 150;
const K_LET: i64 = 151;
const K_VAR: i64 = 152;
const K_CONST: i64 = 153;
const K_STRUCT: i64 = 154;
const K_IF: i64 = 155;
const K_ELSE: i64 = 156;
const K_WHILE: i64 = 157;
const K_RETURN: i64 = 158;
const K_BREAK: i64 = 159;
const K_CONTINUE: i64 = 160;
const K_TRUE: i64 = 161;
const K_FALSE: i64 = 162;
const K_REQUIRES: i64 = 163;
const K_ENSURES: i64 = 164;
const K_INVARIANT: i64 = 165;
const K_DECREASES: i64 = 166;
const K_ARENA: i64 = 167;
const K_ENUM: i64 = 168;
const K_MATCH: i64 = 169;
const K_FOR: i64 = 170;
const K_IN: i64 = 171;
const K_FORALL: i64 = 172;
const K_EXISTS: i64 = 173;
const K_MODIFIES: i64 = 174;
const K_COUNT_IF: i64 = 175;
const K_GHOST: i64 = 176;
const T_FLOAT: i64 = 177;
const T_RANGE: i64 = 178;
const K_PURE: i64 = 179;
const B_PRINT: i64 = 180;
const B_PRINTLN: i64 = 181;
const B_EPRINT: i64 = 182;
const B_EPRINTLN: i64 = 183;
const B_EXIT: i64 = 184;
const B_PANIC: i64 = 185;
const B_ASSERT: i64 = 186;
const B_ARGC: i64 = 187;
const B_ARG: i64 = 188;
const B_READ: i64 = 189;
const B_STDIN: i64 = 190;
const B_WRITE: i64 = 191;
const B_EXE: i64 = 192;
const B_LEN: i64 = 193;
const B_TEXT: i64 = 194;
const B_SLICE: i64 = 195;
const B_CONCAT: i64 = 196;
const B_STR_INT: i64 = 197;
const B_PARSE: i64 = 198;
const B_SAME_FILE: i64 = 199;
const B_MONOTONIC: i64 = 200;
const B_OLD: i64 = 201;
const B_TO_F64: i64 = 202;
const B_TO_I64: i64 = 203;
const B_F64_BITS: i64 = 204;
const B_F64_FROM_BITS: i64 = 205;
const B_SQRT: i64 = 206;
const B_STR_FLOAT: i64 = 207;
const B_PARSE_FLOAT: i64 = 208;
const B_PERMUTATION: i64 = 209;
const B_ADD_FITS: i64 = 210;
const B_SUB_FITS: i64 = 211;
const B_MUL_FITS: i64 = 212;
const B_CHECKED_ADD: i64 = 213;
const B_CHECKED_SUB: i64 = 214;
const B_CHECKED_MUL: i64 = 215;
const K_FOLD_LEFT: i64 = 216;
const K_EXTERN: i64 = 217;
const T_FAT_ARROW: i64 = 218;
const T_UINT: i64 = 219;
const B_STR_UINT: i64 = 220;
const B_PARSE_UINT: i64 = 221;
const B_COUNT_ONES: i64 = 222;
const B_LEADING_ZEROS: i64 = 223;
const B_TRAILING_ZEROS: i64 = 224;
const B_SWAP_BYTES: i64 = 225;
const B_REVERSE_BITS: i64 = 226;
const B_ROTL: i64 = 227;
const B_ROTR: i64 = 228;
const RESULT_ID: i64 = 255;
const USER_NAME: i64 = 256;

// The radix exceeds every byte, and 269^7 < 2^64.
const NAME_RADIX: i64 = 269;
const HASH_SUFFIX_BYTES: i64 = 7;

var next_name: i64 = 256;
var buckets: vec32 = vec32(1024);
var chains: vec32 = vec32(512);

// Byte offsets and lengths fit in 32 bits; reserve_spelling enforces the cap.
var start_at: vec32 = vec32(512);
var sizes: vec32 = vec32(512);
var hashes: vec = vec(512);
var bytes: buf = buf(4096);
var used_bytes: i64 = 0;
var words: str = "";

fn copy_spelling(out: buf, offset_in_name: i64, id: i64) -> i64 {
    let start = start_at[id];
    let size = sizes[id];
    let data = bytes;
    var i = 0;
    while i < size {
        out[offset_in_name + i] = data[start + i];
        i = i + 1;
    }
    return offset_in_name + size;
}

fn same_spelling(a: i64, b: i64) -> bool {
    let size = sizes[a];
    if size != sizes[b] {
        return false;
    }
    return equal_bytes(start_at[a], start_at[b], size);
}

fn equal_bytes(x: i64, y: i64, size: i64) -> bool {
    let data = bytes;
    var i = 0;
    while i < size {
        if data[x + i] != data[y + i] {
            return false;
        }
        i = i + 1;
    }
    return true;
}

// The byte pool is append-only. Only consumers requiring immutable strings
// need a snapshot, which specialization can invalidate by adding names.
fn name_bytes() -> str {
    if len(words) != used_bytes {
        words = text(bytes, used_bytes);
    }
    return words;
}

fn spelling(id: i64) -> str {
    return slice(name_bytes(), start_at[id], start_at[id] + sizes[id]);
}

fn rehash() {
    let larger = vec32(len(buckets) * 4);
    var bucket = 0;
    while bucket < len(buckets) {
        var i = buckets[bucket];
        while i != 0 {
            let rest = chains[i];
            let h = hashes[i] & (len(larger) - 1);
            chains[i] = larger[h];
            larger[h] = i;
            i = rest;
        }
        bucket = bucket + 1;
    }
    buckets = larger;
}

fn new_name(lo: i64, size: i64) -> i64 {
    let id = next_name;
    if id > 0xffffffff {
        fail(position, "too many interned names");
    }
    // Once the tree is large, skip two growth steps in the name and byte
    // tables. The arena retains each copied block until compiler exit.
    if id == len(sizes) {
        var capacity = id * 2;
        if capacity < 16384 {
            capacity = 16384;
        }
        if len(tag) >= 262144 && capacity < 65536 {
            capacity = 65536;
        }
        start_at = resize_ids(start_at, id, capacity);
        sizes = resize_ids(sizes, id, capacity);
        hashes = resize(hashes, id, capacity);
        chains = resize_ids(chains, id, capacity);
    }
    next_name = id + 1;
    start_at[id] = lo;
    sizes[id] = size;
    return id;
}

fn intern(s: str, lo: i64, hi: i64, fixed: i64) -> i64 {
    var h = 0;
    var i = lo;
    while i < hi {
        h = h * NAME_RADIX + s[i];
        i = i + 1;
    }
    // Each predefined spelling is registered once, before any source is scanned.
    if fixed != 0 {
        return record_name(s, lo, hi, fixed, h);
    }
    return intern_hash(s, lo, hi, h);
}

fn intern_hash(s: str, lo: i64, hi: i64, h: i64) -> i64 {
    let size = hi - lo;
    let bucket = h & (len(buckets) - 1);
    var id = buckets[bucket];
    while id != 0 {
        if hashes[id] == h && sizes[id] == size {
            if size <= HASH_SUFFIX_BYTES {
                return id;
            }
            // Equal prefixes cancel modulo 2^64. The remaining suffix
            // fits exactly in the hash, even for raw --entry bytes.
            let end = hi - HASH_SUFFIX_BYTES;
            let from = start_at[id] - lo;
            var i = lo;
            while i < end && bytes[from + i] == s[i] {
                i = i + 1;
            }
            if i == end {
                return id;
            }
        }
        id = chains[id];
    }
    return record_name(s, lo, hi, 0, h);
}

fn reserve_spelling(size: i64) {
    let end = used_bytes + size;
    if end > 0xffffffff {
        fail(position, "name pool too large");
    }
    if end > len(bytes) {
        var capacity = len(bytes) + end;
        if capacity < 131072 {
            capacity = 131072;
        }
        if len(tag) >= 131072 && capacity < 262144 {
            capacity = 262144;
        }
        if len(tag) >= 262144 && capacity < 524288 {
            capacity = 524288;
        }
        // Keep len(bytes) within 32 bits so scan_literal hits the cap at end == len(out).
        if capacity > 0xffffffff {
            capacity = 0xffffffff;
        }
        bytes = resize_buf(bytes, capacity);
    }
}

fn finish_spelling(size: i64, fixed: i64, h: i64) -> i64 {
    let bucket = h & (len(buckets) - 1);
    var id = fixed;
    if id == 0 {
        id = new_name(used_bytes, size);
    } else {
        start_at[id] = used_bytes;
        sizes[id] = size;
    }
    used_bytes = used_bytes + size;
    hashes[id] = h;
    chains[id] = buckets[bucket];
    buckets[bucket] = id;
    if next_name > len(buckets) {
        rehash();
    }
    return id;
}

fn record_name(s: str, lo: i64, hi: i64, fixed: i64, h: i64) -> i64 {
    let size = hi - lo;
    reserve_spelling(size);
    let out = bytes;
    let base = used_bytes - lo;
    var i = lo;
    while i < hi {
        out[base + i] = s[i];
        i = i + 1;
    }
    return finish_spelling(size, fixed, h);
}

// Generic labels are composed in the unused tail. Commit only a new spelling,
// leaving the immutable prefix and any existing snapshot intact on a hit.
fn intern_spelling(size: i64) -> i64 {
    let end = used_bytes + size;
    var i = used_bytes;
    var h = 0;
    while i < end {
        h = h * NAME_RADIX + bytes[i];
        i = i + 1;
    }
    var id = buckets[h & (len(buckets) - 1)];
    while id != 0 {
        if hashes[id] == h && sizes[id] == size && equal_bytes(start_at[id], used_bytes, size) {
            return id;
        }
        id = chains[id];
    }
    return finish_spelling(size, 0, h);
}

fn keyword(s: str, id: i64) {
    intern(s, 0, len(s), id);
}

fn init_names() {
    init_scanner();
    init_precedence();
    keyword("i64", I64);
    keyword("u64", U64);
    keyword("bool", BOOL);
    keyword("f64", F64);
    keyword("void", VOID);
    keyword("str", STR);
    keyword("buf", BUF);
    keyword("vec", VEC);
    keyword("vec32", VEC32);
    keyword("vecf", VECF);
    keyword("fn", K_FN);
    keyword("pure", K_PURE);
    keyword("extern", K_EXTERN);
    keyword("let", K_LET);
    keyword("var", K_VAR);
    keyword("const", K_CONST);
    keyword("struct", K_STRUCT);
    keyword("if", K_IF);
    keyword("else", K_ELSE);
    keyword("while", K_WHILE);
    keyword("return", K_RETURN);
    keyword("break", K_BREAK);
    keyword("continue", K_CONTINUE);
    keyword("true", K_TRUE);
    keyword("false", K_FALSE);
    keyword("requires", K_REQUIRES);
    keyword("ensures", K_ENSURES);
    keyword("invariant", K_INVARIANT);
    keyword("decreases", K_DECREASES);
    keyword("arena", K_ARENA);
    keyword("enum", K_ENUM);
    keyword("match", K_MATCH);
    keyword("for", K_FOR);
    keyword("in", K_IN);
    keyword("forall", K_FORALL);
    keyword("exists", K_EXISTS);
    keyword("count_if", K_COUNT_IF);
    keyword("fold_left", K_FOLD_LEFT);
    keyword("modifies", K_MODIFIES);
    keyword("ghost", K_GHOST);
    keyword("print", B_PRINT);
    keyword("println", B_PRINTLN);
    keyword("eprint", B_EPRINT);
    keyword("eprintln", B_EPRINTLN);
    keyword("exit", B_EXIT);
    keyword("panic", B_PANIC);
    keyword("assert", B_ASSERT);
    keyword("argc", B_ARGC);
    keyword("arg", B_ARG);
    keyword("read_file", B_READ);
    keyword("read_stdin", B_STDIN);
    keyword("write_file", B_WRITE);
    keyword("write_exe", B_EXE);
    keyword("len", B_LEN);
    keyword("text", B_TEXT);
    keyword("slice", B_SLICE);
    keyword("concat", B_CONCAT);
    keyword("str_int", B_STR_INT);
    keyword("str_uint", B_STR_UINT);
    keyword("parse_uint", B_PARSE_UINT);
    keyword("count_ones", B_COUNT_ONES);
    keyword("leading_zeros", B_LEADING_ZEROS);
    keyword("trailing_zeros", B_TRAILING_ZEROS);
    keyword("swap_bytes", B_SWAP_BYTES);
    keyword("reverse_bits", B_REVERSE_BITS);
    keyword("rotl", B_ROTL);
    keyword("rotr", B_ROTR);
    keyword("parse_int", B_PARSE);
    keyword("same_file", B_SAME_FILE);
    keyword("monotonic_ns", B_MONOTONIC);
    keyword("old", B_OLD);
    keyword("to_f64", B_TO_F64);
    keyword("to_i64", B_TO_I64);
    keyword("f64_bits", B_F64_BITS);
    keyword("f64_from_bits", B_F64_FROM_BITS);
    keyword("sqrt", B_SQRT);
    keyword("str_float", B_STR_FLOAT);
    keyword("parse_float", B_PARSE_FLOAT);
    keyword("permutation", B_PERMUTATION);
    keyword("add_fits", B_ADD_FITS);
    keyword("sub_fits", B_SUB_FITS);
    keyword("mul_fits", B_MUL_FITS);
    keyword("checked_add", B_CHECKED_ADD);
    keyword("checked_sub", B_CHECKED_SUB);
    keyword("checked_mul", B_CHECKED_MUL);
    keyword("result", RESULT_ID);
    use_name = intern("use", 0, 3, 0);
    as_name = intern("as", 0, 2, 0);
}
