/// Each stack owns two independent arrays. The active prefix ends at size[0].
struct Stack { data: vec, size: vec }

fn empty(capacity: i64) -> Stack
    requires capacity >= 0 && capacity <= (9223372036854775807 - 4135) / 8;
    ensures len(result.data) == capacity && len(result.size) == 1;
    ensures result.size[0] == 0;
{
    return Stack(vec(capacity), vec(1));
}

/// Append one item and preserve all existing items.
fn push(s: Stack, value: i64)
    requires len(s.size) == 1;
    requires 0 <= s.size[0] && s.size[0] < len(s.data);
    modifies s;
    ensures s.size[0] == old(s).size[0] + 1;
    ensures s.data[old(s).size[0]] == value;
    ensures forall(k in 0..old(s).size[0], s.data[k] == old(s).data[k]);
{
    let n = s.size[0];
    s.data[n] = value;
    s.size[0] = n + 1;
}

/// Return the most recent item and preserve the remaining prefix.
fn pop(s: Stack) -> i64
    requires len(s.size) == 1;
    requires 0 < s.size[0] && s.size[0] <= len(s.data);
    modifies s;
    ensures s.size[0] == old(s).size[0] - 1;
    ensures result == old(s).data[old(s).size[0] - 1];
    ensures forall(k in 0..s.size[0], s.data[k] == old(s).data[k]);
{
    s.size[0] = s.size[0] - 1;
    return s.data[s.size[0]];
}

/// For any stack with room, pushing and popping preserves its logical contents.
fn round_trip(s: Stack, value: i64)
    requires len(s.size) == 1;
    requires 0 <= s.size[0] && s.size[0] < len(s.data);
    modifies s;
    ensures s.size[0] == old(s).size[0];
    ensures forall(k in 0..s.size[0], s.data[k] == old(s).data[k]);
{
    push(s, value);
    assert(pop(s) == value);
}

fn main() {
    let s = empty(3);
    push(s, 12);
    push(s, -9);
    round_trip(s, 42);
    assert(pop(s) == -9);
    assert(pop(s) == 12);
    assert(s.size[0] == 0);
}
