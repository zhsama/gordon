// The wide mixed signature forces arguments onto the stack on every CPU.
extern "C" fn sequence() -> i64;

extern "C" fn blank(text_input: str, buffer: buf);

extern "C" fn observe(values: vec, step: u64) -> u64;

// A legal C name can also be a register in the target assembler.
extern "C" fn d0(x: f64) -> f64;

extern "C" fn probe(
    before: i64,
    a: f64,
    data: str,
    b: f64,
    bytes: buf,
    c: f64,
    words: vec32,
    d: f64,
    integers: vec,
    e: f64,
    floats: vecf,
    f: f64,
    alias: vec,
    g: f64,
    after: i64,
    h: f64,
    middle: u64,
    i: f64,
    tail: i64,
    j: f64,
) -> f64;

fn main() {
    let data = read_stdin();
    let raw = parse_int(arg(1));
    let values = vec(2);
    let words = vec32(3);
    let bytes = buf(4);
    let floats = vecf(1);
    values[0] = raw;
    words[2] = -2;
    bytes[3] = 0xfe;
    floats[0] = -0.0;
    blank("", buf(0));
    let result = probe(
        sequence(),
        0.5,
        data,
        1.5,
        bytes,
        2.5,
        words,
        3.5,
        values,
        4.5,
        floats,
        5.5,
        values,
        6.5,
        sequence(),
        7.5,
        observe(values, ~u64(sequence())),
        8.5,
        sequence(),
        9.5,
    );
    println(f64_bits(d0(f64_from_bits(raw))));
    println(result);
    println(values[0]);
    println(values[1]);
    println(words[2]);
    println(bytes[3]);
    println(f64_bits(floats[0]));
    println(sequence());
}
