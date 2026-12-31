fn main() {
    let n = parse_int(arg(1));
    let composite = buf(n + 1);
    var p = 2;
    while p * p <= n {
        if composite[p] == 0 {
            var k = p * p;
            while k <= n {
                composite[k] = 1;
                k = k + p;
            }
        }
        p = p + 1;
    }
    var count = 0;
    var sum = 0;
    var i = 2;
    while i <= n {
        if composite[i] == 0 {
            count = count + 1;
            sum = sum + i;
        }
        i = i + 1;
    }
    println(count);
    println(sum);
}
