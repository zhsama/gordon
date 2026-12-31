struct Split { left_end: i64, right_start: i64 }

/// Split [lo, hi) at the first separator. A missing separator gives (hi, hi).
fn split_once(data: str, separator: i64, lo: i64, hi: i64) -> Split
    requires separator >= 0 && separator <= 255;
    requires 0 <= lo && lo <= hi && hi <= len(data);
    decreases hi - lo;
    ensures lo <= result.left_end && result.left_end <= result.right_start && result.right_start <= hi;
    ensures result.left_end == hi || data[result.left_end] == separator;
    ensures result.left_end == hi || result.right_start == result.left_end + 1;
    ensures forall(i in lo..result.left_end, data[i] != separator);
{
    if lo == hi {
        return Split(hi, hi);
    }

    // Halving the range keeps the total cost of runtime prefix checks linear.
    let mid = lo + (hi - lo) / 2;
    if exists(i in lo..mid, data[i] == separator) {
        return split_once(data, separator, lo, mid);
    }
    if data[mid] == separator {
        return Split(mid, mid + 1);
    }
    return split_once(data, separator, mid + 1, hi);
}
