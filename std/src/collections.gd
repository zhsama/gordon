/// Maximum vector length used by integer collections. Reserve two pages
/// for the length word, allocator metadata, alignment and page rounding.
const INT_COLLECTION_VEC_LIMIT: i64 = (I64_MAX - 8192) / 8;

/// Fixed-capacity i64 map. Use int_map to construct it and leave its fields alone.
/// All aliases share the entries and the count.
struct IntMap { keys: vec, values: vec, occupied: buf, count: vec }

/// Allocate room for exactly capacity distinct keys, including zero capacity.
fn int_map(capacity: i64) -> IntMap
    requires capacity >= 0 && capacity <= (INT_COLLECTION_VEC_LIMIT - 1) / 2;
    ensures len(result.keys) == 2 * capacity + 1;
    ensures len(result.occupied) == len(result.keys) && len(result.values) == len(result.keys);
    ensures len(result.count) == 1 && result.count[0] == 0;
    ghost ensures forall(k in 0..len(result.keys), result.occupied[k] == 0);
{
    // A probe always reaches an empty slot, even at capacity zero.
    let slots = 2 * capacity + 1;
    return IntMap(vec(slots), vec(slots), buf(slots), vec(1));
}

/// Return the maximum number of distinct keys.
fn int_map_capacity(map: IntMap) -> i64
    ensures result == len(map.keys) / 2;
{
    return len(map.keys) / 2;
}

/// Return the current number of distinct keys.
fn int_map_size(map: IntMap) -> i64
    requires len(map.count) == 1;
    ensures result == map.count[0];
{
    return map.count[0];
}

// Pure specification of the existing straight-line SplitMix64 finalizer.
// The equality in _int_map_home checks it without adding calls on the hot path.
pure fn _int_map_mix(a: i64) -> i64 {
    return (a ^ ((a >> 27) & ((1 << 37) - 1))) * -7723592293110705685;
}

pure fn _int_map_finish(b: i64) -> i64 {
    return (b ^ ((b >> 31) & ((1 << 33) - 1))) & I64_MAX;
}

pure fn _int_map_hash(key: i64) -> i64 {
    return _int_map_finish(
        _int_map_mix((key ^ ((key >> 30) & ((1 << 34) - 1))) * -4658895280553007687)
    );
}

fn _int_map_home(map: IntMap, key: i64) -> i64
    requires len(map.keys) > 0;
    ensures result >= 0 && result < len(map.keys);
    ghost ensures result == _int_map_hash(key) % len(map.keys);
{
    // SplitMix64 finalizer. The masks turn arithmetic shifts into logical shifts.
    let a = (key ^ ((key >> 30) & ((1 << 34) - 1))) * -4658895280553007687;
    let b = (a ^ ((a >> 27) & ((1 << 37) - 1))) * -7723592293110705685;
    let hash = b ^ ((b >> 31) & ((1 << 33) - 1));
    return (hash & I64_MAX) % len(map.keys);
}

pure fn _int_map_before(home: i64, k: i64, end: i64) -> bool {
    return (home <= k && k < end) || (end < home && (k >= home || k < end));
}

pure fn _int_map_clear(map: IntMap, key: i64, home: i64, end: i64) -> bool {
    return len(map.occupied) == len(map.keys) && forall(
        k in 0..len(map.keys),
        !_int_map_before(home, k, end) || (map.occupied[k] != 0 && map.keys[k] != key)
    );
}

// A candidate i is excluded if it is not a hit, or if a slot k before it
// would have stopped the probe. This also handles duplicate keys and holes.
pure fn _int_map_excluded(map: IntMap, key: i64, home: i64, i: i64, k: i64) -> bool {
    return len(map.occupied) != len(map.keys) || i < 0 || i >= len(map.keys) || map.occupied[i] == 0 || map.keys[
        i
    ] != key || (
        k >= 0 && k < len(map.keys) && _int_map_before(home, k, i) && (
            map.occupied[k] == 0 || map.keys[k] == key
        )
    );
}

// A reachable hit is a candidate for which no exclusion witness exists.
pure fn _int_map_present(map: IntMap, key: i64, home: i64) -> bool {
    return !forall(
        i in 0..len(map.keys),
        exists(k in 0..len(map.keys), _int_map_excluded(map, key, home, i, k))
    );
}

