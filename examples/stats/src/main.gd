fn stats_print_median(values: vec)
    requires len(values) > 0;
{
    let a = values[(len(values) - 1) / 2];
    let b = values[len(values) / 2];
    let mid = int_midpoint(a, b);
    if ((a ^ b) & 1) == 0 {
        println(mid);
        return;
    }

    // The exact median is mid + 0.5. Keep the sign even for -0.5.
    if mid < 0 {
        print("-");
        print(-(mid + 1));
    } else {
        print(mid);
    }
    println(".5");
}

fn main() -> i64 {
    if argc() != 1 {
        eprintln("usage: stats < FILE");
        return 2;
    }
    let data = read_stdin();
    let count = str_word_count(data);
    if count == 0 {
        eprintln("stats: expected at least one integer");
        return 1;
    }

    let values = vec(count);
    var i = 0;
    var start = str_skip_space(data, 0);
    while i < count {
        let end = str_word_end(data, start);
        arena {
            let parsed = int_parse(slice(data, start, end));
            if !parsed.ok {
                eprint("stats: invalid i64 at byte ");
                eprintln(start);
                return 1;
            }
            values[i] = parsed.value;
        }
        start = str_skip_space(data, end);
        i = i + 1;
    }

    vec_sort(values);
    print("count ");
    println(count);
    print("min ");
    println(values[0]);
    print("max ");
    println(values[count - 1]);
    print("median ");
    stats_print_median(values);
    return 0;
}
