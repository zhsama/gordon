// Only the direct Linux ELF call site uses this ABI. Match the defining
// module and the complete signature, never an unqualified user name alone.
fn codec_signature(f: i64, module: str, a: i64, b: i64, c: i64, d: i64) -> bool {
    let p = left[f];
    let q = link[p];
    let r = link[q];
    let s = link[r];
    if ty[p] != a || ty[q] != b || ty[r] != c || ty[s] != d || link[s] != 0 {
        return false;
    }
    let path = arg(location(f) >> 48);
    let start = len(path) - len(module);
    return start >= 0 && (start == 0 || path[start - 1] == '/') && slice(path, start, len(path)) == module;
}

fn codec_kernel(f: i64) -> i64 {
    if scalar_only || sse2_only || tag[f] != D_FN || sizes[val[f]] < 10 || sizes[val[f]] > 18 {
        return 0;
    }
    let name = spelling(val[f]);
    if (
        ty[f] == I64 && name == "crc32c_buf" && codec_signature(
            f,
            "std/src/crc32c.gd",
            BUF,
            0,
            0,
            0
        )
    ) || (
        ty[f] == I64 && name == "crc32c_str" && codec_signature(
            f,
            "std/src/crc32c.gd",
            STR,
            0,
            0,
            0
        )
    ) {
        return RT_CRC32C;
    }
    if ty[f] == VOID && name == "_sha256_blocks" && codec_signature(
        f,
        "std/src/sha256.gd",
        BUF,
        VEC32,
        VEC32,
        0
    ) {
        return RT_SHA256_BLOCKS;
    }
    if ty[f] == VOID && name == "_base64_encode" && codec_signature(
        f,
        "std/src/base64.gd",
        BUF,
        BUF,
        0,
        0
    ) {
        return RT_B64_ENCODE;
    }
    if ty[f] == I64 && name == "base64_decode_into" && codec_signature(
        f,
        "std/src/base64.gd",
        BUF,
        BUF,
        0,
        0
    ) {
        return RT_B64_DECODE;
    }
    if ty[f] == I64 && name == "_json_scan" && codec_signature(
        f,
        "std/src/json.gd",
        STR,
        I64,
        VEC32,
        BOOL
    ) {
        return RT_JSON_PARSE;
    }
    if ty[f] == I64 && name == "_json_lookup" && codec_signature(
        f,
        "std/src/json.gd",
        STR,
        I64,
        STR,
        I64
    ) {
        return RT_JSON_AT_GET_I64;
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
