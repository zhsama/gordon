// Private ABI marker checked by native SwissTable acceleration.
const _HASH_MAP_SWISS_ABI: i64 = 0x5357_4953_5348_4d32;

/// Maximum logical capacity accepted by hash_map and hash_map_grow.
const HASH_MAP_MAX_CAPACITY: i64 = 500_000_000_000_000;

/// Maximum number of 16-slot control groups in a valid HashMap.
const HASH_MAP_MAX_GROUPS: i64 = 36_000_000_000_000;

/// Open-addressed 16-way aligned-group SwissTable map from i64 to i64.
/// Use hash_map to construct it and leave its fields alone.
/// All aliases share the table storage and live counters.
/// Layout:
///   ctrl: 8-byte alignment pad + (groups * 16) control bytes (0=EMPTY, 1=DELETED, 128..255=FULL).
///   kv:   [size, tombstones, pad] + (groups * 16) AoS [key, value] pairs (16-byte aligned).
struct HashMap { ctrl: buf, kv: vec, groups: i64, cap: i64 }

struct _HmProbe { found: i64, first_del: i64, first_empty: i64 }

pure fn _hm_hash(key: i64) -> u64 {
    return u64(key) * 0xbf58_476d_1ce4_e5b9u64;
}

// Compute the 7-bit SwissTable tag with bit 7 set (128..255) by folding middle
// and top hash bits: statistically independent of Lemire fastrange for ordinary
// keys while retaining full 7-bit entropy on high-bit-only keys (e.g. i << 48).
fn _hm_tag(key: i64) -> i64
    ensures 128 <= result && result <= 255;
{
    let h = _hm_hash(key);
    return i64((((h >> 32u64) ^ (h >> 57u64)) & 127u64) | 128u64);
}

// Compute the upper 64 bits of unsigned 128-bit product hash * groups (Lemire fastrange).
fn _hm_group(key: i64, groups: i64) -> i64
    requires groups >= 1 && groups <= HASH_MAP_MAX_GROUPS;
    ensures 0 <= result && result < groups;
{
    let h = _hm_hash(key);
    let b = u64(groups);
    let mask = 0xffff_ffffu64;
    let a_lo = h & mask;
    let a_hi = h >> 32u64;
    let b_lo = b & mask;
    let b_hi = b >> 32u64;
    let p0 = a_lo * b_lo;
    let p1 = a_lo * b_hi;
    let p2 = a_hi * b_lo;
    let p3 = a_hi * b_hi;
    let mid = (p0 >> 32u64) + (p1 & mask) + (p2 & mask);
    let hi = p3 + (p1 >> 32u64) + (p2 >> 32u64) + (mid >> 32u64);
    let p = i64(hi);
    return (p & I64_MAX) % groups;
}

pure fn _hm_valid_state(
    ctrl_len: i64,
    kv_len: i64,
    sz: i64,
    tomb: i64,
    groups: i64,
    cap: i64
) -> bool {
    return groups >= 1 && groups <= HASH_MAP_MAX_GROUPS && ctrl_len == (groups << 4) + 8 && kv_len == (
        groups << 5
    ) + 3 && cap >= 0 && cap <= (groups << 4) - (groups << 1) && sz >= 0 && sz <= cap && tomb >= 0 && tomb <= (
        groups << 4
    ) - groups - sz;
}

/// Test whether a HashMap satisfies its structural invariants.
pure fn hash_map_valid(map: HashMap) -> bool {
    return len(map.kv) >= 3 && _hm_valid_state(
        len(map.ctrl),
        len(map.kv),
        map.kv[0],
        map.kv[1],
        map.groups,
        map.cap
    );
}

/// Allocate an empty SwissTable with room for exactly capacity distinct keys,
/// including zero capacity.
fn hash_map(capacity: i64) -> HashMap
    requires 0 <= capacity && capacity <= HASH_MAP_MAX_CAPACITY;
    ensures hash_map_valid(result);
    ensures result.kv[0] == 0 && result.kv[1] == 0 && result.cap == capacity;
    ghost ensures forall(k in 0..len(result.ctrl), result.ctrl[k] == 0);
{
    let groups = capacity / 14 + 1;
    return HashMap(buf((groups << 4) + 8), vec((groups << 5) + 3), groups, capacity);
}

/// Return the maximum number of distinct keys.
fn hash_map_capacity(map: HashMap) -> i64
    ensures result == map.cap;
{
    return map.cap;
}

