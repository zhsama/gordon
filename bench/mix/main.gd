fn main() {
    let n = parse_int(arg(1));
    var x = n;
    var i = 0;
    while i < n {
        x = ((x ^ (x >> 11)) * 1103515245 + i) & 2147483647;
        i = i + 1;
    }
    println(x);
}