pure fn _int_map_aligned(map: IntMap) -> bool {
    return len(map.occupied) == len(map.keys) && len(map.values) == len(map.keys);
}

// One reachable slot receives the new value. If it was occupied, its key
// already matched. Every other slot retains its contents and occupancy.
pure fn _int_map_stores(map: IntMap, prior: IntMap, key: i64, home: i64, value: i64) -> bool {
    return _int_map_aligned(map) && _int_map_aligned(prior) && len(prior.keys) == len(map.keys) && !forall(
        i in 0..len(map.keys),
        exists(
            k in 0..len(map.keys),
            _int_map_excluded(map, key, home, i, k) || map.values[i] != value || (
                prior.occupied[i] != 0 && prior.keys[i] != key
            ) || (
                k != i && (
                    map.occupied[k] != prior.occupied[k] || map.keys[k] != prior.keys[k] || map.values[
                        k
                    ] != prior.values[k]
                )
            )
        )
    );
}

// Any reachable hit must agree with the returned value.
pure fn _int_map_reads(map: IntMap, key: i64, home: i64, value: i64) -> bool {
    return len(map.values) == len(map.keys) && forall(
        i in 0..len(map.keys),
        exists(
            k in 0..len(map.keys),
            _int_map_excluded(map, key, home, i, k) || map.values[i] == value
        )
    );
}

// Return the matching slot or the first empty slot on the probe path.
// A malformed table with no empty slot still terminates after one circuit.
fn _int_map_slot(map: IntMap, key: i64) -> i64
    requires len(map.keys) > 0 && len(map.occupied) == len(map.keys);
    ensures result >= -1 && result < len(map.keys);
    ghost ensures result < 0 || map.occupied[result] == 0 || map.keys[result] == key;
    ghost ensures result >= 0 || forall(
        k in 0..len(map.keys),
        map.occupied[k] != 0 && map.keys[k] != key
    );
    ghost ensures result < 0 || _int_map_clear(map, key, _int_map_hash(key) % len(map.keys), result);
{
    let home = _int_map_home(map, key);
    var i = home;
    for probe in 0..len(map.keys)
        invariant i >= 0 && i < len(map.keys);
        // The probe cursor has wrapped either zero times or exactly once.
        ghost invariant home + probe - i == 0 || home + probe - i == len(map.keys);
        // The unvisited interval starts at i and ends just before home.
        ghost invariant forall(
            k in 0..len(map.keys),
            (probe == 0 || (i > home && (k >= i || k < home)) || (k >= i && k < home)) || (
                map.occupied[k] != 0 && map.keys[k] != key
            )
        );
    {
        if map.occupied[i] == 0 || map.keys[i] == key {
            return i;
        }
        i = i + 1;
        if i == len(map.keys) {
            i = 0;
        }
    }
    return -1;
}

/// Test whether key is present, regardless of its value.
fn int_map_contains(map: IntMap, key: i64) -> bool
    requires len(map.keys) > 0 && len(map.occupied) == len(map.keys);
    ghost ensures !result || exists(
        k in 0..len(map.keys),
        map.occupied[k] != 0 && map.keys[k] == key
    );
    ghost ensures result || exists(k in 0..len(map.keys), map.occupied[k] == 0) || forall(
        k in 0..len(map.keys),
        map.keys[k] != key
    );
    ghost ensures result == _int_map_present(map, key, _int_map_hash(key) % len(map.keys));
{
    let i = _int_map_slot(map, key);
    return i >= 0 && map.occupied[i] != 0;
}

/// Return the value for key or fallback if absent. No value is reserved.
fn int_map_get_or(map: IntMap, key: i64, fallback: i64) -> i64
    requires len(map.keys) > 0 && len(map.occupied) == len(map.keys);
    requires len(map.values) == len(map.keys);
    ghost ensures result == fallback || exists(
        k in 0..len(map.keys),
        map.occupied[k] != 0 && map.keys[k] == key && map.values[k] == result
    );
    ghost ensures _int_map_reads(map, key, _int_map_hash(key) % len(map.keys), result);
{
    let i = _int_map_slot(map, key);
    if i < 0 || map.occupied[i] == 0 {
        return fallback;
    }
    return map.values[i];
}

