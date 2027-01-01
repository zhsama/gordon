/// Return the first non-space byte offset at or after start, or len(s).
fn str_skip_space(s: str, start: i64) -> i64
    requires start >= 0 && start <= len(s);
    ensures result >= start && result <= len(s);
    ghost ensures forall(k in start..result, ascii_space(s[k]));
    ghost ensures result == len(s) || !ascii_space(s[result]);
{
    var i = start;
    while i < len(s) && ascii_space(s[i])
        invariant i >= start && i <= len(s);
        ghost invariant forall(k in start..i, ascii_space(s[k]));
        decreases len(s) - i;
    {
        i = i + 1;
    }
    return i;
}

/// Return the first ASCII whitespace offset at or after start, or len(s).
fn str_word_end(s: str, start: i64) -> i64
    requires start >= 0 && start <= len(s);
    ensures result >= start && result <= len(s);
    ghost ensures forall(k in start..result, !ascii_space(s[k]));
    ghost ensures result == len(s) || ascii_space(s[result]);
{
    var i = start;
    while i < len(s) && !ascii_space(s[i])
        invariant i >= start && i <= len(s);
        ghost invariant forall(k in start..i, !ascii_space(s[k]));
        decreases len(s) - i;
    {
        i = i + 1;
    }
    return i;
}

/// Count runs of bytes separated by ASCII whitespace.
fn str_word_count(s: str) -> i64
    ensures result >= 0 && result <= len(s) - len(s) / 2;
    ghost ensures result == count_if(
        k in 0..len(s),
        (k == 0 || ascii_space(s[k - 1])) && !ascii_space(s[k])
    );
{
    var count = 0;
    var was_space = true;
    for i in 0..len(s)
        ghost invariant was_space == (i == 0 || ascii_space(s[i - 1]));
        ghost invariant count >= 0 && count <= i - i / 2;
        ghost invariant !was_space || count <= i / 2;
        ghost invariant count == count_if(
            k in 0..i,
            (k == 0 || ascii_space(s[k - 1])) && !ascii_space(s[k])
        );
    {
        let b = s[i];
        let space = ascii_space(b);
        if was_space && !space {
            count = count + 1;
        }
        was_space = space;
    }
    return count;
}

// Both copying operations reserve space for the length word, alignment,
// block header and page rounding in the runtime allocator.
/// Remove leading and trailing ASCII whitespace.
fn str_trim(s: str) -> str
    requires len(s) <= I64_MAX - 4135;
    ensures len(result) <= len(s);
    ghost ensures len(result) == 0 || !ascii_space(result[0]);
    ghost ensures len(result) == 0 || !ascii_space(result[len(result) - 1]);
    ghost ensures len(s) == 0 || ascii_space(s[0]) || ascii_space(s[len(s) - 1]) || (
        len(result) == len(s) && forall(k in 0..len(s), s[k] == result[k])
    );
    ghost ensures (len(result) == 0) == forall(k in 0..len(s), ascii_space(s[k]));
    ghost ensures len(result) == 0 || exists(
        start in 0..len(s),
        len(result) <= len(s) - start && forall(k in 0..start, ascii_space(s[k])) && forall(
            k in start + len(result)..len(s),
            ascii_space(s[k])
        ) && forall(k in 0..len(result), result[k] == s[start + k])
    );
{
    let lo = str_skip_space(s, 0);
    var hi = len(s);
    while hi > lo && ascii_space(s[hi - 1])
        invariant lo <= hi && hi <= len(s);
        ghost invariant forall(k in hi..len(s), ascii_space(s[k]));
        decreases hi - lo;
    {
        hi = hi - 1;
    }
    return slice(s, lo, hi);
}

/// Lowercase ASCII letters without changing any other bytes.
fn str_ascii_lower(s: str) -> str
    requires len(s) <= I64_MAX - 4135;
    ensures len(result) == len(s);
    ghost ensures forall(
        k in 0..len(s),
        (
            (s[k] >= 'A' && s[k] <= 'Z' && result[k] == s[k] + 32) || (
                (s[k] < 'A' || s[k] > 'Z') && result[k] == s[k]
            )
        )
    );
{
    let out = buf(len(s));
    for i in 0..len(s)
        ghost invariant forall(
            k in 0..i,
            (
                (s[k] >= 'A' && s[k] <= 'Z' && out[k] == s[k] + 32) || (
                    (s[k] < 'A' || s[k] > 'Z') && out[k] == s[k]
                )
            )
        );
    {
        out[i] = ascii_lower(s[i]);
    }
    return text(out, len(out));
}

