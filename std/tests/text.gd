fn _hex_roundtrip(original: str) -> str
    requires len(original) <= (I64_MAX - 4135) / 2;
    ensures len(result) == 2 * len(original);
    ghost ensures forall(
        k in 0..len(original),
        _hex_pair(original[k], result[2 * k], result[2 * k + 1])
    );
{
    let encoded = bytes_hex(original);
    let decoded = bytes_unhex(encoded);
    assert(decoded.ok && decoded.value == original);
    return encoded;
}

// Keep the full prefix invariant local. The caller checks only the first and last three pairs.
fn _hex_sequence(size: i64) -> str
    requires 3 <= size && size <= 256;
    ensures len(result) == 2 * size;
    ghost ensures forall(k in 0..3, _hex_pair(k, result[2 * k], result[2 * k + 1]));
    ghost ensures forall(k in size - 3..size, _hex_pair(k, result[2 * k], result[2 * k + 1]));
{
    let all = buf(size);
    var i = 0;
    while i < len(all)
        ghost invariant 0 <= i && i <= len(all);
        ghost invariant forall(k in 0..i, all[k] == k);
        decreases len(all) - i;
    {
        all[i] = i;
        i = i + 1;
    }
    return _hex_roundtrip(text(all, len(all)));
}

fn test_hex_all_bytes() {
    let encoded = _hex_sequence(256);
    assert(len(encoded) == 512);
    assert(str_starts_with(encoded, "000102"));
    assert(str_ends_with(encoded, "fdfeff"));
    let mixed = bytes_unhex("aF00B1");
    assert(mixed.ok && mixed.value == "\xaf\0\xb1");
    assert(bytes_unhex("").ok);
}

fn test_hex_rejects_invalid_pairs() {
    assert(!bytes_unhex("abc").ok);
    assert(!bytes_unhex("0x00").ok);
    assert(!bytes_unhex("10 0").ok);
    let invalid = bytes_unhex("00fg");
    assert(!invalid.ok && invalid.value == "");
}

fn test_buf_append_snapshot() {
    let dst = buf(4);
    dst[0] = '[';
    var used = buf_append(dst, 1, "\0\xff");
    let before = text(dst, used);
    used = buf_append(dst, used, "]");
    assert(buf_append(dst, used, "") == len(dst));
    dst[0] = '(';
    assert(before == "[\0\xff");
    assert(text(dst, used) == "(\0\xff]");
}

fn test_word_boundaries() {
    let spaces = " \t\n\x0b\x0c\r";
    assert(str_word_count(spaces) == 0);
    assert(str_trim(spaces) == "");
    assert(str_word_count("") == 0);
    let data = " \tA\0B\r\n世界!  ";
    let start = str_skip_space(data, 0);
    let end = str_word_end(data, start);
    assert(slice(data, start, end) == "A\0B");
    assert(str_word_count(data) == 2);
    assert(str_count_byte(data, 0) == 1);
    assert(str_trim(data) == "A\0B\r\n世界!");
    assert(str_word_count("a\xc2\xa0b") == 1);
    assert(str_ascii_lower("ÄAZ_9\0") == "Äaz_9\0");
}

fn test_str_find_byte_offsets() {
    let data = "猫ababa\0";
    assert(str_find(data, "aba", 0) == 3);
    assert(str_find(data, "aba", 4) == 5);
    assert(str_find(data, "ba\0", 0) == 6);
    assert(str_find(data, "ba", len(data)) == -1);
    assert(str_find(data, "", len(data)) == len(data));
    assert(str_find("a", "aa", 0) == -1);
    assert(!str_ends_with("ab", "cab"));
    assert(str_starts_with("", "") && str_ends_with("", ""));
}

fn _expect_find_by_marker(s: str, needle: str, start: i64, expected: i64, off: i64)
    requires 0 <= start && start <= expected && len(needle) > 0;
    requires len(needle) <= len(s) - expected;
    requires 0 <= off && off < len(needle);
    ghost requires forall(k in 0..len(needle), s[expected + k] == needle[k]);
    ghost requires forall(p in start..expected, s[p + off] != needle[off]);
{
    assert(str_match_at(s, needle, expected));
    let pos = str_find(s, needle, start);
    ghost assert(pos != -1 && pos <= expected);
    ghost assert(s[pos] == needle[0]);
    ghost assert(s[pos + off] == needle[off]);
    assert(pos == expected);
}

fn _expect_not_found_by_marker(s: str, needle: str, start: i64, off: i64)
    requires 0 <= start && start <= len(s) && len(needle) > 0;
    requires 0 <= off && off < len(needle);
    ghost requires forall(p in start..len(s) - len(needle) + 1, s[p + off] != needle[off]);
{
    if len(needle) > len(s) - start {
        assert(str_find(s, needle, start) == -1);
        return;
    }
    let pos = str_find(s, needle, start);
    let probe = if pos == -1 { start } else { pos };
    let b0 = s[probe];
    let key = needle[off];
    ghost assert(b0 == s[probe] && s[probe + off] != key);
    assert(pos == -1);
}