/// Insert or overwrite. Only a new key at capacity fails, leaving the map unchanged.
fn int_map_put(map: IntMap, key: i64, value: i64) -> bool
    requires len(map.keys) > 0 && len(map.occupied) == len(map.keys);
    requires len(map.values) == len(map.keys) && len(map.count) == 1;
    requires map.count[0] >= 0 && map.count[0] <= len(map.keys) / 2;
    modifies map;
    ensures map.count[0] >= 0 && map.count[0] <= len(map.keys) / 2;
    ghost ensures map.count[0] == old(map).count[0] || result;
    ghost ensures result || forall(
        k in 0..len(map.keys),
        map.occupied[k] == old(map).occupied[k] && map.keys[k] == old(map).keys[k] && map.values[k] == old(
            map
        ).values[k]
    );
    ghost ensures result || old(map).count[0] == len(map.keys) / 2 || forall(
        k in 0..len(map.keys),
        old(map).occupied[k] != 0 && old(map).keys[k] != key
    );
    ghost ensures !result || exists(
        k in 0..len(map.keys),
        map.occupied[k] != 0 && map.keys[k] == key && map.values[k] == value && (
            (old(map).occupied[k] == 0 && map.count[0] == old(map).count[0] + 1) || (
                old(map).occupied[k] != 0 && old(map).keys[k] == key && map.count[0] == old(map).count[
                    0
                ]
            )
        )
    );
    ghost ensures !result || _int_map_stores(
        map,
        old(map),
        key,
        _int_map_hash(key) % len(map.keys),
        value
    );
    ghost ensures (result && map.count[0] == old(map).count[0]) || !_int_map_present(
        old(map),
        key,
        _int_map_hash(key) % len(map.keys)
    );
    ghost ensures !_int_map_valid(old(map)) || _int_map_valid(map);
{
    let i = _int_map_slot(map, key);
    if i < 0 {
        return false;
    }
    if map.occupied[i] == 0 {
        if int_map_size(map) == int_map_capacity(map) {
            return false;
        }
        map.occupied[i] = 1;
        map.keys[i] = key;
        map.count[0] = map.count[0] + 1;
    }
    map.values[i] = value;
    return true;
}

// During backward shifts the pending hole is still marked occupied.
// Every surviving pair must have a copy outside that slot.
pure fn _int_map_keeps(map: IntMap, prior: IntMap, key: i64, hole: i64) -> bool {
    return _int_map_aligned(map) && _int_map_aligned(prior) && forall(
        k in 0..len(prior.keys),
        exists(
            j in 0..len(map.keys),
            prior.occupied[k] == 0 || prior.keys[k] == key || (
                j != hole && map.occupied[j] != 0 && map.keys[j] == prior.keys[k] && map.values[j] == prior.values[
                    k
                ]
            )
        )
    );
}

// The public preconditions also admit malformed maps with duplicate keys.
pure fn _int_map_unique(map: IntMap, key: i64) -> bool {
    return len(map.occupied) == len(map.keys) && forall(
        i in 0..len(map.keys),
        forall(
            j in 0..len(map.keys),
            i == j || map.occupied[i] == 0 || map.keys[i] != key || map.occupied[j] == 0 || map.keys[
                j
            ] != key
        )
    );
}

pure fn _int_map_absent(map: IntMap, key: i64, hole: i64) -> bool {
    return len(map.occupied) == len(map.keys) && forall(
        i in 0..len(map.keys),
        i == hole || map.occupied[i] == 0 || map.keys[i] != key
    );
}

// A pending hole still counts as occupied for probing, but has no live key.
pure fn _int_map_valid_except(map: IntMap, hole: i64) -> bool {
    return len(map.occupied) == len(map.keys) && forall(
        i in 0..len(map.keys),
        forall(
            j in 0..len(map.keys),
            i == hole || map.occupied[i] == 0 || (
                (
                    map.occupied[j] != 0 || !_int_map_before(
                        _int_map_hash(map.keys[i]) % len(map.keys),
                        j,
                        i
                    )
                ) && (j == hole || i == j || map.occupied[j] == 0 || map.keys[i] != map.keys[j])
            )
        )
    );
}

pure fn _int_map_valid(map: IntMap) -> bool {
    return _int_map_valid_except(map, -1);
}

