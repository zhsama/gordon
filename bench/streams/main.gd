fn main() {
    let data = read_file(arg(1));
    var lines = 0;
    var words = 0;
    var was_space = true;
    for i in 0..len(data) {
        let b = data[i];
        if b == 10 {
            lines = lines + 1;
        }
        let space = b == 32 || (b >= 9 && b <= 13);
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