/// Count occurrences of one byte, including zero.
fn str_count_byte(s: str, b: i64) -> i64
    requires b >= 0 && b <= 255;
    ensures result >= 0 && result <= len(s);
    ensures result == count_if(k in 0..len(s), s[k] == b);
{
    return count_if(i in 0..len(s), s[i] == b);
}

/// Test for a complete byte-for-byte match at start.
fn str_match_at(s: str, needle: str, start: i64) -> bool
    requires start >= 0 && start <= len(s);
    ensures !result || len(needle) <= len(s) - start;
    ensures len(needle) != 0 || result;
    ghost ensures result == (
        len(needle) <= len(s) - start && forall(k in 0..len(needle), s[start + k] == needle[k])
    );
{
    if len(needle) > len(s) - start {
        return false;
    }
    for i in 0..len(needle)
        ghost invariant forall(k in 0..i, s[start + k] == needle[k]);
    {
        if s[start + i] != needle[i] {
            return false;
        }
    }
    return true;
}

/// Test whether s begins with prefix. The empty prefix always matches.
fn str_starts_with(s: str, prefix: str) -> bool
    ensures !result || len(prefix) <= len(s);
    ensures len(prefix) != 0 || result;
    ghost ensures result == (
        len(prefix) <= len(s) && forall(k in 0..len(prefix), s[k] == prefix[k])
    );
{
    return str_match_at(s, prefix, 0);
}

/// Test whether s ends with suffix. The empty suffix always matches.
fn str_ends_with(s: str, suffix: str) -> bool
    ensures !result || len(suffix) <= len(s);
    ensures len(suffix) != 0 || result;
    ghost ensures result == (
        len(suffix) <= len(s) && forall(
            k in 0..len(suffix),
            s[len(s) - len(suffix) + k] == suffix[k]
        )
    );
{
    return len(suffix) <= len(s) && str_match_at(s, suffix, len(s) - len(suffix));
}

fn _str_find_byte(s: str, b: i64, start: i64) -> i64
    ghost requires 0 <= start && start <= len(s);
    ghost ensures result == -1 || (start <= result && result < len(s));
    ghost ensures result == -1 || s[result] == b;
    ghost ensures forall(p in start..len(s), (result != -1 && p >= result) || s[p] != b);
{
    for i in start..len(s)
        ghost invariant forall(p in start..i, s[p] != b);
    {
        if s[i] == b {
            return i;
        }
    }
    return -1;
}

fn _str_find_pair(s: str, first: i64, probe: i64, key: i64, lo: i64, hi: i64) -> i64
    ghost requires 0 <= lo && lo <= hi && hi <= len(s);
    ghost requires 0 <= probe && probe <= len(s) - hi;
    ghost ensures result == -1 || (lo <= result && result < hi);
    ghost ensures result == -1 || (s[result] == first && s[result + probe] == key);
    ghost ensures forall(
        p in lo..hi,
        (result != -1 && p >= result) || s[p] != first || s[p + probe] != key
    );
{
    for i in lo..hi
        ghost invariant forall(p in lo..i, s[p] != first || s[p + probe] != key);
    {
        if s[i] == first && s[i + probe] == key {
            return i;
        }
    }
    return -1;
}

// A late mismatch can recur at every period even when changing the sampled
// probe would give the same hit count. Check that byte before rescanning.
fn _str_mismatch_at(s: str, needle: str, start: i64, guard: i64) -> i64
    ghost requires 0 <= start && len(needle) <= len(s) - start;
    ghost requires 0 <= guard && guard < len(needle);
    ghost ensures 0 <= result && result <= len(needle);
    ghost ensures (result == len(needle)) == forall(k in 0..len(needle), s[start + k] == needle[k]);
    ghost ensures result == len(needle) || s[start + result] != needle[result];
{
    if s[start + guard] != needle[guard] {
        return guard;
    }
    for i in 0..len(needle)
        ghost invariant forall(k in 0..i, s[start + k] == needle[k]);
    {
        if s[start + i] != needle[i] {
            return i;
        }
    }
    return len(needle);
}