// No live key in (hole, cursor] needs the pending hole for its probe.
pure fn _int_map_scanned(map: IntMap, hole: i64, cursor: i64) -> bool {
    return hole == cursor || (
        len(map.occupied) == len(map.keys) && forall(
            j in 0..len(map.keys),
            j == hole || _int_map_before(hole, cursor, j) || map.occupied[j] == 0 || !_int_map_before(
                _int_map_hash(map.keys[j]) % len(map.keys),
                hole,
                j
            )
        )
    );
}

/// Remove key and return whether it was present.
fn int_map_remove(map: IntMap, key: i64) -> bool
    requires len(map.keys) > 0 && len(map.occupied) == len(map.keys);
    requires len(map.values) == len(map.keys) && len(map.count) == 1;
    requires map.count[0] >= 0 && map.count[0] <= len(map.keys) / 2;
    modifies map;
    ensures map.count[0] >= 0 && map.count[0] <= len(map.keys) / 2;
    ghost ensures map.count[0] == old(map).count[0] || result;
    ghost ensures result || forall(
        k in 0..len(map.keys),
        map.occupied[k] == old(map).occupied[k] && map.keys[k] == old(map).keys[k] && map.values[k] == old(
            map
        ).values[k]
    );
    ghost ensures map.count[0] == old(map).count[0] - 1 || !result;
    ghost ensures !result || exists(
        k in 0..len(map.keys),
        old(map).occupied[k] != 0 && old(map).keys[k] == key
    );
    ghost ensures result || old(map).count[0] == 0 || !_int_map_present(
        old(map),
        key,
        _int_map_hash(key) % len(map.keys)
    );
    ghost ensures !result || !_int_map_unique(old(map), key) || _int_map_absent(map, key, -1);
    ghost ensures !result || _int_map_keeps(old(map), map, key, -1);
    ghost ensures forall(k in 0..len(map.keys), map.occupied[k] == 0 || old(map).occupied[k] != 0);
    ghost ensures !result || _int_map_keeps(map, old(map), key, -1);
    ghost ensures !_int_map_valid(old(map)) || !exists(
        k in 0..len(map.keys),
        old(map).occupied[k] == 0
    ) || _int_map_valid(map);
    ghost ensures !result || exists(
        k in 0..len(map.keys),
        old(map).occupied[k] != 0 && map.occupied[k] == 0
    );
{
    let count = int_map_size(map);
    var hole = _int_map_slot(map, key);
    if count == 0 || hole < 0 || map.occupied[hole] == 0 {
        return false;
    }
    let slots = len(map.keys);
    ghost let first = hole;
    var i = hole;
    for step in 1..slots
        invariant hole >= 0 && hole < slots && i >= 0 && i < slots;
        ghost invariant map.occupied[hole] != 0;
        ghost invariant !_int_map_unique(old(map), key) || _int_map_absent(map, key, hole);
        ghost invariant _int_map_keeps(old(map), map, key, -1);
        ghost invariant _int_map_keeps(map, old(map), key, hole);
        // Every slot in the circular interval [first, i] is occupied.
        ghost invariant step == i + 1 - first || step == i + 1 - first + slots;
        ghost invariant forall(
            k in 0..slots,
            map.occupied[k] != 0 || (first <= i && (k < first || i < k)) || (i < k && k < first)
        );
        ghost invariant !_int_map_valid(old(map)) || _int_map_valid_except(map, hole);
        ghost invariant _int_map_scanned(map, hole, i);
    {
        i = i + 1;
        if i == slots {
            i = 0;
        }
        if map.occupied[i] == 0 {
            break;
        }
        let home = _int_map_home(map, map.keys[i]);
        // A probe crosses the hole precisely when it lies in the circular range [home, i).
        if (home <= hole && hole < i) || (i < home && (hole >= home || hole < i)) {
            map.keys[hole] = map.keys[i];
            map.values[hole] = map.values[i];
            hole = i;
        }
    }
    map.occupied[hole] = 0;
    map.count[0] = count - 1;
    return true;
}

/// Fixed-capacity FIFO. Use int_queue to construct it and leave its fields alone.
/// Aliases share both the ring and its state (head index and size).
struct IntQueue { values: vec, state: vec }

/// Allocate room for exactly capacity integers, including zero capacity.
fn int_queue(capacity: i64) -> IntQueue
    requires capacity >= 0 && capacity <= INT_COLLECTION_VEC_LIMIT;
    ensures len(result.values) == capacity && len(result.state) == 2;
    ensures result.state[0] == 0 && result.state[1] == 0;
{
    return IntQueue(vec(capacity), vec(2));
}

