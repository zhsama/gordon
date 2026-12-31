// User-visible decimal I/O is lowered to these private helpers. Scalar
// results can leave the arena, while parsing and printing need no live scratch.
fn float_read_impl(s: str) -> i64 {
    arena {
        let size = len(s);
        var start = 0;
        var sign = 0;
        if size != 0 && (s[0] == '-' || s[0] == '+') {
            start = 1;
            if s[0] == '-' {
                sign = 0x8000000000000000;
            }
        }
        if size - start == 3 {
            let special = slice(s, start, size);
            if special == "inf" {
                return sign | 0x7ff0000000000000;
            }
            if special == "nan" {
                return sign | 0x7ff8000000000000;
            }
        }
        let bits = decimal_bits(s, start, size);
        if bits < 0 || bits == decimal_infinity {
            panic("invalid floating-point number");
        }
        return sign | bits;
    }
}

fn float_print_impl(bits: i64, mode: i64) {
    arena {
        let s = float_text(bits);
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
