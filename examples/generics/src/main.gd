fn main() {
    let label = demo::Pair[str, i64]("apples", 12);
    let present = demo::Some(label);
    let fallback = demo::Pair("unknown", 0);
    let order = demo::value_or(present, fallback);
    let row = demo::flip[str, i64](order);
    assert(row.left == order.right && row.right == order.left);
    print(row.left);
    print(" ");
    println(row.right);
    let note: str = demo::value_or(demo::None(), "no note");
    println(note);
}
