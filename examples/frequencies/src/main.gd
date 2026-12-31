// Both collections start empty with room for every word. Return the byte
// offset of the first invalid integer, or -1 on success.
fn frequencies_count(data: str, counts: IntMap, order: IntQueue) -> i64 {
    var start = str_skip_space(data, 0);
    while start < len(data) {
        let end = str_word_end(data, start);
        arena {
            let parsed = int_parse(slice(data, start, end));
            if !parsed.ok {
                return start;
            }
            let key = parsed.value;
            let count = int_map_get_or(counts, key, 0);
            if count == 0 {
                assert(int_queue_push(order, key));
            }
            assert(int_map_put(counts, key, count + 1));
        }
        start = str_skip_space(data, end);
    }
    return -1;
}

fn main() -> i64 {
    if argc() != 1 {
        eprintln("usage: frequencies < FILE");
        return 2;
    }
    let data = read_stdin();
    let capacity = str_word_count(data);
    let counts = int_map(capacity);
    let order = int_queue(capacity);
    let invalid = frequencies_count(data, counts, order);
    if invalid >= 0 {
        eprint("frequencies: invalid i64 at byte ");
        eprintln(invalid);
        return 1;
    }
    while int_queue_size(order) > 0 {
        let key = int_queue_pop_or(order, 0);
        print(key);
        print(" ");
        println(int_map_get_or(counts, key, 0));
    }
    return 0;
}
