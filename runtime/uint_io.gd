fn uint_text(x: u64) -> str {
    if i64(x) >= 0 {
        return str_int(i64(x));
    }
    // Removing one decimal digit brings the quotient into signed range.
    let q = x / 10u64;
    return concat(str_int(i64(q)), str_int(i64(x - 10u64 * q)));
}

fn uint_read_impl(s: str) -> u64 {
    var i = 0;
    if len(s) != 0 && s[0] == '+' {
        i = 1;
    }
    if i == len(s) {
        panic("invalid unsigned integer");
    }
    var x = 0u64;
    while i < len(s) {
        let d = u64(s[i] - '0');
        if d > 9u64 {
            panic("invalid unsigned integer");
        }
        if x > 1844674407370955161u64 || (x == 1844674407370955161u64 && d > 5u64) {
            panic("unsigned integer out of range");
        }
        x = x * 10u64 + d;
        i = i + 1;
    }
    return x;
}

fn uint_print_impl(x: u64, mode: i64) {
    arena {
        let s = uint_text(x);
        if mode == 0 {
            print(s);
        } else if mode == 1 {
            println(s);
        } else if mode == 2 {
            eprint(s);
        } else {
            eprintln(s);
        }
    }
}