fn _str_sample_hits(s: str, needle: str, off: i64, lo: i64, hi: i64, cap: i64) -> i64
    ghost requires len(needle) > 0 && len(needle) <= len(s);
    ghost requires 0 <= off && off < len(needle);
    ghost requires 0 <= lo && lo <= hi && hi <= len(s) - len(needle) + 1;
    ghost requires 0 <= cap && cap <= 128;
    ghost ensures 0 <= result && result <= cap;
{
    if cap == 0 {
        return 0;
    }
    let first = needle[0];
    let key = needle[off];
    let hit = _str_find_pair(s, first, off, key, lo, hi);
    if hit < 0 {
        return 0;
    }
    var hits = 1;
    for i in hit + 1..hi
        ghost invariant 1 <= hits && hits <= cap;
    {
        if hits >= cap {
            break;
        }
        if s[i] == first && s[i + off] == key {
            hits = hits + 1;
        }
    }
    return hits;
}

fn _str_probe_score(s: str, needle: str, off: i64, near: i64, mid: i64, limit: i64, cap: i64) -> i64
    ghost requires len(needle) > 0 && len(needle) <= len(s);
    ghost requires limit == len(s) - len(needle) + 1;
    ghost requires 0 <= off && off < len(needle);
    ghost requires 0 <= near && near <= limit - 64;
    ghost requires 0 <= mid && mid <= limit - 64;
    ghost requires 0 <= cap && cap <= 128;
    ghost ensures 0 <= result && result <= cap;
{
    let h = _str_sample_hits(s, needle, off, near, near + 64, cap);
    if h >= cap {
        return cap;
    }
    return h + _str_sample_hits(s, needle, off, mid, mid + 64, cap - h);
}

// Compare candidate probe offsets against the current probe over a nearby and
// a distant 64-byte sample. The sample only chooses an offset; the caller still
// verifies every candidate byte-for-byte.
fn _str_find_probe(
    s: str,
    needle: str,
    pos: i64,
    limit: i64,
    current: i64,
    mis: i64,
    budget: i64
) -> i64
    ghost requires len(needle) >= 3 && len(needle) <= len(s);
    ghost requires limit == len(s) - len(needle) + 1;
    ghost requires 0 <= pos && pos < limit && len(needle) <= len(s) - pos;
    ghost requires 0 <= current && current < len(needle);
    ghost requires 0 <= mis && mis < len(needle);
    ghost requires budget >= 1;
    ghost ensures 0 <= result && result < len(needle);
{
    if limit - pos < 65 {
        return current;
    }
    let first = needle[0];
    let near = pos + 1;
    let rem = limit - near;
    let mid = near + ((rem - 64) >> 1);
    var best = current;
    var best_hits = _str_probe_score(s, needle, current, near, mid, limit, 128);
    if best_hits == 0 {
        return best;
    }
    if mis != current {
        let h = _str_probe_score(s, needle, mis, near, mid, limit, best_hits);
        if h < best_hits {
            best = mis;
            best_hits = h;
            if best_hits == 0 {
                return best;
            }
        }
    }
    var tried = 0;
    let end_j = if len(needle) < budget { len(needle) } else { budget };
    ghost assert(end_j <= len(needle));
    for j in 1..end_j
        ghost invariant 0 <= best && best < len(needle);
        ghost invariant 0 < best_hits && best_hits <= 128;
    {
        if tried >= 4 {
            break;
        }
        if j != current && j != mis && s[pos + j] != needle[j] && (needle[j] != first || j >= 64) {
            let h = _str_probe_score(s, needle, j, near, mid, limit, best_hits);
            if h < best_hits {
                best = j;
                best_hits = h;
                if best_hits == 0 {
                    return best;
                }
            }
            tried = tried + 1;
        }
    }
    return best;
}

fn _str_can_skip_mismatch(s: str, needle: str, end: i64, next_pos: i64, mis: i64, sb: i64) -> bool
    ghost requires len(needle) > 0 && len(needle) <= len(s);
    ghost requires 1 <= mis && mis < len(needle);
    ghost requires mis <= end && end < len(s) && s[end] == sb;
    ghost requires end - mis + 1 <= next_pos && next_pos <= end + 1 && next_pos <= len(s) - len(
        needle
    ) + 1;
    ghost ensures !result || forall(
        p in end - mis + 1..next_pos,
        exists(k in 0..len(needle), len(needle) > len(s) - p || s[p + k] != needle[k])
    );
{
    if mis < 3 || needle[0] == sb || needle[mis - 1] == sb {
        return false;
    }
    for i in 0..mis
        ghost invariant forall(
            p in end - i + 1..next_pos,
            exists(k in 0..len(needle), len(needle) > len(s) - p || s[p + k] != needle[k])
        );
    {
        if needle[i] == sb {
            return false;
        }
    }
    return true;
}

