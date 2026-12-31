fn count_byte(data: buf, needle: i64) -> i64 {
    var count = 0;
    for i in 0..len(data) {
        if data[i] == needle {
            count = count + 1;
        }
    }
    return count;
}

fn main() {
    let n = parse_int(arg(1));
    let data = buf(n);
    for i in 0..n {
        data[i] = (i * 37 + (i >> 7) + n) & 255;
    }
    var checksum = 0;
    for q in 0..64 {
        let count = count_byte(data, (n + q * 37) & 255);
        checksum = (checksum * 31 + count) & 2147483647;
    }
    println(checksum);
}
