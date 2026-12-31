fn wc_report(data: str) {
    var lines = 0;
    var words = 0;
    var was_space = true;
    for i in 0..len(data) {
        let b = data[i];
        if b == '\n' {
            lines = lines + 1;
        }
        let space = ascii_space(b);
        if was_space && !space {
            words = words + 1;
        }
        was_space = space;
    }
    print(lines);
    print(" ");
    print(words);
    print(" ");
    println(len(data));
}

fn main() -> i64 {
    if argc() > 2 {
        eprintln("usage: wordcount [FILE|-]");
        return 2;
    }
    if argc() == 1 || arg(1) == "-" {
        wc_report(read_stdin());
    } else {
        wc_report(read_file(arg(1)));
    }
    return 0;
}
