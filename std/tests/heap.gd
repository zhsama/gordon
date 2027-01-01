fn test_int_heap_capacity_aliases_and_reuse() {
    let empty = int_heap(0);
    assert(int_heap_capacity(empty) == 0 && !int_heap_push(empty, 0));
    let h = int_heap(4);
    let alias = h;
    assert(int_heap_size(h) == 0 && int_heap_capacity(h) == 4);
    assert(int_heap_push(alias, I64_MIN));
    assert(int_heap_push(h, I64_MAX));
    assert(int_heap_push(h, -1));
    assert(int_heap_push(h, I64_MAX));
    assert(!int_heap_push(h, 42));
    assert(int_heap_peek(alias) == I64_MAX && int_heap_size(h) == 4);
    assert(int_heap_pop(h) == I64_MAX);
    assert(int_heap_push(h, 0));
    assert(int_heap_pop(alias) == I64_MAX);
    assert(int_heap_pop(h) == 0);
    assert(int_heap_pop(h) == -1);
    assert(int_heap_pop(h) == I64_MIN);
    assert(int_heap_size(alias) == 0);
    assert(int_heap_push(h, 7) && int_heap_pop(alias) == 7);
}

fn test_int_heap_interleaved_runs() {
    let h = int_heap(513);
    for i in 0..384 {
        assert(int_heap_push(h, (i * 71) % 384));
    }
    for i in 0..128 {
        assert(int_heap_pop(h) == 383 - i);
    }
    for i in 0..257 {
        assert(int_heap_push(h, ((i * 89) % 257) - 1));
    }
    assert(!int_heap_push(h, I64_MAX));
    for i in 0..256 {
        assert(int_heap_peek(h) == 255 - i);
        assert(int_heap_pop(h) == 255 - i);
        assert(int_heap_push(h, I64_MAX));
        assert(int_heap_pop(h) == I64_MAX);
        assert(int_heap_pop(h) == 255 - i);
    }
    assert(int_heap_pop(h) == -1 && int_heap_size(h) == 0);
}
