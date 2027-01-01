fn _assert_hm_invariants(map: HashMap) {
    assert(hash_map_valid(map));
    let slots = map.groups << 4;
    var full = 0;
    var del = 0;
    for i in 0..slots {
        let b = map.ctrl[i + 8];
        if b >= 128 {
            full = full + 1;
        } else if b == 1 {
            del = del + 1;
        } else {
            assert(b == 0);
        }
    }
    assert(full == map.kv[0]);
    assert(del == map.kv[1]);
}

fn test_hash_map_zero_capacity() {
    let map = hash_map(0);
    assert(hash_map_capacity(map) == 0 && hash_map_size(map) == 0);
    assert(!hash_map_contains(map, 0));
    assert(!hash_map_contains(map, I64_MIN));
    assert(!hash_map_contains(map, I64_MAX));
    assert(hash_map_get_or(map, 0, -1) == -1);
    assert(hash_map_get_or(map, I64_MIN, I64_MAX) == I64_MAX);
    assert(!hash_map_put(map, 0, 1));
    assert(!hash_map_put(map, I64_MAX, I64_MIN));
    assert(!hash_map_remove(map, 0));
    assert(hash_map_size(map) == 0);
    hash_map_clear(map);
    _assert_hm_invariants(map);

    let grown0 = hash_map_grow(map, 0);
    assert(hash_map_capacity(grown0) == 0 && !hash_map_put(grown0, 1, 2));
    let grown4 = hash_map_grow(map, 4);
    assert(hash_map_capacity(grown4) == 4 && hash_map_size(grown4) == 0);
    assert(hash_map_put(grown4, 10, 20));
    assert(hash_map_get_or(grown4, 10, -1) == 20);
    _assert_hm_invariants(grown4);
}

fn test_hash_map_exact_capacity_range_and_aliases() {
    let map = hash_map(3);
    let alias = map;
    assert(hash_map_capacity(map) == 3 && hash_map_size(alias) == 0);
    assert(!hash_map_contains(map, 0));
    assert(hash_map_get_or(map, 0, I64_MIN) == I64_MIN);
    assert(hash_map_put(map, 0, 0));
    arena {
        assert(hash_map_put(alias, I64_MIN, I64_MAX));
        assert(hash_map_put(alias, I64_MAX, I64_MIN));
    }
    assert(hash_map_size(map) == 3);
    assert(hash_map_contains(alias, 0) && hash_map_get_or(alias, 0, 1) == 0);
    assert(hash_map_get_or(map, I64_MIN, 0) == I64_MAX);
    assert(hash_map_get_or(map, I64_MAX, 0) == I64_MIN);
    // Exact capacity rejects 4th distinct key without changing map.
    assert(!hash_map_put(alias, -1, 1));
    assert(!hash_map_contains(map, -1));
    assert(hash_map_size(map) == 3);
    // Overwrite at exact capacity succeeds through alias.
    assert(hash_map_put(map, I64_MAX, -1));
    assert(hash_map_get_or(alias, I64_MAX, 0) == -1);
    assert(hash_map_size(alias) == 3);
    // Remove and re-insert another distinct key.
    assert(hash_map_remove(alias, I64_MIN));
    assert(!hash_map_remove(map, I64_MIN));
    assert(hash_map_size(map) == 2 && !hash_map_contains(map, I64_MIN));
    assert(hash_map_put(map, -1, I64_MIN));
    assert(hash_map_size(alias) == 3);
    assert(hash_map_get_or(alias, -1, 0) == I64_MIN);
    assert(!hash_map_put(map, 42, 42));
    _assert_hm_invariants(map);
}

fn test_hash_map_sliding_window_small() {
    let map = hash_map(7);
    for i in 0..7 {
        assert(hash_map_put(map, i, -i));
    }
    for start in 0..10000 {
        assert(hash_map_remove(map, start));
        assert(!hash_map_remove(map, start));
        assert(hash_map_put(map, start + 7, -(start + 7)));
        assert(!hash_map_contains(map, start));
        assert(hash_map_size(map) == 7);
        for key in (start + 1)..(start + 8) {
            assert(hash_map_get_or(map, key, 1) == -key);
        }
        if (start & 1023) == 0 {
            _assert_hm_invariants(map);
        }
    }
    _assert_hm_invariants(map);
}