/// Return the current number of distinct keys.
fn hash_map_size(map: HashMap) -> i64
    requires len(map.kv) >= 1;
    ensures result == map.kv[0];
{
    return map.kv[0];
}

fn _hm_find(map: HashMap, key: i64) -> i64
    requires hash_map_valid(map);
    ensures result == -1 || (
        0 <= result && result < (map.groups << 4) && map.kv[3 + result + result] == key
    );
{
    let groups = map.groups;
    let slots = groups << 4;
    let tag = _hm_tag(key);
    var pos = _hm_group(key, groups) << 4;
    for step in 0..groups
        invariant 0 <= pos && pos < slots && (pos & 15) == 0;
    {
        var has_empty = false;
        for lane in 0..16 {
            let idx = pos + lane;
            let b = map.ctrl[idx + 8];
            if b == tag {
                if map.kv[3 + idx + idx] == key {
                    return idx;
                }
            } else if b == 0 {
                has_empty = true;
            }
        }
        if has_empty {
            return -1;
        }
        pos = pos + 16;
        if pos == slots {
            pos = 0;
        }
    }
    return -1;
}

/// Test whether key is present, regardless of its value.
fn hash_map_contains(map: HashMap, key: i64) -> bool
    requires hash_map_valid(map);
    ghost ensures !result || exists(k in 0..(map.groups << 4), map.kv[3 + k + k] == key);
{
    return _hm_find(map, key) >= 0;
}

/// Return the value for key or fallback if absent. No value is reserved.
fn hash_map_get_or(map: HashMap, key: i64, fallback: i64) -> i64
    requires hash_map_valid(map);
    ghost ensures result == fallback || exists(
        k in 0..(map.groups << 4),
        map.kv[3 + k + k] == key && map.kv[4 + k + k] == result
    );
{
    let idx = _hm_find(map, key);
    if idx < 0 {
        return fallback;
    }
    return map.kv[4 + idx + idx];
}

// Find the first EMPTY slot along ek's aligned-group probe sequence (used during rehash).
fn _hm_find_empty(ctrl: buf, groups: i64, ek: i64) -> i64
    requires groups >= 1 && groups <= HASH_MAP_MAX_GROUPS;
    requires len(ctrl) == (groups << 4) + 8;
    ensures result == -1 || (0 <= result && result < (groups << 4));
{
    let slots = groups << 4;
    var pos = _hm_group(ek, groups) << 4;
    for step in 0..groups
        invariant 0 <= pos && pos < slots && (pos & 15) == 0;
    {
        for lane in 0..16 {
            let dst = pos + lane;
            if ctrl[dst + 8] == 0 {
                return dst;
            }
        }
        pos = pos + 16;
        if pos == slots {
            pos = 0;
        }
    }
    return -1;
}

// Probe for key, tracking the first DELETED and first EMPTY slots encountered.
fn _hm_probe(map: HashMap, key: i64, tag: i64) -> _HmProbe
    requires hash_map_valid(map);
    requires 128 <= tag && tag <= 255;
    ensures result.found == -1 || (
        0 <= result.found && result.found < (map.groups << 4) && map.kv[
            3 + result.found + result.found
        ] == key
    );
    ensures result.first_del == -1 || (
        0 <= result.first_del && result.first_del < (map.groups << 4)
    );
    ensures result.first_empty == -1 || (
        0 <= result.first_empty && result.first_empty < (map.groups << 4)
    );
{
    let groups = map.groups;
    let slots = groups << 4;
    var pos = _hm_group(key, groups) << 4;
    var first_del = -1;
    var first_empty = -1;
    for step in 0..groups
        invariant 0 <= pos && pos < slots && (pos & 15) == 0;
        invariant first_del == -1 || (0 <= first_del && first_del < slots);
        invariant first_empty == -1 || (0 <= first_empty && first_empty < slots);
    {
        for lane in 0..16
            invariant first_del == -1 || (0 <= first_del && first_del < slots);
            invariant first_empty == -1 || (0 <= first_empty && first_empty < slots);
        {
            let idx = pos + lane;
            let b = map.ctrl[idx + 8];
            if b == tag {
                if map.kv[3 + idx + idx] == key {
                    return _HmProbe(idx, first_del, first_empty);
                }
            } else if b == 1 && first_del < 0 {
                first_del = idx;
            } else if b == 0 && first_empty < 0 {
                first_empty = idx;
            }
        }
        if first_empty >= 0 {
            return _HmProbe(-1, first_del, first_empty);
        }
        pos = pos + 16;
        if pos == slots {
            pos = 0;
        }
    }
    return _HmProbe(-1, first_del, first_empty);
}

