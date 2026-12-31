// The proof treats standard input as an arbitrary byte sequence.
fn summarize(data: str) {
    if len(data) == 0 {
        println("empty");
        return;
    }
    for i in 0..len(data) {
        assert(data[i] >= 0 && data[i] <= 255);
    }
    let first = slice(data, 0, 1);
    assert(len(first) == 1 && first[0] == data[0]);
    println(first[0]);
}

fn main() {
    if argc() > 1 {
        summarize(arg(1));
    } else {
        summarize(read_stdin());
    }
}