fn test_hash_map_sliding_window_rehash() {
    let cap = 2000;
    let map = hash_map(cap);
    for i in 0..cap {
        let k = (i * 2654435761) & 2147483647;
        assert(hash_map_put(map, k, i * 3 + 7));
    }
    assert(hash_map_size(map) == cap);
    // 10,000 rounds of delete+insert at full capacity triggers repeated
    // in-place tombstone-clearing rehashes with zero tombstone exhaustion.
    for round in 0..10000 {
        let old_k = (round * 2654435761) & 2147483647;
        let new_i = round + cap;
        let new_k = (new_i * 2654435761) & 2147483647;
        assert(hash_map_remove(map, old_k));
        assert(hash_map_put(map, new_k, new_i * 3 + 7));
    }
    assert(hash_map_size(map) == cap);
    for i in 10000..(10000 + cap) {
        let k = (i * 2654435761) & 2147483647;
        assert(hash_map_get_or(map, k, -1) == i * 3 + 7);
    }
    for i in 0..2000 {
        let k = (i * 2654435761) & 2147483647;
        assert(!hash_map_contains(map, k));
        assert(hash_map_get_or(map, k, -99) == -99);
    }
    _assert_hm_invariants(map);
}

fn test_hash_map_dynamic_growth_and_compact() {
    var map = hash_map(0);
    for i in 0..2000 {
        if hash_map_size(map) == hash_map_capacity(map) {
            let cap = hash_map_capacity(map);
            let next_cap = if cap == 0 { 1 } else { cap * 2 };
            map = hash_map_grow(map, next_cap);
            assert(hash_map_capacity(map) == next_cap);
        }
        assert(hash_map_put(map, i * 17 - 500, i * i));
        // Periodically delete an earlier even key so tombstones exist across growths.
        if i >= 10 && (i % 5) == 0 {
            let drop_i = i - 10;
            if (drop_i % 2) == 0 {
                hash_map_remove(map, drop_i * 17 - 500);
            }
        }
    }
    _assert_hm_invariants(map);
    // Verify exact surviving set.
    var expected_size = 0;
    for i in 0..2000 {
        let k = i * 17 - 500;
        let dropped = i < 1990 && (i % 5) == 0 && (i % 2) == 0;
        if dropped {
            assert(!hash_map_contains(map, k));
        } else {
            assert(hash_map_get_or(map, k, -1) == i * i);
            expected_size = expected_size + 1;
        }
    }
    assert(hash_map_size(map) == expected_size);
    // Compact down to exact live size.
    let compact = hash_map_grow(map, expected_size);
    assert(hash_map_capacity(compact) == expected_size);
    assert(hash_map_size(compact) == expected_size);
    assert(!hash_map_put(compact, 999999999, 1));
    for i in 0..2000 {
        let k = i * 17 - 500;
        let dropped = i < 1990 && (i % 5) == 0 && (i % 2) == 0;
        if dropped {
            assert(!hash_map_contains(compact, k));
        } else {
            assert(hash_map_get_or(compact, k, -1) == i * i);
        }
    }
    _assert_hm_invariants(compact);
}

fn test_hash_map_collision_chains_and_bit_patterns() {
    // Cap = 14 fits in slots = 32; saturate with wrap-around clusters & bit patterns.
    let map = hash_map(14);
    for i in 0..14 {
        assert(hash_map_put(map, 1 << i, i + 100));
    }
    assert(!hash_map_put(map, 1 << 14, 999));
    for i in 0..14 {
        assert(hash_map_get_or(map, 1 << i, -1) == i + 100);
    }
    // Remove every other key, overwrite remaining, insert high-bit strided keys.
    for i in 0..7 {
        assert(hash_map_remove(map, 1 << (i * 2)));
    }
    for i in 0..7 {
        assert(hash_map_put(map, 1 << (i * 2 + 1), i + 200));
        assert(hash_map_put(map, (i + 1) << 50, -(i + 1)));
    }
    assert(hash_map_size(map) == 14);
    for i in 0..7 {
        assert(!hash_map_contains(map, 1 << (i * 2)));
        assert(hash_map_get_or(map, 1 << (i * 2 + 1), -1) == i + 200);
        assert(hash_map_get_or(map, (i + 1) << 50, 0) == -(i + 1));
    }
    _assert_hm_invariants(map);
    // Clear and refill with negative keys.
    hash_map_clear(map);
    assert(hash_map_size(map) == 0 && hash_map_capacity(map) == 14);
    _assert_hm_invariants(map);
    for i in 0..14 {
        assert(hash_map_put(map, -(i + 1), I64_MIN + i));
    }
    for i in 0..14 {
        assert(hash_map_get_or(map, -(i + 1), 0) == I64_MIN + i);
    }
    _assert_hm_invariants(map);
}
