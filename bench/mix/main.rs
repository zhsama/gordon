fn main() {
    let n = std::env::args().nth(1).unwrap().parse::<i64>().unwrap();
    let mut x = n;
    let mut i = 0;
    while i < n {
        x = (x ^ (x >> 11)).wrapping_mul(1103515245).wrapping_add(i) & 2147483647;
        i = i.wrapping_add(1);
    }
    println!("{x}");
}