// Reclaim all tombstones in place by extracting live entries into a temporary
// arena buffer, zeroing ctrl, and re-inserting all live entries.
fn _hm_rehash(map: HashMap)
    requires hash_map_valid(map);
    modifies map;
    ensures hash_map_valid(map);
    ensures map.kv[1] == 0;
    ghost ensures map.kv[0] == old(map).kv[0];
    ghost ensures map.groups == old(map).groups && map.cap == old(map).cap;
{
    let groups = map.groups;
    let slots = groups << 4;
    arena {
        let tmp = vec(slots + slots);
        var live = 0;
        for i in 0..slots
            invariant 0 <= live && live <= i;
        {
            if map.ctrl[i + 8] >= 128 {
                tmp[live + live] = map.kv[3 + i + i];
                tmp[live + live + 1] = map.kv[4 + i + i];
                live = live + 1;
            }
        }
        for i in 0..slots {
            map.ctrl[i + 8] = 0;
        }
        map.kv[1] = 0;
        for j in 0..live
            ghost invariant map.kv[0] == old(map).kv[0] && map.kv[1] == 0;
        {
            let ek = tmp[j + j];
            let ev = tmp[j + j + 1];
            let dst = _hm_find_empty(map.ctrl, groups, ek);
            if dst >= 0 {
                map.ctrl[dst + 8] = _hm_tag(ek);
                map.kv[3 + dst + dst] = ek;
                map.kv[4 + dst + dst] = ev;
            }
        }
    }
}

fn _hm_put_slot(
    map: HashMap,
    idx: i64,
    tag: i64,
    key: i64,
    value: i64,
    new_size: i64,
    new_tomb: i64
)
    requires hash_map_valid(map);
    requires 0 <= idx && idx < (map.groups << 4);
    requires 128 <= tag && tag <= 255;
    requires 0 <= new_size && new_size <= map.cap;
    requires 0 <= new_tomb && new_tomb <= (map.groups << 4) - map.groups - new_size;
    modifies map;
    ensures hash_map_valid(map);
    ensures map.kv[0] == new_size && map.kv[1] == new_tomb;
    ghost ensures map.groups == old(map).groups && map.cap == old(map).cap;
    ghost ensures exists(
        k in 0..(map.groups << 4),
        map.ctrl[k + 8] >= 128 && map.kv[3 + k + k] == key && map.kv[4 + k + k] == value
    );
{
    let ctrl = map.ctrl;
    let kv = map.kv;
    map.ctrl[idx + 8] = tag;
    map.kv[3 + idx + idx] = key;
    map.kv[4 + idx + idx] = value;
    map.kv[0] = new_size;
    map.kv[1] = new_tomb;
    ghost assert(ctrl[idx + 8] >= 128 && kv[3 + idx + idx] == key && kv[4 + idx + idx] == value);
}

fn _hm_insert_fresh(map: HashMap, key: i64, value: i64, tag: i64) -> bool
    requires hash_map_valid(map);
    requires map.kv[1] == 0 && map.kv[0] < map.cap;
    requires 128 <= tag && tag <= 255;
    modifies map;
    ensures hash_map_valid(map);
    ensures map.kv[1] == 0;
    ghost ensures map.groups == old(map).groups && map.cap == old(map).cap;
    ghost ensures map.kv[0] == old(map).kv[0] || (result && map.kv[0] == old(map).kv[0] + 1);
    ghost ensures !result || exists(
        k in 0..(map.groups << 4),
        map.ctrl[k + 8] >= 128 && map.kv[3 + k + k] == key && map.kv[4 + k + k] == value
    );
{
    let p = _hm_probe(map, key, tag);
    if p.found >= 0 {
        _hm_put_slot(map, p.found, tag, key, value, map.kv[0], 0);
        return true;
    }
    if p.first_empty < 0 {
        return false;
    }
    _hm_put_slot(map, p.first_empty, tag, key, value, map.kv[0] + 1, 0);
    return true;
}

