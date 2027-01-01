fn _b64_input(s: str) -> buf {
    let b = buf(len(s));
    buf_append(b, 0, s);
    return b;
}

fn _check_b64(raw: str, encoded: str) {
    assert(base64_encode_str(raw) == encoded);
    let decoded = base64_decode_buf(_b64_input(encoded));
    assert(decoded.ok && text(decoded.data, len(decoded.data)) == raw);
}

fn test_base64_rfc4648() {
    _check_b64("", "");
    _check_b64("f", "Zg==");
    _check_b64("fo", "Zm8=");
    _check_b64("foo", "Zm9v");
    _check_b64("foob", "Zm9vYg==");
    _check_b64("fooba", "Zm9vYmE=");
    _check_b64("foobar", "Zm9vYmFy");
    _check_b64("\xfb\xff\0", "+/8A");
}

fn _bad_b64(s: str) {
    let b = _b64_input(s);
    let decoded = base64_decode_buf(b);
    assert(!decoded.ok && len(decoded.data) == 0);
    assert(base64_decode_into(b, buf(len(s))) == -1);
}

fn test_base64_reject_noncanonical() {
    _bad_b64("abc");
    _bad_b64("AB==");
    _bad_b64("AAB=");
    _bad_b64("AAAAAB==");
    _bad_b64("AA=A");
    _bad_b64("AA==AAAA");
    _bad_b64("AA\nA");
    _bad_b64("A-__");
    _bad_b64("====");
    _bad_b64("AAA\xff");
    let raw = buf(128);
    let enc = base64_encode_buf(raw);
    for i in 0..len(enc) - 1 {
        let saved = enc[i];
        enc[i] = if i % 2 == 0 { 0xc1 } else { '=' };
        assert(base64_decode_into(enc, raw) == -1);
        enc[i] = saved;
    }
    enc[len(enc) - 2] = 'B';
    assert(base64_decode_into(enc, raw) == -1);
}

fn test_base64_decode_capacity_and_tails() {
    for size in 0..260 {
        arena {
            let raw = buf(size);
            for i in 0..size {
                raw[i] = (i * 173 + 37) & 255;
            }
            let enc = base64_encode_buf(raw);
            let snapshot = text(enc, len(enc));
            if size > 0 {
                assert(base64_decode_into(enc, buf(size - 1)) == -1);
            }
            let dst = buf(size + 1);
            dst[size] = 37;
            assert(base64_decode_into(enc, dst) == size && dst[size] == 37);
            assert(text(dst, size) == text(raw, size));
            assert(text(enc, len(enc)) == snapshot);
        }
    }
}
