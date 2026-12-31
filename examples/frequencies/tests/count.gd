fn test_frequencies_first_occurrence() {
    let data = " +04\t-5 4\r\n-0 0 -05 4 ";
    let counts = int_map(str_word_count(data));
    let order = int_queue(str_word_count(data));
    assert(frequencies_count(data, counts, order) == -1);
    assert(int_map_size(counts) == 3 && int_queue_size(order) == 3);
    assert(int_queue_pop_or(order, -1) == 4 && int_map_get_or(counts, 4, 0) == 3);
    assert(int_queue_pop_or(order, -1) == -5 && int_map_get_or(counts, -5, 0) == 2);
    assert(int_queue_pop_or(order, -1) == 0 && int_map_get_or(counts, 0, 0) == 2);
}

fn test_frequencies_empty_and_invalid() {
    assert(frequencies_count(" \t\n", int_map(0), int_queue(0)) == -1);
    assert(frequencies_count("bad 1", int_map(2), int_queue(2)) == 0);
    assert(frequencies_count("-3  9223372036854775808", int_map(2), int_queue(2)) == 4);
}
