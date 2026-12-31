fn main() {
    let path = std::env::args().nth(1).unwrap();
    let data = std::fs::read(&path).unwrap();
    let mut lines = 0usize;
    let mut words = 0usize;
    let mut was_space = true;
    let mut i = 0usize;
    while i < data.len() {
        let b = data[i];
        if b == 10 {
            lines = lines.wrapping_add(1);
        }
        let space = b == 32 || (b >= 9 && b <= 13);
        if was_space && !space {
            words = words.wrapping_add(1);
        }
        was_space = space;
        i = i.wrapping_add(1);
    }
    let n = data.len();
    println!("{lines} {words} {n}");
}