fn _fill_byte(b: i64, n: i64) -> str
    requires 0 <= b && b <= 255;
    requires 0 <= n && n <= 4096;
    ensures len(result) == n;
    ghost ensures forall(k in 0..n, result[k] == b);
{
    let out = buf(n);
    for i in 0..n
        ghost invariant forall(k in 0..i, out[k] == b);
    {
        out[i] = b;
    }
    return text(out, n);
}

fn _repeat_pair(a: i64, b: i64, pairs: i64) -> str
    requires 0 <= a && a <= 255;
    requires 0 <= b && b <= 255;
    requires 0 <= pairs && pairs <= 512;
    ensures len(result) == pairs + pairs;
    ghost ensures forall(k in 0..len(result), result[k] == (if (k & 1) == 0 { a } else { b }));
{
    let out = buf(pairs + pairs);
    for i in 0..pairs
        ghost invariant forall(k in 0..i + i, out[k] == (if (k & 1) == 0 { a } else { b }));
    {
        out[i + i] = a;
        out[i + i + 1] = b;
    }
    return text(out, pairs + pairs);
}

// Keep the full byte-table invariant local to a parameterized helper so
// feasibility checks stay small while proving every offset in 0..size.
fn _check_all_bytes_find(size: i64)
    requires 4 <= size && size <= 256;
{
    let all = buf(size);
    for i in 0..size
        ghost invariant forall(k in 0..i, all[k] == k);
    {
        all[i] = i;
    }
    let table = text(all, size);
    for b in 0..size {
        let single = slice(table, b, b + 1);
        _expect_find_by_marker(table, single, 0, b, 0);
        _expect_find_by_marker(table, single, b, b, 0);
        _expect_not_found_by_marker(table, single, b + 1, 0);
    }
    let pair_lo = slice(table, 0, 2);
    _expect_find_by_marker(table, pair_lo, 0, 0, 0);
    _expect_not_found_by_marker(table, pair_lo, 1, 0);
    let mid = size / 2 - 1;
    let pair_mid = slice(table, mid, mid + 2);
    _expect_find_by_marker(table, pair_mid, 0, mid, 0);
    _expect_not_found_by_marker(table, pair_mid, mid + 1, 0);
    let pair_hi = slice(table, size - 2, size);
    _expect_find_by_marker(table, pair_hi, 0, size - 2, 0);
    _expect_not_found_by_marker(table, pair_hi, size - 1, 0);
    let quad_lo = slice(table, 0, 4);
    _expect_find_by_marker(table, quad_lo, 0, 0, 0);
    let quad_hi = slice(table, size - 4, size);
    _expect_find_by_marker(table, quad_hi, 0, size - 4, 0);
    _expect_not_found_by_marker(table, quad_hi, size - 3, 0);
}

fn _check_periodic_noncand_find(pairs: i64, pat_pairs: i64)
    requires 1 <= pat_pairs && pat_pairs <= pairs && pairs <= 512;
{
    let pat = concat(_repeat_pair('a', 'b', pat_pairs), "xab");
    let lead = concat("z", _repeat_pair('a', 'b', pairs - pat_pairs + 1));
    let per = concat(lead, pat);
    let expected = len(lead);
    let x_off = pat_pairs + pat_pairs;
    _expect_find_by_marker(per, pat, 0, expected, x_off);
    _expect_find_by_marker(per, pat, expected, expected, x_off);
    _expect_not_found_by_marker(per, pat, expected + 1, x_off);
}

fn _check_repeated_ends_find(lead: i64, pad: i64, tail: i64)
    requires 2 <= pad && pad <= 64;
    requires 0 <= lead && lead <= 512;
    requires 0 <= tail && tail <= 512;
{
    let spaces = concat(_fill_byte(' ', pad), "x    ");
    let padded = concat(_fill_byte(' ', lead), concat(spaces, _fill_byte(' ', tail)));
    _expect_find_by_marker(padded, spaces, 0, lead, pad);
    _expect_not_found_by_marker(padded, spaces, lead + 1, pad);
}

fn _check_multiphase_find(n1: i64, n2: i64)
    requires 0 <= n1 && n1 <= 512;
    requires 0 <= n2 && n2 <= 512;
{
    let pat = "acacacacacacacacacaz";
    let mp = concat(
        _repeat_pair('a', 'b', n1),
        concat(_repeat_pair('a', 'c', n2), concat(pat, "tail"))
    );
    let expected = n1 + n1 + n2 + n2;
    _expect_find_by_marker(mp, pat, 0, expected, 19);
    _expect_not_found_by_marker(mp, pat, expected + 1, 19);
}

