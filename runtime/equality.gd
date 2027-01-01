// Keep full-width references and counts without disabling the program-wide
// compact layout of vec. Each slot holds a type ID and two reference words.
fn eq_read(table: vec32, i: i64) -> i64 {
    return table[i] | (table[i + 1] << 32);
}

fn eq_write(table: vec32, i: i64, word: i64) {
    table[i] = word;
    table[i + 1] = word >> 32;
}

// A repeated pair has already compared equal. The type graph is acyclic
// and a mismatch short-circuits the entire comparison, so recording each
// pair on entry cannot expose a pending or failed comparison to a sibling.
fn eq_seen(table: vec32, kind: i64, x: i64, y: i64) -> bool {
    let slots = (len(table) - 2) / 5;
    let used = eq_read(table, 0);
    if used >= slots / 2 {
        return true;
    }
    let mask = slots - 1;
    let hash = (x >> 3) * 1000003 + (y >> 3) * 1000033 + kind;
    var i = 2 + 5 * ((hash ^ (hash >> 17)) & mask);
    while table[i] != 0 {
        if table[i] == kind && eq_read(table, i + 1) == x && eq_read(table, i + 3) == y {
            return true;
        }
        i = i + 5;
        if i == len(table) {
            i = 2;
        }
    }
    table[i] = kind;
    eq_write(table, i + 1, x);
    eq_write(table, i + 3, y);
    eq_write(table, 0, used + 1);
    return false;
}

// A full table skips further descent. Retry with fresh scratch space and
// the same evaluated arguments before accepting any positive result.
fn eq_entry[T](x: T, y: T) -> bool {
    var slots = 64;
    while true {
        arena {
            let table = vec32(2 + 5 * slots);
            let equal = eq_worker(x, y, table);
            if !equal || eq_read(table, 0) < slots / 2 {
                return equal;
            }
        }
        slots = slots * 2;
    }
}
