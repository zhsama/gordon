// Only the direct Linux ELF call site uses this ABI. Match the real
// standard library file beside this compiler and the complete signature.
fn codec_signature(f: i64, file: str, a: i64, b: i64, c: i64, d: i64) -> bool {
    let p = left[f];
    let q = link[p];
    let r = link[q];
    let s = link[r];
    if ty[p] != a || ty[q] != b || ty[r] != c || ty[s] != d || link[s] != 0 {
        return false;
    }
    return std_source(f, file);
}

var json_deps_checked: bool = false;
var json_scan_deps_ok: bool = false;
var json_lookup_sealed: bool = false;

fn codec_check_json(f: i64) {
    if json_deps_checked {
        return;
    }
    json_deps_checked = true;
    json_scan_deps_ok = std_decl_from(D_FN, "ascii_digit", "bytes.gd") && std_decl_from(
        D_FN,
        "ascii_hex_value",
        "bytes.gd"
    ) && std_decl_from(D_FN, "_utf8_step", "utf8.gd") && std_decl_from(
        D_FN,
        "utf8_decode",
        "utf8.gd"
    ) && std_decl_from(D_FN, "str_match_at", "strings.gd");
    if !json_scan_deps_ok || !std_decl_from(D_FN, "int_parse", "lib.gd") {
        return;
    }
    let json_file = location(f) >> 48;
    var doc_decl = 0;
    var doc_ty = 0;
    var elems_field = 0;
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_STRUCT && (location(d) >> 48) == json_file && sizes[val[d]] == 7 && spelling(
            val[d]
        ) == "JsonDoc" {
            let f0 = left[d];
            let f1 = link[f0];
            let f2 = link[f1];
            let f3 = link[f2];
            if f0 != 0 && f1 != 0 && f2 != 0 && f3 != 0 && link[f3] == 0 && ty[f0] == STR && ty[f1] == VEC32 && ty[
                f2
            ] == BOOL && ty[f3] == I64 && spelling(val[f0]) == "raw" && spelling(val[f1]) == "root_elems" && spelling(
                val[f2]
            ) == "ok" && spelling(val[f3]) == "root_len" {
                doc_decl = d;
                doc_ty = val[d];
                elems_field = f1;
                break;
            }
        }
        d = link[d];
    }
    if doc_decl == 0 {
        return;
    }
    // Only accelerate _json_lookup inside std/src/json.gd when no external
    // code can construct a JsonDoc or obtain mutable access to root_elems.
    json_lookup_sealed = true;
    var i = 1;
    while i <= nodes {
        if (location(i) >> 48) != json_file {
            let t = tag[i];
            if (t == E_CALL && binding[i] == doc_decl) || (
                t == E_FIELD && ty[left[i]] == doc_ty && binding[i] == elems_field
            ) || (t == D_EXTERN && ty[i] == doc_ty) {
                json_lookup_sealed = false;
                break;
            }
        }
        i = i + 1;
    }
}

fn codec_kernel(f: i64) -> i64 {
    if scalar_only || sse2_only || tag[f] != D_FN || sizes[val[f]] < 10 || sizes[val[f]] > 18 {
        return 0;
    }
    let name = spelling(val[f]);
    if (ty[f] == I64 && name == "crc32c_buf" && codec_signature(f, "crc32c.gd", BUF, 0, 0, 0)) || (
        ty[f] == I64 && name == "crc32c_str" && codec_signature(f, "crc32c.gd", STR, 0, 0, 0)
    ) {
        return RT_CRC32C;
    }
    if ty[f] == VOID && name == "_sha256_blocks" && codec_signature(
        f,
        "sha256.gd",
        BUF,
        VEC32,
        VEC32,
        0
    ) {
        return RT_SHA256_BLOCKS;
    }
    if ty[f] == VOID && name == "_base64_encode" && codec_signature(f, "base64.gd", BUF, BUF, 0, 0) {
        return RT_B64_ENCODE;
    }
    if ty[f] == I64 && name == "base64_decode_into" && codec_signature(
        f,
        "base64.gd",
        BUF,
        BUF,
        0,
        0
    ) {
        return RT_B64_DECODE;
    }
    if ty[f] == I64 && name == "_json_scan" && codec_signature(f, "json.gd", STR, I64, VEC32, BOOL) {
        codec_check_json(f);
        if json_scan_deps_ok {
            return RT_JSON_PARSE;
        }
        return 0;
    }
    if ty[f] == I64 && name == "_json_lookup" && current_fn != 0 && std_source(
        current_fn,
        "json.gd"
    ) && codec_signature(f, "json.gd", STR, I64, STR, I64) {
        codec_check_json(f);
        if json_lookup_sealed {
            return RT_JSON_AT_GET_I64;
        }
        return 0;
    }
    return 0;
}

fn codec_call(n: i64) {
    let handler = codec_kernel(binding[n]);
    var done = 0;
    if handler != 0 {
        // Carry requests the original Gordon implementation, with all
        // argument registers intact. No argument expression runs twice.
        imm(AX, bit(avx2_limit));
        byte(0xe8);
        runtime_ref(handler);
        done = branch(CC_NO_CARRY, 0);
    }
    call_fn(binding[n], slot[n]);
    resolve(done, offset);
}