fn _expect_not_found_by_next_b(haystack: str, needle: str, next_b: vec, run: i64, used: i64)
    requires 0 < used && used <= len(next_b) && used <= len(haystack);
    requires 1 <= run && run < len(needle) && len(needle) <= len(haystack);
    requires len(haystack) - used < len(needle);
    ghost requires forall(k in 0..len(needle), needle[k] == 'a');
    ghost requires forall(
        k in 0..used,
        k <= next_b[k] && next_b[k] < used && next_b[k] - k <= run && haystack[next_b[k]] == 'b'
    );
{
    let pos = str_find(haystack, needle, 0);
    let probe = if pos == -1 { 0 } else { pos };
    let b_pos = next_b[probe];
    ghost assert(probe <= b_pos && b_pos < used && b_pos - probe <= run);
    let off = b_pos - probe;
    ghost assert(haystack[probe + off] == 'b' && needle[off] == 'a');
    let matched = str_match_at(haystack, needle, probe);
    ghost assert(!matched);
    assert(pos == -1);
}

fn _check_separated_runs_find(run: i64, prefix_len: i64, needle_len: i64)
    requires 1 <= run && run < needle_len && needle_len <= 512;
    requires 0 <= prefix_len && prefix_len <= 4096;
{
    let stride = run + 1;
    let out = buf(prefix_len + needle_len);
    let next_b = vec(prefix_len);
    var used = 0;
    while used + stride <= prefix_len
        invariant 0 <= used && used <= prefix_len;
        ghost invariant forall(
            k in 0..used,
            k <= next_b[k] && next_b[k] < used && next_b[k] - k <= run && out[next_b[k]] == 'b'
        );
        decreases prefix_len - used;
    {
        for j in 0..run
            ghost invariant forall(
                k in 0..used,
                k <= next_b[k] && next_b[k] < used && next_b[k] - k <= run && out[next_b[k]] == 'b'
            );
            ghost invariant forall(k in used..used + j, next_b[k] == used + run);
        {
            out[used + j] = 'a';
            next_b[used + j] = used + run;
        }
        out[used + run] = 'b';
        next_b[used + run] = used + run;
        used = used + stride;
    }
    for j in 0..needle_len
        ghost invariant forall(k in 0..j, out[used + k] == 'a');
        ghost invariant forall(
            k in 0..used,
            k <= next_b[k] && next_b[k] < used && next_b[k] - k <= run && out[next_b[k]] == 'b'
        );
    {
        out[used + j] = 'a';
    }
    let haystack = text(out, used + needle_len);
    let needle = _fill_byte('a', needle_len);
    assert(str_match_at(haystack, needle, used));
    let p0 = str_find(haystack, needle, 0);
    ghost assert(p0 != -1 && p0 <= used);
    if used > 0 {
        let probe = if p0 < used { p0 } else { 0 };
        let b_pos = next_b[probe];
        ghost assert(probe <= b_pos && b_pos < used && b_pos - probe <= run);
        ghost assert(haystack[b_pos] == 'b');
        ghost assert(needle[b_pos - probe] == 'a');
    }
    assert(p0 == used);
    assert(str_find(haystack, needle, used + 1) == -1);
    let longer = _fill_byte('a', needle_len + 1);
    if used > 0 {
        _expect_not_found_by_next_b(haystack, longer, next_b, run, used);
    } else {
        assert(str_find(haystack, longer, 0) == -1);
    }
}

fn test_str_find_arbitrary_bytes_and_utf8() {
    assert(str_find("", "", 0) == 0);
    assert(str_find("", "x", 0) == -1);
    _check_all_bytes_find(256);
    // Valid multi-byte UTF-8, mid-codepoint offsets, and raw invalid bytes.
    let utf8 = "αβ猫🌍\x80\xbf\xff猫🌍";
    _expect_find_by_marker(utf8, "猫", 0, 4, 0);
    _expect_find_by_marker(utf8, "猫", 5, 14, 0);
    _expect_find_by_marker(utf8, "\x80\xbf\xff", 0, 11, 0);
    _expect_find_by_marker(utf8, "\x9f\x8c\x8d", 0, 8, 0);
    _expect_find_by_marker(utf8, "\x9f\x8c\x8d", 9, 18, 0);
    assert(str_starts_with(utf8, "αβ") && str_ends_with(utf8, "猫🌍"));
}

fn test_str_find_adaptive_and_degenerate_patterns() {
    _check_periodic_noncand_find(160, 10);
    _check_repeated_ends_find(140, 16, 100);
    _check_multiphase_find(120, 120);
    _check_separated_runs_find(90, 728, 120);
    let ov = "aaaaaaa";
    for i in 0..5 {
        assert(str_find(ov, "aaa", i) == i);
    }
    assert(str_find(ov, "aaa", 5) == -1);
    assert(str_find(ov, "aaa", len(ov)) == -1);
}