/// Insert or overwrite. Only a new key at capacity fails, leaving the map unchanged.
/// Rehashes in place to clear tombstones whenever non-empty occupancy reaches the load limit.
fn hash_map_put(map: HashMap, key: i64, value: i64) -> bool
    requires hash_map_valid(map);
    modifies map;
    ensures hash_map_valid(map);
    ghost ensures map.groups == old(map).groups && map.cap == old(map).cap;
    ghost ensures map.kv[0] == old(map).kv[0] || (result && map.kv[0] == old(map).kv[0] + 1);
    ghost ensures !result || exists(
        k in 0..(map.groups << 4),
        map.ctrl[k + 8] >= 128 && map.kv[3 + k + k] == key && map.kv[4 + k + k] == value
    );
{
    let tag = _hm_tag(key);
    let p = _hm_probe(map, key, tag);
    let size = map.kv[0];
    let tomb = map.kv[1];
    if p.found >= 0 {
        _hm_put_slot(map, p.found, tag, key, value, size, tomb);
        return true;
    }
    if p.first_empty < 0 || size == map.cap {
        return false;
    }
    if p.first_del >= 0 {
        let next_tomb = if tomb > 0 { tomb - 1 } else { 0 };
        _hm_put_slot(map, p.first_del, tag, key, value, size + 1, next_tomb);
        return true;
    }
    let groups = map.groups;
    let rehash_limit = (groups << 4) - groups;
    if tomb < rehash_limit - size {
        _hm_put_slot(map, p.first_empty, tag, key, value, size + 1, tomb);
        return true;
    }
    _hm_rehash(map);
    return _hm_insert_fresh(map, key, value, tag);
}

/// Remove key and return whether it was present.
fn hash_map_remove(map: HashMap, key: i64) -> bool
    requires hash_map_valid(map);
    modifies map;
    ensures hash_map_valid(map);
    ghost ensures map.groups == old(map).groups && map.cap == old(map).cap;
    ghost ensures result || map.kv[0] == old(map).kv[0];
    ghost ensures !result || map.kv[0] == old(map).kv[0] - 1;
    ghost ensures result || forall(k in 0..len(map.ctrl), map.ctrl[k] == old(map).ctrl[k]);
{
    let size = map.kv[0];
    if size == 0 {
        return false;
    }
    let idx = _hm_find(map, key);
    if idx < 0 {
        return false;
    }
    map.ctrl[idx + 8] = 1;
    map.kv[0] = size - 1;
    map.kv[1] = map.kv[1] + 1;
    return true;
}

/// Remove all entries and tombstones in place while preserving capacity.
fn hash_map_clear(map: HashMap)
    requires hash_map_valid(map);
    modifies map;
    ensures hash_map_valid(map);
    ensures map.kv[0] == 0 && map.kv[1] == 0;
    ghost ensures map.groups == old(map).groups && map.cap == old(map).cap;
    ghost ensures forall(k in 8..len(map.ctrl), map.ctrl[k] == 0);
{
    let end = (map.groups << 4) + 8;
    for i in 8..end
        ghost invariant forall(k in 8..i, map.ctrl[k] == 0);
    {
        map.ctrl[i] = 0;
    }
    map.kv[0] = 0;
    map.kv[1] = 0;
}

fn _hm_copy_entry(map: HashMap, next: HashMap, i: i64)
    requires hash_map_valid(map) && hash_map_valid(next);
    requires 0 <= i && i < (map.groups << 4);
    modifies next;
    ensures hash_map_valid(next);
    ghost ensures next.cap == old(next).cap;
{
    if map.ctrl[i + 8] < 128 {
        return;
    }
    hash_map_put(next, map.kv[3 + i + i], map.kv[4 + i + i]);
}

fn _hm_copy_all(map: HashMap, next: HashMap)
    requires hash_map_valid(map) && hash_map_valid(next);
    modifies next;
    ensures hash_map_valid(next);
    ghost ensures next.cap == old(next).cap;
{
    let slots = map.groups << 4;
    var i = 0;
    while i < slots
        invariant 0 <= i && i <= slots;
        invariant hash_map_valid(next);
        ghost invariant next.cap == old(next).cap;
        decreases slots - i;
    {
        _hm_copy_entry(map, next, i);
        i = i + 1;
    }
}

/// Return a freshly allocated HashMap with capacity new_capacity containing all live entries.
fn hash_map_grow(map: HashMap, new_capacity: i64) -> HashMap
    requires hash_map_valid(map);
    requires map.kv[0] <= new_capacity && new_capacity <= HASH_MAP_MAX_CAPACITY;
    ensures hash_map_valid(result);
    ensures result.cap == new_capacity;
{
    let next = hash_map(new_capacity);
    _hm_copy_all(map, next);
    return next;
}