/// Find the first match at or after start, or -1. An empty needle matches at start.
fn str_find(s: str, needle: str, start: i64) -> i64
    requires start >= 0 && start <= len(s);
    ensures result == -1 || (result >= start && result <= len(s) - len(needle));
    ensures len(needle) != 0 || result == start;
    ghost ensures result == -1 || forall(k in 0..len(needle), s[result + k] == needle[k]);
    ghost ensures len(needle) == 0 || forall(
        p in start..len(s) - len(needle) + 1,
        (result != -1 && p >= result) || len(needle) > len(s) - p || !forall(
            k in 0..len(needle),
            s[p + k] == needle[k]
        )
    );
{
    if len(needle) == 0 {
        return start;
    }
    if len(needle) > len(s) - start {
        return -1;
    }
    let first = needle[0];
    let last = len(needle) - 1;
    if last == 0 {
        return _str_find_byte(s, first, start);
    }
    if last == 1 {
        return _str_find_pair(s, first, 1, needle[1], start, len(s) - 1);
    }
    let limit = len(s) - len(needle) + 1;
    var bad = 0;
    if s[start] == first && s[start + last] == needle[last] {
        if _str_mismatch_at(s, needle, start, 0) == len(needle) {
            return start;
        }
        bad = 1;
    }
    var pos = start + 1;
    var probe = last;
    var guard = 0;
    var last_fp = start;
    var next_probe = start;
    var backoff = 64;
    while pos < limit
        ghost invariant start <= pos && pos <= limit;
        ghost invariant 0 <= probe && probe < len(needle);
        ghost invariant 0 <= guard && guard < len(needle);
        ghost invariant start <= last_fp && last_fp <= pos;
        ghost invariant backoff >= 64;
        ghost invariant forall(
            p in start..pos,
            exists(k in 0..len(needle), len(needle) > len(s) - p || s[p + k] != needle[k])
        );
        decreases I64_MAX - pos;
    {
        let key = needle[probe];
        ghost assert(needle[0] == first && needle[probe] == key);
        let hit = _str_find_pair(s, first, probe, key, pos, limit);
        if hit < 0 {
            return -1;
        }
        let mis = _str_mismatch_at(s, needle, hit, guard);
        if mis == len(needle) {
            return hit;
        }
        ghost assert(
            forall(
                p in start..hit + 1,
                exists(k in 0..len(needle), len(needle) > len(s) - p || s[p + k] != needle[k])
            )
        );
        if hit - last_fp < 32 || hit - last_fp - mis <= mis {
            if bad < 2 {
                bad = bad + 1;
            }
        } else {
            bad = 0;
        }
        last_fp = hit;
        if (bad >= 2 || mis >= 64) && hit >= next_probe {
            probe = _str_find_probe(s, needle, hit, limit, probe, mis, backoff);
            bad = 0;
            if limit - hit > backoff {
                next_probe = hit + backoff;
            } else {
                next_probe = limit;
            }
            if backoff <= limit - backoff {
                backoff = backoff + backoff;
            }
            pos = hit + 1;
        } else if bad >= 2 && mis > 0 && mis != guard {
            let end = hit + mis;
            let sb = s[end];
            let next_pos = if limit - hit > mis { end + 1 } else { limit };
            ghost assert(end - mis == hit);
            ghost assert(end - mis + 1 <= next_pos);
            ghost assert(next_pos <= end + 1);
            ghost assert(next_pos <= limit);
            if _str_can_skip_mismatch(s, needle, end, next_pos, mis, sb) {
                pos = next_pos;
            } else {
                pos = hit + 1;
            }
        } else {
            pos = hit + 1;
        }
        // An early miss at a different phase must not displace the guard.
        // A rejection by the guard itself never needs a second prefix scan.
        if mis >= 64 {
            guard = mis;
        }
    }
    return -1;
}