/// Return the maximum number of queued integers.
fn int_queue_capacity(queue: IntQueue) -> i64
    ensures result == len(queue.values);
{
    return len(queue.values);
}

/// Return the current number of queued integers.
fn int_queue_size(queue: IntQueue) -> i64
    requires len(queue.state) == 2;
    ensures result == queue.state[1];
{
    return queue.state[1];
}

/// Append value, returning false without changes if the queue is full.
fn int_queue_push(queue: IntQueue, value: i64) -> bool
    requires len(queue.state) == 2;
    requires queue.state[1] >= 0 && queue.state[1] <= len(queue.values);
    requires queue.state[0] >= 0 && (len(queue.values) == 0 || queue.state[0] < len(queue.values));
    modifies queue;
    ensures queue.state[1] >= 0 && queue.state[1] <= len(queue.values);
    ensures queue.state[0] >= 0 && (len(queue.values) == 0 || queue.state[0] < len(queue.values));
    ensures result || queue.state[1] == len(queue.values);
    ensures !result || queue.state[1] > 0;
    ghost ensures result == (old(queue).state[1] < len(queue.values));
    ghost ensures queue.state[0] == old(queue).state[0];
    ghost ensures queue.state[1] == old(queue).state[1] + 1 || !result;
    ghost ensures old(queue).state[1] == 0 || queue.values[queue.state[0]] == old(queue).values[
        old(queue).state[0]
    ];
    // At most one wrap is possible. Describe both tail positions without division.
    ghost ensures !result || queue.state[0] + old(queue).state[1] >= len(queue.values) || queue.values[
        queue.state[0] + old(queue).state[1]
    ] == value;
    ghost ensures !result || queue.state[0] + old(queue).state[1] < len(queue.values) || queue.values[
        queue.state[0] + old(queue).state[1] - len(queue.values)
    ] == value;
    ghost ensures forall(
        k in 0..len(queue.values),
        (
            result && (
                k == queue.state[0] + old(queue).state[1] || k == queue.state[0] + old(queue).state[
                    1
                ] - len(queue.values)
            )
        ) || queue.values[k] == old(queue).values[k]
    );
{
    let size = int_queue_size(queue);
    if size == int_queue_capacity(queue) {
        return false;
    }
    var tail = queue.state[0] + size;
    if tail >= len(queue.values) {
        tail = tail - len(queue.values);
    }
    queue.values[tail] = value;
    queue.state[1] = size + 1;
    return true;
}

/// Remove and return the oldest value or return fallback if the queue is empty.
fn int_queue_pop_or(queue: IntQueue, fallback: i64) -> i64
    requires len(queue.state) == 2;
    requires queue.state[1] >= 0 && queue.state[1] <= len(queue.values);
    requires queue.state[0] >= 0 && (len(queue.values) == 0 || queue.state[0] < len(queue.values));
    modifies queue;
    ensures queue.state[1] >= 0 && queue.state[1] <= len(queue.values);
    ensures queue.state[0] >= 0 && (len(queue.values) == 0 || queue.state[0] < len(queue.values));
    ghost ensures old(queue).state[1] != 0 || result == fallback;
    ghost ensures old(queue).state[1] != 0 || (
        queue.state[1] == 0 && queue.state[0] == old(queue).state[0]
    );
    ghost ensures old(queue).state[1] == 0 || result == old(queue).values[old(queue).state[0]];
    ghost ensures old(queue).state[1] == 0 || queue.state[1] == old(queue).state[1] - 1;
    ghost ensures old(queue).state[1] == 0 || old(queue).state[0] + 1 == len(queue.values) || queue.state[
        0
    ] == old(queue).state[0] + 1;
    ghost ensures old(queue).state[1] == 0 || old(queue).state[0] + 1 != len(queue.values) || queue.state[
        0
    ] == 0;
    ghost ensures forall(k in 0..len(queue.values), queue.values[k] == old(queue).values[k]);
{
    let size = int_queue_size(queue);
    if size == 0 {
        return fallback;
    }
    let head = queue.state[0];
    if head + 1 == len(queue.values) {
        queue.state[0] = 0;
    } else {
        queue.state[0] = head + 1;
    }
    queue.state[1] = size - 1;
    return queue.values[head];
}
