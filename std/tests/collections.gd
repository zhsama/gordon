fn test_int_map_range_and_aliases() {
    let map = int_map(3);
    let alias = map;
    assert(int_map_capacity(map) == 3 && int_map_size(alias) == 0);
    assert(!int_map_contains(map, 0));
    assert(int_map_get_or(map, 0, I64_MIN) == I64_MIN);
    assert(int_map_put(map, 0, 0));
    arena {
        assert(int_map_put(alias, I64_MIN, I64_MAX));
        assert(int_map_put(alias, I64_MAX, I64_MIN));
    }
    assert(int_map_size(map) == 3);
    assert(int_map_contains(alias, 0) && int_map_get_or(alias, 0, 1) == 0);
    assert(int_map_get_or(map, I64_MIN, 0) == I64_MAX);
    assert(int_map_get_or(map, I64_MAX, 0) == I64_MIN);
    assert(!int_map_put(alias, -1, 1));
    assert(!int_map_contains(map, -1));
    assert(int_map_put(map, I64_MAX, -1));
    assert(int_map_get_or(alias, I64_MAX, 0) == -1);
    assert(int_map_size(alias) == 3);
    assert(int_map_remove(alias, I64_MIN));
    assert(!int_map_remove(map, I64_MIN));
    assert(int_map_size(map) == 2 && !int_map_contains(map, I64_MIN));
    assert(int_map_put(map, -1, I64_MIN));
    assert(int_map_size(alias) == 3);
}

fn test_int_map_overwrite_before_wrapped_key() {
    // Both keys start at the last slot. At capacity, overwriting the first
    // through an alias must keep the displaced entry reachable at slot zero.
    let map = int_map(2);
    let alias = map;
    assert(int_map_put(map, 1, 10));
    assert(int_map_put(map, 4, 20));
    assert(int_map_put(alias, 1, 30));
    assert(int_map_size(map) == 2);
    assert(int_map_get_or(map, 4, -1) == 20);
    assert(int_map_get_or(map, 1, -1) == 30);
}

fn test_int_map_wrapped_collision_chain() {
    // -6, 8, 13 and 21 start at the final slot. Key 0 starts at the first.
    let map = int_map(4);
    assert(int_map_put(map, -6, 10));
    assert(int_map_put(map, 0, 20));
    assert(int_map_put(map, 8, 30));
    assert(int_map_put(map, 13, 40));
    assert(int_map_remove(map, -6));
    assert(int_map_get_or(map, 0, -1) == 20);
    assert(int_map_get_or(map, 8, -1) == 30);
    assert(int_map_get_or(map, 13, -1) == 40);
    assert(int_map_put(map, 13, 41));
    assert(int_map_put(map, 21, 50));
    assert(int_map_size(map) == 4);
    assert(int_map_remove(map, 0));
    assert(int_map_get_or(map, 13, -1) == 41);
    assert(int_map_get_or(map, 21, -1) == 50);
}

pure fn _window_range(map: IntMap, low: i64, high: i64) -> bool {
    return len(map.occupied) == len(map.keys) && forall(
        k in 0..len(map.keys),
        map.occupied[k] == 0 || (map.keys[k] >= low && map.keys[k] < high)
    );
}

pure fn _window_entries(map: IntMap, low: i64, high: i64) -> bool {
    return _int_map_aligned(map) && forall(
        key in low..high,
        exists(
            k in 0..len(map.keys),
            map.occupied[k] != 0 && map.keys[k] == key && map.values[k] == -key
        )
    );
}

pure fn _window_spare(map: IntMap) -> bool {
    return exists(k in 0..len(map.occupied), map.occupied[k] == 0);
}

fn test_int_map_sliding_window() {
    let map = int_map(7);
    for i in 0..7
        ghost invariant map.count[0] == i;
        ghost invariant _int_map_valid(map);
        ghost invariant _window_range(map, 0, i);
        ghost invariant _window_entries(map, 0, i);
        // Eight sampled slots suffice to witness a spare during the initial fill.
        ghost invariant count_if(k in 0..8, map.occupied[k] != 0) <= i;
    {
        assert(int_map_put(map, i, -i));
    }
    for start in 0..1000
        ghost invariant map.count[0] == 7;
        ghost invariant _int_map_valid(map);
        ghost invariant _window_range(map, start, start + 7);
        ghost invariant _window_entries(map, start, start + 7);
        ghost invariant _window_spare(map);
    {
        assert(int_map_remove(map, start));
        assert(int_map_put(map, start + 7, -(start + 7)));
        assert(!int_map_contains(map, start));
        assert(int_map_size(map) == 7);
        for key in (start + 1)..(start + 8) {
            assert(int_map_get_or(map, key, 1) == -key);
        }
    }
}

fn test_int_queue_wrap_and_aliases() {
    let queue = int_queue(2);
    let alias = queue;
    assert(int_queue_capacity(queue) == 2 && int_queue_size(queue) == 0);
    assert(int_queue_push(queue, I64_MIN));
    assert(int_queue_push(alias, I64_MAX));
    assert(!int_queue_push(queue, 42));
    assert(int_queue_pop_or(alias, 0) == I64_MIN);
    assert(int_queue_push(queue, 0));
    assert(int_queue_size(alias) == 2);
    assert(int_queue_pop_or(queue, 0) == I64_MAX);
    assert(int_queue_pop_or(alias, 1) == 0);
    assert(int_queue_pop_or(queue, 42) == 42);
    assert(int_queue_size(alias) == 0);
}

fn test_zero_capacity_collections() {
    let map = int_map(0);
    assert(!int_map_put(map, 0, 1));
    assert(!int_map_remove(map, 0));
    assert(int_map_get_or(map, 0, -1) == -1);
    assert(int_map_size(map) == 0);
    let queue = int_queue(0);
    assert(!int_queue_push(queue, 1));
    assert(int_queue_pop_or(queue, -1) == -1);
    assert(int_queue_size(queue) == 0);
}
