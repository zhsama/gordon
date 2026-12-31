fn test_missing_and_zero_are_different() {
    assert(demo::value_or[i64](demo::None(), -1) == -1);
    assert(demo::value_or(demo::Some(0), -1) == 0);
}

fn test_two_distinct_instantiations() {
    let first = demo::Pair[bool, i64](true, 9);
    let middle = demo::flip(first);
    let last = demo::flip(middle);
    assert(last.left && last.right == 9);
}
