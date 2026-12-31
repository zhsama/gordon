fn main() {
    let text = std::env::args().nth(1).unwrap();
    println!("{text}");
}
