// The host function treats the input as unsigned bytes. Each output value
// is the corresponding sample multiplied by gain, plus offset.
extern "C" fn calibrate(samples: str, values: vecf, gain: f64, offset: f64) -> f64;

fn main() {
    let data = read_stdin();
    let values = vecf(len(data));
    let average = calibrate(data, values, 0.5, -1.0);
    for i in 0..len(values) {
        println(values[i]);
    }
    println(average);
}
